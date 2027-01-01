"""Made-up sample data for DEMO=1, so you can see the page before connecting anything."""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import config
from .store import iso


def fill(store):
    for t in ("messages", "events", "tasks"):
        store.run(f"DELETE FROM {t} WHERE feed='demo:'")
    tz = ZoneInfo(config.TZ)
    here = datetime.now(tz)
    day = here.replace(hour=0, minute=0, second=0, microsecond=0)

    def at(h, m=0, d=0):
        return iso(day + timedelta(days=d, hours=h, minutes=m))

    def ago(minutes):
        return iso(max(here - timedelta(minutes=minutes), day + timedelta(minutes=5)))

    msgs = [
        ("telegram", "reply", "Dara", "Capstone team", "", "Can you push the API branch before we meet? I need it to test the login.", 12, "Push the API branch before the meeting", "Today, 2:00 PM", "high"),
        ("outlook", "email", "Registrar Office", "student@example.edu", "Course registration closes Friday", "Please confirm your courses for next term in the portal by Friday at 5:00 PM.", 64, "Confirm next term's courses in the portal", "Friday, 5:00 PM", "high"),
        ("telegram", "mention", "Maly", "Robotics Club", "", "@everyone the workshop moved to Lab 3, same time.", 95, "Go to Lab 3 for the workshop", "", "medium"),
        ("gmail", "email", "Vannak Chea", "you@example.com", "Notes from Tuesday", "Here are the notes. Could you check the second page when you have a moment?", 170, "Check page two of the notes", "", "medium"),
        ("outlook", "email", "LinkedIn", "student@example.edu", "Sophea Lim sent you a message", "Hi! Are you still looking for an internship this spring?", 235, "Reply about the spring internship", "", "medium"),
        ("gmail", "email", "Cloud Weekly", "you@example.com", "Issue 212", "This week in containers.", 300, "", "", "low"),
    ]
    for i, (src, kind, who, place, subj, body, mins, action, deadline, pr) in enumerate(msgs):
        store.add_message({"id": f"demo:{i}", "feed": "demo:", "source": src, "kind": kind, "sender": who,
                           "sender_id": f"demo:{who}", "place": place, "subject": subj, "body": body,
                           "received_at": ago(mins), "unread": int(pr != "low")})
        store.run("UPDATE messages SET ai='done', action=?, deadline=?, priority=? WHERE id=?",
                  (action, deadline, pr, f"demo:{i}"))
    evs = [("Algorithms lecture", 8, 0, 9, 30, 0, "Room 204", "School"), ("Capstone stand-up", 14, 0, 14, 30, 0, "Google Meet", "Personal"),
           ("Robotics workshop", 16, 0, 18, 0, 0, "Lab 3", "School"), ("Dentist", 10, 0, 10, 45, 1, "", "Personal"),
           ("Algorithms lecture", 8, 0, 9, 30, 2, "Room 204", "School"), ("Dinner with family", 18, 30, 20, 30, 3, "", "Personal")]
    rows = [{"id": f"demo:e{i}", "source": "google", "calendar": cal, "title": t, "start": at(a, b, d), "end": at(c, e, d),
             "all_day": 0, "location": loc, "url": ""} for i, (t, a, b, c, e, d, loc, cal) in enumerate(evs)]
    first = (day + timedelta(days=4)).date()
    rows.append({"id": "demo:e9", "source": "google", "calendar": "School", "title": "Project report due", "all_day": 1,
                 "start": first.isoformat(), "end": (first + timedelta(days=1)).isoformat(), "location": "", "url": ""})
    store.replace_events("demo:", rows)
    today = day.date().isoformat()
    store.replace_tasks("demo:", [
        {"id": "demo:t1", "source": "google", "title": "Submit scholarship form", "project": "My Tasks", "due": today, "done": 0, "url": "", "position": 1},
        {"id": "demo:t2", "source": "outlook", "title": "Read chapter 6", "project": "School", "due": (day + timedelta(days=2)).date().isoformat(), "done": 0, "url": "", "position": 2},
        {"id": "demo:t3", "source": "outlook", "title": "Draft report outline", "project": "School", "due": "", "done": 0, "url": "", "position": 3}])
    store.run("DELETE FROM courses")
    store.run("DELETE FROM lessons")
    for cid, name, on in ((1, "Algorithms and Data Structures", 1), (2, "Computer Networks", 1), (3, "English for IT", 0)):
        store.run("INSERT INTO courses(id,name,url,watched,seen) VALUES(?,?,'',?,1)", (cid, name, on))
    summary = {"summary": "This lesson explains binary search, a fast way to find a value in a sorted list. Each step compares "
               "the middle value and throws away half of what is left.",
               "points": ["The list must be sorted first.", "Every comparison halves the search range.",
                          "It takes about log2(n) steps, so a million items need about 20.", "On an unsorted list, use linear search instead."],
               "terms": [{"term": "Pivot", "meaning": "The middle value that each step compares with."},
                         {"term": "O(log n)", "meaning": "The time grows slowly, even when the list gets much longer."}], "whole": True}
    quiz = [{"question": "What must be true before you can use binary search?", "options": ["The list is short", "The list is sorted",
             "The list has no zeros", "The list has an even length"], "answer": 1, "why": "Each step relies on knowing which half the value must be in.",
             "quote": "Binary search only works on a sorted list."},
            {"question": "About how many steps does a list of one million items need?", "options": ["20", "1,000", "500,000", "1,000,000"],
             "answer": 0, "why": "Halving one million about 20 times leaves one item.", "quote": ""}]
    text = "Binary search only works on a sorted list. Each step compares the middle value and throws away half. " * 4
    for lid, cid, sec, name, new, status in ((1, 1, "Week 5", "Lecture 5: Binary search", 1, "ready"), (2, 2, "Week 4", "Subnetting basics", 1, "working"),
                                             (3, 1, "Week 4", "Lecture 4: Sorting", 0, "idle"), (4, 2, "Week 3", "The OSI model", 0, "ready"), (5, 1, "Week 5", "Lab 5: Search", 0, "idle")):
        store.run("INSERT INTO lessons(id,course_id,section,name,kind,url,files,text,made_by,position,is_new,status,summary,quiz,found_at,studied,score,total) "
                  "VALUES(?,?,?,?,'resource','https://example.com/','[]',?,'Bonsai 2',?,?,?,?,?,?,?,?,?)",
                  (lid, cid, sec, name, text, lid, new, status, json.dumps(summary) if status == "ready" else None,
                   json.dumps(quiz) if status == "ready" else None, ago(30), int(lid == 4), 7 if lid == 4 else None, 8 if lid == 4 else None))
