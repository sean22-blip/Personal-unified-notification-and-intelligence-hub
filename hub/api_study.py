"""Web API for the Study page, and for the browser extension that reads eLearning."""
import asyncio
import hashlib
import json
import shutil
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import ais, bridge, config, lessontext, study
from .store import iso, now

api = APIRouter()
FOLLOWED = "FROM lessons l JOIN courses c ON c.id=l.course_id WHERE c.watched=1"
WAITING = f"SELECT COUNT(*) AS n {FOLLOWED} AND l.is_new=1 AND l.studied=0 AND l.removed_at=''"


def parts(request):
    return request.app.state.store, request.app.state.engine


def get_lesson(s, lid):
    rows = s.all("SELECT * FROM lessons WHERE id=?", (lid,))
    if not rows:
        raise HTTPException(404, "That lesson is no longer here.")
    return rows[0]


@api.get("/api/study")
async def study_state(request: Request):
    s, e = parts(request)
    a = ais.choose(s, "lessons")
    status = e.status.get("ai:" + a["id"], {}) if a else {}
    return {"site": config.MOODLE_URL, "sync": e.sync_state, "ai": a["name"] if a else "Bonsai 2" if config.DEMO else "",
            "ai_ok": config.DEMO or status.get("state") == "ok" or bool(a and not ais.offline(a["url"]) and not status), "ai_error": status.get("error", ""),
            "courses": s.all("SELECT id,name,url,watched,synced_at,removed_at FROM courses ORDER BY name"),
            "lessons": [study.public(r) for r in s.all(f"SELECT l.* {FOLLOWED} ORDER BY c.name, l.position, l.id DESC")]}


@api.get("/api/study/status")
async def study_status(request: Request):
    """Asked by the script that opens the dashboard at login."""
    s, e = parts(request)
    return {"on": bool(s.all("SELECT 1 FROM courses WHERE watched=1 LIMIT 1")),
            # With eLearning connected, give the browser time to look for new lessons first.
            "checked": not e.sync_state or e.sync_state.get("session") == e.session, "new": s.all(WAITING)[0]["n"],
            "ready": s.all(WAITING + " AND l.status IN ('ready','empty')")[0]["n"]}


@api.get("/api/study/lesson")
async def study_lesson(id: int, request: Request):
    r = get_lesson(parts(request)[0], id)
    return {**study.public(r), "summary": json.loads(r["summary"] or "null"), "quiz": json.loads(r["quiz"] or "[]"),
            "text": (r["text"] or "")[:60000]}


@api.get("/api/study/file")
async def study_file(id: int, n: int, request: Request):
    files = json.loads(get_lesson(parts(request)[0], id)["files"] or "[]")
    path = bridge.folder(id) / files[n]["file"] if 0 <= n < len(files) and "file" in files[n] else None
    if not path or not path.is_file():
        raise HTTPException(404, "That file is no longer here.")
    # Only PDFs open inside the page. Anything else is a download, so a file can never act as part of the dashboard.
    pdf = path.suffix == ".pdf"
    return FileResponse(path, media_type="application/pdf" if pdf else "application/octet-stream", filename=files[n]["name"],
                        content_disposition_type="inline" if pdf else "attachment")


class WatchBody(BaseModel):
    ids: list[int] = Field(max_length=300)


@api.post("/api/study/watch")
async def study_watch(body: WatchBody, request: Request):
    s, _ = parts(request)
    for c in s.all("SELECT id,watched FROM courses WHERE id>0"):
        on = int(c["id"] in body.ids)
        if on != c["watched"]:
            # Picking a course again starts fresh, so old lessons are not announced as new.
            s.run("UPDATE courses SET watched=?, removed_at='', seen=CASE WHEN ?=1 THEN 0 ELSE seen END WHERE id=?", (on, on, c["id"]))
    return {"ok": True}


class CourseBody(BaseModel):
    id: int
    on: bool = True


def get_course(s, cid):
    rows = s.all("SELECT * FROM courses WHERE id=?", (cid,))
    if not rows:
        raise HTTPException(404, "That course is no longer here.")
    return rows[0]


@api.post("/api/study/course/remove")
async def course_remove(body: CourseBody, request: Request):
    """Take a whole course out of Study, or put it back. Its lessons, summaries and scores are kept."""
    s, e = parts(request)
    get_course(s, body.id)
    # seen=0: lessons added while it was away are not all announced as new when it comes back.
    s.run("UPDATE courses SET watched=?, removed_at=?, seen=CASE WHEN id>0 THEN 0 ELSE seen END WHERE id=?",
          (int(not body.on), iso(now()) if body.on else "", body.id))
    e.wake_ai.set()
    return {"ok": True}


