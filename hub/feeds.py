"""Read-only readers for Google, Microsoft, Gmail over IMAP, and calendar links."""
import asyncio
import base64
import imaplib
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

from . import config, mailtext
from .store import iso, now

GAPI = "https://www.googleapis.com"
GRAPH = "https://graph.microsoft.com/v1.0"


def window():
    """Calendar window: from the start of yesterday (UTC) to a little over a week ahead."""
    start = now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    return start, start + timedelta(days=config.CALENDAR_DAYS + 1)


def web(url):
    return url if re.match(r"https?://", url or "") else ""


class Api:
    """Small GET helper with paging and readable errors."""

    def __init__(self, http, oauth, provider, account):
        self.http, self.oauth, self.provider, self.account = http, oauth, provider, account

    async def get(self, url, params=None, headers=None):
        token = await self.oauth.access(self.provider, self.account)
        r = await self.http.get(url, params=params, headers={"Authorization": f"Bearer {token}", **(headers or {})})
        if r.status_code >= 400:
            try:
                err = r.json().get("error", {})
                why = err.get("message") if isinstance(err, dict) else err
            except Exception:
                why = ""
            raise RuntimeError(f"{r.status_code}: {(why or r.reason_phrase)[:200]}")
        return r.json()

    async def pages(self, url, params, key, next_key, headers=None, limit=500):
        out, params = [], dict(params)
        while True:
            data = await self.get(url, params, headers)
            out += data.get(key, [])
            token = data.get(next_key)
            if not token or len(out) >= limit:
                return out
            if next_key == "nextPageToken":
                params["pageToken"] = token
            else:  # Microsoft returns a full URL for the next page
                if not token.startswith(GRAPH + "/"):
                    return out
                url, params = token, None


# ---------- Google ----------

def _gmail_body(payload):
    found = {}

    def walk(p):
        data = p.get("body", {}).get("data")
        if data and p.get("mimeType") in ("text/plain", "text/html"):
            raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
            found.setdefault(p["mimeType"], raw.decode("utf-8", "replace"))
        for child in p.get("parts", []):
            walk(child)

    walk(payload)
    if "text/plain" in found:
        return mailtext.tidy(found["text/plain"])
    return mailtext.strip_html(found.get("text/html", ""))


async def google_mail(api, store, feed):
    base = GAPI + "/gmail/v1/users/me/messages"
    listed = await api.pages(base, {"q": f"in:inbox newer_than:{config.MAIL_DAYS}d", "maxResults": 100},
                             "messages", "nextPageToken", limit=100)
    unread = await api.pages(base, {"q": f"in:inbox is:unread newer_than:{config.MAIL_DAYS}d", "maxResults": 100},
                             "messages", "nextPageToken", limit=100)
    unread_ids = {m["id"] for m in unread}
    state = {}
    for m in listed:
        mid = feed + m["id"]
        state[mid] = m["id"] in unread_ids
        if store.has_message(mid):
            continue
        full = await api.get(f"{base}/{m['id']}", {"format": "full"})
        head = {h["name"].lower(): h["value"] for h in full["payload"].get("headers", [])}
        name, addr = mailtext.sender(head.get("from"))
        store.add_message({
            "id": mid, "feed": feed, "source": "gmail", "kind": "email", "sender": name,
            "sender_id": mute_key(name, addr), "subject": head.get("subject") or "(no subject)",
            "body": _gmail_body(full["payload"]) or full.get("snippet", ""), "place": api.account,
            "url": f"https://mail.google.com/mail/?authuser={quote(api.account)}#all/{full['threadId']}",
            "received_at": iso(datetime.fromtimestamp(int(full["internalDate"]) / 1000, timezone.utc)),
            "unread": int(state[mid])})
    store.keep_messages(feed, state)


async def google_calendar(api, store, feed):
    start, end = window()
    cals = await api.pages(GAPI + "/calendar/v3/users/me/calendarList", {}, "items", "nextPageToken")
    rows = []
    for c in cals:
        if not c.get("selected"):
            continue
        evs = await api.pages(
            f"{GAPI}/calendar/v3/calendars/{quote(c['id'], safe='')}/events",
            {"timeMin": iso(start), "timeMax": iso(end), "singleEvents": "true", "orderBy": "startTime",
             "maxResults": 250}, "items", "nextPageToken")
        for e in evs:
            if e.get("status") == "cancelled" or "start" not in e:
                continue
            if any(a.get("self") and a.get("responseStatus") == "declined" for a in e.get("attendees", [])):
                continue
            all_day = "date" in e["start"]
            rows.append({
                "id": f"{feed}{c['id']}:{e['id']}", "source": "google",
                "calendar": c.get("summaryOverride") or c.get("summary", ""),
                "title": e.get("summary") or "(no title)", "all_day": int(all_day),
                "start": e["start"]["date"] if all_day else iso(datetime.fromisoformat(e["start"]["dateTime"])),
                "end": e["end"]["date"] if all_day else iso(datetime.fromisoformat(e["end"]["dateTime"])),
                "location": e.get("location", ""), "url": web(e.get("hangoutLink") or e.get("htmlLink"))})
    store.replace_events(feed, rows)


