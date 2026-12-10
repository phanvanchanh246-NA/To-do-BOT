"""Trả lời câu hỏi của người dùng về việc / lịch / tiến độ của chính họ.

- Có khóa Claude: gửi câu hỏi kèm dữ liệu việc (đã rút gọn) cho Claude trả lời tự nhiên.
- Không có khóa (hoặc Claude lỗi): tự tra cứu bằng quy tắc — hiểu phạm vi thời gian
  (hôm nay, mai, tuần này, thứ 6, 12/12...), quá hạn, ý tưởng, thống kê, và tìm theo từ khóa.
"""
import html
import logging
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import anthropic

from . import stats
from .categories import CATEGORIES
from .db import Item
from .reports import daily_report
from .rules import normalize
from .service import RECUR_LABEL, WEEKDAYS_SHORT, TodoService

log = logging.getLogger(__name__)

MAX_LEN = 3800  # Telegram giới hạn 4096 ký tự / tin
LIST_LIMIT = 15

ANSWER_PROMPT = """Bạn là trợ lý của một bot checklist công việc trên Telegram.
Trả lời câu hỏi của người dùng CHỈ dựa vào dữ liệu được cung cấp bên dưới (việc, ý tưởng, thống kê).

Cách trả lời:
- Tiếng Việt, ngắn gọn, thân thiện, đi thẳng vào điều người dùng hỏi.
- Văn bản thường: KHÔNG dùng Markdown (không **, không #), không HTML. Được dùng emoji và "•" cho danh sách.
- Mỗi việc nhắc tới: ghi giờ HH:MM và ngày ("hôm nay", "mai" hoặc "T6 12/12"), cuối dòng ghi mã /x<id>
  để người dùng bấm mở (ví dụ: "• 09:00 mai — Họp team /x12").
- Hỏi về tiến độ/hiệu suất: dùng số liệu thống kê, nêu 1 nhận xét và 1 gợi ý ngắn.
- Không có việc phù hợp thì nói rõ là không có. Tuyệt đối không bịa ra việc không có trong dữ liệu.
- Nếu người dùng muốn thêm/sửa: thêm việc thì nhắn việc kèm giờ (vd "mai 9h họp"); đánh dấu xong,
  hoãn, hủy thì bấm mã /x<id> của việc đó."""