@api.post("/api/study/course/erase")
async def course_erase(body: CourseBody, request: Request):
    """Delete a removed course for good, with its lessons and files."""
    s, _ = parts(request)
    if not get_course(s, body.id)["removed_at"]:
        raise HTTPException(409, "Remove the course first.")
    for r in s.all("SELECT id FROM lessons WHERE course_id=?", (body.id,)):
        await asyncio.to_thread(shutil.rmtree, bridge.folder(r["id"]), True)
    s.run("DELETE FROM lessons WHERE course_id=?", (body.id,))
    s.run("DELETE FROM courses WHERE id=?", (body.id,))
    return {"ok": True}


async def body_bytes(request, name):
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > bridge.MAX_FILE:
            raise HTTPException(413, f"{name} is over {bridge.MAX_FILE // 1_000_000} MB.")
    return bytes(data)


@api.post("/api/study/upload")
async def study_upload(name: str, course: str, request: Request):
    """Add a lesson file by hand. The body is the file itself."""
    (s, e), name, course = parts(request), name.strip()[:200], " ".join(course.split())[:120]
    if not course:
        raise HTTPException(422, "Say which course this lesson is for.")
    if not name.lower().endswith(lessontext.READABLE):
        raise HTTPException(422, f"{name}: use a PDF, PowerPoint (.pptx), Word (.docx), web page or text file.")
    data = await body_bytes(request, name)
    try:
        text = await asyncio.to_thread(lessontext.extract, name, data)
    except Exception:
        raise HTTPException(422, f"{name} could not be opened. It may be damaged or password-protected.") from None
    if len(text) < 200:
        raise HTTPException(422, f"{name} has no text to read. It may be a scan or only pictures.")
    found = s.all("SELECT id FROM courses WHERE name=? COLLATE NOCASE ORDER BY id DESC LIMIT 1", (course,))
    cid = found[0]["id"] if found else min(0, s.all("SELECT COALESCE(MIN(id),0) AS n FROM courses")[0]["n"]) - 1
    if not found:
        s.run("INSERT INTO courses(id,name,url,watched,seen) VALUES(?,?,'',1,1)", (cid, course))
    s.run("UPDATE courses SET watched=1, removed_at='' WHERE id=?", (cid,))
    stamp = hashlib.sha256(data).hexdigest()
    same = s.all("SELECT id FROM lessons WHERE course_id=? AND stamp=? AND id<0", (cid, stamp))
    if same:
        s.run("UPDATE lessons SET removed_at='' WHERE id=?", (same[0]["id"],))
        return {"id": same[0]["id"]}
    # Never reuse a number, so an open page cannot mix up two lessons.
    lid = min(s.get("added_lesson", 0), 0) - 1
    s.set("added_lesson", lid)
    s.run("INSERT INTO lessons(id,course_id,section,name,kind,url,files,stamp,position,is_new,status,found_at) "
          "VALUES(?,?,'Added by you',?,'file','','[]',?,?,1,'idle',?)",
          (lid, cid, name.rsplit(".", 1)[0], stamp, 100000 - lid, iso(now())))
    await asyncio.to_thread(bridge.keep_file, s, get_lesson(s, lid), name, data, True)
    s.run("UPDATE lessons SET status='queued' WHERE id=?", (lid,))
    e.wake_ai.set()
    return {"id": lid}


class LessonBody(BaseModel):
    id: int
    on: bool = True
    score: int | None = Field(None, ge=0, le=100)
    total: int | None = Field(None, ge=1, le=100)


class LessonsBody(BaseModel):
    ids: list[int] = Field(max_length=1000)
    on: bool = True


@api.post("/api/study/make")
async def study_make(body: LessonBody, request: Request):
    s, e = parts(request)
    if not ais.choose(s, "lessons"):
        raise HTTPException(409, "Choose an AI for lessons on the AI page first.")
    one = get_lesson(s, body.id)
    if one["text"] or one["id"] < 0:
        s.run("UPDATE lessons SET status='queued', tries=0, error='' WHERE id=? AND status!='working'", (body.id,))
        e.wake_ai.set()
        return {"fetch": False}
    s.run("UPDATE lessons SET want=2, status='idle', error='' WHERE id=?", (body.id,))
    return {"fetch": True}


@api.post("/api/study/get")
async def study_get(body: LessonsBody, request: Request):
    """Fetch lesson files from eLearning, without a summary."""
    for i in body.ids:
        parts(request)[0].run("UPDATE lessons SET want=MAX(want,1), error='', status=CASE WHEN status='failed' THEN 'idle' ELSE status END "
                              "WHERE id=? AND id>0", (i,))
    return {"ok": True}


