import os
import asyncio
from threading import Thread
from flask import Flask
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateStatusRequest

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


api_id = int(os.environ["API_ID"])
api_hash = os.environ["API_HASH"]
session_string = os.environ["TELEGRAM_SESSION"]

REPLY_MESSAGE = "ሰላም! 👋 መልዕክቱ ደርሶኛል። በቅርቡ እመለስልዎታለሁ፣እባክዎ ለጥቂት ደቂቃዎች ይጠብቁ። አመሰግናለው! "

AUTO_DELETE_SECONDS = int(os.environ.get("AUTO_DELETE_SECONDS", "0"))

loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

client = TelegramClient(StringSession(session_string), api_id, api_hash)

MAX_REPLIES_PER_USER = 1
replied_users = {}  

away_mode = False


@client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def handle_incoming_message(event):
    if not away_mode:
        return

    sender = await event.get_sender()

    if not sender or getattr(sender, "bot", False):
        return

    if replied_users.get(sender.id, 0) >= MAX_REPLIES_PER_USER:
        return

    print(f"💬 አዲስ መልዕክት ከ {getattr(sender, 'first_name', 'ተጠቃሚ')} መጣ።")

    try:
        await asyncio.sleep(1)
        sent_message = await event.reply(REPLY_MESSAGE)
        print("📬 አውቶማቲክ ምላሽ ተልኳል።")
        replied_users[sender.id] = replied_users.get(sender.id, 0) + 1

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

    if text == "/on":
        away_mode = True
        replied_users.clear()
        await event.reply("🌙 Away mode ነቅቷል! ከአሁን ጀምሮ አዳዲስ መልዕክቶች auto-reply ያገኛሉ።")
        print("🌙 Away mode: ON")
    elif text == "/of":
        away_mode = False
        await event.reply("✅ Away mode ጠፍቷል። ከአሁን ጀምሮ auto-reply አይላክም።")
        print("✅ Away mode: OFF")


async def stay_online():
    """ Telegram ላይ status ሁልጊዜ 'online' ሆኖ እንዲቆይ (ተቀባዮች ሁልጊዜ 'online' ብቻ
        እንዲያዩ) በየተወሰነ ጊዜ በግድ online ያደርገዋል። """
    while True:
        try:
            await client(UpdateStatusRequest(offline=False))
        except Exception as e:
            print(f"❌ Status ማዘጋጀት አልተቻለም፦ {e}")
        await asyncio.sleep(30)


if __name__ == "__main__":
    print("🚀 የአውቶማቲክ መልዕክት መላኪያ ኮዱ በተሳካ ሁኔታ ተነስቷል...")

    keep_alive()

    client.start()
    print("✨ ሲስተሙ ዝግጁ ነው! አዳዲስ መልዕክቶችን በውስጥ መስመር እየጠበቀ ነው...")

    loop.create_task(stay_online())

    client.run_until_disconnected()
