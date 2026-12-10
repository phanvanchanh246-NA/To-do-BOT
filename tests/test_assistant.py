import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from bot.assistant import Assistant, answer_rules, build_context
from bot.categories import extract_tags
from bot.db import DB
from bot.parser import convert
from bot.rules import is_question, parse_rules
from bot.service import TodoService
from tests.test_core import FakeCal

TZ = ZoneInfo("Asia/Ho_Chi_Minh")


@pytest.mark.parametrize("text", ["hôm nay có việc gì?", "hom nay co viec gi", "mai mấy giờ họp",
                                  "tuần này còn gì không", "việc nào quá hạn", "khi nào gặp chị Mai",
                                  "liệt kê ý tưởng", "tuần này làm được bao nhiêu", "chiều nay có lịch gì"])
def test_detects_questions(text):
    assert is_question(text) and parse_rules(text, datetime.now(TZ)).question


@pytest.mark.parametrize("text", ["mai 9h gọi khách hàng A", "nhắc tôi hỏi chị Mai về hợp đồng", "mua sữa",
                                  "gọi khách hàng xem có lấy hàng không", "ý tưởng: làm gì để tăng doanh thu",
                                  "tối nay học bài", "3h chiều thứ 6 họp team"])
def test_tasks_are_not_questions(text):
    assert not is_question(text) and parse_rules(text, datetime.now(TZ)).items


def test_gap_vs_gặp_priority():
    assert extract_tags("Gặp chị Mai")[2] == "normal"
    assert extract_tags("Làm báo cáo gấp")[2] == "high"


def test_claude_intent_question():
    r = convert({"items": [], "intent": "question", "reply": ""}, TZ)
    assert r.question and not r.items


@pytest.fixture
def svc():
    s = TodoService(DB(":memory:"), FakeCal(), TZ)
    now = datetime.now(TZ).replace(second=0, microsecond=0)
    t0 = now.replace(hour=0, minute=0)
    s.db.add("task", "Họp team dự án", t0 + timedelta(days=1, hours=9), category="cong_viec")
    s.db.add("task", "Gặp chị Mai bàn hợp đồng", t0 + timedelta(days=1, hours=15))
    s.db.add("task", "Gọi <khách>", t0 + timedelta(hours=23, minutes=30))
    s.db.add("task", "Nộp báo cáo", t0 - timedelta(hours=10))
    s.db.add("idea", "Mở quán cafe sách")
    return s


def ask(svc, q):
    return answer_rules(svc, q, datetime.now(TZ))


def test_rule_answers(svc):
    a = ask(svc, "hôm nay có việc gì?")
    assert "Gọi &lt;khách&gt;" in a and "quá hạn" in a and "Họp team" not in a
    assert "Họp team" in ask(svc, "mai có việc gì") and "Gặp chị Mai" in ask(svc, "mai có việc gì")
    a = ask(svc, "mai mấy giờ họp")  # "họp" có dấu không được khớp "hợp đồng"
    assert "Họp team" in a and "hợp đồng" not in a
    assert "Gặp chị Mai" in ask(svc, "khi nào gặp chị Mai?")
    assert "Nộp báo cáo" in ask(svc, "việc nào quá hạn?")
    assert "Mở quán cafe sách" in ask(svc, "liệt kê ý tưởng")
    assert "Hiệu suất" in ask(svc, "tuần này làm được bao nhiêu?")
    assert "Không thấy" in ask(svc, "khi nào đi nha sĩ?")


def test_context_and_fallback(svc):
    ctx = build_context(svc, datetime.now(TZ))
    assert "/x1 | việc | Họp team dự án" in ctx and "Mở quán cafe sách" in ctx

    class Broken:  # Claude lỗi → vẫn trả lời bằng quy tắc
        class beta:
            class messages:
                @staticmethod
                async def create(**kw):
                    raise RuntimeError("down")
    a = asyncio.run(Assistant(svc, Broken(), "m").answer("việc nào quá hạn?"))
    assert "Nộp báo cáo" in a
