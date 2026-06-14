import asyncio
import logging
from datetime import datetime, date
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import aiosqlite

# ================= НАСТРОЙКИ =================
BOT_TOKEN = '8917916293:AAHaW_dtTcKNQSa2Vt-X18blx7WRoPKxXc4'

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
DB_NAME = "reminders.db"


class AddEvent(StatesGroup):
    waiting_for_name = State()
    waiting_for_date = State()


async def safe_answer(callback_query: types.CallbackQuery):
    """Безопасный ответ на callback — игнорирует устаревшие кнопки"""
    try:
        await callback_query.answer()
    except Exception:
        pass


# =============================================
# 1. БАЗА ДАННЫХ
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
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute('SELECT user_id, name, day, month FROM events')
        return await cursor.fetchall()


async def delete_event(user_id: int, event_id: int) -> bool:
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute('DELETE FROM events WHERE id = ? AND user_id = ?', (event_id, user_id))
        await db.execute('UPDATE events SET id = id - 1 WHERE user_id = ? AND id > ?', (user_id, event_id))
        max_id_result = await db.execute('SELECT MAX(id) FROM events WHERE user_id = ?', (user_id,))
        max_id_row = await max_id_result.fetchone()
        max_id = max_id_row[0] if max_id_row[0] else 0
        await db.execute('DELETE FROM sqlite_sequence WHERE name="events"')
        await db.execute('INSERT INTO sqlite_sequence (name, seq) VALUES ("events", ?)', (max_id,))
        await db.commit()
        return True


# =============================================
# 2. РАСЧЕТ ДАТ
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
# 3. ПЛАНИРОВЩИК
# =============================================
async def check_midday_reminders():
    print(" Проверяю события для уведомлений в 12:00...")
    events = await get_all_events_for_cron()
    for user_id, name, day, month in events:
        days_left = get_days_until(month, day)
        if days_left in [7, 3, 1]:
            msg = f"⏰ <b>Напоминание!</b>\nДо события «{name}» осталось <b>{days_left} дн.</b>\n📅 Дата: {day:02d}.{month:02d}"
            try:
                await bot.send_message(chat_id=user_id, text=msg, parse_mode="HTML")
                print(f"✅ Отправлено напоминание пользователю {user_id} про {name}")
            except Exception as e:
                print(f"❌ Ошибка отправки пользователю {user_id}: {e}")


async def check_midnight_reminders():
    print("🔍 Проверяю события для уведомлений в 00:00...")
    events = await get_all_events_for_cron()
    for user_id, name, day, month in events:
        days_left = get_days_until(month, day)
        if days_left == 0:
            msg = f"🎉 <b>СЕГОДНЯ!</b>\nСегодня наступает событие: «{name}»\n📅 Дата: {day:02d}.{month:02d}\nПоздравляй! 🥳"
            try:
                await bot.send_message(chat_id=user_id, text=msg, parse_mode="HTML")
                print(f"✅ Отправлено поздравление пользователю {user_id} про {name}")
            except Exception as e:
                print(f"❌ Ошибка отправки пользователю {user_id}: {e}")


async def background_scheduler():
    print("🕒 Планировщик запущен и работает в фоне...")
    while True:
        now = datetime.now()
        if now.hour == 12 and now.minute == 0:
            await check_midday_reminders()
            await asyncio.sleep(60)
        elif now.hour == 0 and now.minute == 0:
            await check_midnight_reminders()
            await asyncio.sleep(60)
        else:
            await asyncio.sleep(30)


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
        f"📝 Используй кнопки ниже для управления:",
        reply_markup=get_main_keyboard()
    )


@dp.callback_query(F.data == "main_menu")
async def back_to_menu(callback_query: types.CallbackQuery):
    try:
        await callback_query.message.edit_text(" Главное меню:", reply_markup=get_main_keyboard())
    except Exception:
        await callback_query.message.answer("📝 Главное меню:", reply_markup=get_main_keyboard())
    await safe_answer(callback_query)


@dp.callback_query(F.data == "add_event")
async def start_add_event(callback_query: types.CallbackQuery, state: FSMContext):
    await callback_query.message.answer(
        "📝 <b>Введите название события:</b>\n\n"
        "Например: День рождения мамы, Юбилей, Отпуск и т.д.\n"
        "Напиши просто текст без команд:",
        parse_mode="HTML"
    )
    await state.set_state(AddEvent.waiting_for_name)
    await safe_answer(callback_query)


@dp.message(AddEvent.waiting_for_name)
async def process_name(message: types.Message, state: FSMContext):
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
    user_data = await state.get_data()
    name = user_data.get("event_name")
    date_str = message.text.strip()
    user_id = message.from_user.id

    try:
        dt = datetime.strptime(f"{date_str}.{date.today().year}", "%d.%m.%Y")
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

    event_id = await add_event(user_id, name, day, month)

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


@dp.callback_query(F.data == "list_events")
async def show_list(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    events = await get_user_events(user_id)

    if not events:
        await callback_query.message.answer(
            "📭 Список событий пуст.\n"
            "Нажми  чтобы добавить первое событие!",
            reply_markup=get_main_keyboard()
        )
        await safe_answer(callback_query)
        return

    text = "📅 <b>Твои события:</b>\n\n"
    for event_id, name, day, month in events:
        days_left = get_days_until(month, day)
        text += f" <b>ID {event_id}</b> | {name} ({day:02d}.{month:02d})\n"
        text += f"   ⏳ Осталось дней: {days_left}\n\n"

    await callback_query.message.answer(
        text,
        reply_markup=get_main_keyboard(),
        parse_mode="HTML"
    )
    await safe_answer(callback_query)


@dp.callback_query(F.data == "delete_event")
async def start_delete(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    events = await get_user_events(user_id)

    if not events:
        await callback_query.message.answer(
            "📭 Нечего удалять. Список пуст!",
            reply_markup=get_main_keyboard()
        )
        await safe_answer(callback_query)
        return

    await callback_query.message.answer(
        "🗑 <b>Выберите событие для удаления:</b>\n"
        "<i>ID событий перенумеруются автоматически после удаления</i>",
        reply_markup=get_delete_keyboard(events),
        parse_mode="HTML"
    )
    await safe_answer(callback_query)


@dp.callback_query(F.data.startswith("delete_"))
async def confirm_delete(callback_query: types.CallbackQuery):
    user_id = callback_query.from_user.id
    event_id = int(callback_query.data.split("_")[1])
    await delete_event(user_id, event_id)

    await callback_query.message.answer(
        f"✅ Событие с ID {event_id} удалено!\n"
        "Все ID были перенумерованы.",
        reply_markup=get_main_keyboard()
    )
    await safe_answer(callback_query)


@dp.message(Command("add"))
async def cmd_add(message: types.Message):
    await message.answer(
        "💡 Используй кнопку ➕ для удобного добавления!\n"
        "Или напиши: /add [Название] [ДД.ММ]"
    )


@dp.message(Command("list"))
async def cmd_list(message: types.Message):
    user_id = message.from_user.id
    events = await get_user_events(user_id)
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
    print("🚀 Бот запущен! Нажми Ctrl+C для остановки.")

    await asyncio.gather(
        dp.start_polling(bot),
        background_scheduler()
    )


if __name__ == "__main__":
    asyncio.run(main())
