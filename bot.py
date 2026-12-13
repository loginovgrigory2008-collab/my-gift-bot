import asyncio
import random
import sqlite3
import time
from datetime import datetime
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice, PreCheckoutQuery
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

# --- НАСТРОЙКИ ---
import os
BOT_TOKEN = os.getenv("BOT_TOKEN")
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

# --- СОСТОЯНИЯ ---
class TransferStates(StatesGroup):
    waiting_for_stars = State()
    waiting_for_gift = State()

class TopUpStates(StatesGroup):
    waiting_for_amount = State() # Ждем сумму для пополнения

# --- БАЗА ДАННЫХ (без изменений) ---
def init_db():
    conn = sqlite3.connect("/tmp/users.db")
    cursor = conn.cursor()
    cursor.execute("""CREATE TABLE IF NOT EXISTS users 
                      (user_id INTEGER PRIMARY KEY, username TEXT, balance INTEGER, last_bonus INTEGER DEFAULT 0, last_daily INTEGER DEFAULT 0)""")
    cursor.execute("""CREATE TABLE IF NOT EXISTS inventory 
                      (user_id INTEGER, item_name TEXT, amount INTEGER, PRIMARY KEY (user_id, item_name))""")
    conn.commit()
    conn.close()

def get_user_data(user_id, username=""):
    conn = sqlite3.connect("/tmp/users.db")
    cursor = conn.cursor()
    cursor.execute("SELECT balance, last_bonus, last_daily FROM users WHERE user_id = ?", (user_id,))
    result = cursor.fetchone()
    if result is None:
        cursor.execute("INSERT INTO users (user_id, username, balance) VALUES (?, ?, 100)", (user_id, username))
        conn.commit()
        result = (100, 0, 0)
    elif username:
        cursor.execute("UPDATE users SET username = ? WHERE user_id = ?", (username, user_id))
        conn.commit()
    conn.close()
    return result[0], result[1], result[2]

def update_balance(user_id, amount):
    conn = sqlite3.connect("/tmp/users.db")
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, user_id))
    conn.commit()
    conn.close()

def set_time(user_id, column, timestamp):
    conn = sqlite3.connect("/tmp/users.db")
    cursor = conn.cursor()
    cursor.execute(f"UPDATE users SET {column} = ? WHERE user_id = ?", (timestamp, user_id))
    conn.commit()
    conn.close()

def add_to_inventory(user_id, item_name, amount=1):
    conn = sqlite3.connect("/tmp/users.db")
    cursor = conn.cursor()
    cursor.execute("""INSERT INTO inventory (user_id, item_name, amount) VALUES (?, ?, ?) 
                      ON CONFLICT(user_id, item_name) DO UPDATE SET amount = amount + ?""", (user_id, item_name, amount, amount))
    conn.commit()
    conn.close()

def get_inventory(user_id):
    conn = sqlite3.connect("/tmp/users.db")
    cursor = conn.cursor()
    cursor.execute("SELECT item_name, amount FROM inventory WHERE user_id = ? AND amount > 0", (user_id,))
    result = cursor.fetchall()
    conn.close()
    return result

def remove_from_inventory(user_id, item_name, amount):
    conn = sqlite3.connect("/tmp/users.db")
    cursor = conn.cursor()
    cursor.execute("UPDATE inventory SET amount = amount - ? WHERE user_id = ? AND item_name = ?", (amount, user_id, item_name))
    conn.commit()
    conn.close()

