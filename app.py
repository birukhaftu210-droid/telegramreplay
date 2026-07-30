import os
import asyncio
from datetime import datetime, timezone
from threading import Thread
from flask import Flask
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from supabase import create_client, Client

flask_app = Flask("")


@flask_app.route("/")
def home():
    return "እኔ ሁልጊዜ ንቁ ነኝ! 🤖"


def run_flask():
    port = int(os.environ.get("PORT", 8080))
    flask_app.run(host="0.0.0.0", port=port, use_reloader=False)


def keep_alive():
    t = Thread(target=run_flask, daemon=True)
    t.start()


api_id = int(os.environ["API_ID"])
api_hash = os.environ["API_HASH"]
session_string = os.environ["TELEGRAM_SESSION"]

# --- Supabase setup ---------------------------------------------------
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

REPLIED_TABLE = "replied_users"
LOG_TABLE = "auto_replies_log"

# NOTE: በSupabase (SQL editor) ውስጥ የሚከተሉትን tables መፍጠር ያስፈልጋል፦
#
# create table replied_users (
#     user_id      bigint primary key,
#     first_name   text,
#     reply_count  integer default 0,
#     first_reply_at timestamptz,
#     last_reply_at   timestamptz
# );
#
# create table auto_replies_log (
#     id          bigserial primary key,
#     user_id     bigint,
#     first_name  text,
#     message     text,
#     sent_at     timestamptz default now(),
#     deleted     boolean default false
# );

REPLY_MESSAGE = (
    "ሰላም! 👋 መልዕክቱ ደርሶኛል። "
    "በቅርቡ እመልሳለው። "
    "ለጥቂት ደቂቃዎች ይጠብቁ🕦 "
    "እመሰግናለው! 🙏"
)

AUTO_DELETE_SECONDS = int(os.environ.get("AUTO_DELETE_SECONDS", "0"))

loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

client = TelegramClient(StringSession(session_string), api_id, api_hash)

MAX_REPLIES_PER_USER = 1
# in-memory cache: {user_id: reply_count} -- ከSupabase ይሞላል (startup ላይ)
replied_users = {}

away_mode = False


# --- Supabase helper functions (sync client -> executor ውስጥ እናስኬዳቸዋለን) ---

def _db_load_all_sync():
    res = supabase.table(REPLIED_TABLE).select("user_id, reply_count").execute()
    return res.data or []


async def db_load_all_replied_users():
    return await loop.run_in_executor(None, _db_load_all_sync)


def _db_upsert_reply_sync(user_id: int, first_name: str, new_count: int, now: str):
    supabase.table(REPLIED_TABLE).upsert({
        "user_id": user_id,
        "first_name": first_name,
        "reply_count": new_count,
        "last_reply_at": now,
        "first_reply_at": now,
    }, on_conflict="user_id", ignore_duplicates=False).execute()


async def db_record_reply(user_id: int, first_name: str, new_count: int):
    now = datetime.now(timezone.utc).isoformat()
    await loop.run_in_executor(None, _db_upsert_reply_sync, user_id, first_name, new_count, now)


def _db_log_message_sync(user_id: int, first_name: str, message: str):
    res = supabase.table(LOG_TABLE).insert({
        "user_id": user_id,
        "first_name": first_name,
        "message": message,
    }).execute()
    return res.data[0]["id"] if res.data else None


async def db_log_message(user_id: int, first_name: str, message: str):
    return await loop.run_in_executor(None, _db_log_message_sync, user_id, first_name, message)


def _db_mark_deleted_sync(log_id: int):
    supabase.table(LOG_TABLE).update({"deleted": True}).eq("id", log_id).execute()


async def db_mark_deleted(log_id: int):
    await loop.run_in_executor(None, _db_mark_deleted_sync, log_id)


def _db_stats_sync():
    users_res = supabase.table(REPLIED_TABLE).select("user_id, reply_count").execute()
    logs_res = supabase.table(LOG_TABLE).select("id", count="exact").execute()
    users = users_res.data or []
    total_users = len(users)
    total_replies = sum(u.get("reply_count", 0) for u in users)
    total_logged = logs_res.count if logs_res.count is not None else 0
    return total_users, total_replies, total_logged


async def db_get_stats():
    return await loop.run_in_executor(None, _db_stats_sync)


