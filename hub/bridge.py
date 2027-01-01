"""The hub's side of the browser extension: course outlines and files it reads from eLearning with your sign-in."""
import json
import re
import shutil
from html import unescape
from html.parser import HTMLParser

from . import config, lessontext
from .store import iso, now

GET = ("resource", "folder", "page")  # lesson kinds with something to download
MAX_FILE = 60_000_000
# A lab, exercise or test, by its name or its section's name. \u17xx: "exercise", "homework" and "exam" in Khmer.
LAB = re.compile(r"(?i)(?<![a-z])(labs?|laborator(y|ies)|tps?|tds?|practicals?|exercises?|homeworks?|hw|assignments?|"
                 r"worksheets?|quiz(zes)?|exams?|midterms?|solutions?|submissions?)(?![a-z])|លំហាត់|កិច្ចការ|ប្រឡង")


def is_lab(name, section=""):
    return bool(LAB.search(name.replace("_", " ")) or LAB.search(section.replace("_", " ")))


def is_lesson(row):
    """Your own choice wins over the guess made from the names."""
    if row["kind"] not in GET + ("file",):
        return False
    return row["treat"] == "lesson" or (row["treat"] != "lab" and (row["kind"] == "file" or not is_lab(row["name"], row["section"])))


# ---------- reading the course outline ----------

def parse_state(text):
    """Moodle's own course outline, the one behind its side menu."""
    state = json.loads(text)
    mods, out = {str(m["id"]): m for m in state.get("cm", [])}, []
    for s in state.get("section", []):
        for mid in s.get("cmlist") or []:
            m = mods.get(str(mid))
            if m and m.get("module") != "label":
                out.append({"id": int(m["id"]), "section": unescape(s.get("title") or ""), "name": unescape(m.get("name") or "Untitled"),
                            "kind": m.get("module") or "other", "url": unescape(m.get("url") or "")})
    return out


class _Course(HTMLParser):
    """The course page itself, for sites without the outline above."""

    def __init__(self):
        super().__init__()
        self.out, self.section, self.item, self.depth, self.grab, self.hide = [], "", None, 0, None, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag == "li":
            if self.item:
                self.depth += 1
            elif kind := re.search(r"\bmodtype_(\w+)", cls):
                num = re.search(r"\d+", a.get("id") or a.get("data-id") or "")
                self.item = {"id": int(num.group()) if num else 0, "section": self.section, "name": "", "kind": kind.group(1), "url": ""}
            elif re.search(r"\bsection\b", cls) and (a.get("data-sectionname") or a.get("aria-label")):
                self.section = a.get("data-sectionname") or a["aria-label"]
        if self.item:
            self.item["name"] = self.item["name"] or a.get("data-activityname") or ""
            if tag == "a" and "/mod/" in (a.get("href") or "") and not self.item["url"]:
                self.item["url"] = a["href"]
            if "instancename" in cls and not self.item["name"]:
                self.grab = ""
            elif self.grab is not None and tag == "span":
                self.hide += 1  # "File" and similar words meant for screen readers
        elif "sectionname" in cls and tag in ("h3", "h4"):
            self.grab = ""

    def handle_data(self, data):
        if self.grab is not None and not self.hide:
            self.grab += data

    def handle_endtag(self, tag):
        if self.grab is not None and tag in ("span", "h3", "h4"):
            if self.hide:
                self.hide -= 1
            else:
                text, self.grab = " ".join(self.grab.split()), None
                if self.item:
                    self.item["name"] = text
                else:
                    self.section = text
        if tag == "li" and self.item:
            if self.depth:
                self.depth -= 1
            else:
                if self.item["id"] and self.item["kind"] != "label":
                    self.item["name"] = self.item["name"] or "Untitled"
                    self.out.append(self.item)
                self.item = None


def parse_page(html):
    p = _Course()
    p.feed(html)
    return p.out


# ---------- storing it ----------

def save_courses(store, found):
    for c in found:
        store.run("INSERT INTO courses(id,name,url) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, url=excluded.url",
                  (c["id"], unescape(c["name"])[:200], f"{config.MOODLE_URL}/course/view.php?id={int(c['id'])}"))
    keep = {c["id"] for c in found}
    for c in store.all("SELECT id FROM courses WHERE id>0 AND watched=0 AND removed_at=''"):
        if c["id"] not in keep:
            store.run("DELETE FROM courses WHERE id=?", (c["id"],))
    return [c["id"] for c in store.all("SELECT id FROM courses WHERE id>0 AND watched=1")]


