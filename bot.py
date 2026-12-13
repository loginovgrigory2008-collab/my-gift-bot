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

# --- БАЗА ДАННЫХ ---
async def init_db():
    global db_pool
    print("=== ПОДКЛЮЧЕНИЕ К POSTGRESQL ===")
    db_pool = await asyncpg.create_pool(DB_URL)
    async with db_pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                balance INTEGER DEFAULT 100,
                last_bonus INTEGER DEFAULT 0,
                last_daily INTEGER DEFAULT 0,
                daily_sweet INTEGER DEFAULT 0,
                daily_spent INTEGER DEFAULT 0,
                daily_sweet_claimed INTEGER DEFAULT 0,
                daily_spent_claimed INTEGER DEFAULT 0,
                weekly_topup INTEGER DEFAULT 0,
                weekly_cases INTEGER DEFAULT 0,
                subscribed INTEGER DEFAULT 0,
                last_daily_reset DATE DEFAULT CURRENT_DATE,
                last_weekly_reset DATE DEFAULT CURRENT_DATE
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
            user = await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
        elif username and user['username'] != username:
            await conn.execute("UPDATE users SET username = $1 WHERE user_id = $2", username, user_id)
        
        today = datetime.now().date()
        if user['last_daily_reset'] != today:
            await conn.execute("UPDATE users SET daily_sweet = 0, daily_spent = 0, daily_sweet_claimed = 0, daily_spent_claimed = 0, last_daily_reset = $1 WHERE user_id = $2", today, user_id)
            user = await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)

        if datetime.now().weekday() == 0 and user['last_weekly_reset'] != today:
            await conn.execute("UPDATE users SET weekly_topup = 0, weekly_cases = 0, last_weekly_reset = $1 WHERE user_id = $2", today, user_id)
            user = await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
            
        return dict(user)

async def update_balance(user_id, amount):
    async with db_pool.acquire() as conn:
        await conn.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", amount, user_id)

async def update_field(user_id, column, amount=1):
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
        return await conn.fetch("SELECT item_name, amount FROM inventory WHERE user_id = $1 AND amount > 0", user_id)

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
        [InlineKeyboardButton(text="📋 Задания", callback_data="tasks_menu")],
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
@dp.callback_query(F.data == "tasks_menu")
async def tasks_menu(call: CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📅 Ежедневные", callback_data="tasks_daily")],
        [InlineKeyboardButton(text="📆 Еженедельные", callback_data="tasks_weekly")],
        [InlineKeyboardButton(text="🏆 Одноразовые", callback_data="tasks_once")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_menu")]
    ])
    await call.message.edit_text("Выбери категорию заданий:", reply_markup=keyboard)

@dp.callback_query(F.data == "tasks_daily")
async def tasks_daily(call: CallbackQuery):
    user = await get_user(call.from_user.id)
    sweet_status = "✅" if user['daily_sweet_claimed'] == 1 else f"{user['daily_sweet']}/3"
    spent_status = "✅" if user['daily_spent_claimed'] == 1 else f"{user['daily_spent']}/50"
    text = (
        "📅 **Ежедневные задания:**\n\n"
        f"1. Открой 3 сладких кейса (Прогресс: {sweet_status})\n   *Награда: 40⭐*\n\n"
        f"2. Потрать 50⭐ на кейсы (Прогресс: {spent_status})\n   *Награда: Бесплатный Сладкий кейс*"
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="tasks_menu")]])
    await call.message.edit_text(text, reply_markup=keyboard, parse_mode="Markdown")

@dp.callback_query(F.data == "tasks_weekly")
async def tasks_weekly(call: CallbackQuery):
    user = await get_user(call.from_user.id)
    text = (
        "📆 **Еженедельные задания:**\n\n"
        f"1. Пополни баланс на 100⭐ (Прогресс: {user['weekly_topup']}/100)\n   *Награда: Бесплатный Люкс-кейс*\n\n"
        f"2. Открой 10 кейсов за неделю (Прогресс: {user['weekly_cases']}/10)\n   *Награда: 200⭐*"
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="tasks_menu")]])
    await call.message.edit_text(text, reply_markup=keyboard, parse_mode="Markdown")

@dp.callback_query(F.data == "tasks_once")
async def tasks_once(call: CallbackQuery):
    user = await get_user(call.from_user.id)
    status = "✅ Выполнено" if user['subscribed'] == 1 else "❌ Не выполнено"
    text = (
        "🏆 **Одноразовые задания:**\n\n"
        "1. Подписаться на наш Telegram-канал\n   *Награда: 100⭐*\n"
        f"   Статус: {status}"
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Подписаться", url="https://t.me/your_channel")],
        [InlineKeyboardButton(text="Проверить", callback_data="check_sub")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="tasks_menu")]
    ])
    await call.message.edit_text(text, reply_markup=keyboard, parse_mode="Markdown")

@dp.callback_query(F.data == "check_sub")
async def check_sub(call: CallbackQuery):
    user = await get_user(call.from_user.id)
    if user['subscribed'] == 1: return await call.answer("Ты уже выполнил это задание!", show_alert=True)
    await update_field(call.from_user.id, 'subscribed', 1)
    await update_balance(call.from_user.id, 100)
    await call.answer("Задание выполнено! Ты получил 100⭐", show_alert=True)
    await tasks_once(call)