def find_user_by_username(username):
    username = username.replace("@", "")
    conn = sqlite3.connect("/tmp/users.db")
    cursor = conn.cursor()
    cursor.execute("SELECT user_id FROM users WHERE username = ?", (username,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else None

# --- МЕНЮ (ТЕПЕРЬ В ДВА СТОЛБЦА) ---
def get_main_menu():
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"🍬 Сладкий ({PRICE_SWEET}⭐)", callback_data="open_sweet"), 
         InlineKeyboardButton(text=f"💎 Люкс ({PRICE_LUXURY}⭐)", callback_data="open_luxury")],
        [InlineKeyboardButton(text="💳 Пополнить баланс", callback_data="top_up")],
        [InlineKeyboardButton(text="📅 Ежедневный", callback_data="daily_gift"), 
         InlineKeyboardButton(text="🎁 Реклама", callback_data="watch_ad")],
        [InlineKeyboardButton(text="🎒 Инвентарь", callback_data="inventory"), 
         InlineKeyboardButton(text="💸 Переводы", callback_data="transfer_menu")],
        [InlineKeyboardButton(text="🏆 Топ по балансу", callback_data="top_balance")],
        [InlineKeyboardButton(text="👤 Мой профиль", callback_data="profile")]
    ])
    return keyboard

@dp.message(Command("start"))
async def start(message: Message):
    get_user_data(message.from_user.id, message.from_user.username or "")
    await message.answer(f"Добрый день, {message.from_user.first_name}!\nТвой баланс: 100⭐", reply_markup=get_main_menu())

# --- ПОПОЛНЕНИЕ ЛЮБОЙ СУММЫ ---
@dp.callback_query(F.data == "top_up")
async def top_up_start(call: CallbackQuery, state: FSMContext):
    await call.message.edit_text("Введи, на сколько звезд хочешь пополнить баланс (например: 50, 150 или 1000).\nДля отмены напиши /cancel.")
    await state.set_state(TopUpStates.waiting_for_amount)
    await call.answer()

@dp.message(TopUpStates.waiting_for_amount)
async def process_top_up_amount(message: Message, state: FSMContext):
    if message.text == "/cancel":
        await state.clear()
        return await message.answer("Отменено.", reply_markup=get_main_menu())
        
    try:
        amount = int(message.text)
        if amount <= 0:
            raise ValueError
    except:
        return await message.answer("Пожалуйста, введи целое число больше нуля (например: 100).")
        
    await state.clear()
    
    # Выставляем счет на введенную сумму
    await message.answer_invoice(
        title="Пополнение баланса",
        description=f"Покупка {amount} звезд для игры",
        payload=f"topup_{amount}",
        provider_token="", # Для Stars всегда пусто
        currency="XTR",    # XTR = Telegram Stars
        prices=[LabeledPrice(label="Звезды", amount=amount)]
    )

@dp.pre_checkout_query()
async def pre_checkout_query(pre_checkout_q: PreCheckoutQuery):
    await pre_checkout_q.answer(ok=True)

@dp.message(F.successful_payment)
async def successful_payment(message: Message):
    amount = message.successful_payment.total_amount
    user_id = message.from_user.id
    update_balance(user_id, amount)
    new_balance, _, _ = get_user_data(user_id)
    await message.answer(f"✅ Успешная оплата!\nТы пополнил баланс на {amount}⭐.\nТвой новый баланс: {new_balance}⭐", reply_markup=get_main_menu())

