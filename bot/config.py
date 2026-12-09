"""Đọc cấu hình từ biến môi trường."""
import os
from dataclasses import dataclass
from datetime import time
from zoneinfo import ZoneInfo


def _load_dotenv(path: str = ".env") -> None:
    """Nạp file .env đơn giản (không ghi đè biến đã có)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


@dataclass(frozen=True)
class Config:
    telegram_token: str
    allowed_user_id: int
    claude_model: str
    tz: ZoneInfo
    remind_before_min: int
    nag_interval_min: int
    nag_max_times: int
    daily_summary_time: time
    db_path: str
    gcal_id: str | None
    gcal_sa_file: str | None
    gcal_sa_json: str | None


def load_config() -> Config:
    _load_dotenv()
    missing = [k for k in ("TELEGRAM_BOT_TOKEN", "ALLOWED_USER_ID", "ANTHROPIC_API_KEY")
               if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"Thiếu biến môi trường: {', '.join(missing)} (xem .env.example)")
    hh, mm = os.environ.get("DAILY_SUMMARY_TIME", "07:00").split(":")
    tz = ZoneInfo(os.environ.get("TIMEZONE", "Asia/Ho_Chi_Minh"))
    return Config(
        telegram_token=os.environ["TELEGRAM_BOT_TOKEN"],
        allowed_user_id=int(os.environ["ALLOWED_USER_ID"]),
        claude_model=os.environ.get("CLAUDE_MODEL", "claude-opus-5-5"),
        tz=tz,
        remind_before_min=int(os.environ.get("REMIND_BEFORE_MINUTES", "15")),
        nag_interval_min=int(os.environ.get("NAG_INTERVAL_MINUTES", "30")),
        nag_max_times=int(os.environ.get("NAG_MAX_TIMES", "3")),
        daily_summary_time=time(int(hh), int(mm), tzinfo=tz),
        db_path=os.environ.get("DB_PATH", "todo.db"),
        gcal_id=os.environ.get("GOOGLE_CALENDAR_ID") or None,
        gcal_sa_file=os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE") or None,
        gcal_sa_json=os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON") or None,
    )
