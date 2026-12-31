import os
import time
import asyncio
from threading import Thread
from flask import Flask
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateStatusRequest, SetPrivacyRequest
from telethon.tl.types import (
    InputPrivacyKeyStatusTimestamp,
    InputPrivacyValueAllowAll,
    InputPrivacyValueDisallowAll,
)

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

LOG_CHANNEL = -1005837225894
MAX_FILE_SIZE_MB = 50

REPLY_MESSAGE = (
    "ሰላም! 👋 መልዕክቱ ደርሶኛል። "
    "በቅርቡ እመልሳለው። "
    "ለጥቂት ደቂቃዎች ይጠብቁ🕦 "
    "እመሰግናለው! 🙏"
)

AUTO_DELETE_SECONDS = int(os.environ.get("AUTO_DELETE_SECONDS", "0"))

loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

client = TelegramClient(
    StringSession(session_string),
    api_id,
    api_hash,
    loop=loop,
    connection_retries=-1,
    auto_reconnect=True,
)

MAX_REPLIES_PER_USER = 1
replied_users = {}

message_cache = {}
MAX_CACHE_SIZE = 500

away_mode = True
awaiting_new_reply = False
last_offline_time = 0


def is_file_within_limit(message):
    if message.file and message.file.size:
        size_mb = message.file.size / (1024 * 1024)
        return size_mb <= MAX_FILE_SIZE_MB
    return True


# 1. አዳዲስ የግል መልዕክቶችን መቀበል
@client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def handle_incoming_message(event):
    sender = await event.get_sender()

    if not sender or getattr(sender, "bot", False):
        return

    first_name = getattr(sender, "first_name", "ተጠቃሚ")
    username = f"@{sender.username}" if getattr(sender, "username", None) else "Username የለውም"
    sender_info = f"[{first_name}](tg://user?id={sender.id}) ({username})"

    if len(message_cache) >= MAX_CACHE_SIZE:
        oldest_key = next(iter(message_cache))
        del message_cache[oldest_key]

    message_cache[event.id] = {
        "sender_name": first_name,
        "sender_id": sender.id,
        "username": username,
        "text": event.raw_text or "",
        "media": event.media,
        "message": event.message,
    }

    if getattr(event.media, "ttl_seconds", None):
        try:
            if not is_file_within_limit(event.message):
                await client.send_message(
                    LOG_CHANNEL,
                    f"⏱️ **View-Once ሚዲያ (መጠኑ ከ {MAX_FILE_SIZE_MB}MB በላይ ስለሆነ አልወረደም)**\n👤 **ላኪ፦** {sender_info}",
                )
            else:
                file_path = await client.download_media(event.message)
                if file_path:
                    caption = (
                        f"⏱️ **View-Once ሚዲያ ተቀምጧል**\n"
                        f"👤 **ላኪ፦** {sender_info}"
                    )
                    await client.send_file(LOG_CHANNEL, file_path, caption=caption)
                    if os.path.exists(file_path):
                        os.remove(file_path)
                    print(f"⏱️ ከ {first_name} የተላከ View-Once ሚዲያ ወደ ቻናል ተልኳል።")
            await set_offline()
        except Exception as e:
            print(f"❌ View-Once ማውረድ አልተቻለም፦ {e}")

    if not away_mode:
        return

    if replied_users.get(sender.id, 0) >= MAX_REPLIES_PER_USER:
        return

    print(f"💬 አዲስ መልዕክት ከ {first_name} መጣ።")

    try:
        await asyncio.sleep(1)
        sent_message = await client.send_message(
            sender, REPLY_MESSAGE, reply_to=event.id
        )
        print("📬 አውቶማቲክ ምላሽ ተልኳል።")
        await set_offline()

        new_count = replied_users.get(sender.id, 0) + 1
        replied_users[sender.id] = new_count

        if AUTO_DELETE_SECONDS > 0:
            asyncio.create_task(
                delete_after_delay(sent_message, AUTO_DELETE_SECONDS)
            )
    except Exception as e:
        print(f"❌ ስህተት አጋጥሟል፦ {e}")


# 2. Anti-Delete Logger
@client.on(events.MessageDeleted)
async def handle_deleted_message(event):
    for deleted_id in event.deleted_ids:
        if deleted_id in message_cache:
            cached = message_cache.pop(deleted_id)
            sender_info = f"[{cached['sender_name']}](tg://user?id={cached['sender_id']}) ({cached['username']})"

            try:
                if cached["media"]:
                    caption = (
                        f"🗑️ **የተሰረዘ ሚዲያ (Anti-Delete)**\n"
                        f"👤 **ላኪ፦** {sender_info}\n"
                        f"💬 **ጽሑፍ፦** {cached['text'] if cached['text'] else '[ጽሑፍ የለውም]'}"
                    )
                    if is_file_within_limit(cached["message"]):
                        file_path = await client.download_media(cached["message"])
                        if file_path:
                            await client.send_file(LOG_CHANNEL, file_path, caption=caption)
                            if os.path.exists(file_path):
                                os.remove(file_path)
                        else:
                            await client.send_message(LOG_CHANNEL, caption)
                    else:
                        await client.send_message(
                            LOG_CHANNEL,
                            f"{caption}\n⚠️ *(ፋይሉ ከ {MAX_FILE_SIZE_MB}MB በላይ ስለሆነ አልወረደም)*",
                        )
                    await set_offline()
                else:
                    alert_text = (
                        f"🗑️ **የተሰረዘ መልዕክት (Anti-Delete)**\n"
                        f"👤 **ላኪ፦** {sender_info}\n\n"
                        f"📝 **መልዕክቱ፦**\n{cached['text']}"
                    )
                    await client.send_message(LOG_CHANNEL, alert_text)
                    await set_offline()

                print(f"🚨 ከ {cached['sender_name']} የተሰረዘ መልዕክት ወደ ቻናል ተልኳል።")
            except Exception as e:
                print(f"❌ የተሰረዘ መልዕክት መላክ አልተቻለም፦ {e}")


