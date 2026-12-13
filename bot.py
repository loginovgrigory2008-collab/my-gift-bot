import asyncio
import random
import time
from datetime import datetime
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice, PreCheckoutQuery
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
import os

BOT_TOKEN = os.getenv("BOT_TOKEN")
PRICE_SWEET = 30
PRICE_LUXURY = 100
BONUS_COOLDOWN = 3600
DAILY_COOLDOWN = 86400

# Временная "база данных" в памяти
user_data = {}
inventories = {}

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

class TransferStates(StatesGroup):
    waiting_for_stars = State()
    waiting_for_gift = State()

class TopUpStates(StatesGroup):
    waiting_for_amount = State()

def get_user(user_id, username=""):
    if user_id not in user_data:
        user_data[user_id] = {'balance': 100, 'last_bonus': 0, 'last_daily': 0, 'username': username}
    elif username and not user_data[user_id].get('username'):
        user_data[user_id]['username'] = username
    return user_data[user_id]

def update_balance(user_id, amount):
    if user_id not in user_data:
        get_user(user_id)
    user_data[user_id]['balance'] += amount

def add_to_inventory(user_id, item_name):
    if user_id not in inventories:
        inventories[user_id] = {}
    inventories[user_id][item_name] = inventories[user_id].get(item_name, 0) + 1

def remove_from_inventory(user_id, item_name, amount=1):
    if user_id in inventories and item_name in inventories[user_id]:
        inventories[user_id][item_name] -= amount
        if inventories[user_id][item_name] <= 0:
            del inventories[user_id][item_name]

def get_inventory(user_id):
    return list(inventories.get(user_id, {}).items())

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
    get_user(message.from_user.id, message.from_user.username or "")
    await message.answer(f"Добрый день, {message.from_user.first_name}!\nТвой баланс: {get_user(message.from_user.id)['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "open_sweet")
async def sweet_callback(call: CallbackQuery):
    user_id = call.from_user.id
    if get_user(user_id)['balance'] < PRICE_SWEET: return await call.answer("Мало звезд!", show_alert=True)
    update_balance(user_id, -PRICE_SWEET)
    win = random.choices(["🧸 Мишка", "❤️ Сердечко", "🍰 Тортик", "💨 Ничего"], weights=[25, 20, 5, 50], k=1)[0]
    if win != "💨 Ничего": add_to_inventory(user_id, win); msg = f"Выигрыш: {win} (в инвентарь)"
    else: msg = "Выигрыш: 💨 Ничего"
    await call.message.edit_text(f"🍬 {msg}\nБаланс: {get_user(user_id)['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "open_luxury")
async def luxury_callback(call: CallbackQuery):
    user_id = call.from_user.id
    if get_user(user_id)['balance'] < PRICE_LUXURY: return await call.answer("Мало звезд!", show_alert=True)
    update_balance(user_id, -PRICE_LUXURY)
    win = random.choices(["🌹 Роза", "🚀 Ракета", "💍 Колечко", "💨 Ничего"], weights=[20, 5, 1, 74], k=1)[0]
    if win != "💨 Ничего": add_to_inventory(user_id, win); msg = f"Выигрыш: {win} (в инвентарь)"
    else: msg = "Выигрыш: 💨 Ничего"
    await call.message.edit_text(f"💎 {msg}\nБаланс: {get_user(user_id)['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "daily_gift")
async def daily_gift_callback(call: CallbackQuery):
    user_id = call.from_user.id
    if int(time.time()) - get_user(user_id)['last_daily'] < DAILY_COOLDOWN: return await call.answer("Приходи позже!", show_alert=True)
    weekday = datetime.now().weekday()
    reward = 5 if weekday in [0,1] else 10 if weekday in [2,3] else 15 if weekday in [4,5] else 20
    update_balance(user_id, reward); get_user(user_id)['last_daily'] = int(time.time())
    await call.message.edit_text(f"📅 Ежедневный подарок: {reward}⭐\nБаланс: {get_user(user_id)['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "watch_ad")
async def watch_ad_callback(call: CallbackQuery):
    user_id = call.from_user.id
    if int(time.time()) - get_user(user_id)['last_bonus'] < BONUS_COOLDOWN: return await call.answer("Приходи позже!", show_alert=True)
    update_balance(user_id, 50); get_user(user_id)['last_bonus'] = int(time.time())
    await call.message.edit_text(f"🎁 Бонус за рекламу: 50⭐\nБаланс: {get_user(user_id)['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "inventory")
async def inventory_callback(call: CallbackQuery):
    items = get_inventory(call.from_user.id)
    if not items: return await call.answer("Инвентарь пуст!", show_alert=True)
    text = "🎒 Твой инвентарь:\n\n" + "".join([f"{name}: {amount} шт.\n" for name, amount in items])
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_menu")]])
    await call.message.edit_text(text, reply_markup=keyboard)

@dp.callback_query(F.data == "top_balance")
async def top_balance_callback(call: CallbackQuery):
    top = sorted(user_data.items(), key=lambda x: x[1]['balance'], reverse=True)[:10]
    text = "🏆 Топ-10 по балансу:\n\n" + "".join([f"{i}. {u.get('username', 'Игрок')} — {u['balance']}⭐\n" for i, (uid, u) in enumerate(top, 1)])
    await call.message.edit_text(text, reply_markup=get_main_menu())

@dp.callback_query(F.data == "profile")
async def profile_callback(call: CallbackQuery):
    user = get_user(call.from_user.id)
    await call.message.edit_text(f"👤 Профиль:\nИмя: {call.from_user.first_name}\nБаланс: {user['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "back_to_menu")
async def back_to_menu(call: CallbackQuery):
    await call.message.edit_text("Главное меню:", reply_markup=get_main_menu())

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
    update_balance(message.from_user.id, amount)
    await message.answer(f"✅ Успешно пополнено на {amount}⭐\nБаланс: {get_user(message.from_user.id)['balance']}⭐", reply_markup=get_main_menu())

@dp.callback_query(F.data == "transfer_menu")
async def transfer_menu_callback(call: CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_menu")]])
    await call.message.edit_text("Переводы пока недоступны в этой версии.", reply_markup=keyboard)

async def main():
    print("=== БОТ ЗАПУСКАЕТСЯ ===")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
