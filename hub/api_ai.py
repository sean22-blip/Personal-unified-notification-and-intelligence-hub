"""Web API for choosing AIs and watching them work. Keys go in, and never come back out."""
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import ai, ais
from .api_study import FOLLOWED, parts
from .store import now

api = APIRouter()


@api.get("/api/ai")
async def ai_state(request: Request):
    s, e = parts(request)
    return {"ais": [{**ais.public(a), **{k: e.status.get("ai:" + a["id"], {}).get(k, "") for k in ("state", "error")}} for a in ais.every(s)],
            "choice": ais.choices(s), "presets": [{**p, "offline": ais.offline(p["url"]) if p["url"] else None} for p in ais.PRESETS],
            "waiting": s.all(f"SELECT COUNT(*) AS n {FOLLOWED} AND l.removed_at='' AND l.status IN ('queued','working')")[0]["n"]}


@api.get("/api/ai/live")
async def ai_live(request: Request):
    return parts(request)[1].live.view()


class AiBody(BaseModel):
    id: str = Field("", max_length=40)
    name: str = Field("", max_length=60)
    url: str = Field("", max_length=500)
    model: str = Field("", max_length=200)
    key: str = Field("", max_length=1000)


@api.post("/api/ai/models")
async def ai_models(body: AiBody, request: Request):
    """Ask an AI which models it has, before or after saving it."""
    s, e = parts(request)
    try:
        url = ais.clean_url(body.url)
    except ValueError as x:
        raise HTTPException(422, str(x)) from None
    old = ais.find(s, body.id)
    same = old and urlsplit(old["url"]).netloc == urlsplit(url).netloc  # a saved key only ever goes to its own website
    try:
        return {"models": await ai.models(e.http, {"url": url, "key": body.key.strip() or (old["key"] if same else "")})}
    except ai.AiError as x:
        raise HTTPException(422, str(x)) from None


@api.post("/api/ai/save")
async def ai_save(body: AiBody, request: Request):
    s, e = parts(request)
    if not body.name.strip() or not body.model.strip():
        raise HTTPException(422, "Give the AI a name and choose a model.")
    try:
        new = ais.save(s, body.name, body.url, body.model, body.key, body.id)
    except ValueError as x:
        raise HTTPException(422, str(x)) from None
    e.status.pop("ai:" + new["id"], None)
    e.wake_ai.set()
    return {"id": new["id"]}


@api.post("/api/ai/delete")
async def ai_delete(body: AiBody, request: Request):
    ais.delete(parts(request)[0], body.id)
    return {"ok": True}


class ChoiceBody(BaseModel):
    job: Literal["lessons", "messages"]
    id: str = Field("", max_length=40)


@api.post("/api/ai/choose")
async def ai_choose(body: ChoiceBody, request: Request):
    s, e = parts(request)
    if body.id and not ais.find(s, body.id):
        raise HTTPException(404, "That AI was removed.")
    s.set("ai_choice", {**ais.choices(s), body.job: body.id})
    if body.job == "messages" and not body.id:
        s.run("UPDATE messages SET ai='off' WHERE ai='pending'")
    e.wake_ai.set()
    return {"ok": True}


TEST = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"], "additionalProperties": False}


@api.post("/api/ai/test")
async def ai_test(body: AiBody, request: Request):
    s, e = parts(request)
    a, began = ais.find(s, body.id), now()
    if not a:
        raise HTTPException(404, "That AI was removed.")
    try:
        got = await ai.ask(e.http, a, "Answer the question in a few words.", "What is the capital of Cambodia?", TEST, 100, ai.Live())
    except ai.AiError as x:
        e.mark("ai:" + a["id"], "error", str(x))
        raise HTTPException(422, str(x)) from None
    except (ValueError, KeyError, TypeError, IndexError):
        raise HTTPException(422, f"{a['name']} answered, but not in the form the hub needs. Try another model.") from None
    e.mark("ai:" + a["id"], "ok")
    e.wake_ai.set()
    return {"answer": got["answer"][:200], "seconds": round((now() - began).total_seconds(), 1)}
