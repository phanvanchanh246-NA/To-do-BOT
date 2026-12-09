"""Dashboard web: hiệu suất, gợi ý thông minh, biểu đồ và danh sách việc (chạy chung tiến trình với bot).

Đăng nhập:
  - Gõ /web trong Telegram → bot gửi link đăng nhập dùng một lần (hết hạn sau 15 phút), hoặc
  - Đặt biến DASHBOARD_PASSWORD rồi đăng nhập bằng mật khẩu.
"""
import hashlib
import hmac
import html
import logging
import time as _time
from datetime import datetime, timedelta, time
from typing import Awaitable, Callable
from urllib.parse import urlencode

from aiohttp import web

from . import stats
from .categories import CATEGORIES
from .db import Item
from .parser import MessageParser
from .reports import latest_weekly
from .service import RECUR_LABEL, WEEKDAYS_SHORT, TodoService

log = logging.getLogger(__name__)

SESSION_DAYS = 30
LINK_MINUTES = 15
COOKIE = "todo_session"
E = html.escape

# Màu nhóm việc: bảng màu phân loại chuẩn (đã kiểm tra an toàn mù màu), thứ tự cố định theo CATEGORIES.
CAT_COLORS = dict(zip(CATEGORIES, ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#9aa0a6"]))
# Màu trạng thái (chỉ dùng khi màu mang nghĩa tốt/xấu, luôn kèm chữ)
ST_GOOD, ST_LATE, ST_MISSED, ST_UPCOMING = "#0aac23", "#f18a59", "#dc3c3d", "#d5d5d5"


class Auth:
    def __init__(self, secret_seed: str, password: str | None):
        self.key = hashlib.sha256(("dashboard:" + secret_seed).encode()).digest()
        self.password = password or None

    def _sign(self, purpose: str, expires: int) -> str:
        mac = hmac.new(self.key, f"{purpose}:{expires}".encode(), hashlib.sha256).hexdigest()[:40]
        return f"{expires}.{mac}"

    def _verify(self, purpose: str, token: str | None) -> bool:
        if not token or "." not in token:
            return False
        exp, _, _ = token.partition(".")
        if not exp.isdigit() or int(exp) < _time.time():
            return False
        return hmac.compare_digest(token, self._sign(purpose, int(exp)))

    def login_token(self) -> str:
        return self._sign("login", int(_time.time()) + LINK_MINUTES * 60)

    def session_token(self) -> str:
        return self._sign("session", int(_time.time()) + SESSION_DAYS * 86400)

    def check_login(self, token: str | None) -> bool:
        return self._verify("login", token)

    def check_session(self, token: str | None) -> bool:
        return self._verify("session", token)

    def check_password(self, pw: str) -> bool:
        return bool(self.password) and hmac.compare_digest(pw.encode(), self.password.encode())


CSS = """
:root{color-scheme:light;--page:#f6f7f9;--card:#fff;--ink:#191919;--muted:#666;--faint:#8a8a8a;
--line:#e7e7e7;--grid:#ececec;--accent:#e8590c;--accent-soft:#fff1e8;--blue:#257de0;
--good:#0aac23;--good-ink:#006c10;--late:#f18a59;--bad:#dc3c3d;--bad-ink:#b42324;--chip:#f1f2f4}
*{box-sizing:border-box}
body{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--page);color:var(--ink)}
a{color:inherit}
.wrap{max-width:1120px;margin:0 auto;padding:22px 18px 70px}
.top{display:flex;flex-wrap:wrap;align-items:flex-end;justify-content:space-between;gap:12px;margin-bottom:18px}
.top h1{font-size:24px;margin:0;letter-spacing:-.01em}.top .sub{color:var(--muted);font-size:14px}
.seg{display:inline-flex;background:#e9ebef;border-radius:999px;padding:3px}
.seg a{padding:5px 12px;border-radius:999px;text-decoration:none;font-size:13px;color:var(--muted)}
.seg a.on{background:#fff;color:var(--ink);box-shadow:0 1px 2px rgba(0,0,0,.08)}
.link{background:none;border:0;color:var(--muted);text-decoration:underline;cursor:pointer;font:inherit;font-size:13px;padding:0}
.grid{display:grid;gap:14px}
.kpis{grid-template-columns:1.4fr 1fr 1fr 1fr;margin-bottom:14px}
.two{grid-template-columns:1fr 1fr;margin-bottom:14px}
.wide{grid-template-columns:1fr;margin-bottom:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px 18px}
.card h2{font-size:15px;margin:0 0 12px;display:flex;justify-content:space-between;align-items:center;gap:8px}
.card h2 small{font-weight:400;color:var(--muted);font-size:12px}
.kpi .label{color:var(--muted);font-size:13px}
.kpi .num{font-size:30px;font-weight:700;letter-spacing:-.02em;line-height:1.15;margin:4px 0 2px}
.kpi.hero .num{font-size:52px}
.kpi .foot{font-size:13px;color:var(--muted)}
.delta{font-size:13px;font-weight:600}.delta.up{color:var(--good-ink)}.delta.down{color:var(--bad-ink)}
.prog{height:8px;border-radius:4px;background:var(--grid);overflow:hidden;margin-top:8px}
.prog i{display:block;height:100%;background:var(--good);border-radius:4px}
.kpi.alert .num{color:var(--bad-ink)}
.add{display:flex;gap:8px;margin-bottom:6px}
.add input{flex:1;min-width:0;padding:13px 15px;border:1px solid var(--line);border-radius:12px;font-size:15px;background:#fff}
.add input:focus{outline:2px solid #ffd2b8;border-color:var(--accent)}
.btn{border:0;border-radius:12px;background:var(--accent);color:#fff;font:inherit;font-weight:600;padding:0 20px;cursor:pointer}
.hint{color:var(--muted);font-size:12.5px;margin:0 0 16px}
.flash{background:var(--accent-soft);border:1px solid #ffd2b8;border-radius:12px;padding:10px 14px;margin-bottom:14px;font-size:14px}
.ins{list-style:none;margin:0;padding:0;display:grid;gap:8px}
.ins li{display:flex;gap:10px;padding:10px 12px;border-radius:12px;background:#f7f8fa;font-size:14px;align-items:flex-start}
.ins li .ic{font-size:18px;line-height:1.3}
.ins li .tag{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;display:block;margin-bottom:1px}
.ins li.warn .tag{color:var(--bad-ink)}.ins li.tip .tag{color:#9a5b00}.ins li.good .tag{color:var(--good-ink)}
.ins li.warn{background:#fdf2f2}.ins li.good{background:#f0f9f1}.ins li.tip{background:#fff8ec}
.legend{display:flex;flex-wrap:wrap;gap:14px;font-size:12.5px;color:var(--muted);margin:2px 0 8px}
.legend span{display:inline-flex;align-items:center;gap:6px}
.sw{width:10px;height:10px;border-radius:3px;display:inline-block}
svg.chart{width:100%;height:auto;display:block}
.card,.two>*{min-width:0}
.chartbox{max-width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}
svg.chart text{font:11px system-ui,sans-serif;fill:#666}
svg.chart .hit:hover{fill:rgba(0,0,0,.04)}
details{margin-top:8px;font-size:13px}summary{cursor:pointer;color:var(--muted)}
table{border-collapse:collapse;width:100%;margin-top:8px;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:4px 6px;border-bottom:1px solid var(--line);font-size:12.5px}
th:first-child,td:first-child{text-align:left}
.hbar{display:grid;grid-template-columns:120px 1fr 86px;gap:10px;align-items:center;margin:8px 0;font-size:13.5px}
.hbar .track{height:12px;background:var(--grid);border-radius:4px;overflow:hidden}
.hbar .track i{display:block;height:100%;background:var(--blue);border-radius:0 4px 4px 0}
.hbar .val{text-align:right;font-variant-numeric:tabular-nums;color:var(--ink);white-space:nowrap}
.hbar .val small{color:var(--muted)}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block;margin-right:6px;vertical-align:middle}
.empty{color:var(--muted);font-size:14px;padding:6px 0}
.report{white-space:pre-wrap;font-size:14px;line-height:1.6}
.tabs{display:flex;gap:6px;margin:0 0 10px;flex-wrap:wrap}
.tabs a{padding:6px 13px;border-radius:999px;text-decoration:none;font-size:13.5px;background:var(--chip)}
.tabs a.on{background:var(--ink);color:#fff}
.group{font-size:12px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;color:var(--muted);margin:14px 0 4px}
.group.over{color:var(--bad-ink)}
ul.tasks{list-style:none;margin:0;padding:0}
ul.tasks li{display:flex;align-items:center;gap:10px;padding:10px 0;border-bottom:1px solid var(--line)}
ul.tasks li:last-child{border-bottom:0}
.when{min-width:56px;font-variant-numeric:tabular-nums;font-weight:600;font-size:14px}
.when small{display:block;font-weight:500;font-size:11.5px;color:var(--muted)}
.over .when{color:var(--bad-ink)}
.ttl{flex:1;min-width:0;word-break:break-word}
.ttl .meta{display:flex;flex-wrap:wrap;gap:6px;margin-top:3px;font-size:12px;color:var(--muted);align-items:center}
.chip{display:inline-flex;align-items:center;gap:5px;background:var(--chip);border-radius:999px;padding:1px 8px;font-size:12px;color:var(--ink)}
.chip select{border:0;background:transparent;font:inherit;color:inherit;padding:0;cursor:pointer;appearance:none}
li.done .ttl>span{text-decoration:line-through;color:var(--faint)}
.acts{display:flex;gap:4px;flex-shrink:0}
.acts button,.star{border:0;background:var(--chip);border-radius:9px;padding:6px 8px;font:inherit;font-size:12.5px;cursor:pointer}
.acts button:hover{background:#e4e6ea}
.star{background:none;padding:0 2px;font-size:16px;line-height:1;color:#c9c9c9}
.star.on{color:#f2a600}
.focus li{border-bottom:0!important;background:#f7f8fa;border-radius:12px;padding:10px 12px!important;margin-bottom:8px}
.login{max-width:400px;margin:12vh auto;background:#fff;border:1px solid var(--line);border-radius:18px;padding:28px}
.login input{width:100%;padding:12px;border:1px solid var(--line);border-radius:10px;margin:10px 0}
.login .btn{width:100%;padding:12px}
@media (max-width:900px){.kpis{grid-template-columns:1fr 1fr}.two{grid-template-columns:1fr}}
@media (max-width:520px){.wrap{padding:16px 12px 60px}.kpi.hero .num{font-size:44px}.kpi .num{font-size:26px}
.hbar{grid-template-columns:84px 1fr 92px;gap:8px}.chartbox svg.chart{min-width:520px}.acts button{padding:6px 6px}.when{min-width:48px}}
"""

JS = """
document.querySelectorAll('select[data-autosubmit]').forEach(s=>s.addEventListener('change',()=>s.form.submit()));
"""


def page(title: str, body: str) -> web.Response:
    return web.Response(content_type="text/html", text=f"""<!doctype html><html lang="vi"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(title)}</title><style>{CSS}</style></head><body>{body}<script>{JS}</script></body></html>""")


def _rounded_top(x: float, y: float, w: float, h: float, r: float = 4) -> str:
    """Path cột có 2 góc trên bo tròn, đáy vuông (bám trục)."""
    r = min(r, w / 2, h)
    return (f"M{x:.1f},{y + h:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}"
            f"H{x + w - r:.1f}Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f}V{y + h:.1f}Z")


def daily_chart(s: stats.Stats, today) -> str:
    """Cột chồng theo ngày: Đúng hạn / Trễ / Bỏ lỡ / Chưa tới hạn. Hover mỗi cột xem số liệu."""
    days = sorted(s.by_day)
    n = len(days)
    W, H, L, B, T = 680, 210, 28, 26, 10  # rộng, cao, lề trái, lề dưới, lề trên
    pw, ph = W - L - 6, H - B - T
    mx = max([s.by_day[d].evaluable + s.by_day[d].upcoming for d in days] + [1])
    step = 1 if mx <= 5 else 2 if mx <= 10 else 5
    top = ((mx + step - 1) // step) * step
    slot = pw / n
    bw = min(24, slot * 0.62)
    parts = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Kết quả công việc theo ngày">']
    for v in range(0, top + 1, step):
        y = T + ph - ph * v / top
        parts.append(f'<line x1="{L}" x2="{W - 6}" y1="{y:.1f}" y2="{y:.1f}" stroke="#ececec" stroke-width="1"/>'
                     f'<text x="{L - 6}" y="{y + 4:.1f}" text-anchor="end">{v}</text>')
    label_every = 1 if n <= 10 else 5
    for i, d in enumerate(days):
        b = s.by_day[d]
        cx = L + slot * i + slot / 2
        x = cx - bw / 2
        segs = [(b.on_time, ST_GOOD), (b.late, ST_LATE), (b.missed, ST_MISSED), (b.upcoming, ST_UPCOMING)]
        segs = [(c, col) for c, col in segs if c]
        y_base = T + ph
        for j, (c, col) in enumerate(segs):
            h = ph * c / top
            gap = 2 if j < len(segs) - 1 else 0  # khe 2px màu nền giữa các đoạn
            y = y_base - h
            if j == len(segs) - 1:
                parts.append(f'<path d="{_rounded_top(x, y, bw, h)}" fill="{col}"/>')
            else:
                parts.append(f'<rect x="{x:.1f}" y="{y + gap:.1f}" width="{bw:.1f}" '
                             f'height="{max(h - gap, 0):.1f}" fill="{col}"/>')
            y_base = y
        if i % label_every == 0 or i == n - 1:
            lab = "Nay" if d == today and n <= 10 else (
                f"{WEEKDAYS_SHORT[d.weekday()]}" if n <= 10 else f"{d:%d/%m}")
            parts.append(f'<text x="{cx:.1f}" y="{H - 8}" text-anchor="middle">{lab}</text>')
        tip = (f"{WEEKDAYS_SHORT[d.weekday()]} {d:%d/%m}: {b.on_time} đúng hạn, {b.late} trễ, "
               f"{b.missed} bỏ lỡ" + (f", {b.upcoming} chưa tới hạn" if b.upcoming else ""))
        parts.append(f'<rect class="hit" x="{L + slot * i:.1f}" y="{T}" width="{slot:.1f}" height="{ph}" '
                     f'fill="transparent"><title>{E(tip)}</title></rect>')
    parts.append(f'<line x1="{L}" x2="{W - 6}" y1="{T + ph}" y2="{T + ph}" stroke="#cfcfcf" stroke-width="1"/>')
    parts.append("</svg>")
    rows = "".join(f"<tr><td>{WEEKDAYS_SHORT[d.weekday()]} {d:%d/%m}</td><td>{s.by_day[d].on_time}</td>"
                   f"<td>{s.by_day[d].late}</td><td>{s.by_day[d].missed}</td><td>{s.by_day[d].upcoming}</td>"
                   f"<td>{stats.pct(s.by_day[d].rate)}</td></tr>" for d in days)
    legend = "".join(f'<span><i class="sw" style="background:{c}"></i>{t}</span>' for t, c in
                     (("Xong đúng hạn", ST_GOOD), ("Xong trễ", ST_LATE), ("Bỏ lỡ", ST_MISSED),
                      ("Chưa tới hạn", ST_UPCOMING)))
    return (f'<div class="legend">{legend}</div>{"".join(parts)}'
            f'<details><summary>Xem bảng số liệu</summary><table><tr><th>Ngày</th><th>Đúng hạn</th>'
            f'<th>Trễ</th><th>Bỏ lỡ</th><th>Chưa tới</th><th>Hoàn thành</th></tr>{rows}</table></details>')


def hbars(rows: list[tuple[str, stats.Bucket]], empty: str) -> str:
    """Thanh ngang tỉ lệ hoàn thành (một màu), xếp từ cao xuống thấp, kèm số việc."""
    rows = [(lab, b) for lab, b in rows if b.evaluable]
    if not rows:
        return f'<div class="empty">{empty}</div>'
    rows.sort(key=lambda x: -(x[1].rate or 0))
    out = []
    for lab, b in rows:
        p = round((b.rate or 0) * 100)
        out.append(f'<div class="hbar" title="{E(_strip(lab))}: {b.done}/{b.evaluable} việc xong, '
                   f'{b.on_time} đúng hạn"><span>{lab}</span><span class="track"><i style="width:{p}%"></i>'
                   f'</span><span class="val">{p}% <small>{b.done}/{b.evaluable}</small></span></div>')
    return "".join(out)


def _strip(s: str) -> str:
    import re
    return re.sub(r"<[^>]+>", "", s)


class Dashboard:
    def __init__(self, svc: TodoService, parser: MessageParser, auth: Auth, db_warning: str | None = None,
                 weekly: Callable[[], Awaitable[dict]] | None = None):
        self.svc, self.parser, self.auth, self.db_warning = svc, parser, auth, db_warning
        self.weekly = weekly  # hàm tạo báo cáo tuần (gắn từ main)
        self.tz = svc.tz

    # ---------- tiện ích ----------
    def _authed(self, req: web.Request) -> bool:
        return self.auth.check_session(req.cookies.get(COOKIE))

    def _set_session(self, resp: web.StreamResponse, req: web.Request) -> None:
        resp.set_cookie(COOKIE, self.auth.session_token(), max_age=SESSION_DAYS * 86400,
                        httponly=True, samesite="Lax", secure=req.secure or
                        req.headers.get("X-Forwarded-Proto") == "https")

    def _back(self, req: web.Request, msg: str = "", **extra) -> web.HTTPFound:
        q = {}
        ref = req.headers.get("Referer", "")
        for key in ("view", "range"):
            if f"{key}=" in ref:
                q[key] = ref.split(f"{key}=")[1].split("&")[0].split("#")[0]
        q.update({k: v for k, v in extra.items() if v})
        if msg:
            q["msg"] = msg
        return web.HTTPFound("/" + ("?" + urlencode(q) if q else "") + "#tasks")

    def _when(self, item: Item, with_day: bool) -> str:
        if item.due_at is None:
            return ""
        local = item.due_at.astimezone(self.tz)
        hour = "Cả ngày" if item.all_day else local.strftime("%H:%M")
        if not with_day:
            return E(hour)
        return f"{E(hour)}<small>{WEEKDAYS_SHORT[local.weekday()]} {local:%d/%m}</small>"

    def _cat_chip(self, item: Item) -> str:
        opts = "".join(f'<option value="{k}"{" selected" if k == item.category else ""}>{icon} {name}</option>'
                       for k, (name, icon) in CATEGORIES.items())
        color = CAT_COLORS.get(item.category, CAT_COLORS["khac"])
        return (f'<form method="post" action="/item/{item.id}" class="chip"><i class="dot" style="background:{color};'
                f'margin:0"></i><input type="hidden" name="a" value="cat"><select name="category" '
                f'data-autosubmit aria-label="Đổi nhóm">{opts}</select></form>')

    def _row(self, item: Item, with_day: bool = False, compact: bool = False) -> str:
        meta = [self._cat_chip(item)]
        if item.recurrence in RECUR_LABEL:
            meta.append("🔁 " + RECUR_LABEL[item.recurrence])
        if item.snooze_count:
            meta.append(f"đã hoãn {item.snooze_count} lần")
        if item.gcal_event_id:
            meta.append("📆")
        star = (f'<form method="post" action="/item/{item.id}"><button class="star{" on" if item.priority == "high" else ""}"'
                f' name="a" value="prio" title="Ưu tiên cao">★</button></form>')
        acts = ""
        if item.status == "pending":
            btn = lambda a, label, tip: f'<button name="a" value="{a}" title="{tip}">{label}</button>'
            parts = [btn("done", "✅", "Xong")]
            if item.kind == "task" and item.due_at and not compact:
                parts += [btn("snooze60", "+1h", "Hoãn 1 giờ"), btn("tomorrow", "→ Mai", "Dời sang mai")]
            if not compact:
                parts.append(btn("cancel", "🗑", "Hủy" + (" lần này" if item.recurrence != "none" else "")))
            acts = f'<form class="acts" method="post" action="/item/{item.id}">{"".join(parts)}</form>'
        cls = "done" if item.status == "done" else ""
        return (f'<li class="{cls}">{star}<span class="when">{self._when(item, with_day)}</span>'
                f'<span class="ttl"><span>{E(item.title)}</span><span class="meta">{" · ".join(meta)}</span>'
                f'</span>{acts}</li>')

    def _group(self, title: str, items: list[Item], with_day=False, cls="") -> str:
        if not items:
            return ""
        return (f'<div class="group {cls}">{title} · {len(items)}</div>'
                f'<ul class="tasks {cls}">{"".join(self._row(i, with_day) for i in items)}</ul>')

    # ---------- trang chính ----------
    async def index(self, req: web.Request) -> web.Response:
        if not self._authed(req):
            return self.login_page(req)
        db, tz = self.svc.db, self.tz
        rng = 30 if req.query.get("range") == "30" else 7
        view = req.query.get("view", "today")
        now = datetime.now(tz)
        cur = stats.compute(db, tz, *stats.period(tz, rng))
        prev = stats.compute(db, tz, *stats.period(tz, rng, 1))
        start = datetime.combine(now.date(), time(0, 0), tzinfo=tz)
        today = db.tasks_between(start, start + timedelta(days=1))
        today_done = sum(1 for i in today if i.status == "done")
        overdue = db.overdue(start)
        msg = req.query.get("msg", "")

        # --- KPI ---
        rate, prate = cur.total.rate, prev.total.rate
        delta = ""
        if rate is not None and prate is not None:
            d = round((rate - prate) * 100)
            if d:
                delta = (f'<span class="delta {"up" if d > 0 else "down"}">{"▲" if d > 0 else "▼"} {abs(d)} điểm'
                         f'</span> so với {rng} ngày trước')
            else:
                delta = f"Bằng {rng} ngày trước"
        today_pct = round(today_done * 100 / len(today)) if today else 0
        kpis = f"""<div class="grid kpis">
<div class="card kpi hero"><div class="label">Tỉ lệ hoàn thành · {rng} ngày</div>
<div class="num">{stats.pct(rate)}</div><div class="foot">{cur.total.done}/{cur.total.evaluable} việc đến hạn đã xong
{"<br>" + delta if delta else ""}</div></div>
<div class="card kpi"><div class="label">Đúng hạn</div><div class="num">{stats.pct(cur.total.on_time_rate)}</div>
<div class="foot">{cur.total.on_time}/{cur.total.done} việc · trễ TB {stats.fmt_minutes(cur.avg_late_min)}</div></div>
<div class="card kpi"><div class="label">Hôm nay</div><div class="num">{today_done}/{len(today)}</div>
<div class="prog" title="{today_pct}% việc hôm nay đã xong"><i style="width:{today_pct}%"></i></div></div>
<div class="card kpi{" alert" if overdue else ""}"><div class="label">Quá hạn chưa xong</div>
<div class="num">{"⚠ " if overdue else ""}{len(overdue)}</div>
<div class="foot">{"Cần xử lý" if overdue else "Không có việc tồn 👍"} · hoãn {cur.snoozes} lần</div></div>
</div>"""

        # --- Gợi ý + Nên làm trước ---
        tone_label = {"warn": "Cần chú ý", "tip": "Gợi ý", "good": "Làm tốt"}
        ins = "".join(f'<li class="{i.tone}"><span class="ic">{i.icon}</span><span><span class="tag">'
                      f'{tone_label[i.tone]}</span>{E(i.text)}</span></li>'
                      for i in stats.insights(db, tz, cur, prev, now))
        foc = stats.focus(db, tz)
        focus_html = (f'<ul class="tasks focus">{"".join(self._row(i, with_day=True, compact=True) for i in foc)}</ul>'
                      if foc else '<div class="empty">Không còn việc nào cho hôm nay. 🎉</div>')
        smart = f"""<div class="grid two">
<div class="card"><h2>💡 Gợi ý thông minh <small>{rng} ngày gần nhất</small></h2><ul class="ins">{ins}</ul></div>
<div class="card"><h2>🎯 Nên làm trước <small>ưu tiên ★ → quá hạn → giờ sớm</small></h2>{focus_html}</div>
</div>"""

        # --- Biểu đồ ---
        cat_rows = [(f'<i class="dot" style="background:{CAT_COLORS.get(k, CAT_COLORS["khac"])}"></i>'
                     f'{CATEGORIES.get(k, CATEGORIES["khac"])[0]}', b) for k, b in cur.by_category.items()]
        part_order = {"Sáng": 0, "Chiều": 1, "Tối": 2, "Cả ngày": 3}
        part_rows = sorted(cur.by_part.items(), key=lambda x: part_order.get(x[0], 9))
        charts = f"""<div class="grid wide"><div class="card"><h2>📊 Kết quả theo ngày <small>rê chuột vào cột để xem số</small></h2>
<div class="chartbox">{daily_chart(cur, now.date())}</div></div></div>
<div class="grid two">
<div class="card"><h2>🗂 Hoàn thành theo nhóm</h2>{hbars(cat_rows, "Chưa có việc nào đến hạn.")}</div>
<div class="card"><h2>🌗 Hoàn thành theo buổi</h2>{hbars(part_rows, "Chưa có việc nào đến hạn.")}
{f'<p class="hint" style="margin:10px 0 0">⭐ Việc ưu tiên cao: {stats.pct(cur.high.rate)} hoàn thành '
 f'({cur.high.done}/{cur.high.evaluable}).</p>' if cur.high.evaluable else ""}</div>
</div>"""

        # --- Báo cáo tuần ---
        rep = latest_weekly(db)
        rep_html = (f'<div class="report">{E(rep["text"])}</div><p class="hint" style="margin:10px 0 0">'
                    f'{E(rep["range"])} · {"✨ viết bởi AI" if rep.get("by_ai") else "tự tổng hợp"}</p>'
                    if rep else '<div class="empty">Chưa có. Bot tự gửi vào tối Chủ nhật, hoặc bấm “Tạo ngay”.</div>')
        report = f"""<div class="grid wide"><div class="card"><h2>🗓 Đánh giá tuần
<form method="post" action="/report"><button class="link">Tạo ngay</button></form></h2>{rep_html}</div></div>"""

        # --- Danh sách việc ---
        tabs = "".join(f'<a href="/?{urlencode({"view": v, "range": rng})}#tasks" class="{"on" if v == view else ""}">'
                       f'{label}</a>' for v, label in (("today", "Hôm nay"), ("week", "7 ngày tới"), ("ideas", "💡 Ý tưởng")))
        if view == "week":
            groups = []
            for d in range(1, 8):
                ds = start + timedelta(days=d)
                items = db.tasks_between(ds, ds + timedelta(days=1), include_done=False)
                label = "Ngày mai" if d == 1 else f"{WEEKDAYS_SHORT[ds.weekday()]} {ds:%d/%m}"
                groups.append(self._group(label, items))
            tasks = "".join(groups) or '<div class="empty">7 ngày tới chưa có việc nào.</div>'
            tasks += self._group("Chưa có giờ", db.undated_tasks())
        elif view == "ideas":
            ideas = db.ideas()
            tasks = (f'<ul class="tasks">{"".join(self._row(i) for i in ideas)}</ul>' if ideas else
                     '<div class="empty">Chưa có ý tưởng. Gõ “ý tưởng: …” ở ô trên.</div>')
        else:
            tasks = (self._group("⏰ Quá hạn", overdue, with_day=True, cls="over")
                     + self._group("Hôm nay", today)
                     + self._group("Chưa có giờ", db.undated_tasks())) or \
                '<div class="empty">Hôm nay chưa có việc nào. Thêm việc ở ô phía trên.</div>'
        task_card = f"""<div class="grid wide" id="tasks"><div class="card"><h2>📋 Việc của bạn</h2>
<nav class="tabs">{tabs}</nav>{tasks}</div></div>"""

        seg = "".join(f'<a href="/?{urlencode({"range": r, "view": view})}" class="{"on" if r == rng else ""}">'
                      f'{r} ngày</a>' for r in (7, 30))
        hello = "Chào buổi sáng" if now.hour < 11 else "Chào buổi chiều" if now.hour < 18 else "Chào buổi tối"
        warn = (f'<div class="flash">⚠️ Chưa kết nối được cơ sở dữ liệu: {E(self.db_warning)}. '
                f'Dữ liệu sẽ mất khi khởi động lại.</div>' if self.db_warning else "")
        body = f"""<div class="wrap">
<div class="top"><div><h1>{hello} 👋</h1><div class="sub">{stats.WEEKDAYS[now.weekday()]}, {now:%d/%m/%Y} · {now:%H:%M}</div></div>
<div style="display:flex;gap:14px;align-items:center"><nav class="seg">{seg}</nav>
<form method="post" action="/logout"><button class="link">Đăng xuất</button></form></div></div>
{warn}{f'<div class="flash">{E(msg)}</div>' if msg else ''}
<form class="add" method="post" action="/add"><input name="text" autocomplete="off" required
 placeholder="VD: mai 9h nộp báo cáo ! #congviec · ý tưởng: làm video"><button class="btn">Thêm</button></form>
<p class="hint">Gõ như nhắn Telegram. Thêm <b>!</b> hoặc “gấp” để đánh dấu ưu tiên ★, <b>#suckhoe</b>, <b>#congviec</b>…
để chọn nhóm (không ghi thì bot tự đoán). Hiểu câu: {self.parser.mode}.</p>
{kpis}{smart}{charts}{report}{task_card}
</div>"""
        return page("Dashboard công việc", body)

    def login_page(self, req: web.Request, error: str = "") -> web.Response:
        pw_form = ("""<form method="post" action="/login"><input type="password" name="password"
placeholder="Mật khẩu" required autofocus><button class="btn">Đăng nhập</button></form>"""
                   if self.auth.password else "")
        body = f"""<div class="login"><h1 style="margin-top:0">Dashboard <span style="color:var(--accent)">công việc</span></h1>
<p>Mở Telegram, gõ <b>/web</b> cho bot để nhận link đăng nhập.</p>
{f'<div class="flash">{E(error)}</div>' if error else ''}{pw_form}
{'' if self.auth.password else '<p class="hint">Muốn đăng nhập bằng mật khẩu: đặt biến DASHBOARD_PASSWORD trên Render.</p>'}
</div>"""
        return page("Đăng nhập", body)

    async def login_link(self, req: web.Request) -> web.StreamResponse:
        if not self.auth.check_login(req.query.get("t")):
            return self.login_page(req, "Link đăng nhập đã hết hạn hoặc không đúng. Gõ /web để lấy link mới.")
        resp = web.HTTPFound("/")
        self._set_session(resp, req)
        return resp

    async def login_password(self, req: web.Request) -> web.StreamResponse:
        form = await req.post()
        if not self.auth.check_password(str(form.get("password", ""))):
            return self.login_page(req, "Sai mật khẩu.")
        resp = web.HTTPFound("/")
        self._set_session(resp, req)
        return resp

    async def logout(self, req: web.Request) -> web.StreamResponse:
        resp = web.HTTPFound("/")
        resp.del_cookie(COOKIE)
        return resp

    async def add(self, req: web.Request) -> web.StreamResponse:
        if not self._authed(req):
            raise web.HTTPFound("/")
        text = str((await req.post()).get("text", "")).strip()
        if not text:
            raise self._back(req)
        result = await self.parser.parse(text, datetime.now(self.tz))
        if not result.items:
            raise self._back(req, result.reply or "Chưa hiểu, thử lại nhé.")
        names = []
        for p in result.items:
            item = await self.svc.add_parsed(p)
            when = self.svc.fmt_when(item)
            names.append(item.title + (f" ({when})" if when else ""))
        kind = "ý tưởng" if all(p.kind == "idea" for p in result.items) else "việc"
        raise self._back(req, f"Đã thêm {kind}: " + "; ".join(names),
                         view="ideas" if kind == "ý tưởng" else "")

    async def item_action(self, req: web.Request) -> web.StreamResponse:
        if not self._authed(req):
            raise web.HTTPFound("/")
        item_id = int(req.match_info["id"])
        form = await req.post()
        action = str(form.get("a", ""))
        svc = self.svc
        if action == "cat":
            res = svc.set_category(item_id, str(form.get("category", "")))
            raise self._back(req, "🗂 Đã đổi nhóm" if res else "Không đổi được nhóm.")
        if action == "prio":
            res = svc.toggle_priority(item_id)
            raise self._back(req, ("★ Đã đánh dấu ưu tiên cao" if res.priority == "high" else "Đã bỏ ưu tiên")
                             if res else "")
        actions = {
            "done": (svc.mark_done, (), "✅ Đã xong"),
            "snooze15": (svc.snooze, (15,), "⏰ Đã hoãn 15 phút"),
            "snooze60": (svc.snooze, (60,), "⏰ Đã hoãn 1 giờ"),
            "tomorrow": (svc.move_to_tomorrow, (), "➡️ Đã dời sang mai"),
            "cancel": (svc.cancel, (), "🗑 Đã hủy"),
            "stop": (svc.stop_series, (), "⛔ Đã dừng lặp lại"),
        }
        if action not in actions:
            raise self._back(req)
        fn, args, note = actions[action]
        res = await fn(item_id, *args)
        raise self._back(req, note if res else "Mục này đã được xử lý rồi.")

    async def make_report(self, req: web.Request) -> web.StreamResponse:
        if not self._authed(req):
            raise web.HTTPFound("/")
        if self.weekly is None:
            raise self._back(req, "Chưa bật báo cáo tuần.")
        rep = await self.weekly()
        raise self._back(req, "🗓 Đã tạo đánh giá tuần" + (" (AI)" if rep.get("by_ai") else ""))

    async def health(self, req: web.Request) -> web.Response:
        return web.Response(text="OK")

    def app(self) -> web.Application:
        app = web.Application()
        app.add_routes([
            web.get("/", self.index),
            web.get("/healthz", self.health),
            web.get("/login", self.login_link),
            web.post("/login", self.login_password),
            web.post("/logout", self.logout),
            web.post("/add", self.add),
            web.post("/report", self.make_report),
            web.post(r"/item/{id:\d+}", self.item_action),
        ])
        return app
