"""Báo cáo cuối ngày và báo cáo tuần (AI viết nếu có khóa Claude, không thì tự tổng hợp bằng quy tắc)."""
import html
import json
import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import anthropic

from . import stats
from .categories import CATEGORIES
from .db import DB, Item

log = logging.getLogger(__name__)


def _day_range(tz: ZoneInfo, d) -> tuple[datetime, datetime]:
    t0 = datetime.combine(d, time(0, 0), tzinfo=tz)
    return t0, t0 + timedelta(days=1)


def daily_report(db: DB, tz: ZoneInfo) -> tuple[str, list[Item]]:
    """Trả về (tin nhắn HTML, các việc hôm nay chưa xong để gắn nút 'Dời sang mai')."""
    now = datetime.now(tz)
    t0, t1 = _day_range(tz, now.date())
    today = [i for i in db.tasks_between(t0, t1)]
    done = [i for i in today if i.status == "done"]
    left = [i for i in today if i.status == "pending"]
    s = stats.compute(db, tz, now.date(), now.date() + timedelta(days=1), now)
    lines = [f"🌙 <b>Tổng kết hôm nay</b> — {now:%d/%m}"]
    if not today:
        lines.append("Hôm nay không có việc nào trong lịch. Nghỉ ngơi tốt nhé! 😌")
        return "\n".join(lines), []
    pct_done = round(len(done) * 100 / len(today))
    bar = "🟩" * round(pct_done / 10) + "⬜" * (10 - round(pct_done / 10))
    lines.append(f"{bar} <b>{len(done)}/{len(today)}</b> việc xong ({pct_done}%)")
    if s.total.done:
        lines.append(f"⏰ Đúng hạn: {s.total.on_time}/{s.total.done}"
                     + (f" · trễ TB {stats.fmt_minutes(s.avg_late_min)}" if s.avg_late_min else ""))
    if pct_done == 100:
        lines.append("🎉 Xuất sắc, bạn đã hoàn thành hết việc hôm nay!")
    elif left:
        lines.append(f"\n📋 Còn {len(left)} việc chưa xong — bấm để dời sang mai hoặc đánh dấu xong:")
        for i in left:
            when = "cả ngày" if i.all_day else i.due_at.astimezone(tz).strftime("%H:%M")
            lines.append(f"• {when} — {html.escape(i.title)}")
    return "\n".join(lines), left


def _facts(db: DB, tz: ZoneInfo, cur: stats.Stats, prev: stats.Stats) -> dict:
    def b(x: stats.Bucket) -> dict:
        return {"xong_dung_han": x.on_time, "xong_tre": x.late, "bo_lo": x.missed,
                "ti_le_hoan_thanh": stats.pct(x.rate), "ti_le_dung_han": stats.pct(x.on_time_rate)}
    return {
        "khoang": f"{cur.start:%d/%m} - {(cur.end - timedelta(days=1)):%d/%m}",
        "tong": b(cur.total), "tuan_truoc": b(prev.total),
        "tre_trung_binh": stats.fmt_minutes(cur.avg_late_min), "so_lan_hoan": cur.snoozes,
        "viec_da_huy": cur.cancelled,
        "theo_nhom": {CATEGORIES.get(k, CATEGORIES["khac"])[0]: b(v) for k, v in cur.by_category.items()},
        "theo_buoi": {k: b(v) for k, v in cur.by_part.items()},
        "theo_thu": {stats.WEEKDAYS[k]: b(v) for k, v in sorted(cur.by_weekday.items())},
        "uu_tien_cao": b(cur.high),
        "hoan_nhieu_lan": [f"{i.title} ({n} lần)" for i, n in cur.most_snoozed[:5]],
        "nhan_xet_tu_dong": [i.text for i in stats.insights(db, tz, cur, prev)],
    }


WEEKLY_PROMPT = """Bạn là trợ lý năng suất cá nhân, viết đánh giá tuần bằng tiếng Việt, giọng thân thiện, thẳng thắn,
cụ thể, dựa HOÀN TOÀN vào số liệu được cung cấp (không bịa số). Viết dạng văn bản thường, KHÔNG dùng markdown
(không **, không #). Bố cục:
📊 Tổng quan: 1-2 câu với con số chính và so với tuần trước.
✅ Làm tốt: 1-3 gạch đầu dòng "• ".
⚠️ Cần cải thiện: 1-3 gạch đầu dòng "• ", chỉ ra nguyên nhân có thể (khung giờ, nhóm việc, việc hay bị hoãn).
🎯 Tuần tới: đúng 3 hành động cụ thể, đo được.
Tối đa 180 từ. Nếu dữ liệu quá ít, nói rõ và chỉ đưa lời khuyên bắt đầu."""


def _rule_weekly(facts: dict) -> str:
    t = facts["tong"]
    lines = [f"📊 Tổng quan: hoàn thành {t['ti_le_hoan_thanh']}, đúng hạn {t['ti_le_dung_han']} "
             f"(tuần trước: {facts['tuan_truoc']['ti_le_hoan_thanh']}). "
             f"{t['xong_dung_han'] + t['xong_tre']} việc xong, {t['bo_lo']} việc bỏ lỡ, "
             f"hoãn {facts['so_lan_hoan']} lần."]
    if facts["nhan_xet_tu_dong"]:
        lines.append("💡 Nhận xét:")
        lines += [f"• {x}" for x in facts["nhan_xet_tu_dong"]]
    return "\n".join(lines)


async def weekly_report(db: DB, tz: ZoneInfo, client: anthropic.AsyncAnthropic | None, model: str) -> dict:
    """Tạo báo cáo 7 ngày gần nhất; lưu vào kv 'weekly_report' để dashboard hiển thị."""
    cur = stats.compute(db, tz, *stats.period(tz, 7))
    prev = stats.compute(db, tz, *stats.period(tz, 7, 1))
    facts = _facts(db, tz, cur, prev)
    text, by_ai = None, False
    if client is not None and cur.total.evaluable > 0:
        try:
            resp = await client.beta.messages.create(
                model=model, max_tokens=3000, system=WEEKLY_PROMPT,
                messages=[{"role": "user", "content": "Số liệu tuần (JSON):\n"
                           + json.dumps(facts, ensure_ascii=False, indent=1)}],
                output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            )
            if resp.stop_reason not in ("refusal", "max_tokens"):
                text = "".join(b.text for b in resp.content if b.type == "text").strip() or None
                by_ai = text is not None
        except anthropic.APIError as e:
            log.warning("Claude viết báo cáo tuần thất bại (%s) — dùng bản tự tổng hợp", e)
    if not text:
        text = _rule_weekly(facts)
    report = {"text": text, "by_ai": by_ai, "range": facts["khoang"],
              "created_at": datetime.now(tz).isoformat()}
    db.set_kv("weekly_report", json.dumps(report, ensure_ascii=False))
    return report


def latest_weekly(db: DB) -> dict | None:
    raw = db.get_kv("weekly_report")
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def weekly_message(report: dict) -> str:
    head = f"🗓 <b>Đánh giá tuần {html.escape(report['range'])}</b>" + (" · ✨ AI" if report["by_ai"] else "")
    return head + "\n\n" + html.escape(report["text"])
