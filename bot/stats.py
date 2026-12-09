"""Tính hiệu suất công việc và sinh nhận xét/gợi ý tự động (thuần logic, không I/O ngoài DB)."""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .categories import CATEGORIES
from .db import DB, Item

ON_TIME_GRACE_MIN = 60  # làm xong trong vòng 60 phút sau giờ hẹn vẫn tính là đúng hạn
WEEKDAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ nhật"]
PARTS = [("Sáng", 0, 12), ("Chiều", 12, 18), ("Tối", 18, 24)]
MIN_SAMPLE = 3  # cần ít nhất chừng này việc mới đưa ra nhận xét về một nhóm


def _deadline(item: Item, tz: ZoneInfo) -> datetime:
    """Mốc đánh giá: việc cả ngày → hết ngày đó; việc có giờ → giờ hẹn gốc + thời gian ân hạn."""
    due = item.target_due
    if item.all_day:
        d = due.astimezone(tz).date()
        return datetime.combine(d + timedelta(days=1), time(0, 0), tzinfo=tz)
    return due + timedelta(minutes=ON_TIME_GRACE_MIN)


def outcome(item: Item, now: datetime, tz: ZoneInfo) -> str:
    """on_time | late | missed (quá hạn chưa xong) | upcoming (chưa tới hạn) | cancelled"""
    if item.status == "cancelled":
        return "cancelled"
    dl = _deadline(item, tz)
    if item.status == "done":
        return "on_time" if item.done_at and item.done_at <= dl else "late"
    return "missed" if now > dl else "upcoming"


def part_of_day(item: Item, tz: ZoneInfo) -> str:
    if item.all_day:
        return "Cả ngày"
    h = item.target_due.astimezone(tz).hour
    return next(name for name, a, b in PARTS if a <= h < b)


@dataclass
class Bucket:
    on_time: int = 0
    late: int = 0
    missed: int = 0
    upcoming: int = 0

    @property
    def done(self) -> int:
        return self.on_time + self.late

    @property
    def evaluable(self) -> int:
        return self.done + self.missed

    @property
    def rate(self) -> float | None:
        return self.done / self.evaluable if self.evaluable else None

    @property
    def on_time_rate(self) -> float | None:
        return self.on_time / self.done if self.done else None

    def add(self, oc: str) -> None:
        if oc in ("on_time", "late", "missed", "upcoming"):
            setattr(self, oc, getattr(self, oc) + 1)


@dataclass
class Stats:
    start: date
    end: date  # không bao gồm
    total: Bucket = field(default_factory=Bucket)
    by_day: dict = field(default_factory=dict)          # date → Bucket
    by_category: dict = field(default_factory=dict)     # key → Bucket
    by_part: dict = field(default_factory=dict)         # "Sáng" → Bucket
    by_weekday: dict = field(default_factory=dict)      # 0..6 → Bucket
    high: Bucket = field(default_factory=Bucket)
    late_minutes: list = field(default_factory=list)
    snoozes: int = 0
    cancelled: int = 0
    most_snoozed: list = field(default_factory=list)    # [(Item, count)]

    @property
    def avg_late_min(self) -> int | None:
        return int(sum(self.late_minutes) / len(self.late_minutes)) if self.late_minutes else None


def compute(db: DB, tz: ZoneInfo, start: date, end: date, now: datetime | None = None) -> Stats:
    now = now or datetime.now(tz)
    s = Stats(start, end)
    d = start
    while d < end:
        s.by_day[d] = Bucket()
        d += timedelta(days=1)
    t0 = datetime.combine(start, time(0, 0), tzinfo=tz)
    t1 = datetime.combine(end, time(0, 0), tzinfo=tz)
    for it in db.tasks_for_stats(t0, t1):
        oc = outcome(it, now, tz)
        if oc == "cancelled":
            s.cancelled += 1
            continue
        local = it.target_due.astimezone(tz)
        s.total.add(oc)
        s.by_day.setdefault(local.date(), Bucket()).add(oc)
        s.by_category.setdefault(it.category, Bucket()).add(oc)
        s.by_part.setdefault(part_of_day(it, tz), Bucket()).add(oc)
        s.by_weekday.setdefault(local.weekday(), Bucket()).add(oc)
        if it.priority == "high":
            s.high.add(oc)
        if oc == "late":
            s.late_minutes.append(max(0, (it.done_at - it.target_due).total_seconds() / 60))
        s.snoozes += it.snooze_count
        if it.snooze_count >= 2:
            s.most_snoozed.append((it, it.snooze_count))
    s.most_snoozed.sort(key=lambda x: -x[1])
    return s


