"""Bot Telegram: nhận tin nhắn, ghi việc/ý tưởng, nhắc việc, tóm tắt buổi sáng."""
import asyncio
import html
import logging
import os
from datetime import datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import InvalidToken
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

from .config import Config, load_config
from .db import DB, Item
from .gcal import GoogleCalendar
from .assistant import Assistant
from .parser import MessageParser, ParseError
from .service import TodoService
from .reports import daily_report, weekly_message, weekly_report
from .web import Auth, Dashboard

log = logging.getLogger("todo-bot")

HELP = """🤖 <b>Bot checklist công việc</b>

Cứ nhắn tự nhiên, ví dụ:
• <code>mai 9h gọi khách hàng A</code>
• <code>3h chiều thứ 6 họp team</code>
• <code>tập thể dục 6h sáng mỗi ngày</code>
• <code>thứ 7 đi siêu thị</code> (cả ngày)
• <code>ý tưởng: làm video review sản phẩm</code>
• Nhiều việc một lúc: mỗi dòng một việc

<b>Hỏi bot</b> bất cứ điều gì về việc của bạn:
• <code>hôm nay có việc gì?</code> · <code>mai mấy giờ họp?</code>
• <code>tuần này còn gì?</code> · <code>việc nào quá hạn?</code>
• <code>khi nào gặp chị Mai?</code> · <code>tuần này làm được bao nhiêu?</code>

Bot nhắc trước {before} phút, đúng giờ, và nhắc lại nếu chưa bấm ✅.

<b>Lệnh</b>
/today — việc hôm nay
/tomorrow — việc ngày mai
/week — 7 ngày tới + quá hạn
/ideas — danh sách ý tưởng
/web — mở dashboard trên trình duyệt
/report — báo cáo hôm nay + đánh giá tuần

Gắn <b>!</b> hoặc “gấp” để đánh dấu ưu tiên ★; <b>#congviec #suckhoe #hoctap #taichinh #giadinh #canhan</b> để chọn nhóm.
Bot gửi tổng kết lúc 21h mỗi ngày và đánh giá tuần tối Chủ nhật.
/x&lt;số&gt; — mở một mục (vd /x12)"""


def item_keyboard(item: Item) -> InlineKeyboardMarkup | None:
    if item.status != "pending":
        return None
    rows = [[InlineKeyboardButton("✅ Xong", callback_data=f"done:{item.id}")]]
    if item.kind == "task" and item.due_at:
        rows[0].append(InlineKeyboardButton("⏰ +15'", callback_data=f"snooze:{item.id}:15"))
        rows[0].append(InlineKeyboardButton("⏰ +1h", callback_data=f"snooze:{item.id}:60"))
    rows.append([InlineKeyboardButton("🗑 Hủy" + (" lần này" if item.recurrence != "none" else ""),
                                      callback_data=f"cancel:{item.id}")])
    if item.recurrence != "none":
        rows[-1].append(InlineKeyboardButton("⛔ Dừng lặp", callback_data=f"stop:{item.id}"))
    return InlineKeyboardMarkup(rows)


def report_keyboard(items: list[Item]) -> InlineKeyboardMarkup | None:
    """Nút cho báo cáo cuối ngày: mỗi việc còn lại [✅ tên] [→ Mai], cuối cùng [Dời tất cả sang mai]."""
    if not items:
        return None
    rows = [[InlineKeyboardButton(f"✅ {i.title[:28]}", callback_data=f"rdone:{i.id}"),
             InlineKeyboardButton("→ Mai", callback_data=f"rtmr:{i.id}")] for i in items[:8]]
    if len(items) > 1:
        rows.append([InlineKeyboardButton("➡️ Dời tất cả sang mai", callback_data="rtmrall:0")])
    return InlineKeyboardMarkup(rows)


