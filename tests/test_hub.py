import asyncio
import base64
import json
import os
import tempfile
import time
from datetime import timedelta

os.environ.update(DATA_DIR=tempfile.mkdtemp(), TZ="Asia/Phnom_Penh")

import httpx
import pytest
from fastapi.testclient import TestClient

from hub import ai, chat, config, feeds
from hub.engine import Engine, alert_text
from hub.store import Store, iso, now

SOON = now().replace(microsecond=0) + timedelta(hours=3)


@pytest.fixture
def store():
    return Store(":memory:")


def msg(i, **kw):
    return {"id": f"m{i}", "source": "gmail", "kind": "email", "sender": "Ann", "sender_id": "ann@x.com",
            "subject": "Hi", "body": "Body", "received_at": iso(now() + timedelta(seconds=5)), **kw}


def signed_in(store, handler, provider, **token):
    e = Engine(store, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    store.set(f"accounts:{provider}", {"me@x.com": {"access": "tok", "refresh": "r1", "expires": time.time() + 999, **token}})
    return e


def google(request):
    p, q = request.url.path, request.url.params
    assert request.headers["authorization"] == "Bearer tok"
    if p.endswith("/users/me/messages"):
        ids = ["a"] if "is:unread" in q["q"] else ["a", "b"]
        return httpx.Response(200, json={"messages": [{"id": i} for i in ids]})
    if "/users/me/messages/" in p:
        body = base64.urlsafe_b64encode("<p>Hello &amp; <b>សួស្តី</b></p><script>x()</script>".encode()).decode().rstrip("=")
        return httpx.Response(200, json={"threadId": "t", "internalDate": str(int(time.time() * 1000)), "payload": {
            "mimeType": "multipart/mixed", "parts": [{"mimeType": "text/html", "body": {"data": body}}],
            "headers": [{"name": "From", "value": "Ann Lee <Ann@X.com>"}, {"name": "Subject", "value": "Plan"}]}})
    if p.endswith("calendarList"):
        return httpx.Response(200, json={"items": [{"id": "c@x", "summary": "Mine", "selected": True}, {"id": "hidden"}]})
    if "/calendars/" in p:
        if "pageToken" not in q:
            return httpx.Response(200, json={"nextPageToken": "2", "items": [
                {"id": "1", "summary": "Call", "start": {"dateTime": "2027-01-01T14:00:00+07:00"}, "end": {"dateTime": "2027-01-01T15:00:00+07:00"}},
                {"id": "2", "summary": "No", "start": {"date": "2027-01-02"}, "end": {"date": "2027-01-03"}, "attendees": [{"self": True, "responseStatus": "declined"}]}]})
        return httpx.Response(200, json={"items": [{"id": "3", "summary": "Trip", "start": {"date": "2027-01-02"}, "end": {"date": "2027-01-04"}}]})
    if p.endswith("/lists"):
        return httpx.Response(200, json={"items": [{"id": "L", "title": "My Tasks"}]})
    return httpx.Response(200, json={"items": [{"id": "t1", "title": "Pay rent", "due": "2027-01-05T00:00:00.000Z"}]})


def test_google_sync(store, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "id")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "s")
    e = signed_in(store, google, "google")
    asyncio.run(e.sync())
    assert {s["state"] for s in e.status.values()} == {"ok"}, e.status
    mail = store.all("SELECT * FROM messages ORDER BY id")
    assert [m["unread"] for m in mail] == [1, 0]
    assert mail[0]["sender_id"] == "ann@x.com" and "Hello & សួស្តី" in mail[0]["body"] and "x()" not in mail[0]["body"]
    ev = store.all("SELECT * FROM events ORDER BY start")
    assert [(x["title"], x["start"]) for x in ev] == [("Call", "2027-01-01T07:00:00Z"), ("Trip", "2027-01-02")]
    assert store.all("SELECT title,due FROM tasks") == [{"title": "Pay rent", "due": "2027-01-05"}]


def graph(request):
    p = request.url.path
    if p.endswith("/token"):
        assert b"refresh_token=r1" in request.content
        return httpx.Response(200, json={"access_token": "tok", "refresh_token": "r2", "expires_in": 3600})
    assert request.headers["authorization"] == "Bearer tok"
    if "messages" in p:
        return httpx.Response(200, json={"value": [{
            "id": "A1", "subject": "Exam", "isRead": False, "receivedDateTime": iso(now()), "webLink": "https://outlook.office365.com/x",
            "from": {"emailAddress": {"name": "Registrar", "address": "Reg@School.edu"}}, "body": {"content": "Come"}}]})
    if p.endswith("calendarView"):
        t = lambda h: {"dateTime": f"2027-01-01T{h:02}:00:00.0000000", "timeZone": "UTC"}
        return httpx.Response(200, json={"value": [
            {"id": "E1", "subject": "Class", "start": t(1), "end": t(2), "location": {"displayName": "204"}},
            {"id": "E2", "subject": "Gone", "isCancelled": True, "start": t(1), "end": t(2)}]})
    if p.endswith("/lists"):
        return httpx.Response(200, json={"value": [{"id": "L", "displayName": "School"}]})
    return httpx.Response(403, json={"error": {"code": "x", "message": "Admin approval needed"}})


