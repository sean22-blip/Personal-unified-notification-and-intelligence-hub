"""Turn raw email into plain text."""
import re
from email import message_from_bytes, policy
from email.utils import getaddresses, parsedate_to_datetime
from datetime import timezone
from html import unescape


def strip_html(html):
    html = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", html)
    return tidy(unescape(re.sub(r"(?s)<[^>]+>", " ", html)))


def tidy(text):
    text = re.sub(r"[\u200b-\u200f\u2060\ufeff\u00ad\u034f]", "", text)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\s*\n\s*\n\s*", "\n\n", text).strip()


def sender(value):
    """'Ann Lee <ann@x.com>' -> ('Ann Lee', 'ann@x.com')"""
    pairs = getaddresses([str(value or "")])
    name, addr = pairs[0] if pairs else ("", "")
    return (name or addr or "Unknown sender"), addr.lower()


def parse(raw):
    """Parse a (possibly cut short) RFC 822 message."""
    m = message_from_bytes(raw, policy=policy.default)
    body = ""
    try:
        part = m.get_body(("plain", "html"))
        if part is not None:
            body = part.get_content()
            body = strip_html(body) if part.get_content_type() == "text/html" else tidy(body)
    except Exception:  # broken charset or truncated part
        body = ""
    try:
        when = parsedate_to_datetime(str(m["date"]))
        when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    except Exception:
        when = None
    name, addr = sender(m["from"])
    return {"sender": name, "address": addr, "subject": str(m["subject"] or "(no subject)"),
            "body": body, "when": when, "message_id": str(m["message-id"] or "").strip("<> \r\n")}