class Assistant:
    def __init__(self, svc: TodoService, client: "anthropic.AsyncAnthropic | None", model: str):
        self.svc, self.client, self.model = svc, client, model
        self.db, self.tz = svc.db, svc.tz

    async def answer(self, question: str, now: datetime | None = None) -> str:
        """Trả về tin nhắn HTML (Telegram) trả lời câu hỏi."""
        now = now or datetime.now(self.tz)
        if self.client is not None:
            try:
                return await self._answer_claude(question, now)
            except Exception as e:  # mạng, khóa sai, quá tải... → vẫn trả lời bằng quy tắc
                log.warning("Claude không trả lời được (%s) — dùng tra cứu cơ bản", e)
        return answer_rules(self.svc, question, now)

    # ---------- Claude ----------
    async def _answer_claude(self, question: str, now: datetime) -> str:
        resp = await self.client.beta.messages.create(
            model=self.model,
            max_tokens=2000,
            system=ANSWER_PROMPT,
            messages=[{"role": "user", "content": f"{build_context(self.svc, now)}\n\nCâu hỏi: {question}"}],
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError("Claude từ chối")
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        if not text:
            raise RuntimeError("Claude không trả lời")
        text = re.sub(r"\*\*|__|^#+\s*", "", text, flags=re.M)  # phòng khi lỡ dùng Markdown
        return _clip(html.escape(text))


# ---------------------------------------------------------------- dữ liệu gửi Claude
def _ctx_line(svc: TodoService, it: Item, tz: ZoneInfo) -> str:
    parts = [f"/x{it.id}", "ý tưởng" if it.kind == "idea" else "việc", it.title]
    if it.due_at:
        local = it.due_at.astimezone(tz)
        parts.append(f"{WEEKDAYS_SHORT[local.weekday()]} {local:%d/%m/%Y}"
                     + ("" if it.all_day else f" {local:%H:%M}"))
    elif it.kind == "task":
        parts.append("chưa có giờ")
    parts.append({"pending": "chưa xong", "done": "đã xong", "cancelled": "đã hủy"}[it.status])
    if it.status == "done" and it.done_at:
        parts.append(f"xong lúc {it.done_at.astimezone(tz):%d/%m %H:%M}")
    parts.append(CATEGORIES.get(it.category, CATEGORIES["khac"])[0])
    if it.priority == "high":
        parts.append("ưu tiên cao")
    if it.recurrence in RECUR_LABEL:
        parts.append("lặp " + RECUR_LABEL[it.recurrence])
    if it.snooze_count:
        parts.append(f"đã hoãn {it.snooze_count} lần")
    return " | ".join(parts)


def build_context(svc: TodoService, now: datetime) -> str:
    db, tz = svc.db, svc.tz
    t0 = datetime.combine(now.date(), time(0, 0), tzinfo=tz)
    overdue = db.overdue(t0)
    recent = db.tasks_between(t0 - timedelta(days=14), t0 + timedelta(days=1))  # 14 ngày qua + hôm nay
    upcoming = db.tasks_between(t0 + timedelta(days=1), t0 + timedelta(days=60), include_done=False)
    undated = db.undated_tasks()
    ideas = db.ideas()[:40]
    s7 = stats.compute(db, tz, *stats.period(tz, 7), now)
    s30 = stats.compute(db, tz, *stats.period(tz, 30), now)

    def sm(s: stats.Stats) -> str:
        return (f"hoàn thành {stats.pct(s.total.rate)} ({s.total.done}/{s.total.evaluable} việc đến hạn), "
                f"đúng hạn {stats.pct(s.total.on_time_rate)}, bỏ lỡ {s.total.missed}, hoãn {s.snoozes} lần")

    cats = ", ".join(f"{CATEGORIES.get(k, CATEGORIES['khac'])[0]} {stats.pct(b.rate)}"
                     for k, b in s7.by_category.items() if b.evaluable)
    sec = [f"Bây giờ: {stats.WEEKDAYS[now.weekday()]}, {now:%d/%m/%Y %H:%M} (giờ Việt Nam).",
           f"Thống kê 7 ngày: {sm(s7)}." + (f" Theo nhóm: {cats}." if cats else ""),
           f"Thống kê 30 ngày: {sm(s30)}."]
    for title, items in (("VIỆC QUÁ HẠN (chưa xong)", overdue),
                         ("VIỆC 14 NGÀY QUA VÀ HÔM NAY", recent),
                         ("VIỆC SẮP TỚI (60 ngày)", upcoming),
                         ("VIỆC CHƯA CÓ GIỜ", undated),
                         ("Ý TƯỞNG", ideas)):
        sec.append(f"\n{title}:\n" + ("\n".join(_ctx_line(svc, i, tz) for i in items) or "(không có)"))
    return "\n".join(sec)


# ---------------------------------------------------------------- tra cứu bằng quy tắc
_WD = {"2": 0, "hai": 0, "3": 1, "ba": 1, "4": 2, "tu": 2, "5": 3, "nam": 3, "6": 4, "sau": 4, "7": 5, "bay": 5}
_STOP = set("""co con viec gi nao khong ko k chua nhung cac toi minh em anh chi tao ban la lam can phai hom nay mai
tuan sau thang xem cho biet liet ke danh sach lich khi bao gio may luc nhi vay the a oi bot ha hay duoc da xong ngay
thu cn chu nhat sang chieu trua dem kia mot qua han tre ve voi o di nhe y tuong hoan thanh nhieu het roi bay hai ba
tu nam ra sao nhu tien do hieu suat thong ke cao ket qua so sanh ti le ty le gan day dang can""".split())


def _scope(n: str, today: date) -> tuple[date, date, str] | None:
    """Phạm vi ngày người dùng hỏi: (từ ngày, đến ngày — không gồm, nhãn)."""
    one = lambda d, lab: (d, d + timedelta(days=1), lab)
    if re.search(r"\bhom qua\b", n):
        return one(today - timedelta(days=1), "hôm qua")
    if re.search(r"\b(ngay kia|ngay mot)\b|(?<!\w)mot(?!\w)", n):
        return one(today + timedelta(days=2), "ngày kia")
    if re.search(r"\b(ngay mai|sang mai|chieu mai|toi mai|mai)\b", n):
        return one(today + timedelta(days=1), "ngày mai")
    if re.search(r"\b(tuan sau|tuan toi)\b", n):
        mon = today + timedelta(days=7 - today.weekday())
        return mon, mon + timedelta(days=7), "tuần sau"
    if re.search(r"\btuan nay\b", n):
        return today, today + timedelta(days=7 - today.weekday()), "tuần này"
    if re.search(r"\bthang nay\b", n):
        nxt = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
        return today, nxt, "tháng này"
    m = re.search(r"\b(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?\b", n)
    if m:
        y = int(m.group(3)) if m.group(3) else today.year
        y += 2000 if y < 100 else 0
        try:
            d = date(y, int(m.group(2)), int(m.group(1)))
            return one(d, f"{d:%d/%m}")
        except ValueError:
            pass
    m = re.search(r"\bthu\s+(2|3|4|5|6|7|hai|ba|tu|nam|sau|bay)\b|\b(chu nhat|cn)\b", n)
    if m:
        wd = 6 if m.group(2) else _WD[m.group(1)]
        d = today + timedelta(days=(wd - today.weekday()) % 7)
        return one(d, f"{WEEKDAYS_SHORT[wd]} {d:%d/%m}")
    if re.search(r"\b(hom nay|toi nay|chieu nay|sang nay|trua nay|bay gio)\b", n):
        return one(today, "hôm nay")
    return None


_NAME_RE = re.compile(r"\b(?:chi|anh|em|co|ba|ong|ban|be|cau|chu|bac|thay|di|sep|khach)\s+(mai|ba|nam|tu|hai|sau|bay)\b")


def _keywords(n: str, original: str | None = None) -> list[str]:
    """Từ khóa để tìm việc. Từ nào người dùng gõ có dấu thì giữ dấu ("họp" ≠ "hợp"), không dấu thì so không dấu."""
    original = (original or n).lower()
    if len(original) != len(n):
        original = n
    names = {m.group(1) for m in _NAME_RE.finditer(n)}  # "chị Mai", "anh Nam" là tên người, không phải ngày
    out = []
    for m in re.finditer(r"\w+", n):
        w = m.group(0)
        if len(w) < 2 or w.isdigit() or re.fullmatch(r"\d+h?\d*", w) or (w in _STOP and w not in names):
            continue
        out.append(original[m.start():m.end()])
    return out


def _match(word: str, title: str) -> bool:
    plain = normalize(word) == word
    hay = normalize(title) if plain else title.lower()
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", hay) is not None


def _search(svc: TodoService, words: list[str], now: datetime) -> list[Item]:
    db, tz = svc.db, svc.tz
    t0 = datetime.combine(now.date(), time(0, 0), tzinfo=tz)
    pool = (db.overdue(t0) + db.tasks_between(t0, t0 + timedelta(days=90)) + db.undated_tasks() + db.ideas()
            + [i for i in db.tasks_between(t0 - timedelta(days=30), t0) if i.status == "done"])
    need = max(1, (len(words) + 1) // 2)
    scored, seen = [], set()
    for it in pool:
        if it.id in seen:
            continue
        seen.add(it.id)
        score = sum(1 for w in words if _match(w, it.title))
        if score >= need:
            scored.append((-score, it.status != "pending", it.due_at is None,
                           it.due_at or datetime.max.replace(tzinfo=tz), it))
    scored.sort(key=lambda x: x[:4])
    return [x[-1] for x in scored]


def _lines(svc: TodoService, items: list[Item], with_date: bool = True) -> list[str]:
    out = [svc.fmt_line(i, with_date) + (" ★" if i.priority == "high" and i.status == "pending" else "")
           for i in items[:LIST_LIMIT]]
    if len(items) > LIST_LIMIT:
        out.append(f"… và {len(items) - LIST_LIMIT} mục nữa (xem đầy đủ trên /web)")
    return out


def _stats_answer(svc: TodoService, n: str, now: datetime) -> str:
    db, tz = svc.db, svc.tz
    if re.search(r"\b(hom nay|nay)\b", n) and not re.search(r"\b(tuan|thang)\b", n):
        return daily_report(db, tz)[0]
    days = 30 if re.search(r"\bthang\b", n) else 7
    cur = stats.compute(db, tz, *stats.period(tz, days), now)
    prev = stats.compute(db, tz, *stats.period(tz, days, 1), now)
    t = cur.total
    lines = [f"📊 <b>Hiệu suất {days} ngày qua</b>"]
    if not t.evaluable:
        lines.append("Chưa có việc nào đến hạn trong khoảng này để đánh giá.")
        return "\n".join(lines)
    lines.append(f"✅ Hoàn thành: <b>{stats.pct(t.rate)}</b> ({t.done}/{t.evaluable} việc)")
    lines.append(f"⏰ Đúng hạn: <b>{stats.pct(t.on_time_rate)}</b> · bỏ lỡ {t.missed} · hoãn {cur.snoozes} lần")
    if prev.total.rate is not None:
        d = round((t.rate - prev.total.rate) * 100)
        lines.append(f"{'📈' if d >= 0 else '📉'} So với {days} ngày trước: "
                     + (f"{'+' if d > 0 else ''}{d} điểm" if d else "không đổi"))
    ins = stats.insights(db, tz, cur, prev, now)[:3]
    if ins:
        lines.append("")
        lines += [f"{i.icon} {html.escape(i.text)}" for i in ins]
    return "\n".join(lines)


def answer_rules(svc: TodoService, question: str, now: datetime) -> str:
    db, tz = svc.db, svc.tz
    q = question.replace("?", " ").strip()
    n = normalize(q)
    today = now.date()
    t0 = datetime.combine(today, time(0, 0), tzinfo=tz)

    if re.search(r"\b(thong ke|hieu suat|tien do|ti le|ty le|danh gia|ket qua|bao cao|phan tram)\b", n) or \
            re.search(r"\b(lam duoc|xong duoc|hoan thanh duoc|hoan thanh)\b.*\b(bao nhieu|may)\b", n) or \
            re.search(r"\b(bao nhieu|may)\b.*\b(xong|hoan thanh)\b", n):
        return _clip(_stats_answer(svc, n, now))

    if re.search(r"\by tuong\b", n):
        ideas = db.ideas()
        words = _keywords(n, q)
        if words:
            found = [i for i in _search(svc, words, now) if i.kind == "idea"]
            ideas = found or ideas
        if not ideas:
            return "💡 Chưa có ý tưởng nào. Nhắn \"ý tưởng: ...\" để lưu."
        return _clip(f"💡 <b>Ý tưởng</b> ({len(ideas)})\n"
                     + "\n".join(f"• {html.escape(i.title)}  /x{i.id}" for i in ideas[:LIST_LIMIT]))

    if re.search(r"\b(qua han|tre han|bi tre|ton dong|chua lam|bo lo)\b", n):
        over = db.overdue(t0)
        if not over:
            return "👍 Không có việc nào quá hạn."
        return _clip(f"⏰ <b>{len(over)} việc quá hạn</b>\n" + "\n".join(_lines(svc, over)))

    scope = _scope(_NAME_RE.sub(" ", n), today)
    words = _keywords(n, q)
    done_only = bool(re.search(r"\b(da xong|da lam|da hoan thanh|lam xong|lam duoc)\b", n))

    if words:
        found = _search(svc, words, now)
        if scope:
            s0 = datetime.combine(scope[0], time(0, 0), tzinfo=tz)
            s1 = datetime.combine(scope[1], time(0, 0), tzinfo=tz)
            found = [i for i in found if i.due_at and s0 <= i.due_at < s1]
        if found:
            head = f"🔎 Tìm thấy {len(found)} mục liên quan đến “{html.escape(' '.join(words))}”"
            return _clip(head + "\n" + "\n".join(_lines(svc, found)))
        if not scope:
            return (f"🔎 Không thấy việc nào liên quan đến “{html.escape(' '.join(words))}”.\n"
                    "Thử hỏi: \"hôm nay có việc gì?\", \"tuần này còn gì?\", \"việc nào quá hạn?\"")

    if scope:
        d0, d1, label = scope
        s0 = datetime.combine(d0, time(0, 0), tzinfo=tz)
        s1 = datetime.combine(d1, time(0, 0), tzinfo=tz)
        items = db.tasks_between(s0, s1)
        if done_only:
            items = [i for i in items if i.status == "done"]
        if d1 - d0 == timedelta(days=1):
            if not items:
                return f"📭 {'Chưa xong việc nào' if done_only else 'Không có việc nào'} {label}."
            done = sum(1 for i in items if i.status == "done")
            head = f"📋 <b>Việc {label}</b> ({done}/{len(items)} xong)"
            extra = ""
            if d0 == today:
                over = db.overdue(t0)
                if over and not done_only:
                    extra = f"\n\n⏰ Còn {len(over)} việc quá hạn:\n" + "\n".join(_lines(svc, over))
            return _clip(head + "\n" + "\n".join(_lines(svc, items, with_date=False)) + extra)
        if not items:
            return f"📭 Không có việc nào {label}."
        pending = [i for i in items if i.status == "pending"]
        head = f"📅 <b>Việc {label}</b> — còn {len(pending)}/{len(items)} việc"
        return _clip(head + "\n" + "\n".join(_lines(svc, items if done_only else pending or items)))

    # Câu hỏi chung chung ("còn việc gì?", "tôi phải làm gì?") → việc quá hạn + hôm nay + sắp tới
    over = db.overdue(t0)
    today_items = db.tasks_between(t0, t0 + timedelta(days=1), include_done=False)
    soon = db.tasks_between(t0 + timedelta(days=1), t0 + timedelta(days=7), include_done=False)
    undated = db.undated_tasks()
    if not (over or today_items or soon or undated):
        return "🎉 Bạn không còn việc nào trong 7 ngày tới. Nhắn việc kèm giờ để thêm nhé."
    parts = []
    if over:
        parts.append(f"⏰ <b>Quá hạn</b> ({len(over)})\n" + "\n".join(_lines(svc, over)))
    parts.append(f"📋 <b>Hôm nay</b> ({len(today_items)})\n"
                 + ("\n".join(_lines(svc, today_items, with_date=False)) or "Không còn việc nào 👍"))
    if soon:
        parts.append(f"📅 <b>6 ngày tới</b> ({len(soon)})\n" + "\n".join(_lines(svc, soon)))
    if undated:
        parts.append(f"📝 <b>Chưa có giờ</b> ({len(undated)})\n" + "\n".join(_lines(svc, undated, False)))
    return _clip("\n\n".join(parts))


def _clip(text: str) -> str:
    if len(text) <= MAX_LEN:
        return text
    cut = text[:MAX_LEN].rsplit("\n", 1)[0]
    return cut + "\n… (còn nữa, xem đầy đủ trên /web)"