def test_microsoft_sync_refreshes_and_reports_each_part(store, monkeypatch):
    monkeypatch.setattr(config, "MICROSOFT_CLIENT_ID", "id")
    e = signed_in(store, graph, "microsoft", expires=0)
    asyncio.run(e.sync())
    assert store.get("accounts:microsoft")["me@x.com"]["refresh"] == "r2"
    assert e.status["microsoft:me@x.com:Mail:"]["state"] == "ok"
    assert "Admin approval needed" in e.status["microsoft:me@x.com:Tasks:"]["error"]
    assert store.all("SELECT title,start,location FROM events") == [{"title": "Class", "start": "2027-01-01T01:00:00Z", "location": "204"}]
    assert store.all("SELECT sender,unread FROM messages") == [{"sender": "Registrar", "unread": 1}]


def test_expired_sign_in_is_explained(store, monkeypatch):
    monkeypatch.setattr(config, "MICROSOFT_CLIENT_ID", "id")
    e = signed_in(store, lambda r: httpx.Response(400, json={"error": "invalid_grant"}), "microsoft", expires=0)
    asyncio.run(e.sync())
    assert "Sign in again" in e.status["microsoft:me@x.com:Mail:"]["error"]


def test_gmail_app_password(store, monkeypatch):
    raw = ("From: =?utf-8?b?4Z6f4Z674Z6B?= <s@x.com>\r\nSubject: Lunch\r\nDate: Fri, 01 Jan 2027 10:00:00 +0700\r\n"
           "Message-ID: <abc@x>\r\n\r\nAt noon?").encode()

    class Box:
        def __init__(self, *a, **k): pass
        def login(self, *a): pass
        def logout(self): pass
        def select(self, name, readonly=False): assert readonly
        def uid(self, cmd, ids, what):
            if cmd == "search":
                return "OK", [b"7 8"]
            if what == "(FLAGS)":
                return "OK", [b"1 (UID 7 FLAGS (\\Seen))", b"2 (UID 8 FLAGS ())"]
            assert "PEEK" in what
            return "OK", [(b"x", raw), b")"]

    monkeypatch.setattr(feeds.imaplib, "IMAP4_SSL", Box)
    monkeypatch.setattr(config, "GMAIL_ADDRESS", "me@gmail.com")
    asyncio.run(feeds.gmail_imap(store, "imap:"))
    rows = store.all("SELECT * FROM messages ORDER BY id")
    assert [r["unread"] for r in rows] == [0, 1]
    assert rows[0]["sender"] == "សុខ" and rows[0]["received_at"] == "2027-01-01T03:00:00Z"
    assert rows[0]["url"].endswith("rfc822msgid:abc%40x")


def test_calendar_link_repeats_and_local_time():
    day = (now() - timedelta(days=30)).strftime("%Y%m%d")
    text = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VEVENT\r\nUID:1\r\nSUMMARY:Class\r\n"
            f"DTSTART;TZID=Asia/Phnom_Penh:{day}T080000\r\nDTEND;TZID=Asia/Phnom_Penh:{day}T093000\r\nRRULE:FREQ=DAILY\r\nEND:VEVENT\r\n"
            f"BEGIN:VEVENT\r\nUID:2\r\nSUMMARY:Holiday\r\nDTSTART;VALUE=DATE:{SOON:%Y%m%d}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    rows = feeds.parse_ics(text, "School", "link:School:")
    classes = [r for r in rows if r["title"] == "Class"]
    assert len(classes) >= 8 and all(r["start"].endswith("T01:00:00Z") for r in classes)
    assert len({r["id"] for r in rows}) == len(rows)
    holiday = next(r for r in rows if r["title"] == "Holiday")
    assert holiday["all_day"] == 1 and holiday["end"] > holiday["start"]


def test_only_messages_aimed_at_me():
    assert chat.classify("lunch anyone?") is None
    assert chat.classify("mail me at bob@here.com") is None
    assert chat.classify("hey @everyone") == "mention"
    assert chat.classify("@anyone free?") == "mention"
    assert chat.classify("ok", mentioned=True, reply_to_me=True) == "reply"