def period(tz: ZoneInfo, days: int, offset_periods: int = 0) -> tuple[date, date]:
    """Khoảng `days` ngày kết thúc hôm nay (tính cả hôm nay); offset 1 = khoảng liền trước."""
    end = datetime.now(tz).date() + timedelta(days=1) - timedelta(days=days * offset_periods)
    return end - timedelta(days=days), end


# ---------------------------------------------------------------- gợi ý
@dataclass
class Insight:
    tone: str   # good | warn | tip
    icon: str
    text: str


def pct(x: float | None) -> str:
    return "—" if x is None else f"{round(x * 100)}%"


def insights(db: DB, tz: ZoneInfo, cur: Stats, prev: Stats, now: datetime | None = None) -> list[Insight]:
    now = now or datetime.now(tz)
    out: list[Insight] = []
    days = (cur.end - cur.start).days
    if cur.total.evaluable == 0:
        return [Insight("tip", "🌱", "Chưa đủ dữ liệu để đánh giá. Cứ thêm việc và bấm ✅ khi xong, "
                                    "vài ngày sau dashboard sẽ có nhận xét cho bạn.")]

    # 1. Xu hướng tỉ lệ hoàn thành
    r, pr = cur.total.rate, prev.total.rate
    if r is not None and pr is not None and prev.total.evaluable >= MIN_SAMPLE:
        diff = round((r - pr) * 100)
        if diff >= 5:
            out.append(Insight("good", "📈", f"Tỉ lệ hoàn thành tăng {diff} điểm so với {days} ngày trước "
                                             f"({pct(pr)} → {pct(r)}). Giữ phong độ nhé!"))
        elif diff <= -5:
            out.append(Insight("warn", "📉", f"Tỉ lệ hoàn thành giảm {-diff} điểm so với {days} ngày trước "
                                             f"({pct(pr)} → {pct(r)}). Có thể bạn đang nhận quá nhiều việc."))
    elif r is not None and r >= 0.85 and cur.total.evaluable >= MIN_SAMPLE:
        out.append(Insight("good", "🏆", f"Bạn hoàn thành {pct(r)} số việc — rất tốt!"))

    # 2. Đúng hạn
    otr = cur.total.on_time_rate
    if otr is not None and cur.total.done >= MIN_SAMPLE:
        if otr < 0.7:
            avg = cur.avg_late_min
            out.append(Insight("warn", "⏱️", f"Chỉ {pct(otr)} việc xong đúng hạn"
                                             + (f", trễ trung bình {fmt_minutes(avg)}" if avg else "")
                                             + ". Thử đặt giờ hẹn thực tế hơn hoặc chia việc nhỏ ra."))
        elif otr >= 0.9:
            out.append(Insight("good", "⏰", f"{pct(otr)} việc xong đúng hạn — bạn rất đúng giờ."))

    # 3. Khung giờ hay trễ / bỏ lỡ
    worst = [(name, b) for name, b in cur.by_part.items() if b.evaluable >= MIN_SAMPLE]
    if len(worst) >= 2:
        def bad_ratio(b: Bucket) -> float:
            return (b.missed + b.late) / b.evaluable
        name, b = max(worst, key=lambda x: bad_ratio(x[1]))
        best_name, best_b = min(worst, key=lambda x: bad_ratio(x[1]))
        if bad_ratio(b) - bad_ratio(best_b) >= 0.25:
            out.append(Insight("tip", "🌗", f"Việc buổi {name.lower()} hay bị trễ hoặc bỏ lỡ "
                                            f"({b.missed + b.late}/{b.evaluable} việc), trong khi buổi "
                                            f"{best_name.lower()} bạn làm tốt hơn. Cân nhắc dời việc quan trọng "
                                            f"sang buổi {best_name.lower()}."))

    # 4. Nhóm việc yếu nhất
    cats = [(k, b) for k, b in cur.by_category.items() if b.evaluable >= MIN_SAMPLE and b.rate is not None]
    if len(cats) >= 2:
        k, b = min(cats, key=lambda x: x[1].rate)
        if b.rate < 0.6:
            name, icon = CATEGORIES.get(k, CATEGORIES["khac"])
            out.append(Insight("warn", icon, f"Nhóm “{name}” chỉ hoàn thành {pct(b.rate)} "
                                             f"({b.done}/{b.evaluable}). Đây là nhóm cần chú ý nhất."))

    # 5. Việc quan trọng
    if cur.high.evaluable >= MIN_SAMPLE and cur.high.rate is not None and cur.high.rate < 0.8:
        out.append(Insight("warn", "⭐", f"Việc ưu tiên cao mới xong {pct(cur.high.rate)}. "
                                        "Làm việc ⭐ trước khi đụng tới việc khác."))

    # 6. Việc bị hoãn nhiều lần
    if cur.most_snoozed:
        it, n = cur.most_snoozed[0]
        out.append(Insight("tip", "🔁", f"“{it.title}” đã bị hoãn {n} lần. Chia nhỏ thành bước đầu tiên "
                                        "thật dễ (5–10 phút) để bắt đầu được."))

    # 7. Ngày sắp tới bị dồn việc
    avg_per_day = cur.total.evaluable / max(days, 1)
    today = now.date()
    for i in range(1, 8):
        d = today + timedelta(days=i)
        t0 = datetime.combine(d, time(0, 0), tzinfo=tz)
        n = len(db.tasks_between(t0, t0 + timedelta(days=1), include_done=False))
        if n >= 5 and n >= 1.5 * max(avg_per_day, 1):
            out.append(Insight("tip", "📅", f"{WEEKDAYS[d.weekday()]} {d:%d/%m} có {n} việc, nhiều hơn mức "
                                            f"bình thường (~{avg_per_day:.0f}/ngày). Dời bớt sang ngày khác?"))
            break

    # 8. Quá hạn đang tồn
    overdue = db.overdue(datetime.combine(today, time(0, 0), tzinfo=tz))
    if len(overdue) >= 3:
        out.append(Insight("warn", "🧹", f"Còn {len(overdue)} việc quá hạn từ các ngày trước. Dành 15 phút "
                                         "dọn: làm ngay, dời ngày, hoặc hủy nếu không còn cần."))

    # 9. Thứ làm tốt nhất
    wd = [(w, b) for w, b in cur.by_weekday.items() if b.evaluable >= MIN_SAMPLE and b.rate is not None]
    if len(wd) >= 3:
        w, b = max(wd, key=lambda x: x[1].rate)
        if b.rate >= 0.8:
            out.append(Insight("good", "💡", f"{WEEKDAYS[w]} là ngày bạn làm hiệu quả nhất ({pct(b.rate)}). "
                                             "Xếp việc khó vào ngày này."))

    if not out:
        out.append(Insight("good", "👍", "Mọi thứ đang ổn định. Tiếp tục duy trì nhịp làm việc hiện tại."))
    order = {"warn": 0, "tip": 1, "good": 2}
    return sorted(out, key=lambda x: order[x.tone])[:5]


def focus(db: DB, tz: ZoneInfo, limit: int = 3) -> list[Item]:
    """Việc nên làm trước: ưu tiên cao → quá hạn → giờ sớm nhất (trong hôm nay)."""
    now = datetime.now(tz)
    start = datetime.combine(now.date(), time(0, 0), tzinfo=tz)
    pending = db.overdue(start) + db.tasks_between(start, start + timedelta(days=1), include_done=False)
    seen, uniq = set(), []
    for it in pending:
        if it.id not in seen:
            seen.add(it.id)
            uniq.append(it)
    uniq.sort(key=lambda it: (it.priority != "high", it.due_at >= start, it.due_at))
    return uniq[:limit]


def fmt_minutes(m: int | None) -> str:
    if m is None:
        return "—"
    if m < 60:
        return f"{m} phút"
    h, mm = divmod(m, 60)
    if h < 24:
        return f"{h} giờ" + (f" {mm} phút" if mm else "")
    return f"{h // 24} ngày" + (f" {h % 24} giờ" if h % 24 else "")
