import os
import json
import time
import random
import asyncio
from threading import Thread
from flask import Flask
from telethon import TelegramClient, events
from telethon.errors import FloodWaitError, PeerFloodError
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateStatusRequest
from telethon.tl.types import UserStatusOnline

flask_app = Flask(__name__)


@flask_app.route("/")
def home():
    return "እኔ ሁልጊዜ ንቁ ነኝ! 🤖"


def run_flask():
    port = int(os.environ.get("PORT", 8080))
    flask_app.run(host="0.0.0.0", port=port, use_reloader=False)


api_id = int(os.environ["API_ID"])
api_hash = os.environ["API_HASH"]
session_string = os.environ["TELEGRAM_SESSION"]

STATE_FILE = "state.json"
TELEGRAM_SERVICE_ID = 777000
MAX_REPLIES_PER_HOUR = 20       # በአንድ ሰዓት የሚላኩ ከፍተኛ ምላሾች
COOLDOWN_SECONDS = 3 * 3600     # 3 ሰዓት (በሰከንድ: 10,800)
ONLINE_GRACE_SECONDS = 5 * 60   # መልእክት ከላክህ በኋላ ለ5 ደቂቃ እንደ Online ይቆጠራል

DEFAULT_REPLY = (
    "ሰላም! 👋 መልዕክቱ ደርሶኛል። "
    "በቅርቡ እመልሳለው። "
    "ለጥቂት ደቂቃዎች ይጠብቁ🕦 "
    "እመሰግናለው! 🙏"
)


def load_state():
    state = {"away": True, "reply": DEFAULT_REPLY, "replied": {}}
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
            # የድሮው state.json list ከነበረ ወደ dictionary እንዲቀየር
            if isinstance(data.get("replied"), list):
                data["replied"] = {}
            state.update(data)
    except (OSError, ValueError):
        pass
    return state


def save_state():
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
    except OSError as e:
        print(f"❌ state ማስቀመጥ አልተቻለም፦ {e}")


state = load_state()
awaiting_new_reply = False
sent_times = []          # ባለፈው አንድ ሰዓት የተላኩ ምላሾች
paused_until = 0         # FloodWait ሲመጣ እስከዚህ ጊዜ አንልክም
last_offline_time = 0
last_my_activity = 0     # አንተ ለመጨረሻ ጊዜ መልእክት የላክህበት ሰዓት

loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

client = TelegramClient(
    StringSession(session_string),
    api_id,
    api_hash,
    loop=loop,
    connection_retries=10,
    retry_delay=5,
    auto_reconnect=True,
    flood_sleep_threshold=60,
)


async def set_offline(force=False):
    global last_offline_time
    if not force and time.time() - last_offline_time < 3:
        return
    try:
        await client(UpdateStatusRequest(offline=True))
        last_offline_time = time.time()
    except Exception as e:
        print(f"❌ offline status ማዘጋጀት አልተቻለም፦ {e}")


async def is_user_online():
    """አንተ Online መሆንህን በሁለት መንገድ ያረጋግጣል"""
    # 1. ባለፉት 5 ደቂቃዎች ውስጥ ለሌላ ሰው መልእክት ልከህ ከነበረ
    if time.time() - last_my_activity < ONLINE_GRACE_SECONDS:
        return True
    # 2. Telegram ላይ አሁን Online status ላይ ከሆንክ
    try:
        me = await client.get_me()
        if isinstance(me.status, UserStatusOnline):
            return True
    except Exception:
        pass
    return False


def forget_sender(sender_id):
    uid = str(sender_id)
    if uid in state["replied"]:
        del state["replied"][uid]
        save_state()


# አንተ መልእክት ስትልክ እንቅስቃሴህን መመዝገቢያ (Online መሆንህን ለማወቅ)
@client.on(events.NewMessage(outgoing=True))
async def track_outgoing_activity(event):
    global last_my_activity
    # Saved Messages (me) ውስጥ የምትጽፋቸው ትዕዛዞች እንደ Online አይቆጠሩም
    if not event.is_private or event.chat_id != (await client.get_me()).id:
        last_my_activity = time.time()


# 1. Auto-reply
@client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def handle_incoming_message(event):
    global paused_until

    if not state["away"] or time.time() < paused_until:
        return

    # አንተ Online ከሆንክ ኮዱ አይሰራም
    if await is_user_online():
        return

    sender = await event.get_sender()
    if (
        not sender
        or getattr(sender, "bot", False)
        or getattr(sender, "support", False)
        or sender.id == TELEGRAM_SERVICE_ID
    ):
        return

    now = time.time()
    uid = str(sender.id)

    # ለዚህ ሰው መልስ ከተሰጠ 3 ሰዓት (COOLDOWN_SECONDS) ካልሞላው አይልክም
    last_replied_time = state["replied"].get(uid, 0)
    if now - last_replied_time < COOLDOWN_SECONDS:
        return

    sent_times[:] = [t for t in sent_times if now - t < 3600]
    if len(sent_times) >= MAX_REPLIES_PER_HOUR:
        return

    # ከመላኩ በፊት የአሁኑን ሰዓት እንመዘግባለን
    state["replied"][uid] = now
    sent_times.append(now)
    save_state()

    try:
        await asyncio.sleep(random.uniform(3, 8))
        # ከጠበቀ በኋላ በድጋሚ አንተ በመሃል Online አለመሆንህን ያረጋግጣል
        if await is_user_online():
            forget_sender(sender.id)
            return

        await event.reply(state["reply"])
        await set_offline()
    except FloodWaitError as e:
        forget_sender(sender.id)
        paused_until = time.time() + e.seconds
        print(f"⏳ FloodWait፦ ለ {e.seconds} ሰከንድ ቆሟል።")
    except PeerFloodError:
        forget_sender(sender.id)
        state["away"] = False
        save_state()
        print("⚠️ PeerFlood፦ Away mode ጠፍቷል።")
    except Exception as e:
        forget_sender(sender.id)
        print(f"❌ ስህተት አጋጥሟል፦ {e}")


# 2. የቁጥጥር ትዕዛዞች (Saved Messages)
@client.on(events.NewMessage(outgoing=True, chats="me"))
async def handle_command(event):
    global awaiting_new_reply
    original = event.raw_text.strip()
    text = original.lower()

    if awaiting_new_reply:
        awaiting_new_reply = False
        if original and text not in ("on", "of", "sy"):
            state["reply"] = original
            save_state()
            await event.reply(f"✅ ተቀይሯል!\n\nአዲሱ መልዕክት፦\n{original}")
            return

    if text == "on":
        state["away"] = True
        state["replied"] = {}
        save_state()
        await event.reply("🌙 Away mode ነቅቷል! (በየ 3 ሰዓቱ 1 ምላሽ | Online ስትሆን ይቆማል)")
    elif text == "of":
        state["away"] = False
        save_state()
        await event.reply("✅ Away mode ጠፍቷል።")
    elif text == "sy":
        awaiting_new_reply = True
        await event.reply(
            f"✏️ አዲሱን መልዕክት ላክ።\n\nየአሁኑ፦\n{state['reply']}"
        )
    elif text.upper() == "al":
        await event.reply(f"on/nof/nsy/nal")
if __name__ == "__main__":
    Thread(target=run_flask, daemon=True).start()
    client.start()
    loop.run_until_complete(set_offline())
    print("✨ ሲስተሙ ዝግጁ ነው! (በየ 3 ሰዓቱ 1 ምላሽ + Online ሲሆን ይቆማል)")
    client.run_until_disconnected()
