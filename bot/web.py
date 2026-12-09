"""Giao diện web xem và quản lý checklist (chạy chung tiến trình với bot Telegram).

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

from aiohttp import web

from .db import Item
from .parser import MessageParser
from .service import TodoService, WEEKDAYS_SHORT, RECUR_LABEL

log = logging.getLogger(__name__)

SESSION_DAYS = 30
LINK_MINUTES = 15
COOKIE = "todo_session"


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
:root{--bg:#f6f4ef;--card:#fff;--ink:#1d1d1f;--muted:#6e6e73;--line:#e6e2d9;--accent:#e8590c;
--ok:#2b8a3e;--warn:#c92a2a;--soft:#fff4e6}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
background:var(--bg);color:var(--ink)}
.wrap{max-width:760px;margin:0 auto;padding:20px 16px 60px}
header{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:16px}
h1{font-size:22px;margin:0}h1 span{color:var(--accent)}
.date{color:var(--muted);font-size:14px}
.stats{display:flex;gap:10px;margin:0 0 16px}
.stat{flex:1;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px}
.stat b{display:block;font-size:22px}.stat small{color:var(--muted)}
.bar{height:6px;background:var(--line);border-radius:4px;overflow:hidden;margin-top:6px}
.bar i{display:block;height:100%;background:var(--ok)}
form.add{display:flex;gap:8px;margin-bottom:6px}
form.add input{flex:1;padding:12px 14px;border:1px solid var(--line);border-radius:10px;font-size:15px;background:#fff}
button{cursor:pointer;border:0;border-radius:10px;font:inherit}
.primary{background:var(--accent);color:#fff;padding:0 18px;font-weight:600}
.hint{color:var(--muted);font-size:13px;margin:0 0 18px}
.flash{background:var(--soft);border:1px solid #ffd8a8;border-radius:10px;padding:10px 12px;margin-bottom:14px}
section{background:var(--card);border:1px solid var(--line);border-radius:14px;margin-bottom:14px;overflow:hidden}
section h2{font-size:14px;letter-spacing:.02em;text-transform:uppercase;color:var(--muted);margin:0;
padding:12px 14px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between}
section.over h2{color:var(--warn)}
ul{list-style:none;margin:0;padding:0}
li{display:flex;align-items:center;gap:10px;padding:10px 14px;border-bottom:1px solid var(--line)}
li:last-child{border-bottom:0}
li.done .t{text-decoration:line-through;color:var(--muted)}
.when{font-variant-numeric:tabular-nums;color:var(--accent);font-weight:600;min-width:58px;font-size:14px}
.over .when{color:var(--warn)}
.when small{display:block;font-weight:500;font-size:12px;color:var(--muted)}
.t{flex:1;word-break:break-word}.t small{display:block;color:var(--muted);font-size:12px}
.acts{display:flex;gap:4px}
.acts button{background:#f1efe9;padding:6px 9px;font-size:13px}
.acts button:hover{background:#e7e3da}
.empty{padding:14px;color:var(--muted)}
.tabs{display:flex;gap:6px;margin:0 0 14px}
.tabs a{padding:7px 12px;border-radius:999px;text-decoration:none;color:var(--ink);background:#ece8df;font-size:14px}
.tabs a.on{background:var(--ink);color:#fff}
.login{max-width:380px;margin:12vh auto;background:#fff;border:1px solid var(--line);border-radius:16px;padding:26px}
.login input{width:100%;padding:12px;border:1px solid var(--line);border-radius:10px;margin:10px 0}
.login .primary{width:100%;padding:12px}
.link{background:none;color:var(--muted);text-decoration:underline;padding:0}
@media (max-width:520px){.acts button{padding:6px 7px}.when{min-width:48px}}
"""


def page(title: str, body: str) -> web.Response:
    return web.Response(content_type="text/html", text=f"""<!doctype html><html lang="vi"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>{CSS}</style></head><body>{body}</body></html>""")


