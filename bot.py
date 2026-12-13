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
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                balance INTEGER DEFAULT 100,
                last_bonus INTEGER DEFAULT 0,
                last_daily INTEGER DEFAULT 0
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
            return {'balance': 100, 'last_bonus': 0, 'last_daily': 0}
        if username and user['username'] != username:
            await conn.execute("UPDATE users SET username = $1 WHERE user_id = $2", username, user_id)
        return dict(user)

async def update_balance(user_id, amount):
    async with db_pool.acquire() as conn:
        await conn.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", amount, user_id)

async def update_time(user_id, column, timestamp):
    async with db_pool.acquire() as conn:
        await conn.execute(f"UPDATE users SET {column} = $1 WHERE user_id = $2", timestamp, user_id)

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

# --- МЕНЮ И КОМАНДЫ ---
def get_main_menu():
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"🍬 Сладкий ({PRICE_SWEET}⭐)", callback_data="open_sweet"), 
         InlineKeyboardButton(text=f"💎 Люкс ({PRICE_LUXURY}⭐)", callback_data="open_luxury")],
        [InlineKeyboardButton(text="💳 Пополнить баланс", callback_data="top_up")],
        [InlineKeyboardButton(text="📅 Ежедневный", callback_data="daily_gift"), 
         InlineKeyboardButton(text="🎁 Реклама", callback_data="watch_ad")],
        [InlineKeyboardButton(text="🎒 Инвентарь", callback_data="inventory")],
        [InlineKeyboardButton(text="🏆 Топ по балансу", callback_data="top_balance")],
        [InlineKeyboardButton(text="👤 Мой профиль", callback_data="profile")]
    ])
    return keyboard

@dp.message(Command("start"))
async def start(message: Message):
    await get_user(message.from_user.id, message.from_user.username or "")
    user = await get_user(message.from_user.id)
    await message.answer(f"Добрый день, {message.from_user.first_name}!\nТвой баланс: {user['balance']}⭐", reply_markup=get_main_menu())

# --- КЕЙСЫ ---
@dp.callback_query(F.data == "open_sweet")
async def sweet_callback(call: CallbackQuery):
    user_id = call.from_user.id
    user = await get_user(user_id)
    if user['balance'] < PRICE_SWEET: return await call.answer("Мало звезд!", show_alert=True)
    await update_balance(user_id, -PRICE_SWEET)
    win = random.choices(["🧸 Мишка", "❤️ Сердечко", "🍰 Тортик", "💨 Ничего"], weights=[25, 20, 5, 50], k=1)[0]
    if win != "💨 Ничего":
        await add_to_inventory(user_id, win)
        msg = f"Выигрыш: {win} (в инвентарь)"
    else:
        msg = "Выигрыш: 💨 Ничего"
    user = await get_user(user_id)
    await call.message.edit_text(f"🍬 {msg}\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "open_luxury")
async def luxury_callback(call: CallbackQuery):
    user_id = call.from_user.id
    user = await get_user(user_id)
    if user['balance'] < PRICE_LUXURY: return await call.answer("Мало звезд!", show_alert=True)
    await update_balance(user_id, -PRICE_LUXURY)
    win = random.choices(["🌹 Роза", "🚀 Ракета", "💍 Колечко", "💨 Ничего"], weights=[20, 5, 1, 74], k=1)[0]
    if win != "💨 Ничего":
        await add_to_inventory(user_id, win)
        msg = f"Выигрыш: {win} (в инвентарь)"
    else:
        msg = "Выигрыш: 💨 Ничего"
    user = await get_user(user_id)
    await call.message.edit_text(f"💎 {msg}\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

# --- БОНУСЫ ---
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
    await message.answer_invoice(title="Пополнение", description=f"Покупка {amount} звезд", payload="topup", provider_token="", currency="XTR", prices=[LabeledPrice(label="Звезды", amount=amount)])

@dp.pre_checkout_query()
async def pre_checkout_query(pre_checkout_q: PreCheckoutQuery):
    await pre_checkout_q.answer(ok=True)

@dp.message(F.successful_payment)
async def successful_payment(message: Message):
    amount = message.successful_payment.total_amount
    await update_balance(message.from_user.id, amount)
    user = await get_user(message.from_user.id)
    await message.answer(f"✅ Успешно пополнено на {amount}⭐\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

# --- ПРОФИЛЬ И ИНВЕНТАРЬ ---
@dp.callback_query(F.data == "profile")
async def profile_callback(call: CallbackQuery):
    user = await get_user(call.from_user.id)
    await call.message.edit_text(f"👤 Профиль:\nИмя: {call.from_user.first_name}\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "inventory")
async def inventory_callback(call: CallbackQuery):
    items = await get_inventory(call.from_user.id)
    if not items: return await call.answer("Инвентарь пуст!", show_alert=True)
    text = "🎒 Твой инвентарь:\n\n" + "".join([f"{item['item_name']}: {item['amount']} шт.\n" for item in items])
    await call.message.edit_text(text, reply_markup=get_main_menu())

@dp.callback_query(F.data == "top_balance")
async def top_balance_callback(call: CallbackQuery):
    async with db_pool.acquire() as conn:
        top = await conn.fetch("SELECT username, balance FROM users ORDER BY balance DESC LIMIT 10")
    text = "🏆 Топ-10 по балансу:\n\n" + "".join([f"{i}. {u['username'] or 'Игрок'} — {u['balance']}⭐\n" for i, u in enumerate(top, 1)])
    await call.message.edit_text(text, reply_markup=get_main_menu())

async def main():
    await init_db()
    print("=== БОТ ЗАПУСКАЕТСЯ ===")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
