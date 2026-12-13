import asyncio
import random
import time
from datetime import datetime
import asyncpg
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice, PreCheckoutQuery
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
import os

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
DB_URL = os.getenv("DATABASE_URL")
PRICE_SWEET = 30
PRICE_LUXURY = 100
BONUS_COOLDOWN = 3600
DAILY_COOLDOWN = 86400

SELL_PRICES = {
    "🧸 Мишка": 10, "❤️ Сердечко": 10, "🍰 Тортик": 30,
    "🌹 Роза": 15, "🚀 Ракета": 30, "💍 Колечко": 70
}

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
db_pool = None

class TransferStates(StatesGroup):
    waiting_for_stars = State()
    waiting_for_gift = State()

class TopUpStates(StatesGroup):
    waiting_for_amount = State()

# --- БАЗА ДАННЫХ (POSTGRESQL) ---
async def init_db():
    global db_pool
    print("=== ПОДКЛЮЧЕНИЕ К POSTGRESQL ===")
    db_pool = await asyncpg.create_pool(DB_URL)
    async with db_pool.acquire() as conn:
        # Добавляем новые поля для заданий (topup_progress, sweet_progress)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                balance INTEGER DEFAULT 100,
                last_bonus INTEGER DEFAULT 0,
                last_daily INTEGER DEFAULT 0,
                topup_progress INTEGER DEFAULT 0,
                sweet_progress INTEGER DEFAULT 0
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS inventory (
                user_id BIGINT,
                item_name TEXT,
                amount INTEGER DEFAULT 0,
                PRIMARY KEY (user_id, item_name)
            );
        """)
    print("=== БАЗА ДАННЫХ ГОТОВА ===")

async def get_user(user_id, username=""):
    async with db_pool.acquire() as conn:
        user = await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
        if not user:
            await conn.execute("INSERT INTO users (user_id, username, balance) VALUES ($1, $2, 100)", user_id, username)
            return {'balance': 100, 'last_bonus': 0, 'last_daily': 0, 'topup_progress': 0, 'sweet_progress': 0}
        if username and user['username'] != username:
            await conn.execute("UPDATE users SET username = $1 WHERE user_id = $2", username, user_id)
        return dict(user)

async def update_balance(user_id, amount):
    async with db_pool.acquire() as conn:
        await conn.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", amount, user_id)

async def update_time(user_id, column, timestamp):
    async with db_pool.acquire() as conn:
        await conn.execute(f"UPDATE users SET {column} = $1 WHERE user_id = $2", timestamp, user_id)

async def update_progress(user_id, column, amount=1):
    async with db_pool.acquire() as conn:
        await conn.execute(f"UPDATE users SET {column} = {column} + $1 WHERE user_id = $2", amount, user_id)

async def add_to_inventory(user_id, item_name):
    async with db_pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO inventory (user_id, item_name, amount) VALUES ($1, $2, 1)
            ON CONFLICT (user_id, item_name) DO UPDATE SET amount = inventory.amount + 1
        """, user_id, item_name)

async def get_inventory(user_id):
    async with db_pool.acquire() as conn:
        items = await conn.fetch("SELECT item_name, amount FROM inventory WHERE user_id = $1 AND amount > 0", user_id)
        return items

async def remove_from_inventory(user_id, item_name, amount):
    async with db_pool.acquire() as conn:
        await conn.execute("UPDATE inventory SET amount = amount - $1 WHERE user_id = $2 AND item_name = $3", amount, user_id, item_name)

async def find_user_by_username(username):
    username = username.replace("@", "")
    async with db_pool.acquire() as conn:
        user = await conn.fetchrow("SELECT user_id FROM users WHERE username = $1", username)
        return user['user_id'] if user else None

