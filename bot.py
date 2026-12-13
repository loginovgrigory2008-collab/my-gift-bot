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

# --- ОПЛАТА ---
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
    await update_field(user_id, 'weekly_topup', amount)
    
    user = await get_user(user_id)
    msg = f"✅ Успешно пополнено на {amount}⭐\nБаланс: {user['balance']}⭐"
    
    if user['weekly_topup'] >= 100:
        await add_to_inventory(user_id, "💎 Люкс-кейс (Бонус)")
        await update_field(user_id, 'weekly_topup', -100)
        msg += "\n\n🎉 **Еженедельное задание выполнено! Ты получил бесплатный Люкс-кейс!**"
        
    await message.answer(msg, reply_markup=get_main_menu(), parse_mode="Markdown")

# --- ИНВЕНТАРЬ, ПРОФИЛЬ, БОНУСЫ ---
@dp.callback_query(F.data == "daily_gift")
async def daily_gift_callback(call: CallbackQuery):
    user_id = call.from_user.id
    user = await get_user(user_id)
    if int(time.time()) - user['last_daily'] < 86400: return await call.answer("Приходи позже!", show_alert=True)
    weekday = datetime.now().weekday()
    reward = 5 if weekday in [0,1] else 10 if weekday in [2,3] else 15 if weekday in [4,5] else 20
    await update_balance(user_id, reward)
    async with db_pool.acquire() as conn:
        await conn.execute("UPDATE users SET last_daily = $1 WHERE user_id = $2", int(time.time()), user_id)
    user = await get_user(user_id)
    await call.message.edit_text(f"📅 Ежедневный подарок: {reward}⭐\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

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
        if "Бонус" in name:
            keyboard.append([InlineKeyboardButton(text=f"🎁 Открыть {name}", callback_data=f"open_bonus_{name}")])
        elif price > 0:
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
        price = SELL_PRICES.get(item['item_name'], 0)
        if price > 0:
            total_stars += price * item['amount']
            await remove_from_inventory(user_id, item['item_name'], item['amount'])
    await update_balance(user_id, total_stars)
    await call.answer(f"Ты продал всё и получил {total_stars}⭐!", show_alert=True)
    await call.message.edit_text(f"✅ Ты продал весь инвентарь и получил {total_stars}⭐", reply_markup=get_main_menu())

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
