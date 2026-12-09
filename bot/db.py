"""Lưu trữ công việc và ý tưởng bằng SQLite. Mọi thời gian lưu dạng UTC ISO-8601."""
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

log = logging.getLogger(__name__)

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

# Cột thêm sau (bản cũ chưa có) — tự thêm khi khởi động, dữ liệu cũ giữ nguyên
MIGRATIONS = [
    ("category", "TEXT NOT NULL DEFAULT 'khac'"),
    ("priority", "TEXT NOT NULL DEFAULT 'normal'"),
    ("original_due_at", "TEXT"),        # giờ hẹn ban đầu (trước khi hoãn) — để đo đúng hạn/trễ
    ("snooze_count", "INTEGER NOT NULL DEFAULT 0"),
]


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
    category: str = "khac"
    priority: str = "normal"
    original_due_at: datetime | None = None
    snooze_count: int = 0

    @property
    def target_due(self) -> datetime | None:
        """Hạn gốc dùng để đánh giá (giờ hẹn đầu tiên, không tính các lần hoãn)."""
        return self.original_due_at or self.due_at

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> "Item":
        return cls(
            id=r["id"], kind=r["kind"], title=r["title"], due_at=_parse(r["due_at"]),
            all_day=bool(r["all_day"]), recurrence=r["recurrence"], status=r["status"],
            pre_reminded=bool(r["pre_reminded"]), due_reminded=bool(r["due_reminded"]),
            nag_count=r["nag_count"], last_nag_at=_parse(r["last_nag_at"]),
            spawned_next=bool(r["spawned_next"]), gcal_event_id=r["gcal_event_id"],
            created_at=_parse(r["created_at"]), done_at=_parse(r["done_at"]),
            category=r["category"], priority=r["priority"],
            original_due_at=_parse(r["original_due_at"]), snooze_count=r["snooze_count"],
        )


def fix_database_url(url: str) -> str:
    """Sửa lỗi hay gặp: dấu nháy/khoảng trắng, 'postgres://', mật khẩu có ký tự đặc biệt chưa mã hóa."""
    from urllib.parse import quote, unquote
    url = url.strip().strip('"').strip("'").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    scheme, sep, rest = url.partition("://")
    if not sep or "@" not in rest:
        return url
    creds, host = rest.rsplit("@", 1)  # mật khẩu có '@' vẫn tách đúng
    if ":" in creds:
        user, pw = creds.split(":", 1)
        pw = quote(unquote(pw), safe="")
        creds = f"{user}:{pw}"
    return f"{scheme}://{creds}@{host}"


def check_database_url(url: str) -> str | None:
    if not url.startswith("postgresql://"):
        return "DATABASE_URL phải bắt đầu bằng postgresql:// (chép ở Supabase → Connect → Session pooler)"
    if "YOUR-PASSWORD" in url.upper() or "%5BYOUR" in url.upper():
        return "DATABASE_URL vẫn còn chữ [YOUR-PASSWORD] — thay bằng mật khẩu database Supabase của bạn"
    return None


def explain_pg_error(e: Exception) -> str:
    msg = str(e).lower()
    if "password authentication failed" in msg:
        return "Sai mật khẩu trong DATABASE_URL (dùng mật khẩu database lúc tạo project Supabase)"
    if "tenant or user not found" in msg:
        return "Sai tên user trong DATABASE_URL — chép lại nguyên chuỗi Session pooler từ Supabase"
    if "network is unreachable" in msg or "could not translate host" in msg or "timeout" in msg:
        return ("Không tới được máy chủ — hãy dùng chuỗi 'Session pooler' (có pooler.supabase.com), "
                "không dùng 'Direct connection'")
    return f"Lỗi kết nối Postgres: {str(e).splitlines()[0][:200]}"


