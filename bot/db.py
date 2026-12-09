"""Lưu trữ công việc và ý tưởng bằng SQLite. Mọi thời gian lưu dạng UTC ISO-8601."""
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT NOT NULL CHECK (kind IN ('task', 'idea')),
    title           TEXT NOT NULL,
    due_at          TEXT,              -- UTC; NULL = không có giờ
    all_day         INTEGER NOT NULL DEFAULT 0,
    recurrence      TEXT NOT NULL DEFAULT 'none',
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'cancelled')),
    pre_reminded    INTEGER NOT NULL DEFAULT 0,  -- đã nhắc trước giờ chưa
    due_reminded    INTEGER NOT NULL DEFAULT 0,  -- đã nhắc đúng giờ chưa
    nag_count       INTEGER NOT NULL DEFAULT 0,  -- số lần nhắc lại sau giờ
    last_nag_at     TEXT,
    spawned_next    INTEGER NOT NULL DEFAULT 0,  -- việc lặp: đã tạo lần kế tiếp chưa
    gcal_event_id   TEXT,
    created_at      TEXT NOT NULL,
    done_at         TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_status_due ON items (status, due_at);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat() if dt else None


def _parse(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


@dataclass
class Item:
    id: int
    kind: str
    title: str
    due_at: datetime | None
    all_day: bool
    recurrence: str
    status: str
    pre_reminded: bool
    due_reminded: bool
    nag_count: int
    last_nag_at: datetime | None
    spawned_next: bool
    gcal_event_id: str | None
    created_at: datetime
    done_at: datetime | None

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> "Item":
        return cls(
            id=r["id"], kind=r["kind"], title=r["title"], due_at=_parse(r["due_at"]),
            all_day=bool(r["all_day"]), recurrence=r["recurrence"], status=r["status"],
            pre_reminded=bool(r["pre_reminded"]), due_reminded=bool(r["due_reminded"]),
            nag_count=r["nag_count"], last_nag_at=_parse(r["last_nag_at"]),
            spawned_next=bool(r["spawned_next"]), gcal_event_id=r["gcal_event_id"],
            created_at=_parse(r["created_at"]), done_at=_parse(r["done_at"]),
        )


class DB:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---- kv ----
    def get_kv(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_kv(self, key: str, value: str) -> None:
        self.conn.execute("INSERT INTO kv (key, value) VALUES (?, ?) "
                          "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
        self.conn.commit()

    # ---- items ----
    def add(self, kind: str, title: str, due_at: datetime | None = None,
            all_day: bool = False, recurrence: str = "none") -> Item:
        cur = self.conn.execute(
            "INSERT INTO items (kind, title, due_at, all_day, recurrence, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (kind, title, _iso(due_at), int(all_day), recurrence, _iso(utcnow())))
        self.conn.commit()
        return self.get(cur.lastrowid)

    def get(self, item_id: int) -> Item | None:
        row = self.conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return Item.from_row(row) if row else None

    def update(self, item_id: int, **fields) -> None:
        if not fields:
            return
        conv = {k: (_iso(v) if isinstance(v, datetime) else int(v) if isinstance(v, bool) else v)
                for k, v in fields.items()}
        cols = ", ".join(f"{k} = ?" for k in conv)
        self.conn.execute(f"UPDATE items SET {cols} WHERE id = ?", (*conv.values(), item_id))
        self.conn.commit()

    def pending_tasks_with_due(self) -> list[Item]:
        rows = self.conn.execute(
            "SELECT * FROM items WHERE kind = 'task' AND status = 'pending' AND due_at IS NOT NULL "
            "ORDER BY due_at").fetchall()
        return [Item.from_row(r) for r in rows]

    def tasks_between(self, start: datetime, end: datetime, include_done: bool = True) -> list[Item]:
        status = "status IN ('pending', 'done')" if include_done else "status = 'pending'"
        rows = self.conn.execute(
            f"SELECT * FROM items WHERE kind = 'task' AND {status} AND due_at >= ? AND due_at < ? "
            "ORDER BY due_at", (_iso(start), _iso(end))).fetchall()
        return [Item.from_row(r) for r in rows]

    def overdue(self, before: datetime) -> list[Item]:
        rows = self.conn.execute(
            "SELECT * FROM items WHERE kind = 'task' AND status = 'pending' AND due_at < ? "
            "ORDER BY due_at", (_iso(before),)).fetchall()
        return [Item.from_row(r) for r in rows]

    def undated_tasks(self) -> list[Item]:
        rows = self.conn.execute(
            "SELECT * FROM items WHERE kind = 'task' AND status = 'pending' AND due_at IS NULL "
            "ORDER BY id").fetchall()
        return [Item.from_row(r) for r in rows]

    def ideas(self) -> list[Item]:
        rows = self.conn.execute(
            "SELECT * FROM items WHERE kind = 'idea' AND status = 'pending' ORDER BY id DESC").fetchall()
        return [Item.from_row(r) for r in rows]