def test_ai_answers():
    assert ai.clean_answer(ai.outer_json('Sure!\n```json\n{"action_needed":"Reply","deadline":null,"priority":"High"}\n```')) == {
        "action": "Reply", "deadline": "", "priority": "high"}
    for bad in ("no", '{"priority":"urgent"}'):
        with pytest.raises(ValueError):
            ai.clean_answer(ai.outer_json(bad))


def alerting(store, monkeypatch, ai_answer):
    sent = []

    def handler(r):
        if "api.telegram.org" in r.url.host:
            sent.append(json.loads(r.content)["text"])
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json={"choices": [{"message": {"content": ai_answer(json.loads(r.content))}}]})
    monkeypatch.setattr(config, "ALERT_BOT_TOKEN", "b")
    monkeypatch.setattr(config, "ALERT_CHAT_ID", "1")
    monkeypatch.setattr(config, "AI_URL", "http://ai/v1")
    return Engine(store, httpx.AsyncClient(transport=httpx.MockTransport(handler))), sent


def test_alert_rules(store, monkeypatch):
    def answer(body):
        text = body["messages"][1]["content"]
        if "broken" in text:
            return "???"
        return json.dumps({"action_needed": "Do it", "deadline": "", "priority": "high" if "exam" in text else "low"})
    e, sent = alerting(store, monkeypatch, answer)

    async def go():
        await e.on_message(msg(1, kind="mention", source="telegram", place="Club", body="@me hi"))
        assert len(sent) == 1 and "Club" in sent[0]  # before any analysis
        store.run("INSERT INTO mutes VALUES('spam@x.com','S','gmail','')")
        await e.on_message(msg(2, kind="mention", sender_id="spam@x.com"))
        for i, body in enumerate(("exam", "sale", "broken"), 3):
            store.add_message(msg(i, body=body))
        while await e.analyze_next(ais.choose(store, "messages")):
            pass
        await e.send_alerts()
        await e.send_alerts()
        assert len(sent) == 3, sent  # the mention, the exam email, and the one that could not be analysed
        await e.digest()
        assert len(sent) == 4 and "1 other message" in sent[3]
    asyncio.run(go())
    assert store.all("SELECT ai FROM messages WHERE id='m5'")[0]["ai"] == "unprocessed"


def test_linkedin_is_muted_by_name():
    assert feeds.mute_key("Sophea", "messages@linkedin.com") != feeds.mute_key("Dara", "messages@linkedin.com")
    assert alert_text({**msg(1), "place": "", "url": "", "action": "", "deadline": ""}).startswith("Ann emailed you (Gmail)")


def test_page_and_api():
    from hub.app import app
    hub = {"X-Hub": "1"}
    with TestClient(app, base_url="http://localhost:8000") as c:
        assert c.get("/").status_code == 200
        assert c.get("/", headers={"host": "evil.example"}).status_code == 403
        assert c.post("/api/tasks", json={"title": "x"}).status_code == 403
        tid = c.post("/api/tasks", json={"title": " Buy rice ", "due": "2027-01-02"}, headers=hub).json()["id"]
        c.post("/api/tasks/done", json={"id": tid}, headers=hub)
        s = c.get("/api/state").json()
        assert next(t for t in s["tasks"] if t["id"] == tid)["done"] == 1
        assert sum(t["project"] == "Notification hub" for t in s["tasks"]) == 4
        app.state.store.add_message(msg(1))
        c.post("/api/mute", json={"id": "ann@x.com"}, headers=hub)
        s = c.get("/api/state").json()
        assert s["messages"] == [] and s["mutes"][0]["sender"] == "Ann"
        c.post("/api/mute", json={"id": "ann@x.com", "on": False}, headers=hub)
        assert len(c.get("/api/state").json()["messages"]) == 1
        assert c.get("/auth/google/start").status_code == 400
        assert "&lt;b&gt;" in c.get("/auth/google/callback?error=x&error_description=<b>").text


def test_sign_in_round_trip(store, monkeypatch):
    monkeypatch.setattr(config, "MICROSOFT_CLIENT_ID", "id")

    def handler(r):
        if r.url.path.endswith("/token"):
            assert b"code_verifier=" in r.content and b"client_secret" not in r.content
            return httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "expires_in": 3600})
        return httpx.Response(200, json={"userPrincipalName": "Me@School.edu", "id": "1"})
    o = Engine(store, httpx.AsyncClient(transport=httpx.MockTransport(handler))).oauth
    url = httpx.URL(o.start("microsoft"))
    assert url.params["redirect_uri"] == "http://localhost:8000/auth/microsoft/callback"
    assert asyncio.run(o.finish("microsoft", "code", url.params["state"])) == "me@school.edu"
    with pytest.raises(Exception, match="expired"):
        asyncio.run(o.finish("microsoft", "code", url.params["state"]))


