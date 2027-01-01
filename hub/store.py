"""SQLite storage. One file, one connection, guarded by a lock."""
import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

from . import ais, config

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(
  id TEXT PRIMARY KEY, feed TEXT, source TEXT, kind TEXT, sender_id TEXT, sender TEXT,
  subject TEXT, body TEXT, place TEXT, url TEXT, received_at TEXT, unread INTEGER DEFAULT 1,
  action TEXT DEFAULT '', deadline TEXT DEFAULT '', priority TEXT DEFAULT '',
  ai TEXT DEFAULT 'off', attempts INTEGER DEFAULT 0, added_at TEXT,
  done INTEGER DEFAULT 0, alerted INTEGER DEFAULT 0, digested INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS events(
  id TEXT PRIMARY KEY, feed TEXT, source TEXT, calendar TEXT, title TEXT,
  start TEXT, "end" TEXT, all_day INTEGER, location TEXT, url TEXT);
CREATE TABLE IF NOT EXISTS tasks(
  id TEXT PRIMARY KEY, feed TEXT, source TEXT, title TEXT, project TEXT, due TEXT,
  done INTEGER DEFAULT 0, url TEXT, position INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS mutes(sender_id TEXT PRIMARY KEY, sender TEXT, source TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS courses(
  id INTEGER PRIMARY KEY, name TEXT, url TEXT, watched INTEGER DEFAULT 0, seen INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS lessons(
  id INTEGER PRIMARY KEY, course_id INTEGER, section TEXT, name TEXT, kind TEXT, url TEXT, files TEXT, stamp TEXT,
  position INTEGER DEFAULT 0, is_new INTEGER DEFAULT 0, studied INTEGER DEFAULT 0, status TEXT DEFAULT 'idle',
  error TEXT DEFAULT '', tries INTEGER DEFAULT 0, summary TEXT, quiz TEXT, score INTEGER, total INTEGER, found_at TEXT);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
"""


def now():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, path):
        path = str(path)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock, self.db:
            self.db.executescript(SCHEMA)
            self.migrate()
        if path != ":memory:":
            os.chmod(path, 0o600)
        if not self.get("installed_at"):
            self.set("installed_at", iso(now()))

    def migrate(self):
        """Bring a database from an earlier version up to date."""
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(messages)")}
        for name, kind in (("kept", "INTEGER DEFAULT 0"), ("cleared_at", "TEXT DEFAULT ''")):
            if name not in cols:
                self.db.execute(f"ALTER TABLE messages ADD COLUMN {name} {kind}")
        for table, name, kind in (
                ("lessons", "text", "TEXT DEFAULT ''"), ("lessons", "want", "INTEGER DEFAULT 0"),
                ("lessons", "treat", "TEXT DEFAULT ''"), ("lessons", "removed_at", "TEXT DEFAULT ''"),
                ("lessons", "made_by", "TEXT DEFAULT ''"), ("courses", "synced_at", "TEXT DEFAULT ''"), ("courses", "removed_at", "TEXT DEFAULT ''")):
            if name not in {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
        # Discord support was removed.
        self.db.execute("DELETE FROM messages WHERE source='discord'")
        self.db.execute("DELETE FROM mutes WHERE source='discord'")
        self.db.execute("DELETE FROM tasks WHERE id='hub:seed3' AND title='Discord connector'")

    def all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def run(self, sql, args=()):
        with self.lock, self.db:
            return self.db.execute(sql, args).rowcount

    # key/value
    def get(self, key, default=None):
        rows = self.all("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set(self, key, value):
        self.run("INSERT OR REPLACE INTO kv VALUES(?,?)", (key, json.dumps(value)))

    def delete(self, key):
        self.run("DELETE FROM kv WHERE key=?", (key,))

    # messages
    def has_message(self, mid):
        return bool(self.all("SELECT 1 FROM messages WHERE id=?", (mid,)))

    def add_message(self, m):
        """Insert a message once. Returns True when it is new."""
        row = {"feed": "", "place": "", "url": "", "subject": "", "body": "", "unread": 1, **m}
        row["body"] = (row["body"] or "")[:6000]
        row["ai"] = "pending" if ais.choose(self, "messages") else "off"
        row["added_at"] = iso(now())
        cols = ("id", "feed", "source", "kind", "sender_id", "sender", "subject", "body",
                "place", "url", "received_at", "unread", "ai", "added_at")
        return self.run(
            f"INSERT OR IGNORE INTO messages({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
            [row[c] for c in cols]) > 0

    def keep_messages(self, feed, unread_by_id):
        """Mirror an inbox: drop mail that has left it and refresh read state."""
        with self.lock, self.db:
            for r in self.db.execute("SELECT id FROM messages WHERE feed=?", (feed,)).fetchall():
                if r["id"] not in unread_by_id:
                    self.db.execute("DELETE FROM messages WHERE id=?", (r["id"],))
                else:
                    self.db.execute("UPDATE messages SET unread=? WHERE id=?",
                                    (int(unread_by_id[r["id"]]), r["id"]))

    # done: 0 on the dashboard, 1 cleared by hand, 2 cleared by the timer
    def clear(self, ids, on=True):
        with self.lock, self.db:
            for mid in ids:
                if on:
                    self.db.execute("UPDATE messages SET done=1, cleared_at=? WHERE id=?", (iso(now()), mid))
                else:  # a message you bring back stays until you clear it
                    self.db.execute("UPDATE messages SET done=0, kept=1, cleared_at='' WHERE id=?", (mid,))

    def auto_clear(self):
        if config.GMAIL_CLEAR_MINUTES and not config.DEMO:
            cutoff = iso(now() - timedelta(minutes=config.GMAIL_CLEAR_MINUTES))
            self.run("UPDATE messages SET done=2, cleared_at=? WHERE source='gmail' AND done=0 AND kept=0 "
                     "AND added_at<=?", (iso(now()), cutoff))

    def prune(self):
        self.run("DELETE FROM messages WHERE received_at < ?", (iso(now() - timedelta(days=14)),))

    def is_muted(self, sender_id):
        return bool(self.all("SELECT 1 FROM mutes WHERE sender_id=?", (sender_id,)))

    # events and tasks are replaced feed by feed
    def _replace(self, table, feed, cols, rows):
        with self.lock, self.db:
            self.db.execute(f"DELETE FROM {table} WHERE feed=?", (feed,))
            self.db.executemany(
                f"INSERT OR REPLACE INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                [[feed if c.strip('"') == "feed" else r.get(c.strip('"'), "") for c in cols] for r in rows])

    def replace_events(self, feed, rows):
        self._replace("events", feed, ("id", "feed", "source", "calendar", "title", "start", '"end"',
                                       "all_day", "location", "url"), rows)

    def replace_tasks(self, feed, rows):
        self._replace("tasks", feed, ("id", "feed", "source", "title", "project", "due", "done", "url",
                                      "position"), rows)

    def drop_feeds(self, prefix):
        for table in ("messages", "events", "tasks"):
            self.run(f"DELETE FROM {table} WHERE substr(feed,1,?)=?", (len(prefix), prefix))
