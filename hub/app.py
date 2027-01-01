"""The web page and its small JSON API. Meant for this computer only."""
import html
import logging
import re
import secrets
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import ais, api_ai, api_study, config, demo
from .engine import Engine
from .store import Store, iso, now

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # its request lines would include the bot token
STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    app.state.store = Store(config.DATA_DIR / ("demo.db" if config.DEMO else "hub.db"))
    app.state.engine = Engine(app.state.store)
    if config.DEMO:
        demo.fill(app.state.store)
    app.state.engine.start()
    yield
    await app.state.engine.stop()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next):
    """Refuse other host names (DNS rebinding) and changes that other websites try to make."""
    host = request.headers.get("host", "").rsplit(":", 1)[0]
    if host not in ("localhost", "127.0.0.1"):
        return JSONResponse({"detail": "Open this page at " + config.BASE_URL}, 403)
    if request.method not in ("GET", "HEAD") and request.headers.get("x-hub") != "1":
        return JSONResponse({"detail": "Blocked"}, 403)
    r = await call_next(request)
    # A lesson PDF may be shown inside the Study page. Nothing else may be framed by anyone.
    r.headers["Content-Security-Policy"] = "frame-ancestors 'self'" if request.url.path == "/api/study/file" else (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Cache-Control"] = "no-cache" if request.url.path.startswith("/static") else "no-store"
    return r


def connections(e):
    """What the Connections panel shows. state: ok, error, waiting or off."""
    out = []

    def roll(keys):
        got = [e.status.get(k) for k in keys]
        bad = [g["error"] for g in got if g and g["state"] == "error"]
        state = "error" if bad else "ok" if got and all(g and g["state"] == "ok" for g in got) else "waiting"
        return state, " ".join(dict.fromkeys(bad)), min((g["at"] for g in got if g and g["at"]), default="")

    for provider, name, what in (("google", "Google", "Gmail, Google Calendar and Google Tasks"),
                                 ("microsoft", "Microsoft", "Outlook mail, Outlook calendar and To Do")):
        ready = e.oauth.configured(provider)
        for account in e.oauth.accounts(provider) if ready else []:
            parts = ("Mail", "Calendar", "Tasks")
            keys = [f"{provider}:{account}:{p}:" for p in parts]
            state, _, at = roll(keys)
            errors = [f"{p}: {e.status[k]['error']}" for p, k in zip(parts, keys)
                      if e.status.get(k, {}).get("state") == "error"]
            out.append({"name": name, "detail": account, "state": state, "error": " ".join(dict.fromkeys(errors)),
                        "at": at, "provider": provider, "account": account,
                        "connect": f"/auth/{provider}/start" if state == "error" else ""})
        out.append({"name": name, "detail": what, "state": "off", "at": "",
                    "connect": f"/auth/{provider}/start" if ready else "",
                    "error": "" if ready else f"Add the {name} keys to .env first. The README shows how."}
                   if not (ready and e.oauth.accounts(provider)) else
                   {"name": f"Another {name} account", "detail": what, "state": "off", "at": "", "error": "",
                    "connect": f"/auth/{provider}/start"})

    def simple(name, detail, on, key, hint):
        state, error, at = roll([key]) if on else ("off", hint, "")
        out.append({"name": name, "detail": detail, "state": state, "error": error, "at": at, "connect": ""})

    simple("Gmail", "With an app password", bool(config.GMAIL_ADDRESS and config.GMAIL_APP_PASSWORD), "imap:",
           "Add GMAIL_ADDRESS and GMAIL_APP_PASSWORD to .env.")
    links = config.calendar_links()
    for name, _ in links:
        simple(name, "Calendar link", True, f"link:{name}:", "")
    if not links:
        simple("Calendar links", "Google, Outlook or any .ics calendar", False, "", "Add CALENDAR_LINKS to .env.")
    simple("Telegram", "Mentions, replies and direct messages",
           bool(config.TELEGRAM_API_ID and config.TELEGRAM_API_HASH), "telegram", "Add the Telegram keys to .env.")
    sync = e.sync_state
    out.append({"name": "eLearning", "detail": "Through the browser extension", "connect": "", "at": sync.get("ok_at", ""),
                "state": "off" if not sync else "ok" if sync["state"] in ("ok", "busy") else "error",
                "error": sync.get("message", "") if sync else "Open Study and press Connect eLearning."})
    used = ais.choices(e.store)
    for x in ais.every(e.store):
        jobs = [j for j in ais.JOBS if used[j] == x["id"]]
        if jobs:
            simple(x["name"], "AI for " + " and ".join(jobs), True, "ai:" + x["id"], "")
    if not any(used.values()):
        simple("AI", "Priorities, summaries and quizzes", False, "", "Choose one on the AI page.")
    on = bool(config.ALERT_BOT_TOKEN and e.chat_id())
    simple("Phone alerts", "Sent by your Telegram bot", on, "phone", "Add ALERT_BOT_TOKEN to .env." if not config.ALERT_BOT_TOKEN else "Connect Telegram first, or add ALERT_CHAT_ID to .env.")
    if on and "phone" not in e.status:
        out[-1]["detail"] = "Ready. Nothing sent since the hub started"
    return out


@app.get("/")
async def page():
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
async def healthz():
    return {"ok": True}


class IdBody(BaseModel):
    id: str = Field(max_length=2000)
    on: bool = True


@app.get("/api/state")
async def state(request: Request):
    s, e = request.app.state.store, request.app.state.engine
    s.auto_clear()
    messages = s.all("SELECT id,source,kind,sender_id,sender,subject,substr(body,1,600) AS body,place,url,"
                     "received_at,added_at,kept,unread,action,deadline,priority,ai FROM messages WHERE done=0 "
                     "AND sender_id NOT IN (SELECT sender_id FROM mutes) ORDER BY received_at DESC LIMIT 200")
    return {
        "now": iso(now()), "demo": config.DEMO, "syncing": e.syncing, "ai": bool(ais.choose(s, "messages")) or config.DEMO,
        "messages": messages,
        "events": s.all('SELECT id,source,calendar,title,start,"end",all_day,location,url FROM events ORDER BY start'),
        "tasks": s.all("SELECT id,source,title,project,due,done,url FROM tasks ORDER BY position, id"),
        "mutes": s.all("SELECT sender_id,sender,source FROM mutes ORDER BY created_at DESC"),
        "gmail_minutes": config.GMAIL_CLEAR_MINUTES, "study_new": s.all(api_study.WAITING)[0]["n"], "apps": apps(s), "ai_busy": bool(e.live.now), "connections": connections(e)}


@app.get("/api/cleared")
async def cleared(request: Request):
    return request.app.state.store.all(
        "SELECT id,source,kind,sender_id,sender,subject,substr(body,1,600) AS body,place,url,received_at,kept,unread,"
        "action,deadline,priority,ai,cleared_at FROM messages WHERE done>0 ORDER BY cleared_at DESC, received_at DESC LIMIT 200")


def apps(s):
    """Shortcuts in the sidebar. Starts with the usual ones, then it is yours to change."""
    saved = s.get("apps")
    if saved is None:
        who = f"?authuser={quote(config.GMAIL_ADDRESS)}" if config.GMAIL_ADDRESS else ""
        saved = [{"id": i, "name": n, "url": u} for i, n, u in (
            ("gmail", "Gmail", "https://mail.google.com/mail/" + who),
            ("outlook", "Outlook", "https://outlook.office.com/mail/"),
            ("gcal", "Google Calendar", "https://calendar.google.com/calendar/" + who),
            ("telegram", "Telegram", "https://web.telegram.org/a/"),
            ("todo", "Microsoft To Do", "https://to-do.office.com/tasks/"))]
        s.set("apps", saved)
    return saved


class AppBody(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    url: str = Field(min_length=3, max_length=2000)


@app.post("/api/apps")
async def add_app(body: AppBody, request: Request):
    url, name = body.url.strip(), body.name.strip()
    if not re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname or "", parts.port  # reading the port checks it
    except ValueError:
        host = ""
    if not host or parts.scheme.lower() not in ("http", "https") or not ("." in host or host == "localhost") or not name:
        raise HTTPException(422, "Use a web address, such as github.com.")
    s = request.app.state.store
    s.set("apps", apps(s) + [{"id": secrets.token_hex(6), "name": name, "url": url}])
    return {"ok": True}


@app.post("/api/apps/delete")
async def delete_app(body: IdBody, request: Request):
    s = request.app.state.store
    s.set("apps", [a for a in apps(s) if a["id"] != body.id])
    return {"ok": True}


@app.post("/api/sync")
async def sync(request: Request):
    request.app.state.engine.wake.set()
    return {"ok": True}


class IdsBody(BaseModel):
    ids: list[str] = Field(max_length=500)
    on: bool = True


@app.post("/api/messages/clear")
async def messages_clear(body: IdsBody, request: Request):
    request.app.state.store.clear(body.ids, body.on)
    return {"ok": True}


@app.post("/api/messages/keep")
async def message_keep(body: IdBody, request: Request):
    request.app.state.store.run("UPDATE messages SET kept=? WHERE id=?", (int(body.on), body.id))
    return {"ok": True}


@app.post("/api/mute")
async def mute(body: IdBody, request: Request):
    s = request.app.state.store
    if not body.on:
        s.run("DELETE FROM mutes WHERE sender_id=?", (body.id,))
        return {"ok": True}
    who = s.all("SELECT sender,source FROM messages WHERE sender_id=? ORDER BY received_at DESC LIMIT 1", (body.id,))
    if not who:
        raise HTTPException(404, "That sender is no longer in the hub.")
    s.run("INSERT OR REPLACE INTO mutes VALUES(?,?,?,?)", (body.id, who[0]["sender"], who[0]["source"], iso(now())))
    return {"ok": True}


class TaskBody(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    project: str = Field("", max_length=80)
    due: date | None = None


@app.post("/api/tasks")
async def add_task(body: TaskBody, request: Request):
    title = body.title.strip()
    if not title:
        raise HTTPException(422, "Give the task a name.")
    s = request.app.state.store
    top = s.all("SELECT COALESCE(MAX(position),0)+1 AS n FROM tasks")[0]["n"]
    tid = "hub:" + secrets.token_hex(8)
    s.run("INSERT INTO tasks(id,feed,source,title,project,due,position) VALUES(?,'','hub',?,?,?,?)",
          (tid, title, body.project.strip() or "Personal", body.due.isoformat() if body.due else "", top))
    return {"id": tid}


@app.post("/api/tasks/done")
async def task_done(body: IdBody, request: Request):
    if not request.app.state.store.run("UPDATE tasks SET done=? WHERE id=? AND source='hub'", (int(body.on), body.id)):
        raise HTTPException(409, "Tick this one off in the app it came from.")
    return {"ok": True}


@app.post("/api/tasks/delete")
async def task_delete(body: IdBody, request: Request):
    request.app.state.store.run("DELETE FROM tasks WHERE id=? AND source='hub'", (body.id,))
    return {"ok": True}


def notice(title, text, status=200):
    return HTMLResponse(
        f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{html.escape(title)}</title>'
        f'<link rel="stylesheet" href="/static/app.css"><body class="notice"><h1>{html.escape(title)}</h1>'
        f'<p>{html.escape(text)}</p><p><a href="/">Back to the dashboard</a></p></body></html>', status)


@app.get("/auth/{provider}/start")
async def auth_start(provider: str, request: Request):
    oauth = request.app.state.engine.oauth
    if provider not in ("google", "microsoft") or not oauth.configured(provider):
        return notice("Keys missing", "Add this provider's keys to .env, then run: docker compose up -d", 400)
    return RedirectResponse(oauth.start(provider))


@app.get("/auth/{provider}/callback")
async def auth_callback(provider: str, request: Request, code: str = "", state: str = "", error: str = "",
                        error_description: str = ""):
    e = request.app.state.engine
    if provider not in ("google", "microsoft"):
        raise HTTPException(404)
    if error or not code:
        return notice("Sign-in did not finish", (error_description or error or "No sign-in code came back.")[:500], 400)
    try:
        await e.oauth.finish(provider, code, state)
    except Exception as x:
        return notice("Sign-in did not finish", str(x)[:500], 400)
    e.wake.set()
    return RedirectResponse("/")


class AccountBody(BaseModel):
    provider: str
    account: str


@app.post("/api/disconnect")
async def disconnect(body: AccountBody, request: Request):
    if body.provider not in ("google", "microsoft"):
        raise HTTPException(404)
    request.app.state.engine.oauth.remove(body.provider, body.account)
    return {"ok": True}


app.include_router(api_study.api)
app.include_router(api_ai.api)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