def test_gmail_clears_itself_and_outlook_stays(store):
    old = iso(now() - timedelta(minutes=11))
    for i, source in enumerate(("gmail", "gmail", "gmail", "outlook", "telegram")):
        store.add_message(msg(i, source=source))
    store.run("UPDATE messages SET added_at=? WHERE id!='m0'", (old,))
    store.run("UPDATE messages SET kept=1 WHERE id='m2'")
    store.auto_clear()
    left = lambda: [r["id"] for r in store.all("SELECT id FROM messages WHERE done=0 ORDER BY id")]
    assert left() == ["m0", "m2", "m3", "m4"]  # only old, unkept Gmail goes
    store.clear(["m1"], on=False)
    store.auto_clear()
    assert "m1" in left()  # restored mail stays


def test_old_database_is_upgraded(tmp_path):
    import sqlite3
    from hub import store as module
    db = sqlite3.connect(tmp_path / "hub.db")
    db.executescript(module.SCHEMA)
    db.execute("INSERT INTO messages(id,source,done) VALUES('a','discord',0),('b','gmail',1)")
    db.execute("INSERT INTO tasks(id,source,title) VALUES('hub:seed3','hub','Discord connector'),('hub:seed4','hub','Daily digest')")
    db.commit()
    db.close()
    s = Store(tmp_path / "hub.db")
    assert [r["id"] for r in s.all("SELECT id FROM messages")] == ["b"]
    assert [r["title"] for r in s.all("SELECT title FROM tasks")] == ["Daily digest"]
    Store(tmp_path / "hub.db")  # a second start changes nothing


def test_shortcuts_clear_and_restore():
    from hub.app import app
    hub = {"X-Hub": "1"}
    with TestClient(app, base_url="http://localhost:8000") as c:
        assert [a["id"] for a in c.get("/api/state").json()["apps"]][:2] == ["gmail", "outlook"]
        assert c.post("/api/apps", json={"name": "GitHub", "url": "github.com"}, headers=hub).status_code == 200
        for bad in ("javascript:alert(1)", "javascript://x/%0aalert(1)", "file:///c:/x", "https://"):
            assert c.post("/api/apps", json={"name": "x", "url": bad}, headers=hub).status_code == 422, bad
        added = c.get("/api/state").json()["apps"][-1]
        assert added["url"] == "https://github.com"
        c.post("/api/apps/delete", json={"id": added["id"]}, headers=hub)
        assert len(c.get("/api/state").json()["apps"]) == 5
        app.state.store.add_message(msg(70, sender_id="z"))
        app.state.store.add_message(msg(71, sender_id="z"))
        c.post("/api/messages/clear", json={"ids": ["m70", "m71"]}, headers=hub)
        assert {"m70", "m71"} <= {m["id"] for m in c.get("/api/cleared").json()}
        c.post("/api/messages/clear", json={"ids": ["m70"], "on": False}, headers=hub)
        assert "m70" in {m["id"] for m in c.get("/api/state").json()["messages"]}


def test_alerts_find_your_own_chat(store, monkeypatch):
    e, sent = alerting(store, monkeypatch, lambda body: "{}")
    monkeypatch.setattr(config, "ALERT_CHAT_ID", "AAF2xx_half-a-token")
    assert e.chat_id() == ""  # a pasted token half is never used
    asyncio.run(e.hello())
    assert sent == []
    store.set("telegram_me", 12345)
    assert e.chat_id() == "12345"
    asyncio.run(e.hello())
    asyncio.run(e.hello())
    assert len(sent) == 1  # confirmed once
    monkeypatch.setattr(config, "ALERT_CHAT_ID", "-100777")
    assert e.chat_id() == "-100777"


# ---------- eLearning and study ----------
import io
import random
import zipfile

from hub import ais, bridge, lessontext, study

SITE = "https://school.test"
LESSON = ("Binary search only works on a sorted list. Each step compares the middle value and throws away half. " * 6).strip()


def office(path, xml):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in zip(path, xml):
            z.writestr(name, text)
    return buf.getvalue()


def test_reads_office_files_and_khmer():
    slide = "<p:sld><a:p><a:r><a:t>Big &amp; </a:t></a:r><a:r><a:t>small</a:t></a:r></a:p><a:p><a:t>{}</a:t></a:p></p:sld>"
    data = office(["ppt/slides/slide10.xml", "ppt/slides/slide2.xml"], [slide.format("ten"), slide.format("មេរៀន")])
    assert lessontext.extract("a.PPTX", data) == "Slide 1\nBig & small\nមេរៀន\n\nSlide 2\nBig & small\nten"
    assert lessontext.extract("a.docx", office(["word/document.xml"], ["<w:p><w:pPr/><w:t xml:space='preserve'>Hi </w:t><w:t>you</w:t></w:p>"])) == "Hi you"
    assert lessontext.extract("movie.mp4", b"x") == ""


