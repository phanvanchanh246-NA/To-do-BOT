"""Nhóm việc và mức ưu tiên: danh sách, tự đoán từ câu nhắn, và cú pháp #nhóm / '!' để chỉ định."""
import re
import unicodedata

# key → (tên hiển thị, biểu tượng). Thứ tự cố định = thứ tự màu trên dashboard (không đổi).
CATEGORIES: dict[str, tuple[str, str]] = {
    "cong_viec": ("Công việc", "💼"),
    "ca_nhan": ("Cá nhân", "🙂"),
    "suc_khoe": ("Sức khỏe", "💪"),
    "hoc_tap": ("Học tập", "📚"),
    "tai_chinh": ("Tài chính", "💰"),
    "gia_dinh": ("Gia đình", "🏠"),
    "khac": ("Khác", "📌"),
}
DEFAULT_CATEGORY = "khac"
PRIORITIES = ("high", "normal")


def _norm(s: str) -> str:
    out = []
    for c in s:
        if c in "đĐ":
            out.append("d")
        else:
            out.append(unicodedata.normalize("NFD", c)[0].lower())
    return "".join(out)


# Từ khóa (không dấu). Khớp nguyên từ/cụm từ.
KEYWORDS: dict[str, list[str]] = {
    "cong_viec": ["hop", "khach", "khach hang", "bao cao", "email", "mail", "du an", "deadline", "sep",
                  "doi tac", "hop dong", "trinh", "cong ty", "van phong", "giao ban", "team", "nop",
                  "ke hoach", "presentation", "slide", "duyet", "phong van", "cong viec", "kpi", "don hang",
                  "van hanh", "buu cuc", "ca truc", "zalo", "meeting", "call"],
    "suc_khoe": ["tap the duc", "the duc", "tap gym", "tap yoga", "gym", "chay bo", "yoga", "uong nuoc", "uong thuoc", "thuoc", "kham",
                 "bac si", "rang", "ngu som", "boi", "di bo", "dap xe", "an kieng", "vitamin", "tiem"],
    "hoc_tap": ["hoc", "doc sach", "sach", "khoa hoc", "on thi", "di thi", "ky thi", "bai tap", "tieng anh", "ielts",
                "toeic", "lop", "course", "luyen", "nghien cuu"],
    "tai_chinh": ["tien dien", "tien nha", "tien nuoc", "rut tien", "gui tien", "dong tien", "thanh toan", "chuyen khoan", "ngan hang", "hoa don", "luong",
                  "thue", "bao hiem", "tra no", "vay", "dau tu", "chung khoan", "tiet kiem", "chi tieu"],
    "gia_dinh": ["me", "bo me", "cha me", "vo", "chong", "con cai", "gia dinh", "ong ba", "dua con", "don con",
                 "sinh nhat", "ve que", "an com nha", "anh chi em"],
    "ca_nhan": ["mua", "sieu thi", "di cho", "cat toc", "giat", "don nha", "nau", "xem phim", "ban be",
                "cafe", "du lich", "sua xe", "di choi", "shopping"],
}
_KW_RE = {cat: re.compile(r"(?<![\w])(" + "|".join(re.escape(k) for k in sorted(words, key=len, reverse=True))
                          + r")(?![\w])") for cat, words in KEYWORDS.items()}

# "#suckhoe", "#công việc"… → nhóm
_TAG_RE = re.compile(r"(?<![\w])#([\wÀ-ỹđĐ]+)")
_TAG_ALIASES = {
    "congviec": "cong_viec", "cv": "cong_viec", "work": "cong_viec",
    "canhan": "ca_nhan", "cn": "ca_nhan",
    "suckhoe": "suc_khoe", "sk": "suc_khoe", "health": "suc_khoe",
    "hoctap": "hoc_tap", "hoc": "hoc_tap",
    "taichinh": "tai_chinh", "tien": "tai_chinh",
    "giadinh": "gia_dinh", "gd": "gia_dinh",
    "khac": "khac",
}

_PRIO_RE = re.compile(r"(?:^|\s)(!{1,3})(?=\s|$)|(?<![\w])(gap|khan|khan cap|quan trong|uu tien)(?![\w])")


_ACCENTED_PRIO = {"gap": "gấp", "khan": "khẩn"}


def _prio_ok(original: str, m: re.Match) -> bool:
    """"gap"/"khan" chỉ tính khi viết có dấu đúng ("gấp", "khẩn") — tránh nhầm "gặp chị Mai", "khăn"."""
    w = m.group(2)
    if w not in _ACCENTED_PRIO:
        return True
    return original[m.start(2):m.end(2)].lower() == _ACCENTED_PRIO[w]


def classify(title: str) -> str:
    """Đoán nhóm từ tiêu đề; nhóm có nhiều từ khóa khớp nhất thắng, hòa thì theo thứ tự CATEGORIES."""
    n = _norm(title)
    best, best_score = DEFAULT_CATEGORY, 0
    for cat in CATEGORIES:
        rx = _KW_RE.get(cat)
        if not rx:
            continue
        score = len(rx.findall(n))
        if score > best_score:
            best, best_score = cat, score
    return best


def extract_tags(title: str) -> tuple[str, str | None, str]:
    """Tách '#nhóm' và dấu ưu tiên khỏi tiêu đề.
    Trả về (tiêu đề sạch, nhóm chỉ định hoặc None, mức ưu tiên)."""
    category = None
    for m in _TAG_RE.finditer(title):
        key = _TAG_ALIASES.get(_norm(m.group(1)).replace("_", ""))
        if key:
            category = key
    clean = _TAG_RE.sub(lambda m: "" if _TAG_ALIASES.get(_norm(m.group(1)).replace("_", "")) else m.group(0),
                        title)
    priority = "normal"
    n = _norm(clean)
    m = next((m for m in _PRIO_RE.finditer(n) if _prio_ok(clean, m)), None)
    if m:
        priority = "high"
        if m.group(1):  # chỉ bỏ dấu '!' khỏi tiêu đề, giữ chữ "gấp/quan trọng" vì có nghĩa
            clean = clean[:m.start(1)] + clean[m.end(1):]
    clean = re.sub(r"\s+", " ", clean).strip(" ,-")
    return clean, category, priority


def label(cat: str) -> str:
    name, icon = CATEGORIES.get(cat, CATEGORIES[DEFAULT_CATEGORY])
    return f"{icon} {name}"
