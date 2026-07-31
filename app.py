import os
import asyncio
from datetime import datetime, timezone
from threading import Thread
from flask import Flask
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateStatusRequest, SetPrivacyRequest
from telethon.tl.types import InputPrivacyKeyStatusTimestamp, InputPrivacyValueAllowAll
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
SETTINGS_TABLE = "bot_settings"
INCOMING_TABLE = "incoming_messages"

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
#
# create table bot_settings (
#     key   text primary key,
#     value text
# );
#
# create table incoming_messages (
#     id           bigserial primary key,
#     user_id      bigint,
#     first_name   text,
#     message      text,
#     received_at  timestamptz default now()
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
# /setreply ከተጠየቀ በኋላ የሚቀጥለውን ራስህ የላክኸውን መልዕክት እንደ አዲስ reply message ለመያዝ
awaiting_new_reply = False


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


def _db_load_reply_message_sync():
    res = supabase.table(SETTINGS_TABLE).select("value").eq("key", "reply_message").execute()
    return res.data[0]["value"] if res.data else None


async def db_load_reply_message():
    return await loop.run_in_executor(None, _db_load_reply_message_sync)


def _db_save_reply_message_sync(new_text: str):
    supabase.table(SETTINGS_TABLE).upsert(
        {"key": "reply_message", "value": new_text}, on_conflict="key"
    ).execute()


async def db_save_reply_message(new_text: str):
    await loop.run_in_executor(None, _db_save_reply_message_sync, new_text)


def _db_log_incoming_sync(user_id: int, first_name: str, message: str):
    supabase.table(INCOMING_TABLE).insert({
        "user_id": user_id,
        "first_name": first_name,
        "message": message,
    }).execute()


async def db_log_incoming_message(user_id: int, first_name: str, message: str):
    await loop.run_in_executor(None, _db_log_incoming_sync, user_id, first_name, message)


@client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def handle_incoming_message(event):
    sender = await event.get_sender()

    if not sender or getattr(sender, "bot", False):
        return

    first_name = getattr(sender, "first_name", "ተጠቃሚ")
    message_text = event.raw_text or "[ያለ ጽሑፍ / media message]"

    # ሁልጊዜ (away mode ጠፍቶም ቢሆን) ወደኔ የተላከውን መልዕክት Supabase ውስጥ እናስቀምጠዋለን
    try:
        await db_log_incoming_message(sender.id, first_name, message_text)
    except Exception as e:
        print(f"❌ incoming message ማስቀመጥ አልተቻለም፦ {e}")

    if not away_mode:
        return

    if replied_users.get(sender.id, 0) >= MAX_REPLIES_PER_USER:
        return

    print(f"💬 አዲስ መልዕክት ከ {first_name} መጣ።")

    try:
        await asyncio.sleep(1)
        # NOTE: እዚህ ላይ client.send_read_acknowledge() ወይም ማንኛውም "mark as read"
        # የሚያደርግ ጥሪ ሆን ብለን አንጠቀምም -- ስለዚህ ላኪው መልዕክቱን እኛ እንዳነበብነው (read/seen)
        # እንደ ✓✓ ሆኖ አይታየውም። send_message ብቻ እንልካለን።
        sent_message = await client.send_message(
            sender, REPLY_MESSAGE, reply_to=event.id
        )
        print("📬 አውቶማቲክ ምላሽ ተልኳል።")
        await set_offline()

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
    global away_mode, awaiting_new_reply, REPLY_MESSAGE
    original_text = event.raw_text.strip()
    text = original_text.lower()

    # --- /setreply flow: የሚቀጥለውን መልዕክት እንደ አዲስ default reply እንይዘዋለን ---
    if awaiting_new_reply:
        if text == "/cancel":
            awaiting_new_reply = False
            await event.reply("❌ ተሰርዟል። reply message አልተቀየረም።")
            print("❌ /setreply ተሰርዟል።")
        else:
            REPLY_MESSAGE = original_text
            awaiting_new_reply = False
            try:
                await db_save_reply_message(REPLY_MESSAGE)
                await event.reply(
                    "✅ Default reply message ተቀይሯል እና በ Supabase ውስጥ ተቀምጧል!\n\n"
                    f"አዲሱ መልዕክት፦\n{REPLY_MESSAGE}"
                )
                print("✅ Reply message updated & persisted to Supabase.")
            except Exception as e:
                await event.reply(f"❌ Reply message ማስቀመጥ አልተቻለም፦ {e}")
                print(f"❌ db_save_reply_message ስህተት፦ {e}")
        return

    if text == "/on":
        away_mode = True
        replied_users.clear()
        await event.reply("🌙 Away mode ነቅቷል! ከአሁን ጀምሮ አዳዲስ መልዕክቶች auto-reply ያገኛሉ።")
        print("🌙 Away mode: ON")

    elif text == "/off":
        away_mode = False
        await event.reply("✅ Away mode ጠፍቷል። ከአሁን ጀምሮ auto-reply አይላክም።")
        print("✅ Away mode: OFF")

    elif text == "/setreply":
        awaiting_new_reply = True
        await event.reply(
            "✏️ አዲሱን default reply message አሁን ላክልኝ (ወይም /cancel ብለህ አቁም)።\n\n"
            f"የአሁኑ መልዕክት፦\n{REPLY_MESSAGE}"
        )
        print("✏️ /setreply ተጠይቋል፣ አዲስ reply message በመጠባበቅ ላይ...")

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

    elif text == "/all":
        # NOTE: Telegram custom/inline keyboards ከ bot account ብቻ ነው የሚሰሩት፤
        # ከ userbot (ራስህ) ሲላክ አይታይም/አይሰራም። ስለዚህ በጽሑፍ ብቻ ዝርዝር እናሳያለን።
        all_text = (
            "📋 **ያሉት ትዕዛዞች**\n\n"
            "🌙 /on — Away mode ማብራት (auto-reply ይጀምራል)\n"
            "✅ /off — Away mode ማጥፋት (auto-reply ይቆማል)\n"
            "📊 /stats — bot stats ማየት\n"
            "✏️ /setreply — default reply message መቀየር\n"
            "❌ /cancel — /setreply ሲጠየቅ ለማቆም\n"
            "📋 /all — ይህን ዝርዝር እንደገና ማየት"
        )
        await event.reply(all_text)
        print("📋 /all ዝርዝር ተልኳል።")


