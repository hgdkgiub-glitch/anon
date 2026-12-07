import asyncio
import os
import sqlite3

from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
CHANNEL_ID = os.getenv("CHANNEL_ID")
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}
DB_PATH = os.getenv("DB_PATH", "anon.db")

router = Router()


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_conn() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT,
            full_name TEXT NOT NULL,
            kind TEXT NOT NULL,
            text TEXT,
            caption TEXT,
            file_id TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """)


def save_submission(m: Message) -> int:
    kind = m.content_type
    file_id = None

    if m.photo:
        file_id = m.photo[-1].file_id
    elif m.video:
        file_id = m.video.file_id
    elif m.document:
        file_id = m.document.file_id
    elif m.animation:
        file_id = m.animation.file_id
    elif m.audio:
        file_id = m.audio.file_id
    elif m.voice:
        file_id = m.voice.file_id
    elif m.video_note:
        file_id = m.video_note.file_id
    elif m.sticker:
        file_id = m.sticker.file_id

    full_name = " ".join(
        filter(None, [m.from_user.first_name, m.from_user.last_name])
    ) or "без имени"

    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO submissions
               (user_id, username, full_name, kind, text, caption, file_id)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                m.from_user.id,
                m.from_user.username,
                full_name,
                kind,
                m.text,
                m.caption,
                file_id,
            ),
        )
        return cur.lastrowid


def get_submission(sid: int):
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM submissions WHERE id = ?", (sid,)
        ).fetchone()


def set_status(sid: int, status: str):
    with get_conn() as conn:
        conn.execute(
            "UPDATE submissions SET status = ? WHERE id = ? AND status = 'pending'",
            (status, sid),
        )


async def send_content(bot: Bot, chat_id, sub, admin_prefix: str | None = None, reply_markup=None):
    kind = sub["kind"]
    file_id = sub["file_id"]
    text = sub["text"] or ""
    caption = sub["caption"] or ""

    if admin_prefix:
        caption = f"{admin_prefix}\n\n{caption}".strip()
        text = f"{admin_prefix}\n\n{text}".strip()

    if kind == "text":
        await bot.send_message(chat_id, text, reply_markup=reply_markup)

    elif kind == "photo":
        await bot.send_photo(chat_id, file_id, caption=caption or None, reply_markup=reply_markup)

    elif kind == "video":
        await bot.send_video(chat_id, file_id, caption=caption or None, reply_markup=reply_markup)

    elif kind == "document":
        await bot.send_document(chat_id, file_id, caption=caption or None, reply_markup=reply_markup)

    elif kind == "animation":
        await bot.send_animation(chat_id, file_id, caption=caption or None, reply_markup=reply_markup)

    elif kind == "audio":
        await bot.send_audio(chat_id, file_id, caption=caption or None, reply_markup=reply_markup)

    elif kind == "voice":
        await bot.send_voice(chat_id, file_id, caption=caption or None, reply_markup=reply_markup)

    elif kind in ("video_note", "sticker"):
        if admin_prefix:
            await bot.send_message(chat_id, admin_prefix, reply_markup=reply_markup)
            reply_markup = None
        if kind == "video_note":
            await bot.send_video_note(chat_id, file_id)
        else:
            await bot.send_sticker(chat_id, file_id)

    else:
        await bot.send_message(
            chat_id,
            admin_prefix or "Неподдерживаемый тип сообщения",
            reply_markup=reply_markup,
        )


async def notify_admins(bot: Bot, sid: int):
    sub = get_submission(sid)

    prefix = (
        f"Новая анонимка #{sid}\n"
        f"Отправитель: {sub['full_name']} | @{sub['username'] or 'нет'} | ID: {sub['user_id']}"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Опубликовать", callback_data=f"pub:{sid}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"rej:{sid}"),
    ]])

    for admin_id in ADMIN_IDS:
        try:
            await send_content(bot, admin_id, sub, admin_prefix=prefix, reply_markup=kb)
        except Exception as e:
            print(f"Не смог отправить админу {admin_id}: {e}")


@router.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer(
        "Привет. Напиши сюда сообщение — я передам его на модерацию. "
        "В канале оно будет опубликовано анонимно."
    )


@router.message()
async def handle_user_message(message: Message, bot: Bot):
    sid = save_submission(message)
    await message.answer("Принято. Сообщение отправлено на модерацию анонимно.")
    await notify_admins(bot, sid)


@router.callback_query(F.data.startswith("pub:") | F.data.startswith("rej:"))
async def moderate(callback: CallbackQuery, bot: Bot):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Нет доступа", show_alert=True)
        return

    action, sid_str = callback.data.split(":", 1)
    sid = int(sid_str)
    sub = get_submission(sid)

    if not sub:
        await callback.answer("Сообщение не найдено", show_alert=True)
        return

    if sub["status"] != "pending":
        await callback.answer("Уже обработано", show_alert=True)
        return

    if action == "pub":
        try:
            await send_content(bot, CHANNEL_ID, sub)
        except Exception as e:
            await callback.answer(f"Ошибка публикации: {e}", show_alert=True)
            return
        set_status(sid, "published")
        await callback.answer("Опубликовано")
    else:
        set_status(sid, "rejected")
        await callback.answer("Отклонено")

    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


async def main():
    if not BOT_TOKEN or not CHANNEL_ID or not ADMIN_IDS:
        raise RuntimeError("Заполни BOT_TOKEN, CHANNEL_ID и ADMIN_IDS в .env")

    init_db()
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