def test_reads_pdf():
    stream = b"BT /F1 12 Tf 72 700 Td (Hello lesson) Tj ET"
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length %d>>stream\n" % len(stream) + stream + b"\nendstream", b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += b"%d 0 obj" % i + o + b"endobj\n"
    x = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % a for a in at) + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % x
    assert lessontext.extract("x.pdf", out) == "Hello lesson"


def test_long_lessons_are_split():
    parts, whole = lessontext.chunks("\n\n".join(f"Paragraph {i} " + "word " * 300 for i in range(20)))
    assert whole and len(parts) > 1 and all(lessontext.tokens(p) <= 2700 for p in parts)
    parts, whole = lessontext.chunks("ក" * 9000)
    assert len(parts) == 4 and sum(map(len, parts)) == 9000
    assert lessontext.chunks("word " * 60000)[1] is False


def test_quiz_checks():
    good = {"question": "Why?", "options": ["A. one", "two", "three", "four"], "answer": 0, "why": "x", "quote": "works on a SORTED list"}
    bad = [{**good, "question": "q2", "options": ["a", "a", "b", "c"]}, {**good, "question": "q3", "answer": 7}, {"question": "q4"}, good]
    invented = {**good, "question": "Other?", "quote": "this sentence is not in the lesson"}
    out = study.check_quiz([good, *bad, invented], LESSON, random.Random(1))
    assert [q["question"] for q in out] == ["Why?", "Other?"]
    assert out[0]["options"][out[0]["answer"]] == "one"
    assert out[0]["quote"] and out[1]["quote"] == ""



def reply(answer, **kw):
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]}, **kw)


def study_answer(body):
    shape = body["response_format"]["json_schema"]["schema"]["properties"]
    if "questions" in shape:
        return {"questions": [{"question": "What must the list be?", "options": ["sorted", "short", "long", "empty"], "answer": 0, "why": "w", "quote": "works on a sorted list"}]}
    if "priority" in shape:
        return {"action_needed": "", "deadline": "", "priority": "low"}
    return {"summary": "It halves.", "points": ["Sort first.", "Look.", "Repeat."], "terms": [{"term": "pivot", "meaning": "middle"}]}


