import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from bot.db import DB, utcnow
from bot.gcal import GoogleCalendar
from bot.parser import ParsedItem, convert
from bot.schedule import next_occurrence, reminder_due
from bot.service import TodoService

TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class FakeCal(GoogleCalendar):
    def __init__(self):
        self.calendar_id, self.tz_name, self.tz, self.service = "x", "Asia/Ho_Chi_Minh", TZ, None
        self.calls = []

    @property
    def enabled(self):
        return True

    async def create(self, item):
        self.calls.append(("create", item.id))
        return f"evt{item.id}"

    async def mark_done(self, item):
        self.calls.append(("done", item.id))

    async def move(self, item, new_due):
        self.calls.append(("move", item.id))

    async def delete(self, item, whole_series=False):
        self.calls.append(("delete", item.id, whole_series))


PG_URL = os.environ.get("TEST_DATABASE_URL")
BACKENDS = ["sqlite"] + (["postgres"] if PG_URL else [])


@pytest.fixture(params=BACKENDS)
def svc(request, tmp_path):
    """Chạy mọi test trên SQLite; và trên Postgres nếu đặt TEST_DATABASE_URL."""
    if request.param == "postgres":
        import psycopg
        with psycopg.connect(PG_URL, autocommit=True) as c:
            c.execute("DROP TABLE IF EXISTS items, kv")
        db = DB(str(tmp_path / "unused.db"), PG_URL)
    else:
        db = DB(str(tmp_path / "t.db"))
    return TodoService(db, FakeCal(), TZ, 15, 30, 3)


# ---------- schedule ----------
def local(*a):
    return datetime(*a, tzinfo=TZ).astimezone(timezone.utc)


def test_next_occurrence_variants():
    fri = local(2026, 12, 11, 9, 0)  # thứ Sáu
    assert next_occurrence(fri, "daily", TZ) == local(2026, 12, 12, 9, 0)
    assert next_occurrence(fri, "weekdays", TZ) == local(2026, 12, 14, 9, 0)
    assert next_occurrence(fri, "weekly", TZ) == local(2026, 12, 18, 9, 0)
    assert next_occurrence(local(2027, 1, 31, 9, 0), "monthly", TZ) == local(2027, 2, 28, 9, 0)
    assert next_occurrence(local(2026, 12, 15, 9, 0), "monthly", TZ) == local(2027, 1, 15, 9, 0)
    assert next_occurrence(fri, "none", TZ) is None


def test_reminder_sequence(svc):
    due = utcnow() + timedelta(hours=1)
    item = svc.db.add("task", "Họp", due)
    f = lambda it, now: reminder_due(it, now, 15, 30, 3)
    assert f(item, due - timedelta(minutes=20)) is None
    assert f(item, due - timedelta(minutes=10)).kind == "pre"
    item.pre_reminded = True
    assert f(item, due - timedelta(minutes=5)) is None
    assert f(item, due).kind == "due"
    item.due_reminded, item.last_nag_at = True, due
    assert f(item, due + timedelta(minutes=10)) is None
    assert f(item, due + timedelta(minutes=30)).kind == "nag"
    item.nag_count = 3
    assert f(item, due + timedelta(hours=5)) is None
    item.all_day = True
    item.due_reminded = False
    assert f(item, due) is None


# ---------- parser convert ----------
def test_convert():
    r = convert({"items": [
        {"kind": "task", "title": "Gọi khách A", "date": "2026-12-10", "time": "09:00", "recurrence": "none"},
        {"kind": "task", "title": "Đi siêu thị", "date": "2026-12-12", "time": "", "recurrence": "none"},
        {"kind": "idea", "title": "Video review", "date": "2026-12-12", "time": "", "recurrence": "daily"},
        {"kind": "task", "title": "Đọc sách", "date": "", "time": "", "recurrence": "daily"},
        {"kind": "task", "title": "  ", "date": "", "time": "", "recurrence": "none"},
    ], "reply": ""}, TZ)
    assert len(r.items) == 4
    a, b, c, d = r.items
    assert a.due_local == datetime(2026, 12, 10, 9, 0, tzinfo=TZ) and not a.all_day
    assert b.all_day and b.due_local.hour == 8
    assert c.due_local is None and c.recurrence == "none"
    assert d.due_local is None and d.recurrence == "none"


