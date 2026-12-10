"""Bộ hiểu câu tiếng Việt bằng quy tắc — dùng khi chưa có khóa Claude API (hoặc Claude lỗi).

Hiểu được (có dấu hoặc không dấu):
  giờ:   9h, 9h30, 9:30, 9 giờ, 9g, 9h rưỡi, 2h chiều, 8h tối, sáng/trưa/chiều/tối (không kèm giờ)
  ngày:  hôm nay, nay, mai, ngày mai, mốt, ngày kia, thứ 2..thứ 7, chủ nhật/CN, tuần sau, 15/12, 15/12/2027
  tương đối: 30 phút nữa, 2 tiếng nữa
  lặp:   mỗi ngày/hằng ngày, thứ 2 đến thứ 6/ngày thường, mỗi tuần, mỗi tháng
  ý tưởng: bắt đầu bằng "ý tưởng", "idea", "note", "ghi chú"
"""
import re
import unicodedata
from datetime import date, datetime, time, timedelta

from .parser import ParsedItem, ParseResult


def _strip_char(c: str) -> str:
    if c in "đĐ":
        return "d"
    base = unicodedata.normalize("NFD", c)[0]
    return base.lower()


def normalize(s: str) -> str:
    """Bỏ dấu, viết thường; giữ nguyên độ dài để vị trí khớp với câu gốc."""
    return "".join(_strip_char(c) for c in s)


B = r"(?<![\w])"   # đầu từ
E = r"(?![\w])"    # cuối từ

IDEA_RE = re.compile(r"^\s*(y tuong|idea|note|ghi chu)\s*[:\-]?\s*")
GREETING_RE = re.compile(r"^\s*(xin chao|chao|hello|hi|alo|hey)\b.{0,15}$")

REL_RE = re.compile(B + r"(\d+)\s*(phut|p|tieng|gio|h)\s*(nua|sau)" + E)
TIME_RE = re.compile(
    B + r"(?:luc\s+)?(\d{1,2})\s*(?:h|g|gio|:)\s*(\d{1,2}|ruoi)?\s*(?:phut|p)?"
    r"(?:\s+(sang|trua|chieu|toi|dem)(?:\s+(nay|mai))?)?" + E)
TIME_CORE_RE = re.compile(r"(?:luc\s+)?(\d{1,2})\s*(?:h|g|gio|:)\s*(\d{1,2}|ruoi)?\s*(?:phut|p)?" + E)
PART_RE = re.compile(B + r"(?:buoi\s+)?(sang|trua|chieu|toi|dem)(?:\s+(nay|mai))?" + E)
RECUR_RE = re.compile(
    B + r"(?:(moi|hang)\s+ngay|(?:tu\s+)?thu\s*(?:2|hai)\s*(?:den|toi|-)\s*thu\s*(?:6|sau)"
    r"|ngay\s+thuong|cac\s+ngay\s+trong\s+tuan|(moi|hang)\s+tuan|(moi|hang)\s+thang)" + E)
WEEKDAY_RE = re.compile(
    B + r"(?:(tuan\s+(?:sau|toi))\s+)?(?:thu\s*(2|3|4|5|6|7|hai|ba|tu|nam|sau|bay)|(chu\s+nhat|cn))"
    r"(?:\s+(tuan\s+(?:sau|toi)))?" + E)
DAYWORD_RE = re.compile(B + r"(hom\s+nay|ngay\s+mai|ngay\s+kia|ngay\s+mot|mai|mot)" + E)
DMY_RE = re.compile(B + r"(?:ngay\s+)?(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?" + E)

WEEKDAY_NUM = {"2": 0, "hai": 0, "3": 1, "ba": 1, "4": 2, "tu": 2, "5": 3, "nam": 3,
               "6": 4, "sau": 4, "7": 5, "bay": 5}
# Dạng có dấu đúng của các từ dễ trùng khi bỏ dấu (tối/tôi, sáng/sang, mốt/một, đêm/đem)
ACCENTED = {"sang": "sáng", "trua": "trưa", "chieu": "chiều", "toi": "tối", "dem": "đêm", "mot": "mốt"}
HONORIFICS = {"chi", "anh", "em", "co", "ba", "ong", "ban", "be", "cau", "di", "chu", "bac", "thay", "con"}
PART_HOUR = {"sang": 8, "trua": 12, "chieu": 15, "toi": 20, "dem": 22}
FILLER_START_RE = re.compile(r"^(?:[\s,\-:]|(?:vao luc|luc|vao)(?![\w]))+")
FILLER_END_RE = re.compile(r"(?:[\s,\-:.]|(?<![\w])(?:vao luc|luc|vao))+$")


def _accent_ok(original: str, m: re.Match, group: int) -> bool:
    """Gõ có dấu thì phải đúng dấu (tối ≠ tôi); gõ không dấu thì chấp nhận."""
    seg = original[m.start(group):m.end(group)].lower()
    word = normalize(seg)
    if seg == word:  # không dấu
        return True
    return seg == ACCENTED.get(word, seg)


