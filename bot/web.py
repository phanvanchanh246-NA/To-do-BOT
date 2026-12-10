"""Dashboard web: hiệu suất, gợi ý thông minh, biểu đồ và danh sách việc (chạy chung tiến trình với bot).

Đăng nhập:
  - Gõ /web trong Telegram → bot gửi link đăng nhập dùng một lần (hết hạn sau 15 phút), hoặc
  - Đặt biến DASHBOARD_PASSWORD rồi đăng nhập bằng mật khẩu.
"""
import hashlib
import hmac
import html
import logging
import re
import time as _time
from datetime import datetime, timedelta, time
from typing import Awaitable, Callable
from urllib.parse import urlencode

from aiohttp import web

from . import stats
from .assistant import Assistant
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
:root{color-scheme:light;--page:#f4f5f8;--card:#fff;--ink:#16181d;--muted:#5f6470;--faint:#9097a3;
--line:#e8eaef;--grid:#eceef2;--accent:#e8590c;--accent-2:#ff8a3d;--accent-soft:#fff3eb;--blue:#257de0;
--good:#0aac23;--good-ink:#006c10;--late:#f18a59;--bad:#dc3c3d;--bad-ink:#b42324;--chip:#f1f3f6;
--shadow:0 1px 2px rgba(16,24,40,.04),0 4px 16px rgba(16,24,40,.05);--r:18px}
*{box-sizing:border-box}
body{margin:0;font:15px/1.5 "Inter",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--ink);
background:radial-gradient(1200px 380px at 10% -80px,#ffe9db 0,rgba(255,233,219,0) 70%),var(--page);
-webkit-font-smoothing:antialiased}
a{color:inherit}
button{font:inherit;color:inherit}
.wrap{max-width:1180px;margin:0 auto;padding:18px 20px 70px}
.bar{display:flex;align-items:center;justify-content:space-between;margin-bottom:14px}
.brand{display:flex;align-items:center;gap:9px;font-weight:700;font-size:16px;letter-spacing:-.01em}
.brand i{width:30px;height:30px;border-radius:10px;display:grid;place-items:center;color:#fff;font-style:normal;
background:linear-gradient(135deg,var(--accent-2),var(--accent));box-shadow:0 4px 12px rgba(232,89,12,.3)}
.link{background:none;border:0;color:var(--muted);text-decoration:none;cursor:pointer;font-size:13.5px;padding:6px 10px;border-radius:9px}
.link:hover{background:rgba(0,0,0,.05);color:var(--ink)}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:18px 20px;box-shadow:var(--shadow);min-width:0}
.card h2{font-size:15.5px;margin:0 0 14px;display:flex;justify-content:space-between;align-items:center;gap:8px;letter-spacing:-.01em}
.card h2 small{font-weight:500;color:var(--faint);font-size:12.5px}
/* ---- hero ---- */
.hero{display:grid;grid-template-columns:1fr auto;gap:18px;align-items:center;padding:22px 24px;margin-bottom:16px;
background:linear-gradient(135deg,#fff 0,#fff 55%,#fff6f0 100%)}
.hero h1{font-size:27px;margin:0;letter-spacing:-.02em;line-height:1.2}
.hero .sub{color:var(--muted);font-size:14px;margin-top:4px}
.hero .sum{margin-top:10px;display:flex;flex-wrap:wrap;gap:8px}
.pill{display:inline-flex;align-items:center;gap:6px;border-radius:999px;padding:4px 11px;font-size:13px;font-weight:600;background:var(--chip)}
.pill.bad{background:#fdecec;color:var(--bad-ink)}.pill.good{background:#e9f7ec;color:var(--good-ink)}
.pill.warm{background:var(--accent-soft);color:#a8410a}
.ring{position:relative;width:104px;height:104px}
.ring svg{width:104px;height:104px;transform:rotate(-90deg)}
.ring .in{position:absolute;inset:0;display:grid;place-items:center;text-align:center;line-height:1.1}
.ring b{font-size:26px;letter-spacing:-.02em}.ring small{display:block;font-size:11.5px;color:var(--muted);font-weight:500}
.add{grid-column:1/-1;display:flex;gap:8px;background:#fff;border:1.5px solid var(--line);border-radius:14px;padding:5px;
transition:border-color .15s,box-shadow .15s}
.add:focus-within{border-color:var(--accent);box-shadow:0 0 0 4px rgba(232,89,12,.12)}
.add input{flex:1;min-width:0;border:0;outline:0;padding:10px 12px;font:inherit;font-size:15.5px;background:transparent}
.btn{border:0;border-radius:10px;background:linear-gradient(135deg,var(--accent-2),var(--accent));color:#fff;font-weight:600;
padding:0 22px;cursor:pointer;box-shadow:0 2px 8px rgba(232,89,12,.28)}
.btn:hover{filter:brightness(1.05)}
.hint{grid-column:1/-1;color:var(--muted);font-size:12.5px;margin:-8px 2px 0}
.hint code{background:var(--chip);border-radius:6px;padding:1px 6px;font-family:inherit;font-size:12px;color:var(--ink)}
.flash{background:var(--accent-soft);border:1px solid #ffd9c2;border-radius:14px;padding:11px 15px;margin-bottom:14px;font-size:14px}
.answer{border-left:4px solid var(--accent);margin-bottom:16px}
.answer .q{font-size:13px;color:var(--muted);margin-bottom:6px}
.answer .a{white-space:pre-line;font-size:14.5px;line-height:1.65}
/* ---- bố cục ---- */
.main{display:grid;grid-template-columns:minmax(0,1.7fr) minmax(0,1fr);gap:16px;align-items:start;margin-bottom:16px}
.side{display:grid;gap:16px}
.grid{display:grid;gap:16px;margin-bottom:16px}
.two{grid-template-columns:1fr 1fr}
.section{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:30px 2px 12px}
.section h3{margin:0;font-size:18px;letter-spacing:-.01em}
.seg{display:inline-flex;background:#e9ebf0;border-radius:11px;padding:3px}
.seg a{padding:5px 12px;border-radius:8px;text-decoration:none;font-size:13px;color:var(--muted);font-weight:500}
.seg a.on{background:#fff;color:var(--ink);box-shadow:0 1px 3px rgba(0,0,0,.1)}
/* ---- danh sách việc ---- */
.tasks-card{padding:18px 14px 10px}
.tasks-card h2{padding:0 6px}
.tabs{display:flex;gap:4px;background:var(--chip);border-radius:12px;padding:4px;margin:0 6px 6px}
.tabs a{flex:1;text-align:center;padding:7px 10px;border-radius:9px;text-decoration:none;font-size:13.5px;font-weight:500;color:var(--muted)}
.tabs a.on{background:#fff;color:var(--ink);box-shadow:0 1px 3px rgba(0,0,0,.08)}
.tabs a .n{display:inline-block;min-width:18px;margin-left:4px;padding:0 5px;border-radius:999px;background:#e2e5ea;font-size:11.5px;color:var(--ink)}
.tabs a.on .n{background:var(--accent);color:#fff}
.group{font-size:12px;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:var(--faint);margin:16px 8px 6px;display:flex;gap:6px;align-items:center}
.group.over{color:var(--bad-ink)}
ul.tasks{list-style:none;margin:0;padding:0;display:grid;gap:6px}
ul.tasks li{position:relative;display:flex;align-items:center;gap:12px;padding:11px 12px 11px 14px;border-radius:14px;
background:#fff;border:1px solid var(--line);transition:box-shadow .15s,border-color .15s}
ul.tasks li::before{content:"";position:absolute;left:0;top:10px;bottom:10px;width:4px;border-radius:0 4px 4px 0;background:var(--c,#9aa0a6)}
ul.tasks li:hover{border-color:#d9dce3;box-shadow:0 2px 10px rgba(16,24,40,.06)}
ul.tasks li.over{background:#fffafa;border-color:#f6d5d5}
.check{width:24px;height:24px;flex-shrink:0;border-radius:50%;border:2px solid #c5cad3;background:#fff;cursor:pointer;
display:grid;place-items:center;padding:0;color:transparent;font-size:13px;font-weight:700;transition:all .15s}
.check:hover{border-color:var(--good);color:var(--good);background:#effaf1}
li.done .check{background:var(--good);border-color:var(--good);color:#fff;cursor:default}
.ttl{flex:1;min-width:0}
.ttl .name{font-weight:500;word-break:break-word;line-height:1.35}
li.done .ttl .name{text-decoration:line-through;color:var(--faint)}
.meta{display:flex;flex-wrap:wrap;gap:6px;margin-top:5px;font-size:12px;color:var(--muted);align-items:center}
.time{display:inline-flex;align-items:center;gap:4px;font-weight:600;font-variant-numeric:tabular-nums;color:var(--ink);
background:var(--chip);border-radius:7px;padding:1px 7px}
.over .time{background:#fdecec;color:var(--bad-ink)}
.chip{display:inline-flex;align-items:center;gap:5px;background:var(--chip);border-radius:7px;padding:1px 7px;font-size:12px;color:var(--ink)}
.chip select{border:0;background:transparent;font:inherit;color:inherit;padding:0;cursor:pointer;appearance:none;-webkit-appearance:none}
.dot{width:8px;height:8px;border-radius:50%;display:inline-block;flex-shrink:0}
.acts{display:flex;gap:4px;flex-shrink:0;opacity:.55;transition:opacity .15s}
li:hover .acts{opacity:1}
.acts button{border:0;background:var(--chip);border-radius:9px;padding:6px 9px;font-size:12.5px;cursor:pointer;white-space:nowrap}
.acts button:hover{background:#e4e7ec}
.star{border:0;background:none;padding:2px;font-size:18px;line-height:1;color:#d3d6dc;cursor:pointer}
.star:hover{color:#f2a600}.star.on{color:#f2a600}
details.donebox{margin:12px 6px 4px}
details.donebox summary{cursor:pointer;color:var(--muted);font-size:13px;font-weight:600;padding:6px 2px;list-style:none}
details.donebox summary::-webkit-details-marker{display:none}
details.donebox summary::before{content:"▸ ";color:var(--faint)}details.donebox[open] summary::before{content:"▾ "}
.empty{color:var(--muted);font-size:14px;padding:22px 10px;text-align:center}
.empty b{display:block;font-size:30px;margin-bottom:4px}
/* ---- hiệu suất ---- */
.kpis{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.kpi{background:#fafbfc;border:1px solid var(--line);border-radius:14px;padding:12px 14px}
.kpi .label{color:var(--muted);font-size:12.5px;font-weight:500}
.kpi .num{font-size:28px;font-weight:700;letter-spacing:-.02em;line-height:1.15;margin:3px 0 1px}
.kpi .foot{font-size:12px;color:var(--muted)}
.kpi.alert .num{color:var(--bad-ink)}
.delta{font-weight:600}.delta.up{color:var(--good-ink)}.delta.down{color:var(--bad-ink)}
.ins{list-style:none;margin:0;padding:0;display:grid;gap:8px}
.ins li{display:flex;gap:10px;padding:10px 12px;border-radius:12px;background:#f7f8fa;font-size:13.5px;align-items:flex-start;line-height:1.45}
.ins li .ic{font-size:17px;line-height:1.3}
.ins li .tag{font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;display:block;margin-bottom:1px}
.ins li.warn .tag{color:var(--bad-ink)}.ins li.tip .tag{color:#9a5b00}.ins li.good .tag{color:var(--good-ink)}
.ins li.warn{background:#fdf3f3}.ins li.good{background:#f0f9f2}.ins li.tip{background:#fff8ec}
.legend{display:flex;flex-wrap:wrap;gap:14px;font-size:12.5px;color:var(--muted);margin:2px 0 8px}
.legend span{display:inline-flex;align-items:center;gap:6px}
.sw{width:10px;height:10px;border-radius:3px;display:inline-block}
.chartbox{max-width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}
svg.chart{width:100%;height:auto;display:block}
svg.chart text{font:11px system-ui,sans-serif;fill:#666}
svg.chart .hit:hover{fill:rgba(0,0,0,.04)}
details.tbl{margin-top:8px;font-size:13px}details.tbl summary{cursor:pointer;color:var(--muted)}
table{border-collapse:collapse;width:100%;margin-top:8px;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:4px 6px;border-bottom:1px solid var(--line);font-size:12.5px}
th:first-child,td:first-child{text-align:left}
.hbar{display:grid;grid-template-columns:120px 1fr 86px;gap:10px;align-items:center;margin:9px 0;font-size:13.5px}
.hbar>span:first-child{display:flex;align-items:center;gap:7px}
.hbar .track{height:10px;background:var(--grid);border-radius:4px;overflow:hidden}
.hbar .track i{display:block;height:100%;background:var(--blue);border-radius:0 4px 4px 0}
.hbar .val{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.hbar .val small{color:var(--muted)}
.report{white-space:pre-wrap;font-size:14px;line-height:1.65}
.foot-hint{color:var(--muted);font-size:12.5px;margin:10px 0 0}
.login{max-width:400px;margin:12vh auto;background:#fff;border:1px solid var(--line);border-radius:20px;padding:30px;box-shadow:var(--shadow)}
.login input{width:100%;padding:12px;border:1px solid var(--line);border-radius:11px;margin:10px 0;font:inherit}
.login .btn{width:100%;padding:12px}
@media (max-width:960px){.main{grid-template-columns:1fr}.two{grid-template-columns:1fr}}
@media (max-width:560px){.wrap{padding:12px 10px 60px}.hero{padding:18px 16px;gap:12px}.hero h1{font-size:22px}
.ring,.ring svg{width:84px;height:84px}.ring b{font-size:21px}
.tasks-card{padding:14px 8px 8px}ul.tasks li{gap:10px;padding:10px 10px 10px 12px;flex-wrap:wrap}
ul.tasks li{flex-wrap:nowrap}.acts{opacity:1;gap:3px}.acts button{padding:6px 7px}.acts .wide{display:none}
.hero .sum .next,.hint .more{display:none}.tabs a{font-size:12.5px;padding:7px 4px;white-space:nowrap}
.tabs a .n{margin-left:3px}.add input{font-size:15px}
.hbar{grid-template-columns:96px 1fr 84px;gap:8px}.chartbox svg.chart{min-width:520px}.btn{padding:0 16px}}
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
            f'<details class="tbl"><summary>Xem bảng số liệu</summary><table><tr><th>Ngày</th><th>Đúng hạn</th>'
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
    return re.sub(r"<[^>]+>", "", s)


class Dashboard:
    def __init__(self, svc: TodoService, parser: MessageParser, auth: Auth, db_warning: str | None = None,
                 weekly: Callable[[], Awaitable[dict]] | None = None, assistant: Assistant | None = None):
        self.svc, self.parser, self.auth, self.db_warning = svc, parser, auth, db_warning
        self.weekly = weekly  # hàm tạo báo cáo tuần (gắn từ main)
        self.assistant = assistant or Assistant(svc, parser.client, parser.model)
        self._last_answer: tuple[str, str] | None = None  # (câu hỏi, trả lời HTML) — chỉ một người dùng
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
        today = datetime.now(self.tz).date()
        if not with_day or local.date() == today:
            day = "" if not with_day else " · hôm nay"
        elif local.date() == today + timedelta(days=1):
            day = " · mai"
        elif local.date() == today - timedelta(days=1):
            day = " · hôm qua"
        else:
            day = f" · {WEEKDAYS_SHORT[local.weekday()]} {local:%d/%m}"
        return f'<span class="time">🕒 {E(hour)}{day}</span>'

    def _cat_chip(self, item: Item) -> str:
        opts = "".join(f'<option value="{k}"{" selected" if k == item.category else ""}>{icon} {name}</option>'
                       for k, (name, icon) in CATEGORIES.items())
        return (f'<form method="post" action="/item/{item.id}" class="chip"><input type="hidden" name="a" value="cat">'
                f'<select name="category" data-autosubmit aria-label="Đổi nhóm">{opts}</select></form>')

    def _row(self, item: Item, with_day: bool = False, over: bool = False) -> str:
        meta = [m for m in (self._when(item, with_day), self._cat_chip(item)) if m]
        if item.recurrence in RECUR_LABEL:
            meta.append("🔁 " + RECUR_LABEL[item.recurrence])
        if item.snooze_count:
            meta.append(f"đã hoãn {item.snooze_count} lần")
        if item.gcal_event_id:
            meta.append('<span title="Đã có trên Google Calendar">📆</span>')
        star = (f'<form method="post" action="/item/{item.id}"><button class="star{" on" if item.priority == "high" else ""}"'
                f' name="a" value="prio" title="Ưu tiên cao" aria-label="Ưu tiên cao">★</button></form>')
        acts = ""
        if item.status == "pending":
            check = (f'<form method="post" action="/item/{item.id}"><button class="check" name="a" value="done" '
                     f'title="Đánh dấu xong" aria-label="Đánh dấu xong">✓</button></form>')
            btn = lambda a, label, tip: f'<button name="a" value="{a}" title="{tip}">{label}</button>'
            parts = []
            if item.kind == "task" and item.due_at:
                parts += [btn("snooze60", "+1h", "Hoãn 1 giờ").replace("<button", '<button class="wide"', 1),
                          btn("tomorrow", "→ Mai", "Dời sang mai")]
            parts.append(btn("cancel", "🗑", "Hủy" + (" lần này" if item.recurrence != "none" else "")))
            acts = f'<form class="acts" method="post" action="/item/{item.id}">{"".join(parts)}</form>'
        else:
            check = '<span class="check" aria-label="Đã xong">✓</span>'
        cls = " ".join(c for c in ("done" if item.status == "done" else "", "over" if over else "") if c)
        color = CAT_COLORS.get(item.category, CAT_COLORS["khac"])
        return (f'<li class="{cls}" style="--c:{color}">{check}<div class="ttl"><div class="name">{E(item.title)}</div>'
                f'<div class="meta">{"".join(meta)}</div></div>{star}{acts}</li>')

    def _group(self, title: str, items: list[Item], with_day=False, cls="") -> str:
        if not items:
            return ""
        return (f'<div class="group {cls}">{title} · {len(items)}</div>'
                f'<ul class="tasks">{"".join(self._row(i, with_day, over=cls == "over") for i in items)}</ul>')

    @staticmethod
    def _empty(icon: str, text: str) -> str:
        return f'<div class="empty"><b>{icon}</b>{text}</div>'

    @staticmethod
    def _ring(done: int, total: int) -> str:
        p = done / total if total else 0
        c = 2 * 3.14159 * 44
        col = ST_GOOD if total and done == total else "#e8590c"
        return (f'<div class="ring" title="{done}/{total} việc hôm nay đã xong"><svg viewBox="0 0 104 104">'
                f'<circle cx="52" cy="52" r="44" fill="none" stroke="#eef0f3" stroke-width="10"/>'
                f'<circle cx="52" cy="52" r="44" fill="none" stroke="{col}" stroke-width="10" stroke-linecap="round" '
                f'stroke-dasharray="{c * p:.1f} {c:.1f}"/></svg>'
                f'<div class="in"><div><b>{done}/{total}</b><small>hôm nay</small></div></div></div>')

    # ---------- trang chính ----------
    async def index(self, req: web.Request) -> web.Response:
        if not self._authed(req):
            return self.login_page(req)
        db, tz = self.svc.db, self.tz
        rng = 30 if req.query.get("range") == "30" else 7
        view = req.query.get("view", "today")
        now = datetime.now(tz)
        start = datetime.combine(now.date(), time(0, 0), tzinfo=tz)
        today = db.tasks_between(start, start + timedelta(days=1))
        today_left = [i for i in today if i.status == "pending"]
        today_done = [i for i in today if i.status == "done"]
        overdue = db.overdue(start)
        undated = db.undated_tasks()
        week = {d: db.tasks_between(start + timedelta(days=d), start + timedelta(days=d + 1), include_done=False)
                for d in range(1, 8)}
        ideas = db.ideas()
        msg = req.query.get("msg", "")

        # --- Hero: lời chào + vòng tiến độ hôm nay + ô nhập / hỏi ---
        hello = "Chào buổi sáng" if now.hour < 11 else "Chào buổi chiều" if now.hour < 18 else "Chào buổi tối"
        pills = []
        if overdue:
            pills.append(f'<span class="pill bad">⏰ {len(overdue)} quá hạn</span>')
        if today_left:
            pills.append(f'<span class="pill warm">📋 Còn {len(today_left)} việc hôm nay</span>')
        elif today:
            pills.append('<span class="pill good">🎉 Xong hết việc hôm nay</span>')
        else:
            pills.append('<span class="pill">Hôm nay chưa có việc</span>')
        nxt = next((i for i in today_left if i.due_at and not i.all_day and i.due_at >= now), None)
        if nxt:
            pills.append(f'<span class="pill next">Tiếp theo: {nxt.due_at.astimezone(tz):%H:%M} {E(nxt.title[:40])}</span>')
        hero = f"""<div class="card hero"><div><h1>{hello} 👋</h1>
<div class="sub">{stats.WEEKDAYS[now.weekday()]}, {now:%d/%m/%Y}</div><div class="sum">{"".join(pills)}</div></div>
{self._ring(len(today_done), len(today))}
<form class="add" method="post" action="/add"><input name="text" autocomplete="off" required
 placeholder="Thêm việc hoặc hỏi bot…"><button class="btn">Gửi</button></form>
<p class="hint">VD: <code>mai 9h họp team !</code> <code>mai có việc gì?</code>
<span class="more"><code>việc nào quá hạn?</code> · <code>!</code> = ưu tiên, <code>#congviec</code> = nhóm
· Hiểu câu: {self.parser.mode}</span></p></div>"""

        answer = ""
        if req.query.get("ask") and self._last_answer:
            q, a = self._last_answer
            a = re.sub(r"\s*/x\d+", "", a).replace("⬜", "○")  # mã /x12 chỉ bấm được trong Telegram
            answer = (f'<div class="card answer"><div class="q">Bạn hỏi: “{E(q)}”</div>'
                      f'<div class="a">{a}</div></div>')

        # --- Danh sách việc (đưa lên đầu) ---
        n_week = sum(len(v) for v in week.values())
        tab_def = (("today", "Hôm nay", len(overdue) + len(today_left) + len(undated)),
                   ("week", "7 ngày tới", n_week), ("ideas", "💡 Ý tưởng", len(ideas)))
        tabs = "".join(f'<a href="/?{urlencode({"view": v, "range": rng})}#tasks" class="{"on" if v == view else ""}">'
                       f'{label}<span class="n">{n}</span></a>' for v, label, n in tab_def)
        if view == "week":
            groups = [self._group("Ngày mai" if d == 1 else
                                  f"{stats.WEEKDAYS[(start + timedelta(days=d)).weekday()]} "
                                  f"{start + timedelta(days=d):%d/%m}", items, with_day=False)
                      for d, items in week.items()]
            tasks = "".join(groups) or self._empty("🗓", "7 ngày tới chưa có việc nào.")
            tasks += self._group("Chưa có giờ", undated)
        elif view == "ideas":
            tasks = (f'<ul class="tasks" style="margin-top:12px">{"".join(self._row(i) for i in ideas)}</ul>'
                     if ideas else self._empty("💡", "Chưa có ý tưởng. Gõ “ý tưởng: …” ở ô phía trên."))
        else:
            tasks = (self._group("⏰ Quá hạn", overdue, with_day=True, cls="over")
                     + self._group("Hôm nay", today_left)
                     + self._group("Chưa có giờ", undated))
            if not tasks:
                tasks = (self._empty("🎉", "Bạn đã xong hết việc hôm nay!") if today_done else
                         self._empty("☕", "Hôm nay chưa có việc nào. Thêm việc ở ô phía trên."))
            if today_done:
                tasks += (f'<details class="donebox"><summary>Đã xong hôm nay · {len(today_done)}</summary>'
                          f'<ul class="tasks">{"".join(self._row(i) for i in today_done)}</ul></details>')
        task_card = f"""<div class="card tasks-card" id="tasks"><h2>📋 Việc cần làm
<small>bấm ○ khi làm xong</small></h2><nav class="tabs">{tabs}</nav>{tasks}</div>"""

        # --- Hiệu suất (cột phải) ---
        cur = stats.compute(db, tz, *stats.period(tz, rng))
        prev = stats.compute(db, tz, *stats.period(tz, rng, 1))
        rate, prate = cur.total.rate, prev.total.rate
        delta = ""
        if rate is not None and prate is not None:
            d = round((rate - prate) * 100)
            delta = (f'<span class="delta {"up" if d > 0 else "down"}">{"▲" if d > 0 else "▼"} {abs(d)} điểm</span>'
                     if d else "Bằng kỳ trước")
        seg = "".join(f'<a href="/?{urlencode({"range": r, "view": view})}" class="{"on" if r == rng else ""}">'
                      f'{r} ngày</a>' for r in (7, 30))
        kpis = f"""<div class="kpis">
<div class="kpi"><div class="label">Hoàn thành</div><div class="num">{stats.pct(rate)}</div>
<div class="foot">{cur.total.done}/{cur.total.evaluable} việc{" · " + delta if delta else ""}</div></div>
<div class="kpi"><div class="label">Đúng hạn</div><div class="num">{stats.pct(cur.total.on_time_rate)}</div>
<div class="foot">trễ TB {stats.fmt_minutes(cur.avg_late_min)}</div></div>
<div class="kpi{" alert" if overdue else ""}"><div class="label">Quá hạn</div><div class="num">{len(overdue)}</div>
<div class="foot">{"cần xử lý" if overdue else "không có 👍"}</div></div>
<div class="kpi"><div class="label">Đã hoãn</div><div class="num">{cur.snoozes}</div>
<div class="foot">lần trong {rng} ngày</div></div></div>"""
        tone_label = {"warn": "Cần chú ý", "tip": "Gợi ý", "good": "Làm tốt"}
        ins = "".join(f'<li class="{i.tone}"><span class="ic">{i.icon}</span><span><span class="tag">'
                      f'{tone_label[i.tone]}</span>{E(i.text)}</span></li>'
                      for i in stats.insights(db, tz, cur, prev, now))
        side = f"""<div class="side">
<div class="card"><h2>⚡ Hiệu suất <nav class="seg">{seg}</nav></h2>{kpis}</div>
<div class="card"><h2>💡 Gợi ý cho bạn</h2><ul class="ins">{ins}</ul></div></div>"""

        # --- Phân tích chi tiết (bên dưới) ---
        cat_rows = [(f'<i class="dot" style="background:{CAT_COLORS.get(k, CAT_COLORS["khac"])}"></i>'
                     f'{CATEGORIES.get(k, CATEGORIES["khac"])[0]}', b) for k, b in cur.by_category.items()]
        part_order = {"Sáng": 0, "Chiều": 1, "Tối": 2, "Cả ngày": 3}
        part_rows = sorted(cur.by_part.items(), key=lambda x: part_order.get(x[0], 9))
        rep = latest_weekly(db)
        rep_html = (f'<div class="report">{E(rep["text"])}</div><p class="foot-hint">'
                    f'{E(rep["range"])} · {"✨ viết bởi AI" if rep.get("by_ai") else "tự tổng hợp"}</p>'
                    if rep else '<div class="empty">Chưa có. Bot tự gửi vào tối Chủ nhật, hoặc bấm “Tạo ngay”.</div>')
        analysis = f"""<div class="section"><h3>📈 Phân tích {rng} ngày</h3></div>
<div class="grid"><div class="card"><h2>📊 Kết quả theo ngày <small>rê chuột / chạm vào cột để xem số</small></h2>
<div class="chartbox">{daily_chart(cur, now.date())}</div></div></div>
<div class="grid two">
<div class="card"><h2>🗂 Hoàn thành theo nhóm</h2>{hbars(cat_rows, "Chưa có việc nào đến hạn.")}</div>
<div class="card"><h2>🌗 Hoàn thành theo buổi</h2>{hbars(part_rows, "Chưa có việc nào đến hạn.")}
{f'<p class="foot-hint">⭐ Việc ưu tiên cao: {stats.pct(cur.high.rate)} hoàn thành '
 f'({cur.high.done}/{cur.high.evaluable}).</p>' if cur.high.evaluable else ""}</div></div>
<div class="grid"><div class="card"><h2>🗓 Đánh giá tuần
<form method="post" action="/report"><button class="link">↻ Tạo ngay</button></form></h2>{rep_html}</div></div>"""

        warn = (f'<div class="flash">⚠️ Chưa kết nối được cơ sở dữ liệu: {E(self.db_warning)}. '
                f'Dữ liệu sẽ mất khi khởi động lại.</div>' if self.db_warning else "")
        body = f"""<div class="wrap">
<div class="bar"><div class="brand"><i>✓</i>Checklist</div>
<form method="post" action="/logout"><button class="link">Đăng xuất</button></form></div>
{warn}{f'<div class="flash">{E(msg)}</div>' if msg else ''}
{hero}{answer}
<div class="main">{task_card}{side}</div>
{analysis}
</div>"""
        return page("Checklist công việc", body)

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
        if result.question:
            self._last_answer = (text, await self.assistant.answer(text))
            raise web.HTTPFound("/?ask=1")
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
