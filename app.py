import os
import asyncio
from threading import Thread
from flask import Flask
from telethon import TelegramClient, events
from telethon.sessions import StringSession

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

# 🔧 3. Python 3.11+ ላይ asyncio.get_event_loop() በራሱ loop ስለማይፈጥር
#    (Python 3.14 ላይ ሙሉ በሙሉ ተወግዷል)፣ Telethon client ከመፍጠራችን በፊት
#    loop በግልፅ መፍጠር/ማዘጋጀት አለብን፣ አለበለዚያ "no current event loop" ስህተት ይመጣል።
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

client = TelegramClient(StringSession(session_string), api_id, api_hash)
replied_users = set()


@client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def handle_incoming_message(event):
    sender = await event.get_sender()

    if not sender or getattr(sender, "bot", False):
        return

    if sender.id in replied_users:
        return

    print(f"💬 አዲስ መልዕክት ከ {getattr(sender, 'first_name', 'ተጠቃሚ')} መጣ።")

    try:
        await asyncio.sleep(1)
        await event.reply(REPLY_MESSAGE)
        print("📬 አውቶማቲክ ምላሽ ተልኳል።")
        replied_users.add(sender.id)
    except Exception as e:
        print(f"❌ ስህተት አጋጥሟል፦ {e}")


if __name__ == "__main__":
    print("🚀 የአውቶማቲክ መልዕክት መላኪያ ኮዱ በተሳካ ሁኔታ ተነስቷል...")

    keep_alive()

    client.start()
    print("✨ ሲስተሙ ዝግጁ ነው! አዳዲስ መልዕክቶችን በውስጥ መስመር እየጠበቀ ነው...")
    client.run_until_disconnected()
