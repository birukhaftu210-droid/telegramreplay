import os
import time
import random
import asyncio
from threading import Thread
from flask import Flask
from upstash_redis import Redis
from telethon import TelegramClient, events
from telethon.errors import FloodWaitError, PeerFloodError
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateStatusRequest, SetPrivacyRequest
from telethon.tl.types import (
    InputPrivacyKeyStatusTimestamp,
    InputPrivacyValueAllowAll,
)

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

# የ Upstash Redis ግንኙነት
redis = Redis(
    url=os.environ["UPSTASH_REDIS_REST_URL"],
    token=os.environ["UPSTASH_REDIS_REST_TOKEN"],
)

TELEGRAM_SERVICE_ID = 777000
MAX_REPLIES_PER_HOUR = 20       # በአንድ ሰዓት የሚላኩ ከፍተኛ ምላሾች
COOLDOWN_SECONDS = 3 * 3600     # 3 ሰዓት (10,800 ሰከንድ)

DEFAULT_REPLY = (
    "ሰላም! 👋 መልዕክቱ ደርሶኛል። "
    "በቅርቡ እመልሳለው። "
    "ለጥቂት ደቂቃዎች ይጠብቁ🕦 "
    "እመሰግናለው! 🙏"
)


# --- ከ Redis ዳታ ማንበቢያና መጻፊያ ---
def is_away_enabled():
    val = redis.get("bot:away")
    if val is None:
        redis.set("bot:away", "1")
        return True
    return str(val) == "1"


def set_away_enabled(enabled: bool):
    redis.set("bot:away", "1" if enabled else "0")


def get_reply_message():
    val = redis.get("bot:reply")
    if not val:
        redis.set("bot:reply", DEFAULT_REPLY)
        return DEFAULT_REPLY
    return str(val)


def set_reply_message(text: str):
    redis.set("bot:reply", text)


def has_replied_recently(sender_id: int) -> bool:
    return redis.exists(f"replied:{sender_id}") == 1


def mark_sender_replied(sender_id: int):
    # Redis ከ 3 ሰዓት በኋላ በራሱ ያጠፋዋል (EX)
    redis.set(f"replied:{sender_id}", "1", ex=COOLDOWN_SECONDS)


def forget_sender(sender_id: int):
    redis.delete(f"replied:{sender_id}")


def clear_all_replied():
    keys = redis.keys("replied:*")
    if keys:
        redis.delete(*keys)


awaiting_new_reply = False
sent_times = []
paused_until = 0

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


# 1. Auto-reply (በየ 3 ሰዓቱ 1 ምላሽ)
@client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def handle_incoming_message(event):
    global paused_until

    if time.time() < paused_until or not is_away_enabled():
        return

    sender = await event.get_sender()
    if (
        not sender
        or getattr(sender, "bot", False)
        or getattr(sender, "support", False)
        or sender.id == TELEGRAM_SERVICE_ID
    ):
        return

    # ባለፉት 3 ሰዓታት ምላሽ ተሰጥቶት ከሆነ አይልክም
    if has_replied_recently(sender.id):
        return

    now = time.time()
    sent_times[:] = [t for t in sent_times if now - t < 3600]
    if len(sent_times) >= MAX_REPLIES_PER_HOUR:
        return

    # ከመላኩ በፊት Redis ላይ እንመዘግባለን
    mark_sender_replied(sender.id)
    sent_times.append(now)

    try:
        await asyncio.sleep(random.uniform(3, 8))
        await event.reply(get_reply_message())
        await set_offline()
    except FloodWaitError as e:
        forget_sender(sender.id)
        paused_until = time.time() + e.seconds
        print(f"⏳ FloodWait፦ ለ {e.seconds} ሰከንድ ቆሟል።")
    except PeerFloodError:
        forget_sender(sender.id)
        set_away_enabled(False)
        print("⚠️ PeerFlood፦ Away mode ጠፍቷል።")
    except Exception as e:
        forget_sender(sender.id)
        print(f"❌ ስህተት አጋጥሟል፦ {e}")


# 2. የቁጥጥር ትዕዛዞች (Saved Messages)
@client.on(events.NewMessage(outgoing=True, chats="me"))
async def handle_command(event):
    global awaiting_new_reply

    if event.is_reply:  # የኮዱን የራሱን መልሶች ችላ ማለት
        return

    original = event.raw_text.strip()
    text = original.lower()

    if awaiting_new_reply:
        awaiting_new_reply = False
        if original and text not in ("on", "of", "sy", "ss", "al"):
            set_reply_message(original)
            await event.reply(f"✅ በቋሚነት ተቀይሯል!\n\nአዲሱ መልዕክት፦\n{original}")
            return

    if text == "on":
        set_away_enabled(True)
        clear_all_replied()
        await event.reply("🌙 Away mode ነቅቷል! (በየ 3 ሰዓቱ 1 ምላሽ)")
    elif text == "of":
        set_away_enabled(False)
        await event.reply("✅ Away mode ጠፍቷል።")
    elif text == "sy":
        awaiting_new_reply = True
        await event.reply(
            f"✏️ አዲሱን መልዕክት ላክ።\n\nየአሁኑ፦\n{get_reply_message()}"
        )
    elif text == "ss":
        now = time.time()
        status = "🌙 ON" if is_away_enabled() else "✅ OFF"
        last_hour = sum(1 for t in sent_times if now - t < 3600)
        stats = (
            "📊 Status\n\n"
            f"Away mode: {status}\n"
            f"ባለፉት 3 ሰዓታት ምላሽ የተሰጣቸው፦ {len(redis.keys('replied:*'))}\n"
            f"ባለፈው 1 ሰዓት የተላኩ፦ {last_hour}/{MAX_REPLIES_PER_HOUR}\n"
        )
        if now < paused_until:
            stats += f"⏳ FloodWait፦ {int(paused_until - now)} ሰከንድ ቀርቷል\n"
        stats += f"\nየምላሽ መልዕክት፦\n{get_reply_message()}"
        await event.reply(stats)
    elif text == "al":
        await event.reply("on\nof\nsy\nss\nal")


if __name__ == "__main__":
    Thread(target=run_flask, daemon=True).start()
    client.start()
    loop.run_until_complete(set_last_seen_privacy_everybody())
    loop.run_until_complete(set_offline())
    print("✨ ሲስተሙ ከ Upstash Redis ጋር ተገናኝቶ ዝግጁ ሆኗል!")
    client.run_until_disconnected()