@client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def handle_incoming_message(event):
    if not away_mode:
        return

    sender = await event.get_sender()

    if not sender or getattr(sender, "bot", False):
        return

    if replied_users.get(sender.id, 0) >= MAX_REPLIES_PER_USER:
        return

    first_name = getattr(sender, "first_name", "ተጠቃሚ")
    print(f"💬 አዲስ መልዕክት ከ {first_name} መጣ።")

    try:
        await asyncio.sleep(1)
        sent_message = await event.reply(REPLY_MESSAGE)
        print("📬 አውቶማቲክ ምላሽ ተልኳል።")

        new_count = replied_users.get(sender.id, 0) + 1
        replied_users[sender.id] = new_count

        # Supabase ውስጥ persist ማድረግ -- Render ቢሪስታርት እንኳ አይጠፋም
        await db_record_reply(sender.id, first_name, new_count)
        log_id = await db_log_message(sender.id, first_name, REPLY_MESSAGE)

        if AUTO_DELETE_SECONDS > 0:
            asyncio.create_task(
                delete_after_delay(sent_message, AUTO_DELETE_SECONDS, log_id)
            )
    except Exception as e:
        print(f"❌ ስህተት አጋጥሟል፦ {e}")


async def delete_after_delay(message, delay_seconds, log_id=None):
    """ የተላከውን auto-reply መልዕክት ከተወሰነ ሰከንድ በኋላ ይሰርዘዋል። """
    await asyncio.sleep(delay_seconds)
    try:
        await message.delete()
        print(f"🗑️ Auto-reply መልዕክት ከ {delay_seconds} ሰከንድ በኋላ ተሰርዟል።")
        if log_id is not None:
            await db_mark_deleted(log_id)
    except Exception as e:
        print(f"❌ መልዕክት መሰረዝ አልተቻለም፦ {e}")


@client.on(events.NewMessage(outgoing=True, chats="me"))
async def handle_away_command(event):
    global away_mode
    text = event.raw_text.strip().lower()

    if text == "/on":
        away_mode = True
        replied_users.clear()
        await event.reply("🌙 Away mode ነቅቷል! ከአሁን ጀምሮ አዳዲስ መልዕክቶች auto-reply ያገኛሉ።")
        print("🌙 Away mode: ON")

    elif text == "/off":
        away_mode = False
        await event.reply("✅ Away mode ጠፍቷል። ከአሁን ጀምሮ auto-reply አይላክም።")
        print("✅ Away mode: OFF")

    elif text == "/stats":
        try:
            total_users, total_replies, total_logged = await db_get_stats()
            status = "🌙 ON" if away_mode else "✅ OFF"
            stats_text = (
                "📊 **Bot Stats**\n\n"
                f"Away mode: {status}\n"
                f"በአጠቃላይ reply የተደረገላቸው ተጠቃሚዎች: {total_users}\n"
                f"በአጠቃላይ የተላኩ auto-replies: {total_replies}\n"
                f"በ Supabase log ውስጥ ያሉ መልዕክቶች: {total_logged}\n"
                f"በአሁኑ session cache ውስጥ ያሉ ተጠቃሚዎች: {len(replied_users)}"
            )
            await event.reply(stats_text)
            print("📊 /stats ተልኳል።")
        except Exception as e:
            await event.reply(f"❌ Stats ማምጣት አልተቻለም፦ {e}")
            print(f"❌ /stats ስህተት፦ {e}")


async def startup_load_replied_users():
    """ Bot ሲነሳ ካለፈው session (Supabase ውስጥ ያሉ) replied users ወደ memory cache ይጫናል። """
    try:
        rows = await db_load_all_replied_users()
        for row in rows:
            replied_users[row["user_id"]] = row.get("reply_count", 0)
        print(f"📥 ከSupabase {len(rows)} replied users ተጭነዋል።")
    except Exception as e:
        print(f"❌ ካለፈው session data መጫን አልተቻለም፦ {e}")


if __name__ == "__main__":
    print("🚀 የአውቶማቲክ መልዕክት መላኪያ ኮዱ በተሳካ ሁኔታ ተነስቷል...")

    keep_alive()

    client.start()
    loop.run_until_complete(startup_load_replied_users())

    print("✨ ሲስተሙ ዝግጁ ነው! አዳዲስ መልዕክቶችን በውስጥ መስመር እየጠበቀ ነው...")

    client.run_until_disconnected()
