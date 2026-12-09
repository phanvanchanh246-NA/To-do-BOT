from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from bot.categories import classify, extract_tags
from bot.db import DB
from bot import stats

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
NOW = datetime(2026, 12, 9, 20, 0, tzinfo=TZ)  # Thứ Tư 20:00


def at(day, h, m=0):
    return datetime(2026, 12, day, h, m, tzinfo=TZ)


def make(db, title, due, done_at=None, status=None, cat="cong_viec", prio="normal", all_day=False, snoozes=0):
    it = db.add("task", title, due, all_day, "none", cat, prio)
    fields = {}
    if done_at:
        fields.update(status="done", done_at=done_at)
    if status:
        fields["status"] = status
    if snoozes:
        fields.update(snooze_count=snoozes, due_at=due + timedelta(hours=snoozes))
    db.update(it.id, **fields)
    return db.get(it.id)


def test_outcomes_and_rates():
    db = DB(":memory:")
    make(db, "Đúng hạn", at(9, 9), done_at=at(9, 9, 30))                    # on_time (trong 60')
    make(db, "Trễ", at(9, 8), done_at=at(9, 11))                             # late 180'
    make(db, "Bỏ lỡ", at(9, 10))                                            # missed
    make(db, "Chưa tới", at(9, 22))                                         # upcoming
    make(db, "Cả ngày xong tối", at(9, 8), done_at=at(9, 19), all_day=True)  # on_time (trong ngày)
    make(db, "Đã hủy", at(9, 7), status="cancelled")
    make(db, "Hoãn nhiều", at(8, 15), done_at=at(8, 19), snoozes=3, cat="suc_khoe")  # late (hạn gốc 15h)
    s = stats.compute(db, TZ, NOW.date() - timedelta(days=6), NOW.date() + timedelta(days=1), NOW)
    t = s.total
    assert (t.on_time, t.late, t.missed, t.upcoming) == (2, 2, 1, 1)
    assert s.cancelled == 1
    assert t.rate == 4 / 5 and t.on_time_rate == 0.5
    assert s.avg_late_min == int((180 + 240) / 2)
    assert s.snoozes == 3 and s.most_snoozed[0][0].title == "Hoãn nhiều"
    assert s.by_category["suc_khoe"].late == 1
    assert s.by_part["Cả ngày"].on_time == 1 and s.by_part["Sáng"].evaluable == 3


def test_insights_detect_patterns():
    db = DB(":memory:")
    for d in range(3, 10):
        make(db, f"Sáng {d}", at(d, 9), done_at=at(d, 9, 10))             # sáng luôn đúng hạn
        make(db, f"Chiều {d}", at(d, 15))                                  # chiều luôn bỏ lỡ
    make(db, "Báo cáo", at(9, 16), snoozes=2, cat="tai_chinh")
    cur = stats.compute(db, TZ, at(3, 0).date(), NOW.date() + timedelta(days=1), NOW)
    prev = stats.compute(db, TZ, at(3, 0).date() - timedelta(days=7), at(3, 0).date(), NOW)
    texts = " | ".join(i.text for i in stats.insights(db, TZ, cur, prev, NOW))
    assert "buổi chiều hay bị trễ" in texts and "buổi sáng" in texts
    assert "“Báo cáo” đã bị hoãn 2 lần" in texts


def test_insights_empty():
    db = DB(":memory:")
    s = stats.compute(db, TZ, NOW.date(), NOW.date() + timedelta(days=1), NOW)
    assert "Chưa đủ dữ liệu" in stats.insights(db, TZ, s, s, NOW)[0].text


def test_focus_order():
    db = DB(":memory:")
    now = datetime.now(TZ)
    make(db, "Thường hôm nay", now + timedelta(minutes=30) if (now + timedelta(minutes=30)).date() == now.date()
         else now.replace(hour=23, minute=59))
    make(db, "Quá hạn", now - timedelta(days=1))
    make(db, "Gấp", now.replace(hour=23, minute=58), prio="high")
    assert [i.title for i in stats.focus(db, TZ)] == ["Gấp", "Quá hạn", "Thường hôm nay"]


def test_classify_and_tags():
    assert classify("Họp với khách hàng A") == "cong_viec"
    assert classify("Tập thể dục") == "suc_khoe"
    assert classify("Làm bài tập tiếng Anh") == "hoc_tap"
    assert classify("Đóng tiền điện") == "tai_chinh"
    assert classify("Đi chợ mua rau") == "ca_nhan"
    assert classify("Gọi cho mẹ") == "gia_dinh"
    assert classify("Viết blog") == "khac"
    assert extract_tags("Nộp hồ sơ ! #congviec") == ("Nộp hồ sơ", "cong_viec", "high")
    assert extract_tags("Mua quà gấp") == ("Mua quà gấp", None, "high")
    assert extract_tags("Chạy 5km #sk") == ("Chạy 5km", "suc_khoe", "normal")
    assert extract_tags("Thử #hashtag lạ") == ("Thử #hashtag lạ", None, "normal")