class DB:
    """SQLite (mặc định, file trên máy) hoặc Postgres (khi có DATABASE_URL, ví dụ Supabase).

    Postgres dùng cho Render bản Free: ổ đĩa ở đó bị xóa mỗi lần khởi động lại.
    """

    def __init__(self, path: str, database_url: str | None = None):
        self._path = path
        self.database_url = fix_database_url(database_url) if database_url else None
        self.is_pg = bool(self.database_url)
        self.pg_error: str | None = None  # lý do không dùng được Postgres (để báo người dùng)
        if self.is_pg:
            problem = check_database_url(self.database_url)
            try:
                if problem:
                    raise ValueError(problem)
                self._connect()
            except Exception as e:
                self.pg_error = problem or explain_pg_error(e)
                log.error("KHÔNG KẾT NỐI ĐƯỢC DATABASE_URL: %s — tạm lưu vào SQLite (sẽ mất khi khởi động lại)",
                          self.pg_error)
                self.is_pg = False
                self.database_url = None
                self._connect()
        else:
            self._connect()
        schema = SCHEMA
        if self.is_pg:
            schema = schema.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
        self.conn.execute(schema) if self.is_pg else self.conn.executescript(schema)
        self._migrate()

    def _migrate(self) -> None:
        if self.is_pg:
            for col, ddl in MIGRATIONS:
                self.conn.execute(f"ALTER TABLE items ADD COLUMN IF NOT EXISTS {col} {ddl}")
        else:
            have = {r["name"] for r in self.conn.execute("PRAGMA table_info(items)")}
            for col, ddl in MIGRATIONS:
                if col not in have:
                    self.conn.execute(f"ALTER TABLE items ADD COLUMN {col} {ddl}")
        # Bản cũ: hạn gốc = hạn hiện tại
        self._run("UPDATE items SET original_due_at = due_at WHERE original_due_at IS NULL AND due_at IS NOT NULL")

    def _connect(self) -> None:
        if self.is_pg:
            import psycopg
            from psycopg.rows import dict_row
            self.conn = psycopg.connect(self.database_url, autocommit=True, row_factory=dict_row,
                                        connect_timeout=15, prepare_threshold=None)
        else:
            self.conn = sqlite3.connect(self._path, check_same_thread=False,
                                        isolation_level=None)  # autocommit
            self.conn.row_factory = sqlite3.Row

    def _run(self, sql: str, params: tuple = ()):
        """Chạy câu lệnh; Postgres mất kết nối (pooler đóng kết nối rảnh) thì nối lại và thử lại."""
        if not self.is_pg:
            return self.conn.execute(sql, params)
        import psycopg
        sql = sql.replace("?", "%s")
        try:
            return self.conn.execute(sql, params)
        except (psycopg.OperationalError, psycopg.InterfaceError):
            try:
                self.conn.close()
            except Exception:
                pass
            self._connect()
            return self.conn.execute(sql, params)

    # ---- kv ----
    def get_kv(self, key: str) -> str | None:
        row = self._run("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_kv(self, key: str, value: str) -> None:
        self._run("INSERT INTO kv (key, value) VALUES (?, ?) "
                          "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # ---- items ----
    def add(self, kind: str, title: str, due_at: datetime | None = None,
            all_day: bool = False, recurrence: str = "none",
            category: str = "khac", priority: str = "normal") -> Item:
        row = self._run(
            "INSERT INTO items (kind, title, due_at, all_day, recurrence, created_at, category, priority, "
            "original_due_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (kind, title, _iso(due_at), int(all_day), recurrence, _iso(utcnow()), category, priority,
             _iso(due_at))).fetchone()
        return self.get(row["id"])

    def get(self, item_id: int) -> Item | None:
        row = self._run("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return Item.from_row(row) if row else None

    def update(self, item_id: int, **fields) -> None:
        if not fields:
            return
        conv = {k: (_iso(v) if isinstance(v, datetime) else int(v) if isinstance(v, bool) else v)
                for k, v in fields.items()}
        cols = ", ".join(f"{k} = ?" for k in conv)
        self._run(f"UPDATE items SET {cols} WHERE id = ?", (*conv.values(), item_id))

    def pending_tasks_with_due(self) -> list[Item]:
        rows = self._run(
            "SELECT * FROM items WHERE kind = 'task' AND status = 'pending' AND due_at IS NOT NULL "
            "ORDER BY due_at").fetchall()
        return [Item.from_row(r) for r in rows]

    def tasks_between(self, start: datetime, end: datetime, include_done: bool = True) -> list[Item]:
        status = "status IN ('pending', 'done')" if include_done else "status = 'pending'"
        rows = self._run(
            f"SELECT * FROM items WHERE kind = 'task' AND {status} AND due_at >= ? AND due_at < ? "
            "ORDER BY due_at", (_iso(start), _iso(end))).fetchall()
        return [Item.from_row(r) for r in rows]

    def overdue(self, before: datetime) -> list[Item]:
        rows = self._run(
            "SELECT * FROM items WHERE kind = 'task' AND status = 'pending' AND due_at < ? "
            "ORDER BY due_at", (_iso(before),)).fetchall()
        return [Item.from_row(r) for r in rows]

    def undated_tasks(self) -> list[Item]:
        rows = self._run(
            "SELECT * FROM items WHERE kind = 'task' AND status = 'pending' AND due_at IS NULL "
            "ORDER BY id").fetchall()
        return [Item.from_row(r) for r in rows]

    def ideas(self) -> list[Item]:
        rows = self._run(
            "SELECT * FROM items WHERE kind = 'idea' AND status = 'pending' ORDER BY id DESC").fetchall()
        return [Item.from_row(r) for r in rows]

    def tasks_for_stats(self, start: datetime, end: datetime) -> list[Item]:
        """Mọi việc (kể cả đã hủy) có hạn gốc trong [start, end) — dùng để tính hiệu suất."""
        rows = self._run(
            "SELECT * FROM items WHERE kind = 'task' AND original_due_at >= ? AND original_due_at < ? "
            "ORDER BY original_due_at", (_iso(start), _iso(end))).fetchall()
        return [Item.from_row(r) for r in rows]
