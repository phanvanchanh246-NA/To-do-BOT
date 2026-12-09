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
    database_url: str | None = None
    keepalive_url: str | None = None
    public_url: str | None = None
    dashboard_password: str | None = None
    daily_report_time: time = time(21, 0)
    weekly_report_time: time = time(20, 0)


ALIASES = {
    "TELEGRAM_BOT_TOKEN": ("TELEGRAM_TOKEN", "BOT_TOKEN", "TOKEN", "TELEGRAM_BOT_API_TOKEN"),
    "ALLOWED_USER_ID": ("USER_ID", "TELEGRAM_USER_ID", "ALLOWED_USER", "ALLOWED_ID", "ALLOW_USER_ID"),
    "ANTHROPIC_API_KEY": ("CLAUDE_API_KEY", "ANTHROPIC_KEY"),
}


def _norm_key(k: str) -> str:
    """'  telegram bot token ' → 'TELEGRAM_BOT_TOKEN' (tên biến gõ lệch vẫn nhận)."""
    k = k.strip().strip('"').strip("'").strip()
    return "".join(c if c.isalnum() else "_" for c in k).upper().strip("_")


def _env(key: str, default: str = "") -> str:
    """Đọc biến một cách dễ dãi: chấp nhận tên gõ lệch/tên khác thường dùng,
    bỏ khoảng trắng, dấu nháy, và cả tiền tố 'TÊN=' nếu lỡ dán vào ô giá trị."""
    wanted = {key, *ALIASES.get(key, ())}
    value = os.environ.get(key)
    if value is None or not value.strip():
        for k, v in os.environ.items():
            if _norm_key(k) in wanted and v.strip():
                value = v
                break
    if value is None:
        return default
    value = value.strip().strip('"').strip("'").strip()
    for name in wanted:
        if _norm_key(value.split("=", 1)[0]) == name and "=" in value:
            value = value.split("=", 1)[1].strip().strip('"').strip("'").strip()
    return value


def _diagnose_missing() -> list[str]:
    """Liệt kê TÊN các biến bot nhìn thấy (không in giá trị) để biết vì sao bị thiếu."""
    system = {"PATH", "HOME", "HOSTNAME", "PWD", "LANG", "TERM", "SHLVL", "PYTHONUNBUFFERED", "TZ",
              "GPG_KEY", "PYTHON_VERSION", "PYTHON_SHA256", "PYTHON_PIP_VERSION", "_", "OLDPWD"}
    names = sorted(k for k in os.environ if k not in system and not k.startswith("RENDER"))
    lines = [f"Dịch vụ Render đang chạy: {os.environ.get('RENDER_SERVICE_NAME', '(không phải Render)')}",
             "Các biến bot nhìn thấy (chỉ tên): " + (", ".join(repr(n) for n in names) or "(không có biến nào!)")]
    import difflib
    for want in ("TELEGRAM_BOT_TOKEN", "ALLOWED_USER_ID"):
        if _env(want):
            continue
        close = difflib.get_close_matches(_norm_key(want), [_norm_key(n) for n in names], n=1, cutoff=0.7)
        if close:
            orig = next(n for n in names if _norm_key(n) == close[0])
            lines.append(f"→ Có phải bạn gõ nhầm {orig!r}? Tên đúng là {want}")
    lines.append("→ Nếu không thấy tên biến của bạn ở trên: biến chưa gắn vào dịch vụ này. Kiểm tra đúng dịch vụ, "
                 "bấm Save Changes rồi Manual Deploy; nếu dùng Environment Group thì phải Link group vào dịch vụ.")
    return lines


def load_config() -> Config:
    _load_dotenv()
    errors = []
    missing = [k for k in ("TELEGRAM_BOT_TOKEN", "ALLOWED_USER_ID") if not _env(k)]
    if missing:
        errors.append(f"Thiếu biến môi trường: {', '.join(missing)}")
        errors.extend(_diagnose_missing())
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
    def _hhmm(key: str, default: str) -> time:
        v = _env(key, default) or default
        try:
            h, m = (int(x) for x in v.replace("h", ":").split(":"))
            return time(h, m, tzinfo=tz)
        except ValueError:
            errors.append(f"{key} phải dạng HH:MM, đang là: {v!r}")
            return time(0, 0, tzinfo=tz)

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
    report_time = _hhmm("DAILY_REPORT_TIME", "21:00")
    weekly_time = _hhmm("WEEKLY_REPORT_TIME", "20:00")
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
        daily_report_time=report_time,
        weekly_report_time=weekly_time,
        db_path=db_path,
        gcal_id=_env("GOOGLE_CALENDAR_ID") or None,
        gcal_sa_file=_env("GOOGLE_SERVICE_ACCOUNT_FILE") or None,
        gcal_sa_json=os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip() or None,
        use_claude=use_claude,
        database_url=_env("DATABASE_URL") or None,
        # Render tự đặt RENDER_EXTERNAL_URL cho Web Service; bot gọi vào đó để không bị "ngủ"
        keepalive_url=_env("KEEPALIVE_URL") or _env("RENDER_EXTERNAL_URL") or None,
        public_url=(_env("PUBLIC_URL") or _env("RENDER_EXTERNAL_URL") or "").rstrip("/") or None,
        dashboard_password=_env("DASHBOARD_PASSWORD") or None,
    )
