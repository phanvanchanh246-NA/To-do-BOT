"""Nghiệp vụ chính: thêm, hoàn thành, hoãn, hủy, nhắc việc và soạn tóm tắt.

Không phụ thuộc Telegram để dễ test.
"""
import html
from dataclasses import dataclass
from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo

from .db import DB, Item, utcnow
from .categories import CATEGORIES, classify, extract_tags
from .gcal import GoogleCalendar
from .parser import ParsedItem
from .schedule import next_occurrence, reminder_due

RECUR_LABEL = {"daily": "mỗi ngày", "weekdays": "T2–T6", "weekly": "mỗi tuần", "monthly": "mỗi tháng"}
WEEKDAYS_SHORT = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]


@dataclass
class Reminder:
    item: Item
    kind: str  # pre | due | nag
    text: str


class TodoService:
    def __init__(self, db: DB, gcal: GoogleCalendar, tz: ZoneInfo,
                 before_min: int = 15, nag_interval_min: int = 30, nag_max: int = 3):
        self.db, self.gcal, self.tz = db, gcal, tz
        self.before_min, self.nag_interval_min, self.nag_max = before_min, nag_interval_min, nag_max

    # ---------- định dạng ----------
    def fmt_when(self, item: Item, with_date: bool = True) -> str:
        if item.due_at is None:
            return ""
        local = item.due_at.astimezone(self.tz)
        today = datetime.now(self.tz).date()
        if local.date() == today:
            day = "hôm nay"
        elif local.date() == today + timedelta(days=1):
            day = "mai"
        else:
            day = f"{WEEKDAYS_SHORT[local.weekday()]} {local:%d/%m}"
        hour = "cả ngày" if item.all_day else f"{local:%H:%M}"
        s = f"{hour} {day}" if with_date else hour
        if item.recurrence in RECUR_LABEL:
            s += f" 🔁 {RECUR_LABEL[item.recurrence]}"
        return s

    def fmt_line(self, item: Item, with_date: bool = False) -> str:
        box = "✅" if item.status == "done" else "⬜"
        when = self.fmt_when(item, with_date)
        return f"{box} {when + ' — ' if when else ''}{html.escape(item.title)}  /x{item.id}"

    # ---------- thêm ----------
    async def add_parsed(self, p: ParsedItem) -> Item:
        title, tag_cat, prio = extract_tags(p.title)
        title = title or p.title
        title = title[:1].upper() + title[1:]
        category = tag_cat or p.category or classify(title)
        priority = "high" if "high" in (prio, p.priority) else "normal"
        item = self.db.add(p.kind, title, p.due_local, p.all_day, p.recurrence, category, priority)
        # Đã quá giờ nhắc trước thì coi như đã nhắc trước, tránh nhắc 2 lần liền nhau
        if item.due_at and utcnow() >= item.due_at - timedelta(minutes=self.before_min):
            self.db.update(item.id, pre_reminded=True)
        if item.kind == "task" and item.due_at:
            event_id = await self.gcal.create(item)
            if event_id:
                self.db.update(item.id, gcal_event_id=event_id)
        return self.db.get(item.id)

    # ---------- thao tác ----------
    async def _ensure_next(self, item: Item) -> Item | None:
        """Việc lặp: tạo lần kế tiếp (một lần duy nhất cho mỗi lần lặp)."""
        if item.recurrence == "none" or item.spawned_next or item.due_at is None:
            return None
        nxt_due = next_occurrence(item.due_at, item.recurrence, self.tz)
        now = utcnow()
        while nxt_due <= now:  # bot tắt lâu: nhảy tới lần sắp tới
            nxt_due = next_occurrence(nxt_due, item.recurrence, self.tz)
        self.db.update(item.id, spawned_next=True)
        nxt = self.db.add("task", item.title, nxt_due, item.all_day, item.recurrence,
                          item.category, item.priority)
        self.db.update(nxt.id, gcal_event_id=item.gcal_event_id)
        return self.db.get(nxt.id)

    async def mark_done(self, item_id: int) -> Item | None:
        item = self.db.get(item_id)
        if not item or item.status != "pending":
            return None
        self.db.update(item_id, status="done", done_at=utcnow())
        await self.gcal.mark_done(item)
        await self._ensure_next(item)
        return self.db.get(item_id)

    async def snooze(self, item_id: int, minutes: int) -> Item | None:
        item = self.db.get(item_id)
        if not item or item.status != "pending" or item.due_at is None:
            return None
        await self._ensure_next(item)  # lần lặp kế tiếp vẫn theo lịch gốc
        new_due = max(item.due_at, utcnow()) + timedelta(minutes=minutes)
        self.db.update(item_id, due_at=new_due, all_day=False, pre_reminded=True,
                       due_reminded=False, nag_count=0, last_nag_at=None,
                       snooze_count=item.snooze_count + 1)
        await self.gcal.move(item, new_due)
        return self.db.get(item_id)

    async def move_to_tomorrow(self, item_id: int) -> Item | None:
        """Dời việc chưa xong sang ngày mai, giữ nguyên giờ (tính là 1 lần hoãn)."""
        item = self.db.get(item_id)
        if not item or item.status != "pending" or item.due_at is None:
            return None
        await self._ensure_next(item)
        local = item.due_at.astimezone(self.tz)
        tomorrow = datetime.now(self.tz).date() + timedelta(days=1)
        new_due = datetime.combine(tomorrow, local.time().replace(second=0, microsecond=0), tzinfo=self.tz)
        self.db.update(item_id, due_at=new_due, pre_reminded=False, due_reminded=False, nag_count=0,
                       last_nag_at=None, snooze_count=item.snooze_count + 1)
        await self.gcal.move(item, new_due)
        return self.db.get(item_id)

    def set_category(self, item_id: int, category: str) -> Item | None:
        if category not in CATEGORIES or not self.db.get(item_id):
            return None
        self.db.update(item_id, category=category)
        return self.db.get(item_id)

    def toggle_priority(self, item_id: int) -> Item | None:
        item = self.db.get(item_id)
        if not item:
            return None
        self.db.update(item_id, priority="normal" if item.priority == "high" else "high")
        return self.db.get(item_id)

    async def cancel(self, item_id: int) -> Item | None:
        """Hủy mục này. Với việc lặp: chỉ hủy lần này, các lần sau vẫn giữ."""
        item = self.db.get(item_id)
        if not item or item.status != "pending":
            return None
        self.db.update(item_id, status="cancelled")
        await self.gcal.delete(item)
        await self._ensure_next(item)
        return self.db.get(item_id)

    async def stop_series(self, item_id: int) -> Item | None:
        """Dừng hẳn việc lặp lại: hủy lần đang chờ và không tạo lần sau."""
        item = self.db.get(item_id)
        if not item or item.recurrence == "none":
            return None
        if item.status == "pending":
            self.db.update(item_id, status="cancelled")
        # Lần kế tiếp đã tạo sẵn (nếu có) cũng hủy luôn
        for other in self.db.pending_tasks_with_due():
            if other.recurrence == item.recurrence and other.title == item.title \
                    and other.gcal_event_id == item.gcal_event_id:
                self.db.update(other.id, status="cancelled", spawned_next=True)
        self.db.update(item_id, spawned_next=True)
        await self.gcal.delete(item, whole_series=True)
        return self.db.get(item_id)

    # ---------- nhắc việc ----------
    async def tick(self, now: datetime | None = None) -> list[Reminder]:
        """Gọi định kỳ (mỗi 30 giây). Trả về các lời nhắc cần gửi và cập nhật trạng thái."""
        now = now or utcnow()
        out: list[Reminder] = []
        for item in self.db.pending_tasks_with_due():
            if now >= item.due_at:
                await self._ensure_next(item)
            action = reminder_due(item, now, self.before_min, self.nag_interval_min, self.nag_max)
            if action is None:
                continue
            hhmm = item.due_at.astimezone(self.tz).strftime("%H:%M")
            t = html.escape(item.title)
            if action.kind == "pre":
                self.db.update(item.id, pre_reminded=True)
                text = f"⏳ Còn {self.before_min} phút nữa ({hhmm}):\n<b>{t}</b>"
            elif action.kind == "due":
                self.db.update(item.id, due_reminded=True, pre_reminded=True, last_nag_at=now)
                text = f"🔔 Đến giờ rồi ({hhmm}):\n<b>{t}</b>"
            else:
                n = item.nag_count + 1
                self.db.update(item.id, nag_count=n, last_nag_at=now)
                late = int((now - item.due_at).total_seconds() // 60)
                text = (f"⚠️ Nhắc lại ({n}/{self.nag_max}) — trễ {late} phút:\n<b>{t}</b>")
            out.append(Reminder(self.db.get(item.id), action.kind, text))
        return out

    # ---------- danh sách & tóm tắt ----------
    def _day_range(self, day_offset: int) -> tuple[datetime, datetime]:
        d = datetime.now(self.tz).date() + timedelta(days=day_offset)
        start = datetime.combine(d, time(0, 0), tzinfo=self.tz)
        return start, start + timedelta(days=1)

    def day_list(self, day_offset: int = 0) -> str:
        start, end = self._day_range(day_offset)
        items = self.db.tasks_between(start, end)
        label = {0: "hôm nay", 1: "ngày mai"}.get(day_offset, f"{start:%d/%m}")
        if not items:
            return f"📭 Không có việc nào {label}."
        done = sum(1 for i in items if i.status == "done")
        lines = [f"📋 <b>Việc {label}</b> ({done}/{len(items)} xong)"]
        lines += [self.fmt_line(i) for i in items]
        return "\n".join(lines)

    def upcoming_list(self, days: int = 7) -> str:
        start, _ = self._day_range(0)
        items = self.db.tasks_between(start, start + timedelta(days=days), include_done=False)
        overdue = self.db.overdue(start)
        undated = self.db.undated_tasks()
        lines = []
        if overdue:
            lines.append("⏰ <b>Quá hạn</b>")
            lines += [self.fmt_line(i, True) for i in overdue]
        lines.append(f"📅 <b>{days} ngày tới</b>")
        lines += [self.fmt_line(i, True) for i in items] or ["(trống)"]
        if undated:
            lines.append("📝 <b>Chưa có giờ</b>")
            lines += [self.fmt_line(i) for i in undated]
        return "\n".join(lines)

    def ideas_list(self) -> str:
        ideas = self.db.ideas()
        if not ideas:
            return "💡 Chưa có ý tưởng nào. Nhắn \"ý tưởng: ...\" để lưu."
        return "💡 <b>Ý tưởng</b>\n" + "\n".join(f"• {html.escape(i.title)}  /x{i.id}" for i in ideas)

    def morning_summary(self) -> str:
        start, end = self._day_range(0)
        today = self.db.tasks_between(start, end, include_done=False)
        overdue = self.db.overdue(start)
        now = datetime.now(self.tz)
        lines = [f"☀️ <b>Chào buổi sáng!</b> {WEEKDAYS_SHORT[now.weekday()]} {now:%d/%m}"]
        if today:
            lines.append(f"Hôm nay có {len(today)} việc:")
            lines += [self.fmt_line(i) for i in today]
        else:
            lines.append("Hôm nay chưa có việc nào trong lịch.")
        if overdue:
            lines.append(f"\n⏰ Còn {len(overdue)} việc quá hạn:")
            lines += [self.fmt_line(i, True) for i in overdue]
        return "\n".join(lines)
