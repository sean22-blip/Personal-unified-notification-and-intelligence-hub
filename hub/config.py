"""Settings. Everything comes from environment variables, normally the .env file."""
import os
from pathlib import Path


def _get(name, default=""):
    return os.environ.get(name, default).strip()


def _flag(name, default=False):
    value = _get(name).lower()
    return default if not value else value in ("1", "true", "yes", "on")


def _int(name, default):
    try:
        return int(_get(name) or default)
    except ValueError:
        return default


DATA_DIR = Path(_get("DATA_DIR", "/data"))
PORT = _int("HUB_PORT", 8000)
BASE_URL = f"http://localhost:{PORT}"
TZ = _get("TZ") or "UTC"
SYNC_MINUTES = max(1, _int("SYNC_MINUTES", 5))
MAIL_DAYS = 7
CALENDAR_DAYS = 8
DEMO = _flag("DEMO")
# Gmail leaves the dashboard this long after it shows up. 0 keeps it. Outlook always stays.
GMAIL_CLEAR_MINUTES = max(0, _int("GMAIL_CLEAR_MINUTES", 10))

GOOGLE_CLIENT_ID = _get("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = _get("GOOGLE_CLIENT_SECRET")
MICROSOFT_CLIENT_ID = _get("MICROSOFT_CLIENT_ID")
MICROSOFT_TENANT = _get("MICROSOFT_TENANT") or "common"

GMAIL_ADDRESS = _get("GMAIL_ADDRESS")
GMAIL_APP_PASSWORD = _get("GMAIL_APP_PASSWORD").replace(" ", "")


def calendar_links():
    """CALENDAR_LINKS=School|https://...ics, Personal|https://...ics"""
    out = []
    for i, part in enumerate(p.strip() for p in _get("CALENDAR_LINKS").split(",")):
        if not part:
            continue
        name, sep, url = part.partition("|")
        if not sep:
            name, url = f"Calendar {i + 1}", part
        out.append((name.strip(), url.strip().replace("webcal://", "https://", 1)))
    return out


TELEGRAM_API_ID = _int("TELEGRAM_API_ID", 0)
TELEGRAM_API_HASH = _get("TELEGRAM_API_HASH")

ALERT_BOT_TOKEN = _get("ALERT_BOT_TOKEN")
ALERT_CHAT_ID = _get("ALERT_CHAT_ID")
DIGEST_HOUR = _int("DIGEST_HOUR", 8)

# The school's Moodle site. The browser extension reads it with your own sign-in.
MOODLE_URL = (_get("MOODLE_URL") or "https://elearning.cadt.edu.kh").rstrip("/")

AI_URL = _get("AI_URL").rstrip("/")
AI_MODEL = _get("AI_MODEL") or "bonsai-2"