class TodoBot:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.db = DB(cfg.db_path, cfg.database_url)
        gcal = GoogleCalendar(cfg.gcal_id, cfg.gcal_sa_file, str(cfg.tz), cfg.gcal_sa_json)
        self.svc = TodoService(self.db, gcal, cfg.tz, cfg.remind_before_min,
                               cfg.nag_interval_min, cfg.nag_max_times)
        self.parser = MessageParser(cfg.claude_model, cfg.tz, cfg.use_claude)
        self.assistant = Assistant(self.svc, self.parser.client, cfg.claude_model)
        self.auth = Auth(cfg.telegram_token, cfg.dashboard_password)
        self.dashboard = Dashboard(self.svc, self.parser, self.auth, self.db.pg_error, weekly=self.make_weekly,
                                   assistant=self.assistant)

    # ---------- tiện ích ----------
    def _allowed(self, update: Update) -> bool:
        user = update.effective_user
        return user is not None and user.id == self.cfg.allowed_user_id

    @property
    def chat_id(self) -> int | None:
        v = self.db.get_kv("chat_id")
        return int(v) if v else None

    async def _reply(self, update: Update, text: str, markup=None) -> None:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML,
                                                  reply_markup=markup)

    # ---------- lệnh ----------
    async def cmd_start(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._allowed(update):
            await update.effective_message.reply_text(
                f"Bot riêng tư. User ID của bạn: {update.effective_user.id}")
            return
        self.db.set_kv("chat_id", str(update.effective_chat.id))
        await self._reply(update, HELP.format(before=self.cfg.remind_before_min)
                          + f"\n\n⚙️ Chế độ hiểu câu: <b>{self.parser.mode}</b>"
                          + (f"\n\n⚠️ <b>Chưa kết nối được cơ sở dữ liệu</b>: {html.escape(self.db.pg_error)}\n"
                             "Bot vẫn chạy nhưng dữ liệu sẽ mất khi khởi động lại."
                             if self.db.pg_error else ""))

    async def cmd_today(self, update: Update, ctx) -> None:
        if self._allowed(update):
            await self._reply(update, self.svc.day_list(0))

    async def cmd_tomorrow(self, update: Update, ctx) -> None:
        if self._allowed(update):
            await self._reply(update, self.svc.day_list(1))

    async def cmd_week(self, update: Update, ctx) -> None:
        if self._allowed(update):
            await self._reply(update, self.svc.upcoming_list(7))

    async def cmd_ideas(self, update: Update, ctx) -> None:
        if self._allowed(update):
            await self._reply(update, self.svc.ideas_list())

    async def cmd_web(self, update: Update, ctx) -> None:
        if not self._allowed(update):
            return
        base = self.cfg.public_url
        if not base:
            await self._reply(update, "Chưa biết địa chỉ web của bot. Trên Render hãy đặt biến "
                                      "<code>PUBLIC_URL</code> = https://&lt;tên&gt;.onrender.com")
            return
        link = f"{base.rstrip('/')}/login?t={self.auth.login_token()}"
        await self._reply(update, f"🌐 <a href=\"{html.escape(link)}\">Mở checklist trên web</a>\n"
                                  "Link dùng được trong 15 phút, đăng nhập giữ 30 ngày. Đừng chia sẻ link này.")

    async def cmd_open(self, update: Update, ctx) -> None:
        if not self._allowed(update):
            return
        item_id = int(ctx.matches[0].group(1))
        item = self.db.get(item_id)
        if not item:
            await self._reply(update, "Không tìm thấy mục này.")
            return
        kind = "💡 Ý tưởng" if item.kind == "idea" else "📌 Việc"
        status = {"pending": "đang chờ", "done": "đã xong ✅", "cancelled": "đã hủy"}[item.status]
        when = self.svc.fmt_when(item)
        text = (f"{kind} #{item.id}: <b>{html.escape(item.title)}</b>\n"
                f"{'🕒 ' + when + chr(10) if when else ''}Trạng thái: {status}")
        await self._reply(update, text, item_keyboard(item))

    # ---------- tin nhắn tự do ----------
    async def on_text(self, update: Update, ctx) -> None:
        if not self._allowed(update):
            return
        if self.chat_id is None:
            self.db.set_kv("chat_id", str(update.effective_chat.id))
        text = update.effective_message.text.strip()
        await update.effective_chat.send_action("typing")
        try:
            result = await self.parser.parse(text, datetime.now(self.cfg.tz))
        except ParseError as e:
            await self._reply(update, f"⚠️ {html.escape(str(e))}")
            return
        if result.question:
            await self._reply(update, await self.assistant.answer(text))
            return
        if not result.items:
            await self._reply(update, html.escape(result.reply or "Mình chưa hiểu, gõ /start để xem hướng dẫn."))
            return
        for p in result.items:
            item = await self.svc.add_parsed(p)
            t = html.escape(item.title)
            if item.kind == "idea":
                msg = f"💡 Đã lưu ý tưởng: <b>{t}</b>"
            elif item.due_at:
                cal = " · 📆 đã thêm vào lịch" if item.gcal_event_id else ""
                msg = f"📌 Đã thêm: <b>{t}</b>\n🕒 {self.svc.fmt_when(item)}{cal}"
            else:
                msg = f"📝 Đã thêm việc (chưa có giờ): <b>{t}</b>"
            await self._reply(update, msg, item_keyboard(item))

    # ---------- nút bấm ----------
    async def on_button(self, update: Update, ctx) -> None:
        q = update.callback_query
        if not self._allowed(update):
            await q.answer("Không có quyền")
            return
        parts = q.data.split(":")
        action, item_id = parts[0], int(parts[1])
        if action in ("rdone", "rtmr", "rtmrall"):
            await self._report_button(q, action, item_id)
            return
        if action == "done":
            item = await self.svc.mark_done(item_id)
            note = "✅ Xong! Giỏi lắm 👏"
        elif action == "snooze":
            item = await self.svc.snooze(item_id, int(parts[2]))
            note = f"⏰ Dời tới {self.svc.fmt_when(item)}" if item else ""
        elif action == "cancel":
            item = await self.svc.cancel(item_id)
            note = "🗑 Đã hủy"
        elif action == "stop":
            item = await self.svc.stop_series(item_id)
            note = "⛔ Đã dừng việc lặp lại"
        else:
            item, note = None, ""
        if item is None:
            await q.answer("Mục này đã được xử lý rồi")
            await q.edit_message_reply_markup(None)
            return
        await q.answer(note)
        old = q.message.text_html or ""
        await q.edit_message_text(f"{old}\n\n<i>{note}</i>", parse_mode=ParseMode.HTML,
                                  reply_markup=item_keyboard(item))

    async def _report_button(self, q, action: str, item_id: int) -> None:
        if action == "rdone":
            ok = await self.svc.mark_done(item_id)
            note = "✅ Đã xong" if ok else "Đã xử lý rồi"
        elif action == "rtmr":
            ok = await self.svc.move_to_tomorrow(item_id)
            note = "➡️ Đã dời sang mai" if ok else "Đã xử lý rồi"
        else:
            _, left = daily_report(self.db, self.cfg.tz)
            for it in left:
                await self.svc.move_to_tomorrow(it.id)
            note = f"➡️ Đã dời {len(left)} việc sang mai"
        await q.answer(note)
        text, left = daily_report(self.db, self.cfg.tz)
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=report_keyboard(left))

    async def cmd_report(self, update: Update, ctx) -> None:
        """/report — gửi ngay báo cáo hôm nay + đánh giá tuần."""
        if not self._allowed(update):
            return
        text, left = daily_report(self.db, self.cfg.tz)
        await self._reply(update, text, report_keyboard(left))
        await update.effective_chat.send_action("typing")
        rep = await self.make_weekly()
        await self._reply(update, weekly_message(rep))

    async def make_weekly(self) -> dict:
        return await weekly_report(self.db, self.cfg.tz, self.parser.client, self.cfg.claude_model)

    async def job_daily_report(self, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if self.chat_id is None:
            return
        text, left = daily_report(self.db, self.cfg.tz)
        await ctx.bot.send_message(self.chat_id, text, parse_mode=ParseMode.HTML,
                                   reply_markup=report_keyboard(left))

    async def job_weekly_report(self, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if self.chat_id is None:
            return
        rep = await self.make_weekly()
        await ctx.bot.send_message(self.chat_id, weekly_message(rep) + "\n\n🌐 Xem chi tiết: /web",
                                   parse_mode=ParseMode.HTML)

    # ---------- việc định kỳ ----------
    async def job_tick(self, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if self.chat_id is None:
            return
        for r in await self.svc.tick():
            try:
                await ctx.bot.send_message(self.chat_id, r.text, parse_mode=ParseMode.HTML,
                                           reply_markup=item_keyboard(r.item))
            except Exception:
                log.exception("Gửi nhắc nhở thất bại (#%s)", r.item.id)

    async def job_morning(self, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if self.chat_id is not None:
            await ctx.bot.send_message(self.chat_id, self.svc.morning_summary(),
                                       parse_mode=ParseMode.HTML)

    async def job_keepalive(self, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        """Render Free tắt dịch vụ sau ~15 phút không có truy cập web: tự gọi vào để giữ thức."""
        import httpx
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                await client.get(self.cfg.keepalive_url)
        except Exception as e:
            log.warning("Tự đánh thức thất bại: %s", e)

    async def on_error(self, update: object, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        log.error("Lỗi khi xử lý update", exc_info=ctx.error)

    def build(self) -> Application:
        app = Application.builder().token(self.cfg.telegram_token).build()
        app.add_handler(CommandHandler(["start", "help"], self.cmd_start))
        app.add_handler(CommandHandler("today", self.cmd_today))
        app.add_handler(CommandHandler("tomorrow", self.cmd_tomorrow))
        app.add_handler(CommandHandler("week", self.cmd_week))
        app.add_handler(CommandHandler("ideas", self.cmd_ideas))
        app.add_handler(CommandHandler("web", self.cmd_web))
        app.add_handler(CommandHandler("report", self.cmd_report))
        app.add_handler(MessageHandler(filters.Regex(r"^/x(\d+)(@\w+)?$"), self.cmd_open))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.on_text))
        app.add_handler(CallbackQueryHandler(self.on_button))
        app.add_error_handler(self.on_error)
        app.job_queue.run_repeating(self.job_tick, interval=30, first=5)
        app.job_queue.run_daily(self.job_morning, time=self.cfg.daily_summary_time)
        app.job_queue.run_daily(self.job_daily_report, time=self.cfg.daily_report_time)
        # python-telegram-bot: 0 = Chủ nhật … 6 = Thứ Bảy
        app.job_queue.run_daily(self.job_weekly_report, time=self.cfg.weekly_report_time, days=(0,))
        if self.cfg.keepalive_url:
            app.job_queue.run_repeating(self.job_keepalive, interval=600, first=60)
        return app


async def _start_web(app: Application) -> None:
    """Có biến PORT (Render Web Service) thì mở giao diện web checklist trên cổng đó."""
    port = os.environ.get("PORT")
    bot: "TodoBot" = app.bot_data["todo_bot"]
    if not port:
        return
    from aiohttp import web
    runner = web.AppRunner(bot.dashboard.app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(port)).start()
    app.bot_data["web_runner"] = runner
    log.info("Giao diện web chạy ở cổng %s%s", port,
             f" — {bot.cfg.public_url}" if bot.cfg.public_url else "")


async def _stop_web(app: Application) -> None:
    runner = app.bot_data.get("web_runner")
    if runner:
        await runner.cleanup()


def main() -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = load_config()
    log.info("Cấu hình OK — user %s, hiểu câu: %s, lịch Google: %s, dữ liệu: %s",
             cfg.allowed_user_id, f"Claude ({cfg.claude_model})" if cfg.use_claude
             else "cơ bản (chưa có khóa Claude)", "bật" if cfg.gcal_id else "tắt",
             "Postgres (DATABASE_URL)" if cfg.database_url else f"SQLite {cfg.db_path}")
    if os.environ.get("RENDER") and not cfg.database_url and not os.path.ismount(
            os.path.dirname(os.path.abspath(cfg.db_path))):
        log.warning("⚠️ Đang lưu dữ liệu trên ổ tạm của Render — sẽ MẤT khi khởi động lại. "
                    "Hãy đặt DATABASE_URL (Supabase miễn phí) hoặc gắn Disk vào /data.")
    if cfg.keepalive_url:
        log.info("Tự đánh thức mỗi 10 phút: %s", cfg.keepalive_url)
    todo = TodoBot(cfg)
    app = todo.build()
    app.bot_data["todo_bot"] = todo
    app.post_init = _start_web
    app.post_shutdown = _stop_web
    log.info("Bot đang chạy…")
    try:
        app.run_polling(allowed_updates=Update.ALL_TYPES)
    except InvalidToken:
        raise SystemExit("\n=== LỖI: TELEGRAM_BOT_TOKEN không đúng — Telegram từ chối. "
                         "Lấy lại token từ @BotFather (/mybots → API Token) rồi dán lại. ===")


if __name__ == "__main__":
    main()
