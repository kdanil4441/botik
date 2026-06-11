import asyncio
import logging
from datetime import datetime, date
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import aiosqlite
import aiocron

# ================= НАСТРОЙКИ =================
BOT_TOKEN = '8875199245:AAGn5WVouqgorHF7KswN04_vu3x-unvKk2M'

# Инициализация
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
DB_NAME = "reminders.db"


# ================= FSM СОСТОЯНИЯ =================
class AddEvent(StatesGroup):
    waiting_for_name = State()
    waiting_for_date = State()


# =============================================
# 1. РАБОТА С БАЗОЙ ДАННЫХ (Многопользовательская)
# =============================================
async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                day INTEGER NOT NULL,
                month INTEGER NOT NULL
            )
        ''')
        await db.commit()


async def add_event(user_id: int, name: str, day: int, month: int) -> int:
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            'INSERT INTO events (user_id, name, day, month) VALUES (?, ?, ?, ?)',
            (user_id, name, day, month)
        )
        await db.commit()
        return cursor.lastrowid


async def get_user_events(user_id: int):
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute('SELECT id, name, day, month FROM events WHERE user_id = ? ORDER BY id', (user_id,))
        return await cursor.fetchall()


async def get_all_events_for_cron():
    """Получает все события всех пользователей для рассылки"""
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute('SELECT user_id, name, day, month FROM events')
        return await cursor.fetchall()


async def delete_event(user_id: int, event_id: int) -> bool:
    """Удаляет событие конкретного пользователя и сдвигает его ID"""
    async with aiosqlite.connect(DB_NAME) as db:
        # Удаляем только если событие принадлежит этому пользователю (безопасность)
        await db.execute('DELETE FROM events WHERE id = ? AND user_id = ?', (event_id, user_id))

        # Сдвигаем ID только для этого пользователя
        await db.execute('UPDATE events SET id = id - 1 WHERE user_id = ? AND id > ?', (user_id, event_id))

        await db.commit()
        return True


# =============================================
# 2. ЛОГИКА РАСЧЕТА ДАТ
# =============================================
def get_days_until(month: int, day: int) -> int:
    today = date.today()
    try:
        event_date = date(today.year, month, day)
    except ValueError:
        return 999
    if event_date < today:
        event_date = date(today.year + 1, month, day)
    return (event_date - today).days


# =============================================
# 3. ПЛАНИРОВЩИК (РАССЫЛКА ВСЕМ ПОЛЬЗОВАТЕЛЯМ)
# =============================================
@aiocron.crontab('0 12 * * *')  # Каждый день в 12:00
async def check_midday_reminders():
    events = await get_all_events_for_cron()
    for user_id, name, day, month in events:
        days_left = get_days_until(month, day)
        if days_left in [7, 3, 1]:
            msg = f"⏰ <b>Напоминание!</b>\nДо события «{name}» осталось <b>{days_left} дн.</b>\n📅 Дата: {day:02d}.{month:02d}"
            try:
                await bot.send_message(chat_id=user_id, text=msg, parse_mode="HTML")
            except Exception:
                pass  # Если пользователь заблокировал бота, просто пропускаем


@aiocron.crontab('0 0 * * *')  # Каждый день в 00:00
async def check_midnight_reminders():
    events = await get_all_events_for_cron()
    for user_id, name, day, month in events:
        days_left = get_days_until(month, day)
        if days_left == 0:
            msg = f" <b>СЕГОДНЯ!</b>\nСегодня наступает событие: «{name}»\n📅 Дата: {day:02d}.{month:02d}\nПоздравляй! 🥳"
            try:
                await bot.send_message(chat_id=user_id, text=msg, parse_mode="HTML")
            except Exception:
                pass


# =============================================
# 4. КНОПКИ
# =============================================
def get_main_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить дату", callback_data="add_event")],
        [InlineKeyboardButton(text="📋 Мои даты", callback_data="list_events")],
        [InlineKeyboardButton(text=" Удалить дату", callback_data="delete_event")]
    ])


def get_delete_keyboard(events):
    buttons = []
    for event_id, name, day, month in events:
        buttons.append([InlineKeyboardButton(
            text=f"🗑 ID {event_id} - {name} ({day:02d}.{month:02d})",
            callback_data=f"delete_{event_id}"
        )])
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="main_menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# =============================================
# 5. ОБРАБОТЧИКИ
# =============================================
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    await message.answer(
        f" Привет! Я бот-напоминатель о важных датах.\n"
        f" Используй кнопки ниже для управления:",
        reply_markup=get_main_keyboard()
    )


@dp.callback_query(F.data == "main_menu")
async def back_to_menu(callback_query: types.CallbackQuery):
    try:
        await callback_query.message.edit_text(" Главное меню:", reply_markup=get_main_keyboard())
    except Exception:
        await callback_query.message.answer("📝 Главное меню:", reply_markup=get_main_keyboard())
    try:
        await callback_query.answer()
    except Exception:
        pass


# ========== ДОБАВЛЕНИЕ ==========
@dp.callback_query(F.data == "add_event")
async def start_add_event(callback_query: types.CallbackQuery, state: FSMContext):
    await callback_query.message.answer(
        "📝 <b>Введите название события:</b>\n\nНапример: День рождения мамы",
        parse_mode="HTML"
    )
    await state.set_state(AddEvent.waiting_for_name)
    try:
        await callback_query.answer()
    except Exception:
        pass


@dp.message(AddEvent.waiting_for_name)
async def process_name(message: types.Message, state: FSMContext):
    await state.update_data(event_name=message.text)
    await message.answer(
        " <b>Теперь введите дату в формате ДД.ММ:</b>\n\nНапример: 25.12",
        parse_mode="HTML"
    )
    await state.set_state(AddEvent.waiting_for_date)


@dp.message(AddEvent.waiting_for_date)
async def process_date(message: types.Message, state: FSMContext):
    user_data = await state.get_data()
    name = user_data.get("event_name")
    date_str = message.text.strip()
    user_id = message.from_user.id

    try:
        dt = datetime.strptime(date_str, "%d.%m")
        day, month = dt.day, dt.month
    except ValueError:
        await message.answer("❌ Неверный формат! Используй ДД.ММ (например: 25.12)")
        await state.clear()
        return

    event_id = await add_event(user_id, name, day, month)

    await message.answer(
        f"✅ <b>Событие добавлено!</b>\n\n📌 {name}\n📅 {day:02d}.{month:02d}\n🔢 ID: <code>{event_id}</code>",
        reply_markup=get_main_keyboard(),
        parse_mode="HTML"
    )
    await state.clear()


# ========== СПИСОК ==========
@dp.callback_query(F.data == "list_events")
async def show_list(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    events = await get_user_events(user_id)

    if not events:
        await callback_query.message.answer("📭 Список пуст. Нажми ➕ чтобы добавить!", reply_markup=get_main_keyboard())
        try:
            await callback_query.answer()
        except Exception:
            pass
        return

    text = "📅 <b>Твои события:</b>\n\n"
    for event_id, name, day, month in events:
        days_left = get_days_until(month, day)
        text += f"🔹 <b>ID {event_id}</b> | {name} ({day:02d}.{month:02d})\n⏳ Осталось: {days_left} дн.\n\n"

    await callback_query.message.answer(text, reply_markup=get_main_keyboard(), parse_mode="HTML")
    try:
        await callback_query.answer()
    except Exception:
        pass


# ========== УДАЛЕНИЕ ==========
@dp.callback_query(F.data == "delete_event")
async def start_delete(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    events = await get_user_events(user_id)

    if not events:
        await callback_query.message.answer(" Нечего удалять!", reply_markup=get_main_keyboard())
        try:
            await callback_query.answer()
        except Exception:
            pass
        return

    await callback_query.message.answer("🗑 <b>Выберите событие для удаления:</b>",
                                        reply_markup=get_delete_keyboard(events), parse_mode="HTML")
    try:
        await callback_query.answer()
    except Exception:
        pass


@dp.callback_query(F.data.startswith("delete_"))
async def confirm_delete(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    event_id = int(callback_query.data.split("_")[1])

    await delete_event(user_id, event_id)

    await callback_query.message.answer(
        f"✅ Событие удалено! ID перенумерованы.",
        reply_markup=get_main_keyboard()
    )
    try:
        await callback_query.answer()
    except Exception:
        pass


# =============================================
# 6. ЗАПУСК
# =============================================
async def main():
    logging.basicConfig(level=logging.INFO)
    await init_db()
    print("✅ База данных инициализирована.")
    print("✅ Планировщик запущен (00:00 и 12:00).")
    print("🚀 Бот запущен и готов принимать пользователей!")

    await asyncio.gather(dp.start_polling(bot))


if __name__ == "__main__":
    asyncio.run(main())
