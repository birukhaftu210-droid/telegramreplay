import os
import asyncio
from threading import Thread
from flask import Flask
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateStatusRequest

# 🌐 1. Render ላይ "Web Service" ተጠቅመው ካሰማሩ ወደብ (port) ክፍት ማድረግ ይፈልጋል
#    (Background Worker ተጠቅመው ካሰማሩ ግን ይህ ክፍል ላያስፈልግ ይችላል)
flask_app = Flask("")


@flask_app.route("/")
def home():
    return "እኔ ሁልጊዜ ንቁ ነኝ! 🤖"


def run_flask():
    port = int(os.environ.get("PORT", 8080))
    flask_app.run(host="0.0.0.0", port=port)


def keep_alive():
    t = Thread(target=run_flask)
    t.start()


# 🔐 2. ምስጢራዊ መረጃዎችን ከ Render Environment Variables ማንበብ
#    Render Dashboard > Environment ውስጥ እነዚህን ስሞች በዚሁ በትክክል ይፍጠሩ:
#    API_ID, API_HASH, TELEGRAM_SESSION
api_id = int(os.environ["API_ID"])
api_hash = os.environ["API_HASH"]
session_string = os.environ["TELEGRAM_SESSION"]

REPLY_MESSAGE = "ሰላም! መልዕክትዎ ደርሶኛል። እባክዎ ጥቂት ሰከንዶችን ይጠብቁ፣ አሁን እመልስልዎታለሁ። ⏳"

# ⏱️ Auto-reply መልዕክቱ በራሱ የሚጠፋበት ሰከንድ (Render Environment Variable: AUTO_DELETE_SECONDS)
#    0 ካደረጉት ወይም ካልደረጉት (ነባሪ) አይጠፋም።
AUTO_DELETE_SECONDS = int(os.environ.get("AUTO_DELETE_SECONDS", "0"))

# 🔧 3. Python 3.11+ ላይ asyncio.get_event_loop() በራሱ loop ስለማይፈጥር
#    (Python 3.14 ላይ ሙሉ በሙሉ ተወግዷል)፣ Telethon client ከመፍጠራችን በፊት
#    loop በግልፅ መፍጠር/ማዘጋጀት አለብን፣ አለበለዚያ "no current event loop" ስህተት ይመጣል።
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

client = TelegramClient(StringSession(session_string), api_id, api_hash)
replied_users = set()

# 🌙 4. Away Mode: auto-reply የሚሰራው እርስዎ "/away" ብለው ለራስዎ (Saved Messages)
#    ሲልኩ ብቻ ነው። "/back" ብለው ሲልኩ ደግሞ ይጠፋል።
away_mode = False


@client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def handle_incoming_message(event):
    if not away_mode:
        return

    sender = await event.get_sender()

    if not sender or getattr(sender, "bot", False):
        return

    if sender.id in replied_users:
        return

    print(f"💬 አዲስ መልዕክት ከ {getattr(sender, 'first_name', 'ተጠቃሚ')} መጣ።")

    try:
        await asyncio.sleep(1)
        sent_message = await event.reply(REPLY_MESSAGE)
        print("📬 አውቶማቲክ ምላሽ ተልኳል።")
        replied_users.add(sender.id)

        if AUTO_DELETE_SECONDS > 0:
            asyncio.create_task(delete_after_delay(sent_message, AUTO_DELETE_SECONDS))
    except Exception as e:
        print(f"❌ ስህተት አጋጥሟል፦ {e}")


async def delete_after_delay(message, delay_seconds):
    """ የተላከውን auto-reply መልዕክት ከተወሰነ ሰከንድ በኋላ ይሰርዘዋል። """
    await asyncio.sleep(delay_seconds)
    try:
        await message.delete()
        print(f"🗑️ Auto-reply መልዕክት ከ {delay_seconds} ሰከንድ በኋላ ተሰርዟል።")
    except Exception as e:
        print(f"❌ መልዕክት መሰረዝ አልተቻለም፦ {e}")


@client.on(events.NewMessage(outgoing=True, chats="me"))
async def handle_away_command(event):
    global away_mode
    text = event.raw_text.strip().lower()

    if text == "/away":
        away_mode = True
        replied_users.clear()
        await event.reply("🌙 Away mode ነቅቷል! ከአሁን ጀምሮ አዳዲስ መልዕክቶች auto-reply ያገኛሉ።")
        print("🌙 Away mode: ON")
    elif text == "/back":
        away_mode = False
        await event.reply("✅ Away mode ጠፍቷል። ከአሁን ጀምሮ auto-reply አይላክም።")
        print("✅ Away mode: OFF")


async def stay_offline():
    """ Telegram ላይ status ሁልጊዜ 'offline' ሆኖ እንዲቆይ (ተቀባዮች 'online' ወይም 'last seen'
        እንዳያዩ) በየተወሰነ ጊዜ በግድ offline ያደርገዋል። """
    while True:
        try:
            await client(UpdateStatusRequest(offline=True))
        except Exception as e:
            print(f"❌ Status ማዘጋጀት አልተቻለም፦ {e}")
        await asyncio.sleep(30)


if __name__ == "__main__":
    print("🚀 የአውቶማቲክ መልዕክት መላኪያ ኮዱ በተሳካ ሁኔታ ተነስቷል...")

    keep_alive()

    client.start()
    print("✨ ሲስተሙ ዝግጁ ነው! አዳዲስ መልዕክቶችን በውስጥ መስመር እየጠበቀ ነው...")

    loop.create_task(stay_offline())

    client.run_until_disconnected()
