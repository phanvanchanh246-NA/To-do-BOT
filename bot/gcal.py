"""Đồng bộ công việc có giờ lên Google Calendar (dùng service account)."""
import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .db import Item

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
RRULE = {"daily": "RRULE:FREQ=DAILY", "weekdays": "RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
         "weekly": "RRULE:FREQ=WEEKLY", "monthly": "RRULE:FREQ=MONTHLY"}


class GoogleCalendar:
    """Mỗi việc lặp lại là MỘT sự kiện có RRULE trên lịch; các lần sau dùng chung event_id."""

    def __init__(self, calendar_id: str | None, sa_file: str | None, tz_name: str,
                 sa_json: str | None = None):
        self.calendar_id = calendar_id
        self.tz_name = tz_name
        self.tz = ZoneInfo(tz_name)
        self.service = None
        if not calendar_id or not (sa_file or sa_json):
            log.info("Chưa cấu hình Google Calendar — bỏ qua đồng bộ lịch")
            return
        try:
            from google.oauth2 import service_account
            from googleapiclient.discovery import build
            if sa_json:
                import json
                creds = service_account.Credentials.from_service_account_info(
                    json.loads(sa_json), scopes=SCOPES)
            else:
                creds = service_account.Credentials.from_service_account_file(sa_file, scopes=SCOPES)
            self.service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        except Exception:
            log.exception("Không khởi tạo được Google Calendar — tạm tắt đồng bộ")

    @property
    def enabled(self) -> bool:
        return self.service is not None

    def _body(self, item: Item) -> dict:
        start = item.due_at.astimezone(self.tz)
        if item.all_day:
            d = start.date()
            body = {"start": {"date": d.isoformat()},
                    "end": {"date": (d + timedelta(days=1)).isoformat()}}
        else:
            body = {"start": {"dateTime": start.isoformat(), "timeZone": self.tz_name},
                    "end": {"dateTime": (start + timedelta(minutes=30)).isoformat(),
                            "timeZone": self.tz_name}}
        body["summary"] = item.title
        body["description"] = f"Tạo từ bot Telegram (#{item.id})"
        body["reminders"] = {"useDefault": False, "overrides": []}  # bot tự nhắc
        if item.recurrence in RRULE:
            body["recurrence"] = [RRULE[item.recurrence]]
        return body

    async def create(self, item: Item) -> str | None:
        if not self.enabled or item.due_at is None:
            return None
        def _do():
            return self.service.events().insert(calendarId=self.calendar_id,
                                                body=self._body(item)).execute()["id"]
        try:
            return await asyncio.to_thread(_do)
        except Exception:
            log.exception("Tạo sự kiện lịch thất bại cho #%s", item.id)
            return None

    async def mark_done(self, item: Item) -> None:
        """Việc đơn lẻ: thêm ✅ vào tiêu đề. Việc lặp: giữ nguyên chuỗi sự kiện."""
        if not self.enabled or not item.gcal_event_id or item.recurrence != "none":
            return
        def _do():
            self.service.events().patch(calendarId=self.calendar_id, eventId=item.gcal_event_id,
                                        body={"summary": f"✅ {item.title}"}).execute()
        try:
            await asyncio.to_thread(_do)
        except Exception:
            log.exception("Cập nhật lịch thất bại cho #%s", item.id)

    async def move(self, item: Item, new_due: datetime) -> None:
        if not self.enabled or not item.gcal_event_id or item.recurrence != "none":
            return
        moved = Item(**{**item.__dict__, "due_at": new_due})
        body = self._body(moved)
        def _do():
            self.service.events().patch(calendarId=self.calendar_id, eventId=item.gcal_event_id,
                                        body={"start": body["start"], "end": body["end"]}).execute()
        try:
            await asyncio.to_thread(_do)
        except Exception:
            log.exception("Dời lịch thất bại cho #%s", item.id)

    async def delete(self, item: Item, whole_series: bool = False) -> None:
        if not self.enabled or not item.gcal_event_id:
            return
        if item.recurrence != "none" and not whole_series:
            return
        def _do():
            self.service.events().delete(calendarId=self.calendar_id,
                                         eventId=item.gcal_event_id).execute()
        try:
            await asyncio.to_thread(_do)
        except Exception:
            log.exception("Xóa sự kiện lịch thất bại cho #%s", item.id)