# --- ОСТАЛЬНЫЕ ФУНКЦИИ (без изменений) ---
@dp.callback_query(F.data == "open_sweet")
async def sweet_callback(call: CallbackQuery):
    user_id = call.from_user.id
    balance, _, _ = get_user_data(user_id)
    if balance < PRICE_SWEET: return await call.answer("Мало звезд!", show_alert=True)
    update_balance(user_id, -PRICE_SWEET)
    win = random.choices(["🧸 Мишка", "❤️ Сердечко", "🍰 Тортик", "💨 Ничего"], weights=[25, 20, 5, 50], k=1)[0]
    if win != "💨 Ничего": add_to_inventory(user_id, win); msg = f"Выигрыш: {win} (в инвентарь)"
    else: msg = "Выигрыш: 💨 Ничего"
    await call.message.edit_text(f"🍬 {msg}\nБаланс: {get_user_data(user_id)[0]}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "open_luxury")
async def luxury_callback(call: CallbackQuery):
    user_id = call.from_user.id
    balance, _, _ = get_user_data(user_id)
    if balance < PRICE_LUXURY: return await call.answer("Мало звезд!", show_alert=True)
    update_balance(user_id, -PRICE_LUXURY)
    win = random.choices(["🌹 Роза", "🚀 Ракета", "💍 Колечко", "💨 Ничего"], weights=[20, 5, 1, 74], k=1)[0]
    if win != "💨 Ничего": add_to_inventory(user_id, win); msg = f"Выигрыш: {win} (в инвентарь)"
    else: msg = "Выигрыш: 💨 Ничего"
    await call.message.edit_text(f"💎 {msg}\nБаланс: {get_user_data(user_id)[0]}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "daily_gift")
async def daily_gift_callback(call: CallbackQuery):
    user_id = call.from_user.id
    balance, _, last_daily = get_user_data(user_id)
    if int(time.time()) - last_daily < DAILY_COOLDOWN: return await call.answer("Приходи позже!", show_alert=True)
    weekday = datetime.now().weekday()
    reward = 5 if weekday in [0,1] else 10 if weekday in [2,3] else 15 if weekday in [4,5] else 20
    update_balance(user_id, reward); set_time(user_id, "last_daily", int(time.time()))
    await call.message.edit_text(f"📅 Ежедневный подарок: {reward}⭐\nБаланс: {get_user_data(user_id)[0]}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "watch_ad")
async def watch_ad_callback(call: CallbackQuery):
    user_id = call.from_user.id
    balance, last_bonus, _ = get_user_data(user_id)
    if int(time.time()) - last_bonus < BONUS_COOLDOWN: return await call.answer("Приходи позже!", show_alert=True)
    update_balance(user_id, 50); set_time(user_id, "last_bonus", int(time.time()))
    await call.message.edit_text(f"🎁 Бонус за рекламу: 50⭐\nБаланс: {get_user_data(user_id)[0]}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "inventory")
async def inventory_callback(call: CallbackQuery):
    items = get_inventory(call.from_user.id)
    if not items: return await call.answer("Инвентарь пуст!", show_alert=True)
    keyboard = []
    text = "🎒 Твой инвентарь (нажми, чтобы продать 1 шт):\n\n"
    for item_name, amount in items:
        price = SELL_PRICES.get(item_name, 0)
        text += f"{item_name}: {amount} шт.\n"
        keyboard.append([InlineKeyboardButton(text=f"Продать {item_name} (+{price}⭐)", callback_data=f"sell_{item_name}")])
    keyboard.append([InlineKeyboardButton(text="💰 Продать ВСЁ", callback_data="sell_all")])
    keyboard.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_menu")])
    await call.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard))

@dp.callback_query(F.data.startswith("sell_"), F.data != "sell_all")
async def sell_item_callback(call: CallbackQuery):
    item_name = call.data.replace("sell_", "")
    user_id = call.from_user.id
    items = get_inventory(user_id)
    user_item = next((i for i in items if i[0] == item_name), None)
    if not user_item or user_item[1] <= 0: return await call.answer("У тебя нет этого предмета!", show_alert=True)
    price = SELL_PRICES.get(item_name, 0)
    remove_from_inventory(user_id, item_name, 1)
    update_balance(user_id, price)
    await call.answer(f"Ты продал {item_name} за {price}⭐", show_alert=True)
    await inventory_callback(call) 

@dp.callback_query(F.data == "sell_all")
async def sell_all_callback(call: CallbackQuery):
    user_id = call.from_user.id
    items = get_inventory(user_id)
    if not items: return await call.answer("Инвентарь пуст!", show_alert=True)
    total_stars = 0
    for item_name, amount in items:
        total_stars += SELL_PRICES.get(item_name, 0) * amount
        remove_from_inventory(user_id, item_name, amount)
    update_balance(user_id, total_stars)
    await call.answer(f"Ты продал всё и получил {total_stars}⭐!", show_alert=True)
    await call.message.edit_text(f"✅ Ты продал весь инвентарь и получил {total_stars}⭐", reply_markup=get_main_menu())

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
    target_id = find_user_by_username(username)
    sender_id = message.from_user.id
    if not target_id: return await message.answer("Пользователь не найден. Он должен сначала зайти в бота.")
    if target_id == sender_id: return await message.answer("Нельзя переводить самому себе!")
    balance, _, _ = get_user_data(sender_id)
    if balance < amount: return await message.answer("Недостаточно звезд!")
    update_balance(sender_id, -amount)
    update_balance(target_id, amount)
    await state.clear()
    await message.answer(f"✅ Ты перевел {amount}⭐ пользователю {username}!", reply_markup=get_main_menu())
    try: await bot.send_message(target_id, f"💸 Тебе перевели {amount}⭐ от @{message.from_user.username}!")
    except: pass

@dp.callback_query(F.data == "transfer_gift")
async def transfer_gift_start(call: CallbackQuery, state: FSMContext):
    items = get_inventory(call.from_user.id)
    if not items: return await call.answer("У тебя нет подарков!", show_alert=True)
    text = "Введи юзернейм и название подарка (например: `@durov 🧸 Мишка`).\nДоступные подарки: " + ", ".join([i[0] for i in items]) + "\nДля отмены напиши /cancel."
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
    target_id = find_user_by_username(username)
    sender_id = message.from_user.id
    if not target_id: return await message.answer("Пользователь не найден.")
    items = get_inventory(sender_id)
    user_item = next((i for i in items if i[0].lower() == item_name.lower()), None)
    if not user_item: return await message.answer("У тебя нет такого подарка.")
    remove_from_inventory(sender_id, user_item[0], 1)
    add_to_inventory(target_id, user_item[0], 1)
    await state.clear()
    await message.answer(f"✅ Ты подарил {user_item[0]} пользователю {username}!", reply_markup=get_main_menu())
    try: await bot.send_message(target_id, f"🎁 Тебе подарили {user_item[0]} от @{message.from_user.username}!")
    except: pass

@dp.callback_query(F.data == "top_balance")
async def top_balance_callback(call: CallbackQuery):
    conn = sqlite3.connect("users.db"); cursor = conn.cursor()
    cursor.execute("SELECT username, balance FROM users ORDER BY balance DESC LIMIT 10")
    top = cursor.fetchall(); conn.close()
    text = "🏆 Топ-10 по балансу:\n\n" + "".join([f"{i}. @{u if u else 'Игрок'} — {b}⭐\n" for i, (u, b) in enumerate(top, 1)])
    await call.message.edit_text(text, reply_markup=get_main_menu())

@dp.callback_query(F.data == "profile")
async def profile_callback(call: CallbackQuery):
    user_id = call.from_user.id
    balance, _, _ = get_user_data(user_id)
    await call.message.edit_text(f"👤 Профиль:\nИмя: {call.from_user.first_name}\nБаланс: {balance}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "back_to_menu")
async def back_to_menu(call: CallbackQuery):
    await call.message.edit_text("Главное меню:", reply_markup=get_main_menu())

async def main():
    try:
        print("=== ПОПЫТКА ИНИЦИАЛИЗАЦИИ БАЗЫ ДАННЫХ ===")
        init_db()
        print("=== БАЗА ДАННЫХ УСПЕШНО ИНИЦИАЛИЗИРОВАНА ===")
        print("=== ЗАПУСК БОТА (POLLING) ===")
        await dp.start_polling(bot)
    except Exception as e:
        print(f"!!! КРИТИЧЕСКАЯ ОШИБКА В MAIN: {e} !!!")
# --- АДМИН-КОМАНДА ДЛЯ ПРОСМОТРА БАЛАНСА ЗВЁЗД ---
@dp.message(Command("admin_balance"))
async def admin_balance(message: Message):
    # Вставь свой ID вместо 8353945226
    ADMIN_ID = 8353945226 
    
    if message.from_user.id != ADMIN_ID:
        await message.answer("У вас нет прав для этой команды.")
        return
        
    try:
        star_balance = await bot.get_my_star_balance()
        await message.answer(f"⭐ Баланс звёзд бота: {star_balance}")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")

if __name__ == "__main__":
    asyncio.run(main())