def _recurrence(m: re.Match) -> str:
    t = m.group(0)
    if "ngay" in t and ("moi" in t or "hang" in t) and "thuong" not in t and "tuan" not in t:
        return "daily"
    if "tuan" in t and "trong" not in t:
        return "weekly"
    if "thang" in t:
        return "monthly"
    return "weekdays"


def parse_line(line: str, now: datetime) -> ParsedItem | None:
    tz = now.tzinfo
    original = line.strip()
    if not original:
        return None
    n = normalize(original)
    spans: list[tuple[int, int]] = []

    def take(m: re.Match) -> None:
        spans.append(m.span())

    def free(m: re.Match) -> bool:
        a, b = m.span()
        return all(b <= x or a >= y for x, y in spans)

    def first(rx: re.Pattern) -> re.Match | None:
        return next((m for m in rx.finditer(n) if free(m)), None)

    # Ý tưởng
    m = IDEA_RE.match(n)
    if m:
        title = original[m.end():].strip() or original
        return ParsedItem("idea", title[:1].upper() + title[1:], None, False, "none")

    due: datetime | None = None
    all_day = False
    recurrence = "none"

    # "30 phút nữa", "2 tiếng nữa"
    m = first(REL_RE)
    if m:
        take(m)
        qty = int(m.group(1))
        unit = m.group(2)
        delta = timedelta(minutes=qty) if unit in ("phut", "p") else timedelta(hours=qty)
        due = (now + delta).replace(second=0, microsecond=0)

    m = first(RECUR_RE)
    if m:
        take(m)
        recurrence = _recurrence(m)

    # Giờ
    hour = minute = None
    part_day = None  # "nay" / "mai" đi sau buổi trong ngày
    m = first(TIME_RE)
    if m and due is None:
        h, mi, part = int(m.group(1)), m.group(2), m.group(3)
        if part and not _accent_ok(original, m, 3):  # "9h tôi đi..." — "tôi" không phải "tối"
            m = TIME_CORE_RE.match(n, m.start())
            part = None
        mi = 30 if mi == "ruoi" else int(mi or 0)
        if h <= 23 and mi <= 59:
            take(m)
            if part in ("chieu", "toi", "dem") and h < 12:
                h += 12
            elif part == "trua" and h < 11:
                h += 12
            hour, minute = h, mi
            if part:
                part_day = m.group(4)
    m = None
    for cand in PART_RE.finditer(n):
        if not free(cand) or not _accent_ok(original, cand, 1):
            continue
        typed_plain = original[cand.start(1):cand.end(1)].lower() == cand.group(1)
        after_buoi = n[cand.start():cand.start(1)].strip() == "buoi"
        # Không dấu & đứng một mình ("toi", "sang") quá dễ nhầm: cần "buổi" trước hoặc "nay/mai" sau
        if typed_plain and not (cand.group(2) or after_buoi):
            continue
        m = cand
        break
    if m:
        take(m)
        if hour is None and due is None:
            hour, minute = PART_HOUR[m.group(1)], 0
        part_day = part_day or m.group(2)

    # Ngày
    day: date | None = None
    m = first(DMY_RE)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        year = (int(y) + 2000 if len(y) == 2 else int(y)) if y else now.year
        try:
            day = date(year, mo, d)
            take(m)
            if not y and day < now.date():
                day = date(year + 1, mo, d)
        except ValueError:
            day = None
    if day is None:
        m = first(WEEKDAY_RE)
        if m:
            take(m)
            target = 6 if m.group(3) else WEEKDAY_NUM[m.group(2)]
            if m.group(1) or m.group(4):  # tuần sau
                monday_next = now.date() - timedelta(days=now.weekday()) + timedelta(weeks=1)
                day = monday_next + timedelta(days=target)
            else:
                ahead = (target - now.weekday()) % 7
                day = now.date() + timedelta(days=ahead)
                if ahead == 0 and (hour is None or time(hour, minute) <= now.time()):
                    day += timedelta(days=7)
    if day is None:
        m = None
        for cand in DAYWORD_RE.finditer(n):
            if not free(cand):
                continue
            w = cand.group(1)
            prev = n[:cand.start()].split()[-1:] or [""]
            if w == "mai" and prev[0] in HONORIFICS:  # "chị Mai" là tên người
                continue
            if w == "mot" and not _accent_ok(original, cand, 1):  # "một" ≠ "mốt"
                continue
            if w == "mot" and original[cand.start():cand.end()].lower() == "mot":
                continue  # không dấu: không phân biệt được một/mốt
            m = cand
            break
        if m:
            take(m)
            w = m.group(1)
            offset = {"hom nay": 0, "ngay mai": 1, "mai": 1}.get(w, 2)
            day = now.date() + timedelta(days=offset)
    if day is None and part_day:
        day = now.date() + timedelta(days=1 if part_day == "mai" else 0)

    if due is None:
        if day is not None and hour is not None:
            due = datetime.combine(day, time(hour, minute), tzinfo=tz)
        elif day is not None:
            due = datetime.combine(day, time(8, 0), tzinfo=tz)
            all_day = True
        elif hour is not None:
            due = datetime.combine(now.date(), time(hour, minute), tzinfo=tz)
            if due <= now:
                due += timedelta(days=1)
        elif recurrence != "none":
            due = datetime.combine(now.date(), time(8, 0), tzinfo=tz)
            all_day = True
            if recurrence == "weekdays":
                while due.weekday() >= 5:
                    due += timedelta(days=1)

    # Việc lặp "T2–T6" không bắt đầu vào cuối tuần; lần đầu không được ở quá khứ
    if due is not None and recurrence == "weekdays":
        while due.weekday() >= 5:
            due += timedelta(days=1)
    if due is not None and recurrence != "none" and not all_day and due <= now:
        due += timedelta(days=1)
        while recurrence == "weekdays" and due.weekday() >= 5:
            due += timedelta(days=1)

    # Tiêu đề = câu gốc bỏ phần thời gian
    keep = [c if all(not (a <= i < b) for a, b in spans) else " " for i, c in enumerate(original)]
    title = re.sub(r"\s+", " ", "".join(keep)).strip()
    for rx in (FILLER_START_RE, FILLER_END_RE):
        m2 = rx.search(normalize(title))
        if m2:
            title = (title[:m2.start()] + title[m2.end():]).strip()
    if not title:
        title = original
    title = title[:1].upper() + title[1:]
    return ParsedItem("task", title, due, all_day, recurrence)