class Dashboard:
    def __init__(self, svc: TodoService, parser: MessageParser, auth: Auth, db_warning: str | None = None):
        self.svc, self.parser, self.auth, self.db_warning = svc, parser, auth, db_warning
        self.tz = svc.tz

    # ---------- tiện ích ----------
    def _authed(self, req: web.Request) -> bool:
        return self.auth.check_session(req.cookies.get(COOKIE))

    def _set_session(self, resp: web.StreamResponse, req: web.Request) -> None:
        resp.set_cookie(COOKIE, self.auth.session_token(), max_age=SESSION_DAYS * 86400,
                        httponly=True, samesite="Lax", secure=req.secure or
                        req.headers.get("X-Forwarded-Proto") == "https")

    def _back(self, msg: str = "", view: str = "") -> web.HTTPFound:
        from urllib.parse import urlencode
        q = {k: v for k, v in (("msg", msg), ("view", view)) if v}
        return web.HTTPFound("/" + ("?" + urlencode(q) if q else ""))

    def _when(self, item: Item, with_day: bool) -> str:
        if item.due_at is None:
            return ""
        local = item.due_at.astimezone(self.tz)
        hour = "Cả ngày" if item.all_day else local.strftime("%H:%M")
        if not with_day:
            return hour
        return f"{hour}<small>{WEEKDAYS_SHORT[local.weekday()]} {local:%d/%m}</small>"

    def _row(self, item: Item, with_day: bool = False) -> str:
        sub = []
        if item.recurrence in RECUR_LABEL:
            sub.append("🔁 " + RECUR_LABEL[item.recurrence])
        if item.gcal_event_id:
            sub.append("📆 trên lịch")
        acts = ""
        if item.status == "pending":
            btn = lambda a, label, tip: (f'<button name="a" value="{a}" title="{tip}">{label}</button>')
            parts = [btn("done", "✅", "Xong")]
            if item.kind == "task" and item.due_at:
                parts += [btn("snooze15", "+15'", "Hoãn 15 phút"), btn("snooze60", "+1h", "Hoãn 1 giờ")]
            parts.append(btn("cancel", "🗑", "Hủy" + (" lần này" if item.recurrence != "none" else "")))
            if item.recurrence != "none":
                parts.append(btn("stop", "⛔", "Dừng lặp lại"))
            acts = f'<form class="acts" method="post" action="/item/{item.id}">{"".join(parts)}</form>'
        cls = "done" if item.status == "done" else ""
        when = self._when(item, with_day)
        return (f'<li class="{cls}"><span class="when">{when}</span>'
                f'<span class="t">{html.escape(item.title)}'
                f'{"<small>" + " · ".join(sub) + "</small>" if sub else ""}</span>{acts}</li>')

    def _section(self, title: str, items: list[Item], with_day=False, cls="", empty="") -> str:
        if not items and not empty:
            return ""
        body = "".join(self._row(i, with_day) for i in items) if items else f'<div class="empty">{empty}</div>'
        return (f'<section class="{cls}"><h2>{title}<span>{len(items)}</span></h2>'
                f'<ul>{body}</ul></section>')

    # ---------- trang ----------
    async def index(self, req: web.Request) -> web.Response:
        if not self._authed(req):
            return self.login_page(req)
        db = self.svc.db
        view = req.query.get("view", "today")
        now = datetime.now(self.tz)
        start = datetime.combine(now.date(), time(0, 0), tzinfo=self.tz)
        today = db.tasks_between(start, start + timedelta(days=1))
        done = sum(1 for i in today if i.status == "done")
        pct = int(done * 100 / len(today)) if today else 0
        overdue = db.overdue(start)
        msg = req.query.get("msg", "")

        tabs = "".join(f'<a href="/?view={v}" class="{"on" if v == view else ""}">{label}</a>'
                       for v, label in (("today", "Hôm nay"), ("week", "7 ngày"), ("ideas", "Ý tưởng")))
        if view == "week":
            days = []
            for d in range(1, 8):
                ds = start + timedelta(days=d)
                items = db.tasks_between(ds, ds + timedelta(days=1), include_done=False)
                label = "Ngày mai" if d == 1 else f"{WEEKDAYS_SHORT[ds.weekday()]} {ds:%d/%m}"
                days.append(self._section(label, items))
            content = "".join(days) or '<section><div class="empty">7 ngày tới chưa có việc nào.</div></section>'
            content += self._section("Chưa có giờ", db.undated_tasks())
        elif view == "ideas":
            content = self._section("💡 Ý tưởng", db.ideas(), empty="Chưa có ý tưởng. Gõ “ý tưởng: …” ở ô trên.")
        else:
            content = (self._section("⏰ Quá hạn", overdue, with_day=True, cls="over")
                       + self._section("Hôm nay", today, empty="Hôm nay chưa có việc nào 🎉")
                       + self._section("Chưa có giờ", db.undated_tasks()))

        warn = (f'<div class="flash">⚠️ Chưa kết nối được cơ sở dữ liệu: {html.escape(self.db_warning)}. '
                f'Dữ liệu sẽ mất khi khởi động lại.</div>' if self.db_warning else "")
        body = f"""<div class="wrap">
<header><div><h1>Checklist <span>hôm nay</span></h1>
<div class="date">{WEEKDAYS_SHORT[now.weekday()]}, {now:%d/%m/%Y} · {now:%H:%M}</div></div>
<form method="post" action="/logout"><button class="link">Đăng xuất</button></form></header>
{warn}{f'<div class="flash">{html.escape(msg)}</div>' if msg else ''}
<div class="stats">
 <div class="stat"><b>{done}/{len(today)}</b><small>việc hôm nay đã xong</small>
  <div class="bar"><i style="width:{pct}%"></i></div></div>
 <div class="stat"><b>{len(overdue)}</b><small>việc quá hạn</small></div>
 <div class="stat"><b>{len(db.ideas())}</b><small>ý tưởng</small></div>
</div>
<form class="add" method="post" action="/add"><input name="text" autocomplete="off" required
 placeholder="VD: mai 9h gọi khách A · ý tưởng: làm video"><button class="primary">Thêm</button></form>
<p class="hint">Gõ như nhắn Telegram: giờ, ngày, “mỗi ngày”, “ý tưởng: …”. Chế độ hiểu câu: {self.parser.mode}.</p>
<nav class="tabs">{tabs}</nav>
{content}
</div>"""
        return page("Checklist công việc", body)

    def login_page(self, req: web.Request, error: str = "") -> web.Response:
        pw_form = ("""<form method="post" action="/login"><input type="password" name="password"
placeholder="Mật khẩu" required autofocus><button class="primary">Đăng nhập</button></form>"""
                   if self.auth.password else "")
        body = f"""<div class="login"><h1>Checklist <span style="color:var(--accent)">công việc</span></h1>
<p>Mở Telegram, gõ <b>/web</b> cho bot để nhận link đăng nhập.</p>
{f'<div class="flash">{html.escape(error)}</div>' if error else ''}{pw_form}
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
            raise self._back()
        result = await self.parser.parse(text, datetime.now(self.tz))
        if not result.items:
            raise self._back(result.reply or "Chưa hiểu, thử lại nhé.")
        names = []
        for p in result.items:
            item = await self.svc.add_parsed(p)
            when = self.svc.fmt_when(item)
            names.append(f"{item.title}" + (f" ({when})" if when else ""))
        kind = "ý tưởng" if all(p.kind == "idea" for p in result.items) else "việc"
        raise self._back(f"Đã thêm {kind}: " + "; ".join(names),
                         "ideas" if kind == "ý tưởng" else "")

    async def item_action(self, req: web.Request) -> web.StreamResponse:
        if not self._authed(req):
            raise web.HTTPFound("/")
        item_id = int(req.match_info["id"])
        action = str((await req.post()).get("a", ""))
        ref_view = ""
        ref = req.headers.get("Referer", "")
        if "view=" in ref:
            ref_view = ref.split("view=")[1].split("&")[0]
        svc = self.svc
        actions = {
            "done": (svc.mark_done, (), "✅ Đã xong"),
            "snooze15": (svc.snooze, (15,), "⏰ Đã hoãn 15 phút"),
            "snooze60": (svc.snooze, (60,), "⏰ Đã hoãn 1 giờ"),
            "cancel": (svc.cancel, (), "🗑 Đã hủy"),
            "stop": (svc.stop_series, (), "⛔ Đã dừng lặp lại"),
        }
        if action not in actions:
            raise self._back("", ref_view)
        fn, args, note = actions[action]
        res = await fn(item_id, *args)
        raise self._back(note if res else "Mục này đã được xử lý rồi.", ref_view)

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
            web.post(r"/item/{id:\d+}", self.item_action),
        ])
        return app
