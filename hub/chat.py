"""Telegram listener. Group chatter is ignored unless it is aimed at you."""
import re
from datetime import timezone

from . import config
from .store import iso

CALL_ALL = re.compile(r"(?<!\w)@(anyone|everyone|here|all)\b", re.I)
SESSION = config.DATA_DIR / "telegram.session"


def classify(text, mentioned=False, reply_to_me=False):
    """Return the kind of message, or None when it should be ignored."""
    if reply_to_me:
        return "reply"
    if mentioned or CALL_ALL.search(text or ""):
        return "mention"
    return None


async def run_telegram(on_message, status, on_me=lambda my_id: None):
    from telethon import TelegramClient, events, utils

    client = TelegramClient(str(SESSION), config.TELEGRAM_API_ID, config.TELEGRAM_API_HASH)
    await client.connect()
    if not await client.is_user_authorized():
        await client.disconnect()
        raise RuntimeError("Telegram needs its one-time sign-in. See the README, step 4.")
    me = await client.get_me()
    on_me(me.id)

    @client.on(events.NewMessage(incoming=True))
    async def handler(event):
        who = await event.get_sender()
        if who is None or getattr(who, "bot", False) or getattr(who, "is_self", False):
            return
        msg, text = event.message, event.raw_text or ""
        if event.is_private:
            kind = "direct"
        else:
            reply = False
            if msg.mentioned and msg.is_reply:
                original = await event.get_reply_message()
                reply = bool(original and original.sender_id == me.id)
            kind = classify(text, bool(msg.mentioned), reply)
        if not kind:
            return
        chat = await event.get_chat()
        title = "" if event.is_private else utils.get_display_name(chat)
        if event.is_private:
            name = getattr(who, "username", None)
            url = f"https://t.me/{name}" if name else ""
        else:
            name = getattr(chat, "username", None)
            bare = utils.resolve_id(event.chat_id)[0]
            url = f"https://t.me/{name}/{msg.id}" if name else (
                f"https://t.me/c/{bare}/{msg.id}" if event.is_channel else "")
        await on_message({
            "id": f"telegram:{event.chat_id}:{msg.id}", "feed": "telegram:", "source": "telegram",
            "kind": kind, "sender": utils.get_display_name(who) or "Unknown",
            "sender_id": f"telegram:{event.sender_id}", "place": title, "subject": "",
            "body": text or "(photo, sticker or file)", "url": url,
            "received_at": iso(msg.date.astimezone(timezone.utc))})

    status("ok")
    try:
        await client.run_until_disconnected()
    finally:
        await client.disconnect()