async def google_tasks(api, store, feed):
    base = "https://tasks.googleapis.com/tasks/v1"
    rows = []
    for tl in await api.pages(base + "/users/@me/lists", {"maxResults": 100}, "items", "nextPageToken"):
        for t in await api.pages(f"{base}/lists/{tl['id']}/tasks", {"showCompleted": "false", "maxResults": 100},
                                 "items", "nextPageToken"):
            if t.get("title"):
                rows.append({"id": feed + t["id"], "source": "google", "title": t["title"],
                             "project": tl.get("title", "Google Tasks"), "due": (t.get("due") or "")[:10],
                             "done": 0, "url": web(t.get("webViewLink")), "position": len(rows)})
    store.replace_tasks(feed, rows)


# ---------- Microsoft ----------

def _graph_time(value):
    return iso(datetime.fromisoformat(value["dateTime"][:19]).replace(tzinfo=timezone.utc))


async def microsoft_mail(api, store, feed):
    since = iso(now() - timedelta(days=config.MAIL_DAYS))
    rows = await api.pages(
        GRAPH + "/me/mailFolders/inbox/messages",
        {"$filter": f"receivedDateTime ge {since}", "$orderby": "receivedDateTime desc", "$top": 50,
         "$select": "id,subject,from,receivedDateTime,isRead,webLink,body"},
        "value", "@odata.nextLink", {"Prefer": 'outlook.body-content-type="text"'}, limit=100)
    state = {}
    for m in rows:
        mid = feed + m["id"]
        state[mid] = not m["isRead"]
        who = (m.get("from") or {}).get("emailAddress", {})
        addr = (who.get("address") or "").lower()
        name = who.get("name") or addr or "Unknown sender"
        store.add_message({
            "id": mid, "feed": feed, "source": "outlook", "kind": "email", "sender": name,
            "sender_id": mute_key(name, addr), "subject": m.get("subject") or "(no subject)",
            "body": mailtext.tidy((m.get("body") or {}).get("content", "")), "place": api.account,
            "url": web(m.get("webLink")), "received_at": m["receivedDateTime"][:19] + "Z",
            "unread": int(state[mid])})
    store.keep_messages(feed, state)


async def microsoft_calendar(api, store, feed):
    start, end = window()
    rows = await api.pages(
        GRAPH + "/me/calendarView",
        {"startDateTime": iso(start), "endDateTime": iso(end), "$top": 100, "$orderby": "start/dateTime",
         "$select": "id,subject,start,end,isAllDay,isCancelled,location,webLink,onlineMeeting,responseStatus"},
        "value", "@odata.nextLink", {"Prefer": 'outlook.timezone="UTC"'})
    out = []
    for e in rows:
        if e.get("isCancelled") or (e.get("responseStatus") or {}).get("response") == "declined":
            continue
        all_day = bool(e.get("isAllDay"))
        out.append({
            "id": feed + e["id"], "source": "outlook", "calendar": "Outlook",
            "title": e.get("subject") or "(no title)", "all_day": int(all_day),
            "start": e["start"]["dateTime"][:10] if all_day else _graph_time(e["start"]),
            "end": e["end"]["dateTime"][:10] if all_day else _graph_time(e["end"]),
            "location": (e.get("location") or {}).get("displayName", ""),
            "url": web((e.get("onlineMeeting") or {}).get("joinUrl") or e.get("webLink"))})
    store.replace_events(feed, out)


async def microsoft_tasks(api, store, feed):
    rows = []
    for tl in await api.pages(GRAPH + "/me/todo/lists", {}, "value", "@odata.nextLink"):
        for t in await api.pages(f"{GRAPH}/me/todo/lists/{quote(tl['id'], safe='')}/tasks",
                                 {"$filter": "status ne 'completed'", "$top": 100}, "value", "@odata.nextLink"):
            rows.append({"id": feed + t["id"], "source": "outlook", "title": t.get("title", ""),
                         "project": tl.get("displayName", "To Do"),
                         "due": ((t.get("dueDateTime") or {}).get("dateTime") or "")[:10],
                         "done": 0, "url": "https://to-do.office.com/tasks/", "position": len(rows)})
    store.replace_tasks(feed, rows)


