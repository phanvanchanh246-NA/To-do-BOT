from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bot.db import DB, utcnow
from bot.parser import MessageParser, ParsedItem
from bot.service import TodoService
from bot.web import COOKIE, Auth, Dashboard
from tests.test_core import FakeCal

TZ = ZoneInfo("Asia/Ho_Chi_Minh")


@pytest.fixture
async def env(tmp_path):
    svc = TodoService(DB(str(tmp_path / "w.db")), FakeCal(), TZ)
    auth = Auth("seed-for-tests", "matkhau123")
    dash = Dashboard(svc, MessageParser("m", TZ, use_claude=False), auth)
    client = TestClient(TestServer(dash.app()))
    await client.start_server()
    yield svc, auth, client
    await client.close()
    svc.db.conn.close()


async def login(client, auth):
    r = await client.get(f"/login?t={auth.login_token()}", allow_redirects=False)
    assert r.status == 302 and COOKIE in r.cookies
    client.session.cookie_jar.update_cookies({COOKIE: r.cookies[COOKIE].value})


async def test_requires_login(env):
    svc, auth, client = env
    await svc.add_parsed(ParsedItem("task", "Việc bí mật", datetime.now(TZ) + timedelta(hours=1), False, "none"))
    r = await client.get("/")
    text = await r.text()
    assert r.status == 200 and "/web" in text and "Việc bí mật" not in text
    r = await client.post("/add", data={"text": "mai 9h hack"}, allow_redirects=False)
    assert r.status == 302 and svc.db.undated_tasks() == [] and len(svc.db.pending_tasks_with_due()) == 1
    assert (await client.get("/healthz")).status == 200


async def test_bad_or_expired_link(env):
    svc, auth, client = env
    r = await client.get("/login?t=123.abc", allow_redirects=False)
    assert r.status == 200 and "hết hạn" in await r.text()
    expired = auth._sign("login", 1)
    assert not auth.check_login(expired)
    assert not auth.check_session(auth.login_token())  # token đăng nhập không dùng làm phiên được


async def test_password_login(env):
    svc, auth, client = env
    r = await client.post("/login", data={"password": "sai"}, allow_redirects=False)
    assert "Sai mật khẩu" in await r.text()
    r = await client.post("/login", data={"password": "matkhau123"}, allow_redirects=False)
    assert r.status == 302 and COOKIE in r.cookies


async def test_dashboard_flow(env):
    svc, auth, client = env
    await login(client, auth)
    due = datetime.now(TZ) + timedelta(minutes=30)
    if due.date() != datetime.now(TZ).date():
        due = datetime.now(TZ).replace(hour=23, minute=59)
    item = await svc.add_parsed(ParsedItem("task", "Gọi <khách> A", due, False, "none"))
    late = await svc.add_parsed(ParsedItem("task", "Việc hôm qua", datetime.now(TZ) - timedelta(days=1), False, "none"))

    text = await (await client.get("/")).text()
    assert "Gọi &lt;khách&gt; A" in text and "Quá hạn" in text and "Việc hôm qua" in text
    assert "<khách>" not in text  # chống chèn mã

    r = await client.post("/add", data={"text": "ý tưởng: mở quán cafe"})
    assert "Đã thêm ý tưởng" in await r.text()
    assert "Mở quán cafe" in await (await client.get("/?view=ideas")).text()

    r = await client.post(f"/item/{item.id}", data={"a": "done"})
    assert "Đã xong" in await r.text() and svc.db.get(item.id).status == "done"
    r = await client.post(f"/item/{item.id}", data={"a": "done"})
    assert "đã được xử lý" in await r.text()

    before = svc.db.get(late.id).due_at
    await client.post(f"/item/{late.id}", data={"a": "snooze60"})
    assert svc.db.get(late.id).due_at > utcnow() + timedelta(minutes=59) > before
    await client.post(f"/item/{late.id}", data={"a": "cancel"})
    assert svc.db.get(late.id).status == "cancelled"

    assert (await client.get("/?view=week")).status == 200
    r = await client.post("/logout", allow_redirects=False)
    assert r.status == 302


async def test_ask_question_on_web(env):
    svc, auth, client = env
    await login(client, auth)
    svc.db.add("idea", "Mở quán cafe sách")
    r = await client.post("/add", data={"text": "liệt kê ý tưởng"})
    text = await r.text()
    assert "Bạn hỏi" in text and "Mở quán cafe sách" in text and "/x" not in text.split("Bạn hỏi")[1][:300]
    assert svc.db.ideas()[0].title == "Mở quán cafe sách" and len(svc.db.ideas()) == 1  # không bị thêm thành việc