async def delete_after_delay(message, delay_seconds):
    await asyncio.sleep(delay_seconds)
    try:
        await message.delete()
        print(f"🗑️ Auto-reply መልዕክት ከ {delay_seconds} ሰከንድ በኋላ ተሰርዟል።")
    except Exception as e:
        print(f"❌ መልዕክት መሰረዝ አልተቻለም፦ {e}")


# 3. የቁጥጥር ትዕዛዞች
@client.on(events.NewMessage(outgoing=True, chats="me"))
async def handle_away_command(event):
    global away_mode, awaiting_new_reply, REPLY_MESSAGE
    original_text = event.raw_text.strip()
    text = original_text.lower()

    if awaiting_new_reply:
        if text == "cl":
            awaiting_new_reply = False
            await event.reply("❌ ተሰርዟል። reply message አልተቀየረም።")
        else:
            REPLY_MESSAGE = original_text
            awaiting_new_reply = False
            await event.reply(
                "✅ Default reply message ተቀይሯል!\n\n"
                f"አዲሱ መልዕክት፦\n{REPLY_MESSAGE}"
            )
        return

    if text == "on":
        away_mode = True
        replied_users.clear()
        await event.reply("🌙 Away mode ነቅቷል! ከአሁን ጀምሮ አዳዲስ መልዕክቶች auto-reply ያገኛሉ።")
        print("🌙 Away mode: ON")

    elif text == "of":
        away_mode = False
        await event.reply("✅ Away mode ጠፍቷል። ከአሁን ጀምሮ auto-reply አይላክም።")
        print("✅ Away mode: OFF")

    elif text == "rt":
        count = len(replied_users)
        replied_users.clear()
        await event.reply(
            f"🔄 **Reset ተደርጓል!**\n"
            f"በፊት ምላሽ ተሰጥቷቸው የነበሩ {count} ተጠቃሚዎች ዝርዝር ጸድቷል። አሁን እንደገና ቢጽፉ ምላሽ ያገኛሉ።"
        )
        print("🔄 Replied users cache cleared.")

    elif text == "sy":
        awaiting_new_reply = True
        await event.reply(
            "✏️ አዲሱን default reply message አሁን ላክልኝ (ወይም cl ብለህ አቁም)።\n\n"
            f"የአሁኑ መልዕክት፦\n{REPLY_MESSAGE}"
        )

    elif text == "ey":
        try:
            await client(
                SetPrivacyRequest(
                    key=InputPrivacyKeyStatusTimestamp(),
                    rules=[InputPrivacyValueAllowAll()],
                )
            )
            await event.reply("👁️ **Last Seen** ወደ **Everybody** (ለሁሉም የሚታይ) ተቀይሯል!")
        except Exception as e:
            await event.reply(f"❌ ስህተት አጋጥሟል፦ {e}")

    elif text == "ny":
        try:
            await client(
                SetPrivacyRequest(
                    key=InputPrivacyKeyStatusTimestamp(),
                    rules=[InputPrivacyValueDisallowAll()],
                )
            )
            await event.reply("🙈 **Last Seen** ወደ **Nobody** (ለማንም የማይታይ) ተቀይሯል!")
            await set_offline(force=True)
        except Exception as e:
            await event.reply(f"❌ ስህተት አጋጥሟል፦ {e}")

    elif text == "ss":
        total_users = len(replied_users)
        total_replies = sum(replied_users.values())
        status = "🌙 ON" if away_mode else "✅ OFF"
        stats_text = (
            "📊 **Bot Stats**\n\n"
            f"Away mode: {status}\n"
            f"ምላሽ የተደረገላቸው ተጠቃሚዎች: {total_users}\n"
            f"በአጠቃላይ የተላኩ auto-replies: {total_replies}\n"
            f"ለ Anti-Delete የተያዙ መልዕክቶች: {len(message_cache)}/{MAX_CACHE_SIZE}\n"
            f"Log Channel: {LOG_CHANNEL}"
        )
        await event.reply(stats_text)

    elif text == "al":
        all_text = (
            "📋 ያሉት ትዕዛዞች\n\n"
            "🌙 on — Away mode ማብራት\n"
            "✅ of — Away mode ማጥፋት\n"
            "🔄 rt — ምላሽ የተሰጣቸውን ሰዎች ዝርዝር ማጽዳት\n"
            "📊 ss — bot stats ማየት\n"
            "✏️ sy — default reply message መቀየር\n"
            "❌ cl — sy ለማቆም\n"
            "👁️ ey — Last Seen: Everybody\n"
            "🙈 ny — Last Seen: Nobody\n"
            "📋 al — ይህን ዝርዝር ማየት"
        )
        await event.reply(all_text)


async def set_offline(force=False):
    global last_offline_time
    if not force and (time.time() - last_offline_time < 15):
        return
    try:
        await client(UpdateStatusRequest(offline=True))
        last_offline_time = time.time()
    except Exception as e:
        print(f"❌ offline status ማዘጋጀት አልተቻለም፦ {e}")


if __name__ == "__main__":
    print("🚀 የአውቶማቲክ መልዕክት መላኪያ ኮዱ በተሳካ ሁኔታ ተነስቷል...")

    keep_alive()

    client.start()
    loop.run_until_complete(set_offline())

    print("✨ ሲስተሙ ዝግጁ ነው! (Auto-Reply + Anti-Delete + View-Once + Privacy እየሰሩ ነው)...")

    client.run_until_disconnected()