# ---------- service ----------
async def test_full_flow_with_reminders(svc):
    due = (utcnow() + timedelta(hours=2)).replace(second=0, microsecond=0)
    item = await svc.add_parsed(ParsedItem("task", "Gọi <khách>", due.astimezone(TZ), False, "none"))
    assert item.gcal_event_id == f"evt{item.id}"
    assert await svc.tick(due - timedelta(hours=1)) == []
    r = await svc.tick(due - timedelta(minutes=14))
    assert [x.kind for x in r] == ["pre"] and "&lt;khách&gt;" in r[0].text
    assert await svc.tick(due - timedelta(minutes=13)) == []
    assert [x.kind for x in await svc.tick(due)] == ["due"]
    assert await svc.tick(due + timedelta(minutes=10)) == []
    assert [x.kind for x in await svc.tick(due + timedelta(minutes=31))] == ["nag"]
    done = await svc.mark_done(item.id)
    assert done.status == "done"
    assert await svc.tick(due + timedelta(hours=2)) == []
    assert await svc.mark_done(item.id) is None  # bấm lại không lỗi


async def test_add_close_to_due_skips_pre(svc):
    due = utcnow() + timedelta(minutes=5)
    item = await svc.add_parsed(ParsedItem("task", "Gấp", due, False, "none"))
    assert item.pre_reminded


async def test_recurring_spawns_once(svc):
    due = utcnow() + timedelta(minutes=1)
    item = await svc.add_parsed(ParsedItem("task", "Tập thể dục", due, False, "daily"))
    await svc.tick(due + timedelta(seconds=1))
    await svc.tick(due + timedelta(seconds=31))
    pending = svc.db.pending_tasks_with_due()
    assert len(pending) == 2  # lần hiện tại (chưa xong) + ngày mai
    nxt = [p for p in pending if p.id != item.id][0]
    assert nxt.due_at == next_occurrence(item.due_at, "daily", TZ)
    assert nxt.gcal_event_id == item.gcal_event_id
    await svc.mark_done(item.id)
    assert len(svc.db.pending_tasks_with_due()) == 1  # không tạo thêm lần thứ 3


async def test_cancel_recurring_keeps_series_and_stop_ends_it(svc):
    due = (utcnow() + timedelta(hours=3)).replace(second=0, microsecond=0)
    item = await svc.add_parsed(ParsedItem("task", "Báo cáo", due, False, "weekly"))
    await svc.cancel(item.id)
    pending = svc.db.pending_tasks_with_due()
    assert len(pending) == 1 and pending[0].due_at == due + timedelta(weeks=1)
    await svc.stop_series(pending[0].id)
    assert svc.db.pending_tasks_with_due() == []
    assert ("delete", pending[0].id, True) in svc.gcal.calls


async def test_snooze(svc):
    due = utcnow() - timedelta(minutes=1)
    item = await svc.add_parsed(ParsedItem("task", "Uống thuốc", due, False, "none"))
    await svc.tick()
    s = await svc.snooze(item.id, 15)
    assert s.due_at > utcnow() + timedelta(minutes=14)
    assert not s.due_reminded and s.nag_count == 0 and s.pre_reminded


async def test_lists(svc):
    now_local = datetime.now(TZ)
    await svc.add_parsed(ParsedItem("idea", "Mở kênh YouTube", None, False, "none"))
    await svc.add_parsed(ParsedItem("task", "Việc không giờ", None, False, "none"))
    assert "Mở kênh YouTube" in svc.ideas_list()
    assert "Việc không giờ" in svc.upcoming_list()
    assert "Chào buổi sáng" in svc.morning_summary()
    assert svc.day_list(1).startswith("📭") or "Việc ngày mai" in svc.day_list(1)
    assert now_local  # tránh cảnh báo biến không dùng


def test_fix_database_url():
    from bot.db import check_database_url, fix_database_url
    host = "@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"
    secret = "ab@c#d/1"  # ký tự đặc biệt chưa mã hóa
    fixed = fix_database_url(' "postgres://postgres.ref:' + secret + host + '" ')
    assert fixed == "postgresql://postgres.ref:ab%40c%23d%2F1" + host
    assert fix_database_url(fixed) == fixed  # đã mã hóa thì giữ nguyên
    assert check_database_url(fixed) is None
    assert check_database_url("postgresql://u:[YOUR-" + "PASSWORD]" + host)