# --- КЕЙСЫ ---
@dp.callback_query(F.data == "open_sweet")
async def sweet_callback(call: CallbackQuery):
    user_id = call.from_user.id
    user = await get_user(user_id)
    if user['balance'] < PRICE_SWEET: return await call.answer("Мало звезд!", show_alert=True)
    
    await update_balance(user_id, -PRICE_SWEET)
    await update_field(user_id, 'daily_spent', PRICE_SWEET)
    await update_field(user_id, 'weekly_cases')
    
    await call.message.edit_text("🎰 Крутим рулетку...", reply_markup=None)
    await asyncio.sleep(1.5)
    
    win = random.choices(["🧸 Мишка", "❤️ Сердечко", "🍰 Тортик", "💨 Ничего"], weights=[25, 20, 5, 50], k=1)[0]
    if win != "💨 Ничего":
        await add_to_inventory(user_id, win)
        msg = f"Выигрыш: {win} (в инвентарь)"
    else:
        msg = "Выигрыш: 💨 Ничего"
        
    await update_field(user_id, 'daily_sweet')
    user = await get_user(user_id)
    
    if user['daily_sweet'] >= 3 and user['daily_sweet_claimed'] == 0:
        await update_balance(user_id, 40)
        await update_field(user_id, 'daily_sweet_claimed', 1)
        msg += "\n\n🎉 **Задание выполнено! Ты получил 40⭐ за 3 кейса!**"
    if user['daily_spent'] >= 50 and user['daily_spent_claimed'] == 0:
        await add_to_inventory(user_id, "🍬 Сладкий кейс (Бонус)")
        await update_field(user_id, 'daily_spent_claimed', 1)
        msg += "\n\n🎉 **Задание выполнено! Ты получил бесплатный Сладкий кейс!**"
        
    user = await get_user(user_id)
    await call.message.edit_text(f"🍬 {msg}\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu(), parse_mode="Markdown")

@dp.callback_query(F.data == "open_luxury")
async def luxury_callback(call: CallbackQuery):
    user_id = call.from_user.id
    user = await get_user(user_id)
    if user['balance'] < PRICE_LUXURY: return await call.answer("Мало звезд!", show_alert=True)
    
    await update_balance(user_id, -PRICE_LUXURY)
    await update_field(user_id, 'daily_spent', PRICE_LUXURY)
    await update_field(user_id, 'weekly_cases')
    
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

# --- ОТКРЫТИЕ БОНУСНЫХ КЕЙСОВ ---
@dp.callback_query(F.data.startswith("open_bonus_"))
async def open_bonus_callback(call: CallbackQuery):
    item_name = call.data.replace("open_bonus_", "")
    user_id = call.from_user.id
    
    items = await get_inventory(user_id)
    user_item = next((i for i in items if i['item_name'] == item_name), None)
    if not user_item or user_item['amount'] <= 0:
        return await call.answer("У тебя нет такого кейса!", show_alert=True)
        
    await remove_from_inventory(user_id, item_name, 1)
    
    await call.message.edit_text("🎰 Крутим рулетку...", reply_markup=None)
    await asyncio.sleep(1.5)
    
    win = random.choices(["🧸 Мишка", "❤️ Сердечко", "🍰 Тортик", "💨 Ничего"], weights=[25, 20, 5, 50], k=1)[0]
    if win != "💨 Ничего":
        await add_to_inventory(user_id, win)
        msg = f"Выигрыш: {win} (в инвентарь)"
    else:
        msg = "Выигрыш: 💨 Ничего"
        
    await update_field(user_id, 'daily_sweet')
    await update_field(user_id, 'weekly_cases')
    
    user = await get_user(user_id)
    await call.message.edit_text(f"🍬 {msg}\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

# --- БОНУСЫ ---
@dp.callback_query(F.data == "watch_ad")
async def watch_ad_callback(call: CallbackQuery):
    user_id = call.from_user.id
    user = await get_user(user_id)
    if int(time.time()) - user['last_bonus'] < BONUS_COOLDOWN: 
        return await call.answer("Приходи позже! Следующий бонус через час.", show_alert=True)
    
    await update_balance(user_id, 50)
    async with db_pool.acquire() as conn:
        await conn.execute("UPDATE users SET last_bonus = $1 WHERE user_id = $2", int(time.time()), user_id)
    
    user = await get_user(user_id)
    await call.answer("Реклама просмотрена! Бонус начислен.", show_alert=True)
    await call.message.edit_text(f"🎁 Бонус за рекламу: 50⭐\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "daily_gift")
async def daily_gift_callback(call: CallbackQuery):
    user_id = call.from_user.id
    user = await get_user(user_id)
    if int(time.time()) - user['last_daily'] < 86400: 
        return await call.answer("Приходи позже! Следующий подарок завтра.", show_alert=True)
    
    weekday = datetime.now().weekday()
    reward = 5 if weekday in [0,1] else 10 if weekday in [2,3] else 15 if weekday in [4,5] else 20
    await update_balance(user_id, reward)
    async with db_pool.acquire() as conn:
        await conn.execute("UPDATE users SET last_daily = $1 WHERE user_id = $2", int(time.time()), user_id)
    
    user = await get_user(user_id)
    await call.message.edit_text(f"📅 Ежедневный подарок: {reward}⭐\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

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

async def main():
    await init_db()
    print("=== БОТ ЗАПУСКАЕТСЯ ===")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
