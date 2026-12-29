import os
import asyncio
from threading import Thread
from flask import Flask
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateStatusRequest, SetPrivacyRequest
from telethon.tl.types import InputPrivacyKeyStatusTimestamp, InputPrivacyValueAllowAll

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
    auto_reconnect=True
)

MAX_REPLIES_PER_USER = 1
# in-memory cache: {user_id: reply_count}
replied_users = {}

away_mode = True
# /setreply ከተጠየቀ በኋላ የሚቀጥለውን ራስህ የላክኸውን መልዕክት እንደ አዲስ reply message ለመያዝ
awaiting_new_reply = False


@client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def handle_incoming_message(event):
    sender = await event.get_sender()

    if not sender or getattr(sender, "bot", False):
        return

    first_name = getattr(sender, "first_name", "ተጠቃሚ")
    message_text = event.raw_text or "[ያለ ጽሑፍ / media message]"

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

        if AUTO_DELETE_SECONDS > 0:
            asyncio.create_task(
                delete_after_delay(sent_message, AUTO_DELETE_SECONDS)
            )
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
            await event.reply(
                "✅ Default reply message ተቀይሯል!\n\n"
                f"አዲሱ መልዕክት፦\n{REPLY_MESSAGE}"
            )
            print("✅ Reply message updated.")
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
            total_users = len(replied_users)
            total_replies = sum(replied_users.values())
            status = "🌙 ON" if away_mode else "✅ OFF"
            stats_text = (
                "📊 **Bot Stats**\n\n"
                f"Away mode: {status}\n"
                f"በአጠቃላይ reply የተደረገላቸው ተጠቃሚዎች: {total_users}\n"
                f"በአጠቃላይ የተላኩ auto-replies: {total_replies}\n"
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
    loop.run_until_complete(set_last_seen_privacy_everybody())
    loop.run_until_complete(set_offline())

    print("✨ ሲስተሙ ዝግጁ ነው! አዳዲስ መልዕክቶችን በውስጥ መስመር እየጠበቀ ነው...")

    client.run_until_disconnected()