# --- МЕНЮ ---
def get_main_menu():
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"🍬 Сладкий ({PRICE_SWEET}⭐)", callback_data="open_sweet"), 
         InlineKeyboardButton(text=f"💎 Люкс ({PRICE_LUXURY}⭐)", callback_data="open_luxury")],
        [InlineKeyboardButton(text="💳 Пополнить баланс", callback_data="top_up")],
        [InlineKeyboardButton(text="📅 Ежедневный", callback_data="daily_gift"), 
         InlineKeyboardButton(text="🎁 Реклама", callback_data="watch_ad")],
        [InlineKeyboardButton(text="🎒 Инвентарь", callback_data="inventory"), 
         InlineKeyboardButton(text="💸 Переводы", callback_data="transfer_menu")],
        [InlineKeyboardButton(text="📋 Задания", callback_data="tasks")], # НОВАЯ КНОПКА
        [InlineKeyboardButton(text="🏆 Топ по балансу", callback_data="top_balance")],
        [InlineKeyboardButton(text="👤 Мой профиль", callback_data="profile")]
    ])
    return keyboard

@dp.message(Command("start"))
async def start(message: Message):
    await get_user(message.from_user.id, message.from_user.username or "")
    user = await get_user(message.from_user.id)
    await message.answer(f"Добрый день, {message.from_user.first_name}!\nТвой баланс: {user['balance']}⭐", reply_markup=get_main_menu())

