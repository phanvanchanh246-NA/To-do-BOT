"""Đọc cấu hình từ biến môi trường."""
import logging
import os
from dataclasses import dataclass
from datetime import time
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)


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
    use_claude: bool = False


def _env(key: str, default: str = "") -> str:
    """Đọc biến, bỏ khoảng trắng và dấu nháy thừa (lỗi hay gặp khi dán vào Render)."""
    return os.environ.get(key, default).strip().strip('"').strip("'").strip()


def load_config() -> Config:
    _load_dotenv()
    errors = []
    missing = [k for k in ("TELEGRAM_BOT_TOKEN", "ALLOWED_USER_ID") if not _env(k)]
    if missing:
        errors.append(f"Thiếu biến môi trường: {', '.join(missing)}")
    token = _env("TELEGRAM_BOT_TOKEN")
    if token and (":" not in token or " " in token):
        errors.append("TELEGRAM_BOT_TOKEN sai dạng (phải giống 123456789:ABCdef..., lấy từ @BotFather)")
    uid = _env("ALLOWED_USER_ID")
    if uid and not uid.lstrip("-").isdigit():
        errors.append(f"ALLOWED_USER_ID phải là dãy số (lấy từ @userinfobot), đang là: {uid!r}")
    # Khóa Claude là TÙY CHỌN: thiếu hoặc sai dạng thì bot chạy chế độ cơ bản (quy tắc)
    key = _env("ANTHROPIC_API_KEY")
    use_claude = key.startswith("sk-ant-")
    if use_claude:
        os.environ["ANTHROPIC_API_KEY"] = key  # SDK đọc lại bản đã làm sạch
    elif key:
        log.warning("ANTHROPIC_API_KEY sai dạng (phải bắt đầu bằng sk-ant-) — bỏ qua, dùng chế độ cơ bản")
    summary = _env("DAILY_SUMMARY_TIME", "07:00")
    try:
        hh, mm = (int(x) for x in summary.split(":"))
        summary_time = time(hh, mm)
    except ValueError:
        errors.append(f"DAILY_SUMMARY_TIME phải dạng HH:MM, đang là: {summary!r}")
        summary_time = time(7, 0)
    try:
        tz = ZoneInfo(_env("TIMEZONE", "Asia/Ho_Chi_Minh") or "Asia/Ho_Chi_Minh")
    except Exception:
        errors.append(f"TIMEZONE không hợp lệ: {_env('TIMEZONE')!r} (dùng Asia/Ho_Chi_Minh)")
        tz = ZoneInfo("Asia/Ho_Chi_Minh")
    nums = {}
    for k, d in (("REMIND_BEFORE_MINUTES", "15"), ("NAG_INTERVAL_MINUTES", "30"), ("NAG_MAX_TIMES", "3")):
        v = _env(k, d) or d
        if v.isdigit():
            nums[k] = int(v)
        else:
            errors.append(f"{k} phải là số, đang là: {v!r}")
            nums[k] = int(d)
    if errors:
        raise SystemExit("\n".join(["", "=== LỖI CẤU HÌNH — sửa trong tab Environment rồi Save ==="]
                                    + [f"  ✗ {e}" for e in errors]))
    db_path = _env("DB_PATH", "todo.db") or "todo.db"
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return Config(
        telegram_token=token,
        allowed_user_id=int(uid),
        claude_model=_env("CLAUDE_MODEL", "claude-opus-5-5") or "claude-opus-5-5",
        tz=tz,
        remind_before_min=nums["REMIND_BEFORE_MINUTES"],
        nag_interval_min=nums["NAG_INTERVAL_MINUTES"],
        nag_max_times=nums["NAG_MAX_TIMES"],
        daily_summary_time=summary_time.replace(tzinfo=tz),
        db_path=db_path,
        gcal_id=_env("GOOGLE_CALENDAR_ID") or None,
        gcal_sa_file=_env("GOOGLE_SERVICE_ACCOUNT_FILE") or None,
        gcal_sa_json=os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip() or None,
        use_claude=use_claude,
    )
