import asyncio
import logging
from datetime import datetime, date
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import aiosqlite
import aiocron

# ================= НАСТРОЙКИ =================
BOT_TOKEN = '8875199245:AAGn5WVouqgorHF7KswN04_vu3x-unvKk2M'
ADMIN_ID = 6080367498

# Инициализация
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
DB_NAME = "reminders.db"


# ================= FSM СОСТОЯНИЯ =================
class AddEvent(StatesGroup):
    waiting_for_name = State()
    waiting_for_date = State()


# =============================================
# 1. РАБОТА С БАЗОЙ ДАННЫХ
# =============================================
async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                day INTEGER NOT NULL,
                month INTEGER NOT NULL
            )
        ''')
        await db.commit()


async def add_event(name: str, day: int, month: int) -> int:
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            'INSERT INTO events (name, day, month) VALUES (?, ?, ?)',
            (name, day, month)
        )
        await db.commit()
        return cursor.lastrowid


async def get_all_events():
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute('SELECT id, name, day, month FROM events ORDER BY id')
        return await cursor.fetchall()


async def delete_event(event_id: int) -> bool:
    """Удаляет событие и перенумеровывает все ID"""
    async with aiosqlite.connect(DB_NAME) as db:
        # 1. Удаляем событие
        await db.execute('DELETE FROM events WHERE id = ?', (event_id,))

        # 2. Перенумеровываем все оставшиеся ID (сдвигаем на 1 все, что больше удалённого)
        await db.execute('''
            UPDATE events 
            SET id = id - 1 
            WHERE id > ?
        ''', (event_id,))

        # 3. Сбрасываем AUTOINCREMENT чтобы следующий ID начинался с правильного числа
        max_id_result = await db.execute('SELECT MAX(id) FROM events')
        max_id_row = await max_id_result.fetchone()
        max_id = max_id_row[0] if max_id_row[0] else 0

        await db.execute('DELETE FROM sqlite_sequence WHERE name="events"')
        await db.execute('INSERT INTO sqlite_sequence (name, seq) VALUES ("events", ?)', (max_id,))

        await db.commit()
        return True


# =============================================
# 2. ЛОГИКА РАСЧЕТА ДАТ
# =============================================
def get_days_until(month: int, day: int) -> int:
    """Возвращает количество дней до следующего события"""
    today = date.today()
    try:
        event_date = date(today.year, month, day)
    except ValueError:
        return 999

    if event_date < today:
        event_date = date(today.year + 1, month, day)

    return (event_date - today).days


# =============================================
# 3. ПЛАНИРОВЩИК (УВЕДОМЛЕНИЯ)
# =============================================
@aiocron.crontab('0 12 * * *')
async def check_midday_reminders():
    events = await get_all_events()
    for event_id, name, day, month in events:
        days_left = get_days_until(month, day)
        if days_left in [7, 3, 1]:
            msg = f"⏰ <b>Напоминание!</b>\nДо события «{name}» осталось <b>{days_left} дн.</b>\n📅 Дата: {day:02d}.{month:02d}"
            await bot.send_message(chat_id=ADMIN_ID, text=msg, parse_mode="HTML")


@aiocron.crontab('0 0 * * *')
async def check_midnight_reminders():
    events = await get_all_events()
    for event_id, name, day, month in events:
        days_left = get_days_until(month, day)
        if days_left == 0:
            msg = f"🎉 <b>СЕГОДНЯ!</b>\nСегодня наступает событие: «{name}»\n📅 Дата: {day:02d}.{month:02d}\nПоздравляй! 🥳"
            await bot.send_message(chat_id=ADMIN_ID, text=msg, parse_mode="HTML")


# =============================================
# 4. КНОПКИ
# =============================================
def get_main_keyboard():
    """Главное меню с кнопками"""
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить дату", callback_data="add_event")],
        [InlineKeyboardButton(text="📋 Мои даты", callback_data="list_events")],
        [InlineKeyboardButton(text="🗑 Удалить дату", callback_data="delete_event")]
    ])
    return keyboard


def get_delete_keyboard(events):
    """Клавиатура с кнопками удаления для каждого события"""
    buttons = []
    for event_id, name, day, month in events:
        buttons.append([InlineKeyboardButton(
            text=f"🗑 ID {event_id} - {name} ({day:02d}.{month:02d})",
            callback_data=f"delete_{event_id}"
        )])
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="main_menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# =============================================
# 5. ОБРАБОТЧИКИ КОМАНД И КНОПОК
# =============================================
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return

    await message.answer(
        f"👋 Привет! Я бот-напоминатель о важных датах.\n"
        f"📝 Используй кнопки ниже для управления:",
        reply_markup=get_main_keyboard()
    )


@dp.callback_query(F.data == "main_menu")
async def back_to_menu(callback_query: types.CallbackQuery):
    await callback_query.message.edit_text(
        "📝 Главное меню:",
        reply_markup=get_main_keyboard()
    )
    await callback_query.answer()


# ========== ДОБАВЛЕНИЕ СОБЫТИЯ (ПОШАГОВО) ==========
@dp.callback_query(F.data == "add_event")
async def start_add_event(callback_query: types.CallbackQuery, state: FSMContext):
    await callback_query.message.answer(
        "📝 <b>Введите название события:</b>\n\n"
        "Например: День рождения мамы, Юбилей, Отпуск и т.д.\n"
        "Напиши просто текст без команд:",
        parse_mode="HTML"
    )
    await state.set_state(AddEvent.waiting_for_name)
    await callback_query.answer()


@dp.message(AddEvent.waiting_for_name)
async def process_name(message: types.Message, state: FSMContext):
    # Сохраняем название
    await state.update_data(event_name=message.text)

    await message.answer(
        "📅 <b>Теперь введите дату в формате ДД.ММ:</b>\n\n"
        "Например: 25.12 (25 декабря) или 01.05 (1 мая)\n"
        "Просто напиши дату:",
        parse_mode="HTML"
    )
    await state.set_state(AddEvent.waiting_for_date)


@dp.message(AddEvent.waiting_for_date)
async def process_date(message: types.Message, state: FSMContext):
    # Получаем данные
    user_data = await state.get_data()
    name = user_data.get("event_name")
    date_str = message.text.strip()

    # Проверяем формат даты
    try:
        dt = datetime.strptime(date_str, "%d.%m")
        day, month = dt.day, dt.month
    except ValueError:
        await message.answer(
            "❌ <b>Неверный формат даты!</b>\n"
            "Используй формат ДД.ММ (например: 25.12)\n\n"
            "Попробуй добавить событие заново через кнопку ➕",
            parse_mode="HTML"
        )
        await state.clear()
        return

    # Добавляем в БД
    event_id = await add_event(name, day, month)

    await message.answer(
        f"✅ <b>Событие добавлено!</b>\n\n"
        f"📌 Название: {name}\n"
        f"📅 Дата: {day:02d}.{month:02d}\n"
        f"🔢 ID: <code>{event_id}</code>\n\n"
        f"Теперь бот будет напоминать тебе об этом событии!",
        reply_markup=get_main_keyboard(),
        parse_mode="HTML"
    )
    await state.clear()


# ========== ПРОСМОТР СПИСКА ==========
@dp.callback_query(F.data == "list_events")
async def show_list(callback_query: types.CallbackQuery):
    events = await get_all_events()

    if not events:
        await callback_query.message.answer(
            "📭 Список событий пуст.\n"
            "Нажми ➕ чтобы добавить первое событие!",
            reply_markup=get_main_keyboard()
        )
        await callback_query.answer()
        return

    text = "📅 <b>Твои события:</b>\n\n"
    for event_id, name, day, month in events:
        days_left = get_days_until(month, day)
        text += f"🔹 <b>ID {event_id}</b> | {name} ({day:02d}.{month:02d})\n"
        text += f"   ⏳ Осталось дней: {days_left}\n\n"

    await callback_query.message.answer(
        text,
        reply_markup=get_main_keyboard(),
        parse_mode="HTML"
    )
    await callback_query.answer()


# ========== УДАЛЕНИЕ СОБЫТИЯ ==========
@dp.callback_query(F.data == "delete_event")
async def start_delete(callback_query: types.CallbackQuery):
    events = await get_all_events()

    if not events:
        await callback_query.message.answer(
            "📭 Нечего удалять. Список пуст!",
            reply_markup=get_main_keyboard()
        )
        await callback_query.answer()
        return

    await callback_query.message.answer(
        "🗑 <b>Выберите событие для удаления:</b>\n"
        "<i>ID событий перенумеруются автоматически после удаления</i>",
        reply_markup=get_delete_keyboard(events),
        parse_mode="HTML"
    )
    await callback_query.answer()


@dp.callback_query(F.data.startswith("delete_"))
async def confirm_delete(callback_query: types.CallbackQuery):
    event_id = int(callback_query.data.split("_")[1])
    await delete_event(event_id)

    await callback_query.message.answer(
        f"✅ Событие с ID {event_id} удалено!\n"
        "Все ID были перенумерованы.",
        reply_markup=get_main_keyboard()
    )
    await callback_query.answer()


# ========== КОМАНДЫ (для совместимости) ==========
@dp.message(Command("add"))
async def cmd_add(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    await message.answer(
        "💡 Используй кнопку ➕ для удобного добавления!\n"
        "Или напиши: /add [Название] [ДД.ММ]"
    )


@dp.message(Command("list"))
async def cmd_list(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    events = await get_all_events()
    if not events:
        await message.answer("📭 Список пуст")
        return

    text = "📅 <b>Твои события:</b>\n\n"
    for event_id, name, day, month in events:
        days_left = get_days_until(month, day)
        text += f"🔹 <b>ID {event_id}</b> | {name} ({day:02d}.{month:02d}) — через {days_left} дн.\n"

    await message.answer(text, parse_mode="HTML", reply_markup=get_main_keyboard())


@dp.message(Command("delete"))
async def cmd_delete(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    await message.answer(
        "💡 Используй кнопку 🗑 для удобного удаления!\n"
        "Или напиши: /delete [ID]"
    )


# =============================================
# 6. ЗАПУСК
# =============================================
async def main():
    logging.basicConfig(level=logging.INFO)
    await init_db()
    print("✅ База данных инициализирована.")
    print("✅ Планировщик запущен (00:00 и 12:00).")
    print("🚀 Бот запущен! Нажми Ctrl+C для остановки.")

    await asyncio.gather(dp.start_polling(bot))


if __name__ == "__main__":
    asyncio.run(main())