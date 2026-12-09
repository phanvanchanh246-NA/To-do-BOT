from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from bot.rules import parse_rules

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
NOW = datetime(2026, 12, 9, 10, 0, tzinfo=TZ)  # Thứ Tư 09/12/2026, 10:00


def one(text):
    r = parse_rules(text, NOW)
    assert len(r.items) == 1, r
    return r.items[0]


def dt(d, h, m=0):
    return datetime(2026, 12, d, h, m, tzinfo=TZ)


@pytest.mark.parametrize("text, title, due, all_day, rec", [
    ("mai 9h gọi khách hàng A", "Gọi khách hàng A", dt(10, 9), False, "none"),
    ("mai 9h goi khach hang A", "Goi khach hang A", dt(10, 9), False, "none"),
    ("3h chiều thứ 6 họp team", "Họp team", dt(11, 15), False, "none"),
    ("họp team lúc 15:30 thứ 6", "Họp team", dt(11, 15, 30), False, "none"),
    ("8h tối nay xem phim", "Xem phim", dt(9, 20), False, "none"),
    ("9h30 sáng mai nộp báo cáo", "Nộp báo cáo", dt(10, 9, 30), False, "none"),
    ("2h rưỡi chiều đi ngân hàng", "Đi ngân hàng", dt(9, 14, 30), False, "none"),
    ("thứ 7 đi siêu thị", "Đi siêu thị", dt(12, 8), True, "none"),
    ("chủ nhật dọn nhà", "Dọn nhà", dt(13, 8), True, "none"),
    ("thứ 4 tuần sau 10h khám răng", "Khám răng", dt(16, 10), False, "none"),
    ("15/12 sinh nhật mẹ", "Sinh nhật mẹ", dt(15, 8), True, "none"),
    ("ngày kia 7h đón con", "Đón con", dt(11, 7), False, "none"),
    ("9h gửi email", "Gửi email", dt(10, 9), False, "none"),          # 9h đã qua → mai
    ("tập thể dục 6h sáng mỗi ngày", "Tập thể dục", dt(10, 6), False, "daily"),
    ("họp giao ban 8h thứ 2 hằng tuần", "Họp giao ban", dt(14, 8), False, "weekly"),
    ("chấm công 8h từ thứ 2 đến thứ 6", "Chấm công", dt(10, 8), False, "weekdays"),
    ("đóng tiền nhà ngày 15/12 mỗi tháng", "Đóng tiền nhà", dt(15, 8), True, "monthly"),
    ("mua sữa", "Mua sữa", None, False, "none"),
])
def test_tasks(text, title, due, all_day, rec):
    p = one(text)
    assert (p.kind, p.title, p.due_local, p.all_day, p.recurrence) == ("task", title, due, all_day, rec)


def test_relative():
    assert one("30 phút nữa uống nước").due_local == dt(9, 10, 30)
    p = one("2 tiếng nữa gọi lại cho anh Nam")
    assert p.due_local == dt(9, 12) and p.title == "Gọi lại cho anh Nam"


def test_idea():
    p = one("ý tưởng: làm video review sản phẩm")
    assert (p.kind, p.title, p.due_local) == ("idea", "Làm video review sản phẩm", None)
    assert one("Y tuong mo quan cafe").kind == "idea"


def test_multi_line_and_greeting():
    r = parse_rules("mai 9h họp\nmua sữa\n\ný tưởng: viết blog", NOW)
    assert [i.kind for i in r.items] == ["task", "task", "idea"]
    g = parse_rules("chào bot", NOW)
    assert g.items == [] and g.reply


@pytest.mark.parametrize("text, title, due, all_day", [
    ("gọi chị Mai", "Gọi chị Mai", None, False),                 # Mai là tên người
    ("mai 9h gọi chị Mai", "Gọi chị Mai", dt(10, 9), False),
    ("tôi cần mua một cái bàn", "Tôi cần mua một cái bàn", None, False),  # tôi ≠ tối, một ≠ mốt
    ("làm cái này", "Làm cái này", None, False),                 # này ≠ nay
    ("9h tôi đi chợ", "Tôi đi chợ", dt(10, 9), False),           # 9h sáng, không phải 21h
    ("mốt đi Đà Lạt", "Đi Đà Lạt", dt(11, 8), True),
    ("tối mai ăn tiệc", "Ăn tiệc", dt(10, 20), False),
    ("toi mai an tiec", "An tiec", dt(10, 20), False),
    ("buổi chiều gặp đối tác", "Gặp đối tác", dt(9, 15), False),
    ("chuyển sang tuần", "Chuyển sang tuần", None, False),       # sang ≠ sáng
])
def test_ambiguous_words(text, title, due, all_day):
    p = one(text)
    assert (p.title, p.due_local, p.all_day) == (title, due, all_day)


async def test_message_parser_without_key_and_fallback():
    from bot.parser import MessageParser, ParseError
    no_key = MessageParser("claude-opus-5-5", TZ, use_claude=False)
    r = await no_key.parse("mai 9h họp", NOW)
    assert r.items[0].due_local == dt(10, 9) and no_key.mode.startswith("cơ bản")

    broken = MessageParser.__new__(MessageParser)
    broken.client, broken.model, broken.tz = object(), "x", TZ

    async def fail(*a, **k):
        raise ParseError("ANTHROPIC_API_KEY không hợp lệ")
    broken._parse_claude = fail
    r = await broken.parse("mai 9h họp", NOW)
    assert r.items[0].title == "Họp"