def with_ai(store, monkeypatch, handler=None):
    monkeypatch.setattr(config, "AI_URL", f"http://{ais.HOST}:8080/v1")
    handler = handler or (lambda r: reply(study_answer(json.loads(r.content))) if r.method == "POST" else httpx.Response(200, json={}))
    return Engine(store, httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def outline(*cms, title="Week 1"):
    """Moodle's answer to core_courseformat_get_state, cut down."""
    return json.dumps({"course": {}, "section": [{"id": "1", "title": title, "cmlist": [str(c[0]) for c in cms]}],
                       "cm": [{"id": str(c[0]), "name": c[1], "module": c[2], "url": f"https://elearning.cadt.edu.kh/mod/{c[2]}/view.php?id={c[0]}"} for c in cms]})


def test_labs_are_told_apart():
    for name in ("Lab 3: Routing", "lab_02", "LAB01", "TP 4", "Homework 1", "Week 2 Exercises", "Midterm exam", "លំហាត់ទី១", "Assignment"):
        assert bridge.is_lab(name), name
    for name in ("Lecture 3: Collaboration", "Labels and captions", "Chapter 1 - Tables", "Laboratories of ideas"[12:], "HTTP basics", "Example networks"):
        assert not bridge.is_lab(name), name
    assert bridge.is_lab("Routing.pdf", "Lab session")
    row = {"kind": "resource", "name": "Lab 1", "section": "", "treat": ""}
    assert not bridge.is_lesson(row) and bridge.is_lesson({**row, "treat": "lesson"}) and not bridge.is_lesson({**row, "name": "x", "treat": "lab"})


def test_reads_the_course_page_without_the_outline():
    page = """<ul><li id="section-1" class="section course-section main" data-sectionname="Week 1">
      <h3 class="sectionname">Week 1</h3><ul>
      <li class="activity resource modtype_resource" id="module-55"><div class="activity-item" data-activityname="Lecture 1 &amp; intro"><a href="https://x/mod/resource/view.php?id=55"><span class="instancename">Lecture 1 <span class="accesshide"> File</span></span></a><ul><li>note</li></ul></div></li>
      <li class="activity label modtype_label" id="module-56">Hi</li>
      <li class="activity assign modtype_assign" id="module-57"><a href="https://x/mod/assign/view.php?id=57"><span class="instancename">Do this<span class="accesshide "> Assignment</span></span></a></li></ul></li></ul>"""
    assert bridge.parse_page(page) == [
        {"id": 55, "section": "Week 1", "name": "Lecture 1 & intro", "kind": "resource", "url": "https://x/mod/resource/view.php?id=55"},
        {"id": 57, "section": "Week 1", "name": "Do this", "kind": "assign", "url": "https://x/mod/assign/view.php?id=57"}]


def test_sync_study_remove_and_restore(monkeypatch):
    from hub.app import app
    hub = {"X-Hub": "1"}
    monkeypatch.setattr(config, "AI_URL", "")
    with TestClient(app, base_url="http://localhost:8000") as c:
        s = app.state.store
        s.run("DELETE FROM lessons")
        s.run("DELETE FROM courses")
        send = lambda path, **kw: c.post(path, headers=hub, **kw)
        put = lambda *cms: send("/api/bridge/outline?course=10&format=state", content=outline(*cms).encode()).json()
        lessons = lambda: {x["id"]: x for x in c.get("/api/study").json()["lessons"]}
        want = lambda: [x["id"] for x in c.get("/api/bridge/wanted", headers=hub).json()["lessons"]]
        assert send("/api/bridge/courses", json={"courses": [{"id": 10, "name": "Nets &amp; co"}, {"id": 11, "name": "Maths"}]}).json() == {"watched": []}
        assert put((1, "L1", "resource"))["new"] == 0 and lessons() == {}  # not ticked, so not shown
        s.run("DELETE FROM lessons")
        s.run("UPDATE courses SET seen=0")
        send("/api/study/watch", json={"ids": [10]})
        assert put((1, "Lecture 1", "resource"), (2, "Lab 1", "resource"), (3, "Talk", "forum"))["new"] == 0
        d = lessons()
        assert [d[i]["lesson"] for i in (1, 2, 3)] == [True, False, False] and want() == []  # old lessons are not fetched unasked
        assert put((1, "Lecture 1", "resource"), (2, "Lab 1", "resource"), (4, "Lecture 2", "resource"), (5, "Lab 2", "resource"))["new"] == 1
        assert want() == [4] and 3 not in lessons()  # the new lecture is fetched, the new lab is not
        assert send("/api/bridge/file", params={"lesson": 1, "name": "x.txt"}, content=b"x").status_code == 409  # never asked for
        send("/api/bridge/file", params={"lesson": 4, "name": "../../e vil.txt", "first": True}, content=LESSON.encode())
        send("/api/bridge/finish", json={"lesson": 4})
        d = lessons()[4]
        assert d["status"] == "queued" and d["is_new"] and d["files"] == [{"n": 0, "name": ".. .. e vil.txt", "pdf": False}]
        f = c.get("/api/study/file?id=4&n=0")
        assert f.content == LESSON.encode() and f.headers["content-disposition"].startswith("attachment")
        assert c.get("/api/study/file?id=4&n=1").status_code == 404 and c.get("/api/study/file?id=4&n=-1").status_code == 404
        e = with_ai(s, monkeypatch)
        assert asyncio.run(e.study_next(ais.choose(s, "lessons")))
        assert c.get("/api/study/lesson?id=4").json()["made_by"] == "Bonsai 2"
        # remove any lesson, sync again, and put it back with everything it had
        send("/api/study/studied", json={"id": 4, "score": 1, "total": 1})
        send("/api/study/remove", json={"ids": [4, 1]})
        put((1, "Lecture 1", "resource"), (4, "Lecture 2", "resource"))
        assert lessons()[4]["removed_at"] and lessons()[1]["removed_at"]
        send("/api/study/remove", json={"ids": [4, 1], "on": False})
        back = c.get("/api/study/lesson?id=4").json()
        assert back["removed_at"] == "" and back["quiz"] and back["score"] == 1 and back["files"]
        # an old lesson, fetched only when opened
        assert send("/api/study/make", json={"id": 1}).json() == {"fetch": True} and want() == [1]
        send("/api/bridge/finish", json={"lesson": 1, "error": "No file found in this lesson."})
        assert lessons()[1]["status"] == "failed" and want() == []
        send("/api/study/treat", json={"id": 1, "treat": "lab"})
        assert not lessons()[1]["lesson"]
        send("/api/bridge/outline?course=10&format=state", content=b"<html>oops")
        assert 4 in lessons()  # a broken answer never empties a course
        send("/api/study/watch", json={"ids": []})
        assert lessons() == {} and c.get("/api/study/status").json()["on"] is False
        send("/api/study/watch", json={"ids": [10]})
        put((4, "Lecture 2", "resource"), (9, "Lecture 3", "page"))
        assert lessons()[4]["score"] == 1 and want() == []  # picked again: kept, and nothing called new
        send("/api/bridge/report", json={"state": "signed_out", "message": "Sign in"})
        assert c.get("/api/study").json()["sync"]["state"] == "signed_out"


def test_add_a_lesson_by_hand(monkeypatch):
    from hub.app import app
    hub = {"X-Hub": "1"}
    with TestClient(app, base_url="http://localhost:8000") as c:
        s = app.state.store
        s.run("DELETE FROM lessons")
        s.run("DELETE FROM courses")
        up = lambda name, data, course="Networks": c.post("/api/study/upload", params={"name": name, "course": course}, content=data, headers=hub)
        assert up("a.exe", b"x").status_code == 422
        assert up("a.pdf", b"not a pdf").status_code == 422
        assert "no text" in up("a.txt", b"short").json()["detail"]
        assert up("a.txt", LESSON.encode(), " ").status_code == 422
        assert c.post("/api/study/upload?name=a.txt&course=x", content=LESSON.encode()).status_code == 403
        one = up("Week 1.txt", LESSON.encode()).json()["id"]
        assert up("Week 1.txt", LESSON.encode(), "networks").json()["id"] == one  # the same file twice
        assert c.get("/api/study/file", params={"id": one, "n": 0}).content == LESSON.encode()
        c.post("/api/study/watch", json={"ids": []}, headers=hub)
        assert len(c.get("/api/study").json()["lessons"]) == 1  # choosing eLearning courses leaves yours alone
        assert c.post("/api/study/erase", json={"id": one}, headers=hub).status_code == 409
        c.post("/api/study/remove", json={"ids": [one]}, headers=hub)
        assert c.get("/api/study").json()["lessons"][0]["removed_at"]
        c.post("/api/study/erase", json={"id": one}, headers=hub)
        assert not s.all("SELECT 1 FROM lessons") and not s.all("SELECT 1 FROM courses") and not bridge.folder(one).exists()
        assert c.get("/api/study/lesson?id=404").status_code == 404


# ---------- choosing an AI ----------

def sse(*pieces):
    lines = "".join(f"data: {json.dumps({'choices': [{'delta': {'content': p}}]})}\n\n" for p in pieces)
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=(": hi\n\n" + lines + "data: [DONE]\n\n").encode())