# --- ЗАДАНИЯ ---
@dp.callback_query(F.data == "tasks")
async def tasks_callback(call: CallbackQuery):
    user = await get_user(call.from_user.id)
    text = (
        "📋 **Ежедневные задания:**\n\n"
        f"1. Пополни баланс на 100⭐ (Прогресс: {user['topup_progress']}/100)\n"
        "   *Награда: Бесплатный Люкс-кейс!*\n\n"
        f"2. Открой 3 сладких кейса (Прогресс: {user['sweet_progress']}/3)\n"
        "   *Награда: 40⭐*\n\n"
        "Задания сбрасываются каждый день."
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_menu")]])
    await call.message.edit_text(text, reply_markup=keyboard, parse_mode="Markdown")

# --- КЕЙСЫ С АНИМАЦИЕЙ ---
@dp.callback_query(F.data == "open_sweet")
async def sweet_callback(call: CallbackQuery):
    user_id = call.from_user.id
    user = await get_user(user_id)
    if user['balance'] < PRICE_SWEET: return await call.answer("Мало звезд!", show_alert=True)
    
    await update_balance(user_id, -PRICE_SWEET)
    await call.message.edit_text("🎰 Крутим рулетку...", reply_markup=None) # Анимация
    await asyncio.sleep(1.5) # Пауза 1.5 сек
    
    win = random.choices(["🧸 Мишка", "❤️ Сердечко", "🍰 Тортик", "💨 Ничего"], weights=[25, 20, 5, 50], k=1)[0]
    if win != "💨 Ничего":
        await add_to_inventory(user_id, win)
        msg = f"Выигрыш: {win} (в инвентарь)"
    else:
        msg = "Выигрыш: 💨 Ничего"
        
    # Обновляем прогресс задания
    await update_progress(user_id, 'sweet_progress')
    
    # Проверяем выполнение задания
    user = await get_user(user_id)
    if user['sweet_progress'] >= 3:
        await update_balance(user_id, 40)
        await update_progress(user_id, 'sweet_progress', -3) # Сбрасываем прогресс
        msg += "\n\n🎉 **Задание выполнено! Ты получил 40⭐ за 3 кейса!**"
        
    user = await get_user(user_id)
    await call.message.edit_text(f"🍬 {msg}\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu(), parse_mode="Markdown")

@dp.callback_query(F.data == "open_luxury")
async def luxury_callback(call: CallbackQuery):
    user_id = call.from_user.id
    user = await get_user(user_id)
    if user['balance'] < PRICE_LUXURY: return await call.answer("Мало звезд!", show_alert=True)
    
    await update_balance(user_id, -PRICE_LUXURY)
    await call.message.edit_text("🎰 Крутим рулетку...", reply_markup=None)
    await asyncio.sleep(1.5)
    
    win = random.choices(["🌹 Роза", "🚀 Ракета", "💍 Колечко", "💨 Ничего"], weights=[20, 5, 1, 74], k=1)[0]
    if win != "💨 Ничего":
        await add_to_inventory(user_id, win)
        msg = f"Выигрыш: {win} (в инвентарь)"
    else:
        msg = "Выигрыш: 💨 Ничего"
        
    user = await get_user(user_id)
    await call.message.edit_text(f"💎 {msg}\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

# --- ОПЛАТА С ЗАДАНИЕМ ---
@dp.callback_query(F.data == "top_up")
async def top_up_start(call: CallbackQuery, state: FSMContext):
    await call.message.edit_text("Введи сумму (например: 50, 100):\n/cancel для отмены.")
    await state.set_state(TopUpStates.waiting_for_amount)

@dp.message(TopUpStates.waiting_for_amount)
async def process_top_up_amount(message: Message, state: FSMContext):
    if message.text == "/cancel":
        await state.clear()
        return await message.answer("Отменено.", reply_markup=get_main_menu())
    try:
        amount = int(message.text)
        if amount <= 0: raise ValueError
    except:
        return await message.answer("Введи целое число больше нуля.")
    await state.clear()
    await message.answer_invoice(title="Пополнение", description=f"Покупка {amount} звезд", payload=f"topup_{amount}", provider_token="", currency="XTR", prices=[LabeledPrice(label="Звезды", amount=amount)])

@dp.pre_checkout_query()
async def pre_checkout_query(pre_checkout_q: PreCheckoutQuery):
    await pre_checkout_q.answer(ok=True)

@dp.message(F.successful_payment)
async def successful_payment(message: Message):
    amount = message.successful_payment.total_amount
    user_id = message.from_user.id
    await update_balance(user_id, amount)
    await update_progress(user_id, 'topup_progress', amount)
    
    # Проверяем задание на пополнение
    user = await get_user(user_id)
    msg = f"✅ Успешно пополнено на {amount}⭐\nБаланс: {user['balance']}⭐"
    
    if user['topup_progress'] >= 100:
        await add_to_inventory(user_id, "💎 Люкс-кейс (Бонус)") # Можно сделать просто кейс в инвентаре
        await update_progress(user_id, 'topup_progress', -100)
        msg += "\n\n🎉 **Задание выполнено! Ты получил бесплатный Люкс-кейс!**"
        
    await message.answer(msg, reply_markup=get_main_menu(), parse_mode="Markdown")

# --- БОНУСЫ (Ежедневный и Реклама) ---
@dp.callback_query(F.data == "daily_gift")
async def daily_gift_callback(call: CallbackQuery):
    user_id = call.from_user.id
    user = await get_user(user_id)
    if int(time.time()) - user['last_daily'] < DAILY_COOLDOWN: return await call.answer("Приходи позже!", show_alert=True)
    weekday = datetime.now().weekday()
    reward = 5 if weekday in [0,1] else 10 if weekday in [2,3] else 15 if weekday in [4,5] else 20
    await update_balance(user_id, reward)
    await update_time(user_id, 'last_daily', int(time.time()))
    user = await get_user(user_id)
    await call.message.edit_text(f"📅 Ежедневный подарок: {reward}⭐\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "watch_ad")
async def watch_ad_callback(call: CallbackQuery):
    user_id = call.from_user.id
    user = await get_user(user_id)
    if int(time.time()) - user['last_bonus'] < BONUS_COOLDOWN: return await call.answer("Приходи позже!", show_alert=True)
    await update_balance(user_id, 50)
    await update_time(user_id, 'last_bonus', int(time.time()))
    user = await get_user(user_id)
    await call.message.edit_text(f"🎁 Бонус за рекламу: 50⭐\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

# --- ИНВЕНТАРЬ И ПРОДАЖА ---
@dp.callback_query(F.data == "inventory")
async def inventory_callback(call: CallbackQuery):
    items = await get_inventory(call.from_user.id)
    if not items: return await call.answer("Инвентарь пуст!", show_alert=True)
    keyboard = []
    text = "🎒 Твой инвентарь:\n\n"
    for item in items:
        name = item['item_name']
        price = SELL_PRICES.get(name, 0)
        text += f"{name}: {item['amount']} шт.\n"
        keyboard.append([InlineKeyboardButton(text=f"Продать {name} (+{price}⭐)", callback_data=f"sell_{name}")])
    keyboard.append([InlineKeyboardButton(text="💰 Продать ВСЁ", callback_data="sell_all")])
    keyboard.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_menu")])
    await call.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard))

@dp.callback_query(F.data.startswith("sell_"), F.data != "sell_all")
async def sell_item_callback(call: CallbackQuery):
    item_name = call.data.replace("sell_", "")
    user_id = call.from_user.id
    items = await get_inventory(user_id)
    user_item = next((i for i in items if i['item_name'] == item_name), None)
    if not user_item or user_item['amount'] <= 0: return await call.answer("У тебя нет этого предмета!", show_alert=True)
    price = SELL_PRICES.get(item_name, 0)
    await remove_from_inventory(user_id, item_name, 1)
    await update_balance(user_id, price)
    await call.answer(f"Ты продал {item_name} за {price}⭐", show_alert=True)
    await inventory_callback(call) 

@dp.callback_query(F.data == "sell_all")
async def sell_all_callback(call: CallbackQuery):
    user_id = call.from_user.id
    items = await get_inventory(user_id)
    if not items: return await call.answer("Инвентарь пуст!", show_alert=True)
    total_stars = 0
    for item in items:
        total_stars += SELL_PRICES.get(item['item_name'], 0) * item['amount']
        await remove_from_inventory(user_id, item['item_name'], item['amount'])
    await update_balance(user_id, total_stars)
    await call.answer(f"Ты продал всё и получил {total_stars}⭐!", show_alert=True)
    await call.message.edit_text(f"✅ Ты продал весь инвентарь и получил {total_stars}⭐", reply_markup=get_main_menu())

# --- ПЕРЕВОДЫ ---
@dp.callback_query(F.data == "transfer_menu")
async def transfer_menu_callback(call: CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💸 Перевести звёзды", callback_data="transfer_stars")],
        [InlineKeyboardButton(text="🎁 Подарить предмет", callback_data="transfer_gift")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_menu")]
    ])
    await call.message.edit_text("Выбери, что хочешь перевести:", reply_markup=keyboard)

@dp.callback_query(F.data == "transfer_stars")
async def transfer_stars_start(call: CallbackQuery, state: FSMContext):
    await call.message.edit_text("Введи юзернейм и сумму через пробел (например: `@durov 50`).\nДля отмены напиши /cancel.")
    await state.set_state(TransferStates.waiting_for_stars)

@dp.message(TransferStates.waiting_for_stars)
async def process_transfer_stars(message: Message, state: FSMContext):
    if message.text == "/cancel":
        await state.clear()
        return await message.answer("Отменено.", reply_markup=get_main_menu())
    try:
        username, amount_str = message.text.split()
        amount = int(amount_str)
        if amount <= 0: raise ValueError
    except:
        return await message.answer("Ошибка! Напиши в формате: `@username 50`")
    target_id = await find_user_by_username(username)
    sender_id = message.from_user.id
    if not target_id: return await message.answer("Пользователь не найден. Он должен сначала зайти в бота.")
    if target_id == sender_id: return await message.answer("Нельзя переводить самому себе!")
    balance = (await get_user(sender_id))['balance']
    if balance < amount: return await message.answer("Недостаточно звезд!")
    await update_balance(sender_id, -amount)
    await update_balance(target_id, amount)
    await state.clear()
    await message.answer(f"✅ Ты перевел {amount}⭐ пользователю {username}!", reply_markup=get_main_menu())

@dp.callback_query(F.data == "transfer_gift")
async def transfer_gift_start(call: CallbackQuery, state: FSMContext):
    items = await get_inventory(call.from_user.id)
    if not items: return await call.answer("У тебя нет подарков!", show_alert=True)
    text = "Введи юзернейм и название подарка (например: `@durov 🧸 Мишка`).\nДоступные подарки: " + ", ".join([i['item_name'] for i in items]) + "\nДля отмены напиши /cancel."
    await call.message.edit_text(text)
    await state.set_state(TransferStates.waiting_for_gift)

@dp.message(TransferStates.waiting_for_gift)
async def process_transfer_gift(message: Message, state: FSMContext):
    if message.text == "/cancel":
        await state.clear()
        return await message.answer("Отменено.", reply_markup=get_main_menu())
    try:
        parts = message.text.split(maxsplit=1)
        username = parts[0]
        item_name = parts[1]
    except:
        return await message.answer("Ошибка! Напиши в формате: `@username 🧸 Мишка`")
    target_id = await find_user_by_username(username)
    sender_id = message.from_user.id
    if not target_id: return await message.answer("Пользователь не найден.")
    items = await get_inventory(sender_id)
    user_item = next((i for i in items if i['item_name'].lower() == item_name.lower()), None)
    if not user_item: return await message.answer("У тебя нет такого подарка.")
    await remove_from_inventory(sender_id, user_item['item_name'], 1)
    await add_to_inventory(target_id, user_item['item_name'])
    await state.clear()
    await message.answer(f"✅ Ты подарил {user_item['item_name']} пользователю {username}!", reply_markup=get_main_menu())

# --- ПРОФИЛЬ И ТОП ---
@dp.callback_query(F.data == "profile")
async def profile_callback(call: CallbackQuery):
    user = await get_user(call.from_user.id)
    await call.message.edit_text(f"👤 Профиль:\nИмя: {call.from_user.first_name}\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "top_balance")
async def top_balance_callback(call: CallbackQuery):
    async with db_pool.acquire() as conn:
        top = await conn.fetch("SELECT username, balance FROM users ORDER BY balance DESC LIMIT 10")
    text = "🏆 Топ-10 по балансу:\n\n" + "".join([f"{i}. {u['username'] or 'Игрок'} — {u['balance']}⭐\n" for i, u in enumerate(top, 1)])
    await call.message.edit_text(text, reply_markup=get_main_menu())

@dp.callback_query(F.data == "back_to_menu")
async def back_to_menu(call: CallbackQuery):
    await call.message.edit_text("Главное меню:", reply_markup=get_main_menu())

# --- КОМАНДЫ (для меню) ---
@dp.message(Command("top"))
async def top_command(message: Message):
    async with db_pool.acquire() as conn:
        top = await conn.fetch("SELECT username, balance FROM users ORDER BY balance DESC LIMIT 10")
    text = "🏆 Топ-10 по балансу:\n\n" + "".join([f"{i}. {u['username'] or 'Игрок'} — {u['balance']}⭐\n" for i, u in enumerate(top, 1)])
    await message.answer(text, reply_markup=get_main_menu())

@dp.message(Command("profile"))
async def profile_command(message: Message):
    user = await get_user(message.from_user.id)
    await message.answer(f"👤 Профиль:\nИмя: {message.from_user.first_name}\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

@dp.message(Command("inventory"))
async def inventory_command(message: Message):
    items = await get_inventory(message.from_user.id)
    if not items:
        return await message.answer("Инвентарь пуст!", reply_markup=get_main_menu())
    text = "🎒 Твой инвентарь:\n\n" + "".join([f"{item['item_name']}: {item['amount']} шт.\n" for item in items])
    await message.answer(text, reply_markup=get_main_menu())

async def main():
    await init_db()
    print("=== БОТ ЗАПУСКАЕТСЯ ===")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