async def startup_load_replied_users():
    """ Bot ሲነሳ ካለፈው session (Supabase ውስጥ ያሉ) replied users ወደ memory cache ይጫናል። """
    try:
        rows = await db_load_all_replied_users()
        for row in rows:
            replied_users[row["user_id"]] = row.get("reply_count", 0)
        print(f"📥 ከSupabase {len(rows)} replied users ተጭነዋል።")
    except Exception as e:
        print(f"❌ ካለፈው session data መጫን አልተቻለም፦ {e}")


async def startup_load_reply_message():
    """ ከዚህ ቀደም /setreply ተጠቅመህ ካስቀመጥከው custom reply message ካለ ይጫነዋል፣
    ካልሆነ ደግሞ ከላይ ያለው default REPLY_MESSAGE ጥቅም ላይ ይውላል። """
    global REPLY_MESSAGE
    try:
        saved = await db_load_reply_message()
        if saved:
            REPLY_MESSAGE = saved
            print("✏️ Custom reply message ከSupabase ተጭኗል።")
        else:
            print("ℹ️ Custom reply message አልተገኘም፣ default ጥቅም ላይ ይውላል።")
    except Exception as e:
        print(f"❌ reply message መጫን አልተቻለም፦ {e}")


async def run_startup_tasks():
    await asyncio.gather(
        startup_load_replied_users(),
        startup_load_reply_message(),
    )


async def set_offline():
    """ Telegram/MTProto client ተገናኝቶ ባለበት ጊዜ account "online" ተብሎ ይታያል።
    ይህንን ለማስቀረት (auto-reply ልንልክ ብንልም እንኳ) explicit ሆነን offline/last-seen
    status እናዘጋጃለን። """
    try:
        await client(UpdateStatusRequest(offline=True))
    except Exception as e:
        print(f"❌ offline status ማዘጋጀት አልተቻለም፦ {e}")


async def set_last_seen_privacy_everybody():
    """ Last Seen & Online privacy setting-ን ወደ 'Everybody' ያደርገዋል፣ ስለዚህ
    ትክክለኛው/ወቅታዊው last-seen ጊዜ (ለምሳሌ 'last seen just now') ለሌሎች ይታያል።
    NOTE: 'just now' → 'recently' የሚለው ራሱ ጊዜ ሲያልፍ Telegram በራሱ የሚቀይረው
    ነው፤ በኮድ ልንቆጣጠረው አንችልም -- online/offline እና ይህን privacy setting ብቻ
    ነው ልንቆጣጠር የምንችለው። """
    try:
        await client(
            SetPrivacyRequest(
                key=InputPrivacyKeyStatusTimestamp(),
                rules=[InputPrivacyValueAllowAll()],
            )
        )
        print("👁️ Last Seen privacy → Everybody ተደርጓል።")
    except Exception as e:
        print(f"❌ Last Seen privacy ማዘጋጀት አልተቻለም፦ {e}")


if __name__ == "__main__":
    print("🚀 የአውቶማቲክ መልዕክት መላኪያ ኮዱ በተሳካ ሁኔታ ተነስቷል...")

    keep_alive()

    client.start()
    loop.run_until_complete(run_startup_tasks())
    loop.run_until_complete(set_last_seen_privacy_everybody())
    loop.run_until_complete(set_offline())

    print("✨ ሲስተሙ ዝግጁ ነው! አዳዲስ መልዕክቶችን በውስጥ መስመር እየጠበቀ ነው...")

    client.run_until_disconnected()
