import asyncio
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from bot.db import DB
from bot import reports

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
FAKE_TOKEN = "123456:" + "FAKE" * 3


def test_load_config(monkeypatch, tmp_path):
    from bot.config import load_config
    monkeypatch.chdir(tmp_path)  # không đọc .env của máy
    for k, v in {"TELEGRAM_BOT_TOKEN": FAKE_TOKEN, "ALLOWED_USER_ID": " 42 ",
                 "DAILY_REPORT_TIME": "21h30", "DB_PATH": str(tmp_path / "x.db")}.items():
        monkeypatch.setenv(k, v)
    c = load_config()
    assert c.allowed_user_id == 42 and c.daily_report_time.replace(tzinfo=None) == time(21, 30)
    assert c.weekly_report_time.replace(tzinfo=None) == time(20, 0) and not c.use_claude
    monkeypatch.setenv("WEEKLY_REPORT_TIME", "tối")
    with pytest.raises(SystemExit, match="WEEKLY_REPORT_TIME"):
        load_config()


def test_daily_report_lists_leftovers():
    db = DB(":memory:")
    now = datetime.now(TZ)
    t0 = datetime.combine(now.date(), time(0, 0), tzinfo=TZ)
    a = db.add("task", "Xong rồi", t0 + timedelta(hours=1))
    db.update(a.id, status="done", done_at=t0 + timedelta(hours=1, minutes=5))
    db.add("task", "Còn <lại>", t0 + timedelta(hours=23))
    text, left = reports.daily_report(db, TZ)
    assert "1/2" in text and "Còn &lt;lại&gt;" in text and [i.title for i in left] == ["Còn <lại>"]


def test_weekly_report_without_ai_is_saved():
    db = DB(":memory:")
    now = datetime.now(TZ)
    for d in range(1, 6):
        it = db.add("task", f"Việc {d}", now - timedelta(days=d))
        if d % 2:
            db.update(it.id, status="done", done_at=now - timedelta(days=d) + timedelta(minutes=10))
    rep = asyncio.run(reports.weekly_report(db, TZ, None, "m"))
    assert not rep["by_ai"] and "Tổng quan" in rep["text"] and "60%" in rep["text"]
    assert reports.latest_weekly(db)["text"] == rep["text"]
    assert "Đánh giá tuần" in reports.weekly_message(rep)