PARTS = {
    "google": {"Mail": google_mail, "Calendar": google_calendar, "Tasks": google_tasks},
    "microsoft": {"Mail": microsoft_mail, "Calendar": microsoft_calendar, "Tasks": microsoft_tasks},
}


# ---------- Gmail with an app password ----------

def _imap_fetch(known):
    """Runs in a thread. Opens the inbox read-only, so nothing gets marked as read."""
    box = imaplib.IMAP4_SSL("imap.gmail.com", timeout=30)
    try:
        box.login(config.GMAIL_ADDRESS, config.GMAIL_APP_PASSWORD)
        box.select("INBOX", readonly=True)
        since = (now() - timedelta(days=config.MAIL_DAYS)).strftime("%d-%b-%Y")
        uids = box.uid("search", None, f"(SINCE {since})")[1][0].split()[-100:]
        if not uids:
            return {}, []
        flags = {}
        for line in box.uid("fetch", b",".join(uids), "(FLAGS)")[1]:
            text = line if isinstance(line, bytes) else line[0]
            uid = re.search(rb"UID (\d+)", text)
            if uid:
                flags[uid.group(1).decode()] = b"\\Seen" not in text
        fresh = []
        for uid in flags:
            if uid not in known:
                data = box.uid("fetch", uid, "(BODY.PEEK[]<0.60000>)")[1]
                raw = next((d[1] for d in data if isinstance(d, tuple)), None)
                if raw:
                    fresh.append((uid, mailtext.parse(raw)))
        return flags, fresh
    finally:
        try:
            box.logout()
        except Exception:
            pass


async def gmail_imap(store, feed):
    known = {r["id"][len(feed):] for r in store.all("SELECT id FROM messages WHERE feed=?", (feed,))}
    try:
        flags, fresh = await asyncio.to_thread(_imap_fetch, known)
    except imaplib.IMAP4.error as e:
        if "AUTHENTICATIONFAILED" in str(e).upper() or "APPLICATION-SPECIFIC" in str(e).upper():
            raise RuntimeError("Gmail refused the address or app password. Check both in .env.") from None
        raise
    for uid, m in fresh:
        store.add_message({
            "id": feed + uid, "feed": feed, "source": "gmail", "kind": "email", "sender": m["sender"],
            "sender_id": mute_key(m["sender"], m["address"]), "subject": m["subject"], "body": m["body"],
            "place": config.GMAIL_ADDRESS, "received_at": iso(m["when"] or now()), "unread": int(flags[uid]),
            "url": f"https://mail.google.com/mail/?authuser={quote(config.GMAIL_ADDRESS)}"
                   f"#search/rfc822msgid:{quote(m['message_id'], safe='')}"})
    store.keep_messages(feed, {feed + uid: unread for uid, unread in flags.items()})


# ---------- Calendar links (.ics) ----------

def parse_ics(text, name, feed):
    import icalendar
    import recurring_ical_events

    start, end = window()
    tz = ZoneInfo(config.TZ)
    rows = []
    for e in recurring_ical_events.of(icalendar.Calendar.from_ical(text)).between(start, end):
        if str(e.get("STATUS", "")).upper() == "CANCELLED":
            continue
        s = e["DTSTART"].dt
        f = e["DTEND"].dt if "DTEND" in e else s
        all_day = isinstance(s, date) and not isinstance(s, datetime)
        if all_day:
            a, b = s.isoformat(), (f if f > s else s + timedelta(days=1)).isoformat()
        else:
            a, b = (iso(x if x.tzinfo else x.replace(tzinfo=tz)) for x in (s, f))
        rows.append({"id": f"{feed}{e.get('UID', '')}:{a}", "source": "link", "calendar": name,
                     "title": str(e.get("SUMMARY") or "(no title)"), "start": a, "end": b,
                     "all_day": int(all_day), "location": str(e.get("LOCATION") or ""),
                     "url": web(str(e.get("URL") or ""))})
    return rows


async def calendar_link(http, store, feed, name, url):
    r = await http.get(url, follow_redirects=True)
    if r.status_code >= 400:
        raise RuntimeError(f"The calendar link answered {r.status_code}. Copy it again from your calendar.")
    if "BEGIN:VCALENDAR" not in r.text[:2000]:
        raise RuntimeError("This link is not an .ics calendar. Use the ICS link, not the HTML one.")
    store.replace_events(feed, await asyncio.to_thread(parse_ics, r.text, name, feed))


def mute_key(name, addr):
    """LinkedIn sends everyone's messages from shared addresses, so mute by name there."""
    return f"{addr}#{name.lower()}" if addr.endswith("linkedin.com") else (addr or name.lower())
