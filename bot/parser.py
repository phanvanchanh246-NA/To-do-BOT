"""Dùng Claude để hiểu câu nhập tự nhiên tiếng Việt thành công việc / ý tưởng."""
import json
import logging
from dataclasses import dataclass
from datetime import datetime, date, time
from zoneinfo import ZoneInfo

import anthropic

from .categories import CATEGORIES
from .schedule import RECURRENCES

log = logging.getLogger(__name__)

WEEKDAYS_VI = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ nhật"]

SYSTEM_PROMPT = """Bạn là bộ phân tích tin nhắn cho một bot checklist công việc trên Telegram.
Người dùng nhắn tiếng Việt (có thể không dấu, viết tắt). Hãy tách tin nhắn thành các mục:

- "task": việc cần làm. Nếu có ngày/giờ thì điền date (YYYY-MM-DD) và time (HH:MM, 24h).
  Có ngày mà không có giờ thì để time rỗng. Không có ngày/giờ thì để cả hai rỗng.
- "idea": ý tưởng, ghi chú để dành, không cần làm vào giờ cụ thể
  (thường bắt đầu bằng "ý tưởng", "idea", "note", "ghi chú", hoặc là một suy nghĩ chứ không phải việc).

Quy tắc thời gian (dựa trên thời điểm hiện tại được cung cấp):
- "mai" = ngày mai, "mốt"/"ngày kia" = 2 ngày nữa, "tuần sau" + thứ = thứ đó của tuần sau.
- "9h", "9g", "9 giờ" = 09:00; "9h30" = 09:30; "2h chiều" = 14:00; "8h tối" = 20:00; "trưa" = 12:00.
- Chỉ có giờ mà không có ngày: nếu giờ đó hôm nay chưa qua thì là hôm nay, nếu đã qua thì là ngày mai.
- "thứ 2".."thứ 7", "CN": lấy ngày gần nhất sắp tới (không phải hôm nay nếu giờ đã qua).
- Lặp lại: "mỗi ngày/hằng ngày" = daily, "các ngày trong tuần/thứ 2 đến thứ 6" = weekdays,
  "mỗi tuần/hằng tuần" (+thứ) = weekly, "mỗi tháng/hằng tháng" = monthly; còn lại none.
  Việc lặp mà không nói ngày bắt đầu thì bắt đầu từ lần gần nhất sắp tới.

title: ngắn gọn, giữ nguyên ý người dùng, bỏ phần thời gian, bỏ thẻ #nhóm và dấu "!", viết hoa chữ đầu.
category: cong_viec (công việc, khách hàng, họp, báo cáo), ca_nhan (việc riêng, mua sắm, nhà cửa),
  suc_khoe (tập luyện, thuốc, khám), hoc_tap (học, đọc sách, thi), tai_chinh (tiền, hóa đơn, ngân hàng),
  gia_dinh (bố mẹ, vợ chồng, con cái), khac (không rõ). Có thẻ #congviec/#suckhoe… thì theo thẻ.
priority: high nếu có "!", "gấp", "khẩn", "quan trọng", "ưu tiên"; còn lại normal.
intent:
- "add": tin nhắn là việc cần làm / ý tưởng cần lưu (mặc định).
- "question": người dùng HỎI về việc, lịch, tiến độ của họ — ví dụ "hôm nay có việc gì",
  "mai mấy giờ họp", "tuần này còn gì", "việc nào quá hạn", "tôi làm được bao nhiêu rồi",
  "khi nào gặp chị Mai", "liệt kê ý tưởng". Khi đó items rỗng, reply rỗng (bot sẽ tra dữ liệu để trả lời).
  Lưu ý: "nhắc tôi hỏi chị Mai về hợp đồng" là việc cần làm (add), không phải câu hỏi.
- "chat": chào hỏi, cảm ơn, nói chuyện khác. items rỗng, viết reply ngắn, thân thiện bằng tiếng Việt
  gợi ý cách dùng (nhắn việc kèm giờ, hoặc hỏi "hôm nay có việc gì?").
Với "add" thì reply để rỗng."""

SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["task", "idea"]},
                    "title": {"type": "string"},
                    "date": {"type": "string", "description": "YYYY-MM-DD hoặc rỗng"},
                    "time": {"type": "string", "description": "HH:MM hoặc rỗng"},
                    "recurrence": {"type": "string", "enum": list(RECURRENCES)},
                    "category": {"type": "string", "enum": list(CATEGORIES)},
                    "priority": {"type": "string", "enum": ["high", "normal"]},
                },
                "required": ["kind", "title", "date", "time", "recurrence", "category", "priority"],
                "additionalProperties": False,
            },
        },
        "intent": {"type": "string", "enum": ["add", "question", "chat"]},
        "reply": {"type": "string"},
    },
    "required": ["items", "intent", "reply"],
    "additionalProperties": False,
}