def save_course(store, cid, items):
    """Update one course outline. Lessons that appear after the first look are new, and get fetched and prepared."""
    course = store.all("SELECT seen FROM courses WHERE id=?", (cid,))
    if not course or not items:  # an empty outline is more likely a hiccup than an emptied course
        return 0
    first, fresh = not course[0]["seen"], 0
    for i, m in enumerate(items):
        old = store.all("SELECT id FROM lessons WHERE id=?", (m["id"],))
        if old:
            store.run("UPDATE lessons SET course_id=?,section=?,name=?,kind=?,url=?,position=? WHERE id=?",
                      (cid, m["section"], m["name"], m["kind"], m["url"], i, m["id"]))
            continue
        wanted = not first and is_lesson({**m, "treat": ""})
        fresh += wanted
        store.run("INSERT INTO lessons(id,course_id,section,name,kind,url,files,stamp,position,is_new,want,status,found_at) "
                  "VALUES(?,?,?,?,?,?,'[]','',?,?,?,'idle',?)",
                  (m["id"], cid, m["section"], m["name"], m["kind"], m["url"], i, int(wanted), 2 if wanted else 0, iso(now())))
    here = {m["id"] for m in items}
    for r in store.all("SELECT id FROM lessons WHERE course_id=? AND id>0 AND files='[]' AND summary IS NULL", (cid,)):
        if r["id"] not in here:  # gone from eLearning, and nothing of it was kept here
            store.run("DELETE FROM lessons WHERE id=?", (r["id"],))
    store.run("UPDATE courses SET seen=1, synced_at=? WHERE id=?", (iso(now()), cid))
    return fresh


def wanted(store):
    """Files to fetch. want: 1 to read it here, 2 to also write a summary and quiz."""
    return store.all("SELECT l.id, l.kind FROM lessons l JOIN courses c ON c.id=l.course_id WHERE l.want>0 AND l.id>0 "
                     "AND l.removed_at='' AND c.watched=1 ORDER BY l.is_new DESC, l.want DESC, l.position LIMIT 60")


def folder(lesson_id):
    return config.DATA_DIR / "files" / str(int(lesson_id))


def main_text(page):
    """The teacher's text from a Moodle page, without the menus around it."""
    start = re.search(r'(?i)<div[^>]+role="main"[^>]*>', page)
    return lessontext.strip_html(page[start.end():] if start else page)


def keep_file(store, lesson, name, data, first):
    """Store one file and add its text to the lesson."""
    lid, name = lesson["id"], re.sub(r'[\x00-\x1f/\\:*?"<>|]+', " ", name).strip()[-150:] or "file"
    files = [] if first else json.loads(lesson["files"])
    if first:
        shutil.rmtree(folder(lid), ignore_errors=True)
    if lesson["kind"] == "page":
        text = main_text(data.decode("utf-8", "replace"))
    else:
        try:
            text = lessontext.extract(name, data)
        except Exception:  # damaged or password-protected: still worth keeping to open yourself
            text = ""
        ext = re.search(r"\.[A-Za-z0-9]{1,8}$", name)
        stored = f"{len(files)}{ext.group().lower() if ext else ''}"
        folder(lid).mkdir(parents=True, exist_ok=True)
        (folder(lid) / stored).write_bytes(data)
        files.append({"name": name, "file": stored, "size": len(data)})
    joined = text if first else "\n\n".join(t for t in (lesson["text"], text) if t)
    store.run("UPDATE lessons SET files=?, text=?, error='' WHERE id=?", (json.dumps(files), joined[:lessontext.MAX_TEXT], lid))


def finish(store, lesson, error=""):
    """All files of a lesson have arrived, or could not be fetched."""
    if error:
        store.run("UPDATE lessons SET want=0, error=?, status=CASE WHEN status='idle' THEN 'failed' ELSE status END WHERE id=?",
                  (error[:200], lesson["id"]))
        return
    status = "idle"
    if lesson["want"] == 2:
        status = "queued" if len(lesson["text"]) >= 200 else "empty"
    store.run("UPDATE lessons SET want=0, tries=0, error='', status=CASE WHEN summary IS NULL OR ?='queued' THEN ? ELSE status END "
              "WHERE id=?", (status, status, lesson["id"]))
