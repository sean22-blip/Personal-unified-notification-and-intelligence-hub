"""Background work: syncing, listening, analysing and alerting."""
import asyncio
import json
import logging
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from . import ai, ais, chat, config, feeds, study
from .oauth import OAuth, SignInNeeded
from .store import iso, now

log = logging.getLogger("hub")
NAMES = {"gmail": "Gmail", "outlook": "Outlook", "telegram": "Telegram"}


class Engine:
    def __init__(self, store, http=None):
        self.store = store
        self.http = http or httpx.AsyncClient(timeout=30)
        self.oauth = OAuth(store, self.http)
        self.status = {}  # id -> {"state": ok|error|waiting, "at": iso, "error": str}
        self.wake = asyncio.Event()
        self.wake_ai = asyncio.Event()
        self.live = ai.Live()
        self.session = secrets.token_hex(4)
        self.sync_state = self.store.get("elearning") or {}  # what the browser extension last reported
        self.syncing = False
        self.jobs = []

    # ---------- life cycle ----------
    def start(self):
        self.seed()
        if config.DEMO:
            return
        loops = [self.sync_loop(), self.digest_loop(), self.ai_loop()]
        if config.TELEGRAM_API_ID and config.TELEGRAM_API_HASH:
            loops.append(self.listen("telegram", chat.run_telegram))
        self.jobs = [asyncio.create_task(c) for c in loops]

    async def stop(self):
        for j in self.jobs:
            j.cancel()
        await asyncio.gather(*self.jobs, return_exceptions=True)
        await self.http.aclose()

    def seed(self):
        """First run only: turn seed/projects.json into tasks you can tick off."""
        path = Path(__file__).resolve().parent.parent / "seed" / "projects.json"
        if self.store.get("seeded") or not path.exists():
            return
        n = 0
        for project in json.loads(path.read_text("utf-8")):
            for title in project["steps"]:
                self.store.run("INSERT OR IGNORE INTO tasks(id,feed,source,title,project,due,position) "
                               "VALUES(?,'','hub',?,?,'',?)", (f"hub:seed{n}", title, project["name"], n))
                n += 1
        self.store.set("seeded", True)

    def mark(self, key, state, error=""):
        old = self.status.get(key, {})
        at = iso(now()) if state == "ok" else old.get("at", "")
        self.status[key] = {"state": state, "at": at, "error": error}

    # ---------- syncing ----------
    def jobs_to_sync(self):
        """Every feed to read: (status id, name, coroutine function)."""
        out = []
        for provider, parts in feeds.PARTS.items():
            if not self.oauth.configured(provider):
                continue
            for account in self.oauth.accounts(provider):
                api = feeds.Api(self.http, self.oauth, provider, account)
                for part, read in parts.items():
                    feed = f"{provider}:{account}:{part}:"
                    out.append((feed, part, lambda r=read, a=api, f=feed: r(a, self.store, f)))
        if config.GMAIL_ADDRESS and config.GMAIL_APP_PASSWORD:
            out.append(("imap:", "Mail", lambda: feeds.gmail_imap(self.store, "imap:")))
        for name, url in config.calendar_links():
            feed = f"link:{name}:"
            out.append((feed, name, lambda f=feed, n=name, u=url: feeds.calendar_link(self.http, self.store, f, n, u)))
        return out

    async def _one(self, key, part, run):
        try:
            await asyncio.wait_for(run(), 240)
            self.mark(key, "ok")
        except SignInNeeded as e:
            self.mark(key, "error", str(e))
        except (httpx.TransportError, OSError, TimeoutError):
            self.mark(key, "error", "No connection. Trying again shortly.")
        except Exception as e:
            log.warning("%s failed: %s", part, type(e).__name__)
            self.mark(key, "error", str(e)[:250] or type(e).__name__)

    async def sync(self):
        if self.syncing:
            return
        self.syncing = True
        try:
            work = self.jobs_to_sync()
            # Feeds removed from .env should not leave old entries behind.
            live = {k for k, _, _ in work}
            for table in ("events", "messages"):
                for r in self.store.all(f"SELECT DISTINCT feed FROM {table}"):
                    if r["feed"].startswith(("link:", "imap:")) and r["feed"] not in live:
                        self.store.drop_feeds(r["feed"])
            await asyncio.gather(*(self._one(*w) for w in work))
            self.store.prune()
            self.store.auto_clear()
            await self.hello()
            await self.send_alerts()
        finally:
            self.syncing = False

    async def sync_loop(self):
        while True:
            self.wake.clear()
            try:
                await self.sync()
            except Exception:
                log.exception("sync failed")
            try:
                await asyncio.wait_for(self.wake.wait(), config.SYNC_MINUTES * 60)
            except TimeoutError:
                pass

    # ---------- listeners ----------
    async def on_message(self, m):
        if self.store.add_message(m) and not self.store.is_muted(m["sender_id"]):
            await self.send_alerts()

    async def listen(self, key, run):
        self.mark(key, "waiting")
        while True:
            try:
                await run(self.on_message, lambda s: self.mark(key, s), lambda i: self.store.set("telegram_me", i))
                self.mark(key, "error", "Disconnected. Trying again shortly.")
            except Exception as e:
                log.warning("%s listener stopped: %s", key, type(e).__name__)
                self.mark(key, "error", str(e)[:250] or type(e).__name__)
            await asyncio.sleep(60)

    # ---------- the AI ----------
    async def analyze_next(self, a):
        """Analyse one message. Returns False when there is nothing to do."""
        rows = self.store.all("SELECT * FROM messages WHERE ai IN ('pending','unprocessed') AND attempts<3 AND done!=1 "
                              "AND sender_id NOT IN (SELECT sender_id FROM mutes) "
                              "ORDER BY ai='pending' DESC, received_at DESC LIMIT 1")
        if not rows:
            return False
        m = rows[0]
        self.live.start(a, "messages", f"Message from {m['sender']}")
        self.live.step("Looking for what to do and by when")
        try:
            got = await ai.analyze(self.http, a, m, self.live)
            self.store.run("UPDATE messages SET action=?, deadline=?, priority=?, ai='done' WHERE id=?",
                           (got["action"], got["deadline"], got["priority"], m["id"]))
            self.live.end(f"Rated {got['priority']} priority")
        except Exception as e:
            log.warning("analysis failed: %s", type(e).__name__)
            self.live.end(str(e)[:200] if isinstance(e, ai.AiError) else "The answer could not be used")
            if isinstance(e, ai.AiError) and (e.wait or e.status in (401, 402, 403, 404)):
                raise  # the AI is the problem, not this message
            self.store.run("UPDATE messages SET attempts=attempts+1, ai='unprocessed' WHERE id=?", (m["id"],))
        return True

    async def study_next(self, a):
        """Prepare one lesson. Returns False when none is waiting."""
        rows = self.store.all("SELECT l.* FROM lessons l JOIN courses c ON c.id=l.course_id WHERE c.watched=1 AND l.removed_at='' "
                              "AND l.status IN ('queued','working') ORDER BY l.is_new DESC, l.found_at, l.position LIMIT 1")
        if not rows:
            return False
        one, lid = rows[0], rows[0]["id"]
        if len(one["text"] or "") < 200:
            self.store.run("UPDATE lessons SET status='empty', error='' WHERE id=?", (lid,))
            return True
        self.store.run("UPDATE lessons SET status='working' WHERE id=?", (lid,))
        self.live.start(a, "lessons", one["name"])
        try:
            summary, quiz = await study.make(
                lambda system, text, shape, size: ai.ask(self.http, a, system, text, shape, size, self.live),
                self.live.step, one["name"], one["text"])
            self.store.run("UPDATE lessons SET status='ready', error='', tries=0, summary=?, quiz=?, score=NULL, total=NULL, made_by=? "
                           "WHERE id=? AND status='working'", (json.dumps(summary), json.dumps(quiz), a["name"], lid))
            self.live.end(f"Summary and {len(quiz)} quiz question{'s' * (len(quiz) != 1)}")
        except Exception as e:
            log.warning("lesson failed: %s", type(e).__name__)
            why = str(e)[:200] if isinstance(e, ai.AiError) else f"{a['name']} could not finish this lesson."
            self.live.end(why)
            if isinstance(e, ai.AiError) and (e.wait or e.status in (401, 402, 403, 404)):
                self.store.run("UPDATE lessons SET status='queued', error=? WHERE id=?", (why, lid))
                raise
            self.store.run("UPDATE lessons SET tries=tries+1, error=?, status=CASE WHEN tries>=2 THEN 'failed' ELSE 'queued' END "
                           "WHERE id=?", (why, lid))
        return True

    async def ai_turn(self):
        """One round: all waiting messages, then one lesson. Returns how long to rest."""
        rest, down = 10, False
        for job in ais.JOBS[::-1]:  # messages first, so they never wait behind a pile of lessons
            a = ais.choose(self.store, job)
            if not a:
                continue
            key = "ai:" + a["id"]
            try:
                if not await ai.healthy(self.http, a):
                    raise ai.AiError(f"No answer from {a['name']}. Start it on your computer.", 0, True)
                # An online AI counts as working only after it has answered something.
                if ais.offline(a["url"]) and self.status.get(key, {}).get("state") != "ok":
                    self.mark(key, "ok")
                if job == "messages":
                    self.store.run("UPDATE messages SET ai='pending' WHERE ai='off' AND done=0")
                    while await self.analyze_next(a):
                        self.mark(key, "ok")
                        await self.send_alerts()
                elif await self.study_next(a):
                    self.mark(key, "ok")
                    rest = 0.1
            except ai.AiError as e:
                self.mark(key, "error", str(e))
                down = True
                if job == "messages":
                    # Do not let a stopped AI hide messages.
                    self.store.run("UPDATE messages SET ai='unprocessed' WHERE ai='pending' AND added_at < ?",
                                   (iso(now() - timedelta(minutes=3)),))
                    await self.send_alerts()
        return 60 if down and rest == 10 else rest

    async def ai_loop(self):
        while True:
            self.wake_ai.clear()
            try:
                rest = await self.ai_turn()
            except Exception:
                log.exception("AI loop failed")
                rest = 60
            try:
                await asyncio.wait_for(self.wake_ai.wait(), rest)
            except TimeoutError:
                pass

    # ---------- phone alerts ----------
    def chat_id(self):
        """Where alerts go. A private chat with a bot has your own Telegram ID, so the sign-in already knows it."""
        if re.fullmatch(r"-?\d+", config.ALERT_CHAT_ID):
            return config.ALERT_CHAT_ID
        return str(self.store.get("telegram_me") or "")

    async def hello(self):
        """One confirmation message, the first time alerts can reach this chat."""
        to = self.chat_id()
        if config.ALERT_BOT_TOKEN and to and self.store.get("phone_hello") != to:
            if await self.phone("Your hub is connected. Alerts will arrive here."):
                self.store.set("phone_hello", to)

    async def phone(self, text):
        if not (config.ALERT_BOT_TOKEN and self.chat_id()):
            return False
        try:
            r = await self.http.post(f"https://api.telegram.org/bot{config.ALERT_BOT_TOKEN}/sendMessage",
                                     json={"chat_id": self.chat_id(), "text": text[:4000],
                                           "link_preview_options": {"is_disabled": True}})
            if r.status_code != 200:
                why = str(r.json().get("description", r.status_code))
                if "chat not found" in why or "blocked" in why or "initiate" in why:
                    why = "open your bot in Telegram, press Start, then refresh"
                raise RuntimeError(why)
            self.mark("phone", "ok")
            return True
        except httpx.TransportError:
            self.mark("phone", "error", "Could not reach Telegram to send an alert.")
        except Exception as e:
            self.mark("phone", "error", f"Alert not sent: {e}")
        return False

    async def send_alerts(self):
        """Mentions go out at once. Email goes out when rated high, or when analysis failed."""
        if not (config.ALERT_BOT_TOKEN and self.chat_id()):
            return
        since = max(self.store.get("installed_at"), iso(now() - timedelta(hours=12)))
        for m in self.store.all(
                "SELECT * FROM messages WHERE alerted=0 AND done!=1 AND received_at>=? AND (kind!='email' "
                "OR (ai='done' AND priority='high') OR ai='unprocessed') "
                "AND sender_id NOT IN (SELECT sender_id FROM mutes) ORDER BY received_at LIMIT 20", (since,)):
            # Claim first, so two callers never send the same alert twice.
            if not self.store.run("UPDATE messages SET alerted=1 WHERE id=? AND alerted=0", (m["id"],)):
                continue
            if not await self.phone(alert_text(m)):
                self.store.run("UPDATE messages SET alerted=0 WHERE id=?", (m["id"],))
                return

    async def digest(self):
        rows = self.store.all("SELECT * FROM messages WHERE alerted=0 AND digested=0 AND done!=1 AND unread=1 "
                              "AND received_at>=? AND sender_id NOT IN (SELECT sender_id FROM mutes) "
                              "ORDER BY received_at DESC LIMIT 30", (iso(now() - timedelta(days=1)),))
        if rows:
            lines = [f"- {m['sender']}: {m['action'] or m['subject'] or m['body'][:80]}" for m in rows]
            if not await self.phone(f"Daily digest: {len(rows)} other message{'s' * (len(rows) > 1)}\n" + "\n".join(lines)):
                return False
            for m in rows:
                self.store.run("UPDATE messages SET digested=1 WHERE id=?", (m["id"],))
        return True

    async def digest_loop(self):
        while True:
            local = datetime.now(ZoneInfo(config.TZ))
            today = local.date().isoformat()
            if local.hour >= config.DIGEST_HOUR and self.store.get("digest_day") != today:
                if config.ALERT_BOT_TOKEN and await self.digest():
                    self.store.set("digest_day", today)
            await asyncio.sleep(300)


def alert_text(m):
    what = {"email": "emailed you", "reply": "replied to you", "mention": "mentioned you",
            "direct": "messaged you"}[m["kind"]]
    where = NAMES[m["source"]] + (f", {m['place']}" if m["place"] and m["kind"] != "email" else "")
    lines = [f"{m['sender']} {what} ({where})"]
    lines += [m["subject"]] if m["subject"] else []
    lines += [f"To do: {m['action']}"] if m["action"] else [m["body"][:300]]
    lines += [f"Deadline: {m['deadline']}"] if m["deadline"] else []
    return "\n".join(lines + ([m["url"]] if m["url"] else []))