@dataclass
class ParsedItem:
    kind: str
    title: str
    due_local: datetime | None  # có tzinfo
    all_day: bool
    recurrence: str
    category: str | None = None   # None = để bot tự đoán
    priority: str = "normal"


@dataclass
class ParseResult:
    items: list[ParsedItem]
    reply: str
    question: bool = False  # người dùng đang HỎI về việc của mình (không thêm việc mới)


class ParseError(Exception):
    pass


def build_user_message(text: str, now_local: datetime) -> str:
    return (f"Thời điểm hiện tại: {WEEKDAYS_VI[now_local.weekday()]}, "
            f"{now_local:%Y-%m-%d %H:%M} (giờ Việt Nam).\n\nTin nhắn:\n{text}")


def convert(data: dict, tz: ZoneInfo) -> ParseResult:
    """Chuyển JSON Claude trả về thành ParseResult (tách riêng để test)."""
    items = []
    for raw in data.get("items", []):
        title = raw["title"].strip()
        if not title:
            continue
        kind = raw["kind"]
        due, all_day = None, False
        recurrence = raw.get("recurrence", "none")
        if kind == "task" and raw.get("date"):
            d = date.fromisoformat(raw["date"])
            if raw.get("time"):
                hh, mm = raw["time"].split(":")[:2]
                due = datetime.combine(d, time(int(hh), int(mm)), tzinfo=tz)
            else:
                due = datetime.combine(d, time(8, 0), tzinfo=tz)  # việc cả ngày: mốc 8h sáng
                all_day = True
        if kind == "idea" or due is None:
            recurrence = "none"  # lặp lại cần có ngày bắt đầu
        cat = raw.get("category")
        items.append(ParsedItem(kind, title, due, all_day, recurrence,
                                cat if cat in CATEGORIES else None,
                                "high" if raw.get("priority") == "high" else "normal"))
    if data.get("intent") == "question":
        return ParseResult([], "", question=True)
    return ParseResult(items, data.get("reply", "").strip())


class MessageParser:
    """Có khóa Claude: dùng Claude (hiểu câu tốt nhất), lỗi thì tự chuyển sang quy tắc.
    Không có khóa: dùng bộ quy tắc trong rules.py."""

    def __init__(self, model: str, tz: ZoneInfo, use_claude: bool = True):
        self.client = anthropic.AsyncAnthropic() if use_claude else None
        self.model = model
        self.tz = tz

    @property
    def mode(self) -> str:
        return "Claude AI" if self.client else "cơ bản (quy tắc)"

    async def parse(self, text: str, now_local: datetime) -> ParseResult:
        from .rules import parse_rules  # import muộn để tránh vòng lặp import
        if self.client is None:
            return parse_rules(text, now_local)
        try:
            return await self._parse_claude(text, now_local)
        except ParseError as e:
            log.warning("Claude không dùng được (%s) — chuyển sang bộ quy tắc", e)
            return parse_rules(text, now_local)

    async def _parse_claude(self, text: str, now_local: datetime) -> ParseResult:
        try:
            resp = await self.client.beta.messages.create(
                model=self.model,
                max_tokens=4000,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": build_user_message(text, now_local)}],
                output_config={"effort": "low",
                               "format": {"type": "json_schema", "schema": SCHEMA}},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.APIConnectionError as e:
            raise ParseError("Không kết nối được Claude API") from e
        except anthropic.RateLimitError as e:
            raise ParseError("Claude API đang quá tải") from e
        except anthropic.AuthenticationError as e:
            raise ParseError("ANTHROPIC_API_KEY không hợp lệ") from e
        except anthropic.APIStatusError as e:
            raise ParseError(f"Claude API lỗi ({e.status_code})") from e

        if resp.stop_reason == "refusal":
            raise ParseError("Claude từ chối xử lý tin nhắn này")
        if resp.stop_reason == "max_tokens":
            raise ParseError("Tin nhắn quá dài")
        text_out = next((b.text for b in resp.content if b.type == "text"), None)
        if not text_out:
            raise ParseError("Claude không trả về kết quả")
        try:
            return convert(json.loads(text_out), self.tz)
        except (ValueError, KeyError) as e:
            raise ParseError("Kết quả Claude không đọc được") from e