HELP_REPLY = ("Chào bạn! Nhắn việc cần làm kèm thời gian, ví dụ \"mai 9h gọi khách A\", "
              "hoặc \"ý tưởng: ...\" để lưu ý tưởng. Muốn xem việc thì hỏi, ví dụ "
              "\"hôm nay có việc gì?\", \"tuần này còn gì?\". Gõ /start để xem hướng dẫn.")


# ---------- nhận biết câu hỏi (khi không có Claude) ----------
_Q_START = re.compile(
    r"^(?:(?:cho\s+)?(?:toi|minh|em|tao)\s+)?(?:"
    r"co\s+(?:viec|gi|lich|hen|hop|y tuong)|con\s+(?:viec|gi|bao nhieu|may)|viec\s+gi|nhung\s+viec|cac\s+viec|"
    r"liet\s+ke|danh\s+sach|(?:cho\s+\w+\s+)?xem|thong\s+ke|bao\s+cao|tien\s+do|hieu\s+suat|"
    r"khi\s+nao|bao\s+gio|may\s+gio|luc\s+may|luc\s+nao|lich\s+(?:hom|ngay|mai|tuan|thang|cua)|"
    r"(?:hom\s+nay|ngay\s+mai|mai|mot|ngay\s+kia|tuan\s+nay|tuan\s+sau|tuan\s+toi|thang\s+nay|"
    r"thu\s+\w+|chu\s+nhat|cn|toi\s+nay|chieu\s+nay|sang\s+mai)\s+(?:co|con|lam|phai|can)\s+(?:gi|viec|nhung|bao|may|lich|hop)|"
    r"(?:viec|y tuong)\s+nao|qua\s+han|da\s+(?:xong|lam|hoan thanh)\s+(?:gi|bao|nhung|duoc|may))")
_Q_ANY = re.compile(r"(?<![\w])(?:bao nhieu|may gio|luc nao|khi nao|bao gio|lam gi|viec gi|nhung gi|the nao|ra sao|nhu the nao)(?![\w])")
_Q_END = re.compile(r"(?<![\w])(?:khong|ko|k|chua|nhi|vay|nhe ban|ha)\s*$")
_Q_SCOPE = re.compile(r"^(?:hom nay|ngay mai|mai|mot|tuan nay|tuan sau|toi nay|chieu nay|thu \w+|cn|chu nhat|toi|minh|co)\b")


def is_question(text: str) -> bool:
    """Đoán người dùng đang HỎI (về việc/lịch/tiến độ) chứ không phải nhắn việc mới."""
    t = text.strip()
    if not t or "\n" in t:
        return False
    n = normalize(t).rstrip(" .!")
    if IDEA_RE.match(n):
        return False
    if t.rstrip().endswith("?"):
        return True
    n = n.rstrip("?").strip()
    return bool(_Q_START.match(n) or _Q_ANY.search(n) or (_Q_END.search(n) and _Q_SCOPE.match(n)))


def parse_rules(text: str, now: datetime) -> ParseResult:
    if GREETING_RE.match(normalize(text.strip())):
        return ParseResult([], HELP_REPLY)
    if is_question(text):
        return ParseResult([], "", question=True)
    items = [p for line in text.splitlines() if (p := parse_line(line, now))]
    return ParseResult(items, "" if items else HELP_REPLY)
