"""Logic thuần (không I/O): tính lần lặp kế tiếp và quyết định khi nào cần nhắc."""
import calendar
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .db import Item

RECURRENCES = ("none", "daily", "weekdays", "weekly", "monthly")


def next_occurrence(due_utc: datetime, recurrence: str, tz: ZoneInfo) -> datetime | None:
    """Lần kế tiếp của việc lặp lại, tính theo giờ địa phương (giữ nguyên giờ trong ngày)."""
    if recurrence == "none":
        return None
    local = due_utc.astimezone(tz)
    if recurrence == "daily":
        nxt = local + timedelta(days=1)
    elif recurrence == "weekdays":
        nxt = local + timedelta(days=1)
        while nxt.weekday() >= 5:  # 5 = thứ Bảy, 6 = Chủ nhật
            nxt += timedelta(days=1)
    elif recurrence == "weekly":
        nxt = local + timedelta(weeks=1)
    elif recurrence == "monthly":
        year, month = (local.year + 1, 1) if local.month == 12 else (local.year, local.month + 1)
        day = min(local.day, calendar.monthrange(year, month)[1])
        nxt = local.replace(year=year, month=month, day=day)
    else:
        raise ValueError(f"recurrence không hợp lệ: {recurrence}")
    # Dựng lại theo giờ tường để không lệch khi đổi múi giờ
    nxt = datetime(nxt.year, nxt.month, nxt.day, nxt.hour, nxt.minute, tzinfo=tz)
    return nxt.astimezone(due_utc.tzinfo)


@dataclass(frozen=True)
class ReminderAction:
    kind: str  # 'pre' | 'due' | 'nag'


def reminder_due(item: Item, now: datetime, before_min: int,
                 nag_interval_min: int, nag_max: int) -> ReminderAction | None:
    """Trả về loại nhắc cần gửi bây giờ, hoặc None.

    - 'pre': trước giờ `before_min` phút (bỏ qua nếu đã quá giờ)
    - 'due': đúng giờ
    - 'nag': nhắc lại mỗi `nag_interval_min` phút sau giờ, tối đa `nag_max` lần
    Việc cả ngày (all_day) không có giờ cụ thể: chỉ có trong tóm tắt buổi sáng.
    """
    if item.status != "pending" or item.due_at is None or item.all_day:
        return None
    due = item.due_at
    if now >= due:
        if not item.due_reminded:
            return ReminderAction("due")
        if item.nag_count < nag_max:
            last = item.last_nag_at or due
            if now - last >= timedelta(minutes=nag_interval_min):
                return ReminderAction("nag")
        return None
    if not item.pre_reminded and before_min > 0 and now >= due - timedelta(minutes=before_min):
        return ReminderAction("pre")
    return None