def test_addresses():
    assert ais.clean_url("localhost:11434/v1/") == f"http://{ais.HOST}:11434/v1"
    assert ais.clean_url("https://api.openai.com/v1/chat/completions") == "https://api.openai.com/v1"
    for bad in ("http://api.openai.com/v1", "ftp://x", "https://user:pw@x.com", "https://"):
        with pytest.raises(ValueError):
            ais.clean_url(bad)
    assert ais.offline("http://192.168.1.5:1234/v1") and not ais.offline("https://openrouter.ai/api/v1")


def test_online_ai_finds_options_that_work(monkeypatch):
    seen = []

    def picky(r):
        body = json.loads(r.content)
        seen.append(body)
        assert r.headers["authorization"] == "Bearer k" and "top_k" not in body and "temperature" not in body
        if "max_tokens" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."}})
        if "response_format" in body:
            return httpx.Response(400, json=[{"error": {"message": "schema keyword not supported"}}])
        return sse('```json\n{"ans', 'wer": "Phnom', ' Penh"}\n```')
    a = {"id": "x", "name": "Cloud", "url": "https://ai.test/v1", "model": "m", "key": "k"}
    live, shape = ai.Live(), {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
    live.start(a, "lessons", "T")
    http = httpx.AsyncClient(transport=httpx.MockTransport(picky))
    ask = lambda: asyncio.run(ai.ask(http, a, "sys", "q", shape, 50, live))
    assert ask() == {"answer": "Phnom Penh"} and len(seen) == 4
    assert ask() == {"answer": "Phnom Penh"} and len(seen) == 5  # remembers what worked
    assert "Phnom Penh" in live.view()["now"]["text"] and live.view()["now"]["offline"] is False


def test_ai_trouble_is_explained_and_work_is_kept(store, monkeypatch):
    answer = [httpx.Response(429, json={"error": {"message": "slow down"}})]
    e = with_ai(store, monkeypatch, lambda r: answer[0] if r.method == "POST" else httpx.Response(200, json={}))
    store.run("INSERT INTO courses(id,name,watched) VALUES(1,'C',1)")
    store.run("INSERT INTO lessons(id,course_id,name,kind,files,status,text) VALUES(1,1,'L','resource','[]','queued',?)", (LESSON,))
    row = lambda: store.all("SELECT status,tries FROM lessons")[0]
    assert asyncio.run(e.ai_turn()) == 60
    assert row() == {"status": "queued", "tries": 0} and "too many requests" in e.status["ai:bonsai"]["error"]
    answer[0] = httpx.Response(401, json={"error": {"message": "bad"}})
    asyncio.run(e.ai_turn())
    assert "refused the key" in e.status["ai:bonsai"]["error"] and row()["status"] == "queued"
    answer[0] = reply({"summary": "only half"})  # an unusable answer counts as a failed try
    for _ in range(3):
        asyncio.run(e.ai_turn())
    assert row()["status"] == "failed"


def test_choosing_and_keeping_keys_private(monkeypatch):
    from hub.app import app
    hub = {"X-Hub": "1"}
    monkeypatch.setattr(config, "AI_URL", "")
    with TestClient(app, base_url="http://localhost:8000") as c:
        send = lambda path, **kw: c.post(path, headers=hub, **kw)
        s = app.state.store
        mine = {"name": "Cloud", "url": "https://ai.test/v1", "model": "m", "key": "sk-secret"}
        new = send("/api/ai/save", json=mine).json()["id"]
        assert send("/api/ai/save", json={**mine, "url": "http://ai.test/v1"}).status_code == 422
        text = c.get("/api/ai").text + c.get("/api/state").text + c.get("/api/study").text
        assert "sk-secret" not in text and '"has_key":true' in text
        send("/api/ai/save", json={**mine, "id": new, "model": "m2", "key": ""})
        assert ais.find(s, new)["key"] == "sk-secret" and ais.find(s, new)["model"] == "m2"
        send("/api/ai/save", json={**mine, "id": new, "url": "https://other.test/v1", "key": ""})
        assert ais.find(s, new)["key"] == ""  # a saved key never follows to another website
        assert ais.choose(s, "lessons") is None
        send("/api/ai/choose", json={"job": "lessons", "id": new})
        assert ais.choose(s, "lessons")["id"] == new and ais.choose(s, "messages") is None
        asyncio.run(app.state.engine.ai_turn())
        assert c.get("/api/ai").json()["ais"][0]["state"] == ""  # never called working before it has answered
        assert send("/api/ai/choose", json={"job": "lessons", "id": "nope"}).status_code == 404
        send("/api/ai/delete", json={"id": new})
        assert ais.choose(s, "lessons") is None and c.get("/api/ai").json()["ais"] == []


def test_remove_a_course_and_put_it_back():
    from hub.app import app
    hub = {"X-Hub": "1"}
    with TestClient(app, base_url="http://localhost:8000") as c:
        s = app.state.store
        s.run("DELETE FROM lessons")
        s.run("DELETE FROM courses")
        send = lambda path, **kw: c.post(path, headers=hub, **kw)
        up = lambda: send("/api/study/upload", params={"name": "a.txt", "course": "Mine"}, content=LESSON.encode()).json()["id"]
        study_now = lambda: c.get("/api/study").json()
        lid = up()
        cid = study_now()["courses"][0]["id"]
        assert send("/api/study/course/erase", json={"id": cid}).status_code == 409
        send("/api/study/course/remove", json={"id": cid})
        d = study_now()
        assert d["lessons"] == [] and d["courses"][0]["removed_at"] and c.get("/api/state").json()["study_new"] == 0
        send("/api/study/course/remove", json={"id": cid, "on": False})
        assert study_now()["lessons"][0]["id"] == lid and study_now()["lessons"][0]["files"]
        send("/api/study/course/remove", json={"id": cid})
        assert up() == lid and study_now()["courses"][0]["removed_at"] == ""  # adding a file brings its course back
        send("/api/study/course/remove", json={"id": cid})
        send("/api/study/course/erase", json={"id": cid})
        assert study_now()["courses"] == [] and not s.all("SELECT 1 FROM lessons") and not bridge.folder(lid).exists()
        # one from eLearning survives a sync while it is removed, and can be ticked again
        send("/api/bridge/courses", json={"courses": [{"id": 10, "name": "Nets"}]})
        send("/api/study/watch", json={"ids": [10]})
        send("/api/study/course/remove", json={"id": 10})
        assert send("/api/bridge/courses", json={"courses": [{"id": 10, "name": "Nets"}]}).json() == {"watched": []}
        assert study_now()["courses"][0]["removed_at"]
        send("/api/study/watch", json={"ids": [10]})
        assert study_now()["courses"][0] | {"url": ""} == {"id": 10, "name": "Nets", "url": "", "watched": 1, "synced_at": "", "removed_at": ""}