@api.post("/api/study/remove")
async def study_remove(body: LessonsBody, request: Request):
    """Take lessons out of the list, or put them back. Files, summaries and scores are kept."""
    s, e = parts(request)
    for i in body.ids:
        s.run("UPDATE lessons SET removed_at=? WHERE id=?", (iso(now()) if body.on else "", i))
    e.wake_ai.set()
    return {"ok": True}


@api.post("/api/study/erase")
async def study_erase(body: LessonBody, request: Request):
    """Free the space of a removed lesson. One from eLearning can still be put back and fetched again."""
    s, _ = parts(request)
    if not get_lesson(s, body.id)["removed_at"]:
        raise HTTPException(409, "Remove the lesson first.")
    await asyncio.to_thread(shutil.rmtree, bridge.folder(body.id), True)
    if body.id < 0:
        s.run("DELETE FROM lessons WHERE id=?", (body.id,))
        s.run("DELETE FROM courses WHERE id<0 AND id NOT IN (SELECT course_id FROM lessons)")
    else:
        s.run("UPDATE lessons SET files='[]', text='', summary=NULL, quiz=NULL, score=NULL, total=NULL, status='idle', is_new=0, "
              "studied=0, want=0 WHERE id=?", (body.id,))
    return {"ok": True}


class TreatBody(BaseModel):
    id: int
    treat: Literal["", "lab", "lesson"]


@api.post("/api/study/treat")
async def study_treat(body: TreatBody, request: Request):
    parts(request)[0].run("UPDATE lessons SET treat=? WHERE id=?", (body.treat, body.id))
    return {"ok": True}


@api.post("/api/study/studied")
async def study_done(body: LessonBody, request: Request):
    s, _ = parts(request)
    s.run("UPDATE lessons SET studied=? WHERE id=?", (int(body.on), body.id))
    if body.score is not None and body.total is not None:
        s.run("UPDATE lessons SET score=?, total=? WHERE id=?", (min(body.score, body.total), body.total, body.id))
    return {"ok": True}


# ---------- the browser extension ----------
# It only brings what it read. What to fetch, and what anything means, is decided here.

class SyncBody(BaseModel):
    state: Literal["ok", "busy", "signed_out", "error"]
    message: str = Field("", max_length=300)
    version: str = Field("", max_length=20)


@api.post("/api/bridge/report")
async def bridge_report(body: SyncBody, request: Request):
    s, e = parts(request)
    at, old = iso(now()), e.sync_state
    e.sync_state = {**body.model_dump(), "at": at, "ok_at": at if body.state == "ok" else old.get("ok_at", ""),
                    # Marks that a check has finished since the hub started.
                    "session": old.get("session") if body.state == "busy" else e.session}
    s.set("elearning", e.sync_state)
    return {"ok": True}


class CourseItem(BaseModel):
    id: int = Field(gt=0)
    name: str = Field(max_length=500)


class CoursesBody(BaseModel):
    courses: list[CourseItem] = Field(max_length=500)


@api.post("/api/bridge/courses")
async def bridge_courses(body: CoursesBody, request: Request):
    return {"watched": bridge.save_courses(parts(request)[0], [c.model_dump() for c in body.courses])}


@api.post("/api/bridge/outline")
async def bridge_outline(course: int, format: Literal["state", "page"], request: Request):
    text = (await body_bytes(request, "The course page")).decode("utf-8", "replace")
    try:
        items = bridge.parse_state(text) if format == "state" else bridge.parse_page(text)
    except (ValueError, KeyError, TypeError, AttributeError):
        items = []
    return {"items": len(items), "new": bridge.save_course(parts(request)[0], course, items)}


@api.get("/api/bridge/wanted")
async def bridge_wanted(request: Request):
    return {"lessons": bridge.wanted(parts(request)[0])}


@api.post("/api/bridge/file")
async def bridge_file(lesson: int, name: str, request: Request, first: bool = True):
    s, _ = parts(request)
    one = get_lesson(s, lesson)
    if one["id"] < 0 or not one["want"]:
        raise HTTPException(409, "This lesson was not asked for.")
    data = await body_bytes(request, name)
    await asyncio.to_thread(bridge.keep_file, s, one, name, data, first)
    return {"ok": True}


class FinishBody(BaseModel):
    lesson: int
    error: str = Field("", max_length=300)


@api.post("/api/bridge/finish")
async def bridge_finish(body: FinishBody, request: Request):
    s, e = parts(request)
    bridge.finish(s, get_lesson(s, body.lesson), body.error)
    e.wake_ai.set()
    return {"ok": True}
