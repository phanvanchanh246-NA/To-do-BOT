# Bot checklist công việc trên Telegram

Nhắn tin tự nhiên cho bot → bot ghi thành **việc cần làm** hoặc **ý tưởng**, thêm vào **Google Calendar**, và **nhắc** khi đến giờ.

## Bot làm được gì

| Bạn nhắn | Bot làm |
|---|---|
| `mai 9h gọi khách hàng A` | Thêm việc lúc 09:00 ngày mai, lên lịch |
| `3h chiều thứ 6 họp team` | 15:00 thứ Sáu gần nhất |
| `tập thể dục 6h sáng mỗi ngày` | Việc lặp lại hằng ngày |
| `thứ 7 đi siêu thị` | Việc cả ngày (chỉ có trong tóm tắt sáng) |
| `ý tưởng: làm video review` | Lưu vào danh sách ý tưởng |
| `mai 9h nộp báo cáo ! #congviec` | `!` (hoặc "gấp", "quan trọng") = ưu tiên cao ★; `#congviec` chọn nhóm |
| Nhiều dòng | Mỗi dòng thành một mục |

**Hỏi bot** về việc của bạn — bot tra dữ liệu và trả lời (không lưu thành việc mới):
`hôm nay có việc gì?` · `mai mấy giờ họp?` · `tuần này còn gì?` · `việc nào quá hạn?` ·
`khi nào gặp chị Mai?` · `thứ 6 có lịch gì?` · `tuần này làm được bao nhiêu?` · `liệt kê ý tưởng`.
Có khóa Claude thì trả lời tự nhiên như trợ lý; không có thì bot tự tra cứu bằng quy tắc.
Hỏi được cả trong ô nhập trên trang web.

Nhóm việc: 💼 Công việc · 🙂 Cá nhân · 💪 Sức khỏe · 📚 Học tập · 💰 Tài chính · 🏠 Gia đình · 📌 Khác.
Không ghi `#nhóm` thì bot tự đoán; đổi lại được trên trang web.

- **Nhắc việc:** trước 15 phút → đúng giờ → nhắc lại mỗi 30 phút (tối đa 3 lần) nếu chưa bấm ✅.
- **Nút bấm** trên mỗi lời nhắc: ✅ Xong · ⏰ +15' · ⏰ +1h · 🗑 Hủy · ⛔ Dừng lặp.
- **7:00 sáng** bot gửi danh sách việc hôm nay và việc quá hạn.
- **21:00 tối** báo cáo cuối ngày: xong bao nhiêu, đúng hạn bao nhiêu, việc còn lại kèm nút ✅ / → Mai.
- **Chủ nhật 20:00** đánh giá tuần (có khóa Claude thì AI viết nhận xét, không có thì bot tự tổng hợp).
- **Lệnh:** `/today`, `/tomorrow`, `/week`, `/ideas`, `/report` (báo cáo hôm nay), `/x12` (mở mục số 12), `/web`.
- **Trang web / Dashboard** (`https://<tên>.onrender.com`): việc cần làm ở ngay đầu trang (quá hạn → hôm nay →
  chưa có giờ, bấm ○ là xong), vòng tiến độ hôm nay; bên dưới là tỉ lệ hoàn thành, tỉ lệ đúng hạn (so với kỳ trước),
  biểu đồ theo ngày, theo nhóm, theo buổi; gợi ý thông minh; danh sách "Nên làm trước"; đánh giá tuần;
  danh sách việc với ★ ưu tiên, đổi nhóm, Xong / +1h / → Mai / Hủy. Xem 7 hoặc 30 ngày. Đăng nhập: gõ `/web` trong Telegram để nhận link (hiệu lực 15 phút, giữ đăng nhập 30 ngày),
  hoặc đặt biến `DASHBOARD_PASSWORD` để đăng nhập bằng mật khẩu.

Mọi thông số (phút nhắc trước, giờ tóm tắt...) chỉnh trong file `.env`.

---

## Cài đặt (khoảng 20 phút)

### Bước 1: Tạo bot Telegram
1. Mở Telegram, tìm **@BotFather** → gõ `/newbot` → đặt tên → nhận **token** (dạng `123456:ABC...`).
2. Tìm **@userinfobot** → bấm Start → nhận **User ID** của bạn (dãy số).

### Bước 2: Lấy khóa Claude API (tùy chọn, có thể bỏ qua)

**Không có khóa bot vẫn chạy** ở chế độ cơ bản: hiểu các câu dạng `mai 9h ...`, `3h chiều thứ 6 ...`,
`30 phút nữa ...`, `thứ 7 ...`, `15/12 ...`, `... mỗi ngày`, `ý tưởng: ...`. Có khóa thì bot dùng Claude,
hiểu được câu tự do, phức tạp hơn; nếu Claude lỗi, bot tự quay về chế độ cơ bản.

1. Vào https://console.anthropic.com → đăng ký → nạp tiền (tối thiểu 5 USD).
2. Mục **API Keys** → **Create Key** → sao chép khóa `sk-ant-...`.

> **Chi phí:** mặc định dùng `claude-opus-5-5` (hiểu tiếng Việt tốt nhất), khoảng 0,3–0,5 cent mỗi tin nhắn,
> tức khoảng 1–3 USD/tháng nếu nhắn 20 tin/ngày. Muốn rẻ hơn khoảng 40 lần thì đặt
> `CLAUDE_MODEL=claude-haiku-5-5`, nhưng có thể hiểu sai câu phức tạp nhiều hơn.

### Bước 3: Kết nối Google Calendar (có thể bỏ qua, làm sau)
1. Vào https://console.cloud.google.com → tạo project mới.
2. **APIs & Services → Library** → tìm **Google Calendar API** → **Enable**.
3. **APIs & Services → Credentials → Create credentials → Service account** → đặt tên → **Done**.
4. Bấm vào service account vừa tạo → tab **Keys → Add key → JSON** → tải file về, đổi tên thành `service-account.json`.
   Sao chép địa chỉ email của service account (dạng `ten@project.iam.gserviceaccount.com`).
5. Mở **Google Calendar** trên máy tính → ⚙️ cạnh lịch của bạn → **Cài đặt và chia sẻ** →
   **Chia sẻ với những người cụ thể** → thêm email service account, quyền **"Thực hiện thay đổi đối với sự kiện"**.
6. Cũng trong trang đó, kéo xuống **Tích hợp lịch** → sao chép **ID lịch** (với lịch chính thường là Gmail của bạn).

### Bước 4: Điền cấu hình
```bash
cp .env.example .env
```
Mở `.env`, điền `TELEGRAM_BOT_TOKEN`, `ALLOWED_USER_ID` (bắt buộc), `ANTHROPIC_API_KEY` (tùy chọn),
và nếu làm Bước 3 thì thêm `GOOGLE_CALENDAR_ID`. Đặt file `service-account.json` vào thư mục `data/`.

### Bước 5: Chạy bot 24/7

Bot phải chạy liên tục thì mới nhắc đúng giờ. Có hai cách:

**Cách A: VPS (khuyên dùng, khoảng 4–5 USD/tháng, ví dụ Vultr, DigitalOcean, Hetzner, hoặc VPS Việt Nam)**
```bash
# Trên VPS Ubuntu đã cài Docker
git clone <repo-của-bạn> todo-bot && cd todo-bot
cp .env.example .env && nano .env          # điền cấu hình
mkdir -p data && cp /đường-dẫn/service-account.json data/
docker compose up -d --build                # chạy nền, tự khởi động lại
docker compose logs -f                      # xem log
```

**Cách B: Railway (https://railway.app, khoảng 5 USD/tháng, không cần biết server)**
1. Đưa thư mục này lên GitHub (file `.env` và `service-account.json` **không** được đưa lên vì đã có trong `.gitignore`).
2. Railway → **New Project → Deploy from GitHub repo** → chọn repo (Railway tự nhận Dockerfile).
3. **Variables:** thêm các biến trong `.env.example`.
4. **Volume:** thêm một volume gắn vào `/data` (để không mất dữ liệu khi khởi động lại).
5. Google Calendar trên Railway: dán **toàn bộ nội dung** file `service-account.json` vào biến
   `GOOGLE_SERVICE_ACCOUNT_JSON`.

**Cách C: Render bản MIỄN PHÍ + Supabase để lưu dữ liệu**

Render Free có 2 hạn chế, bot đã xử lý sẵn:
- *Ngủ sau 15 phút không ai truy cập* → bot tự gọi vào trang của mình mỗi 10 phút
  (nên thêm UptimeRobot ở bước C3 cho chắc).
- *Ổ đĩa bị xóa khi khởi động lại* → lưu dữ liệu ở **Supabase** (Postgres miễn phí) qua biến `DATABASE_URL`.

*C1. Tạo cơ sở dữ liệu Supabase (5 phút)*
1. Vào https://supabase.com → **Start your project** → đăng nhập bằng GitHub.
2. **New project** → tên `todo-bot` → đặt mật khẩu cơ sở dữ liệu **chỉ gồm chữ và số**
   (ký tự đặc biệt như `@ # /` làm hỏng chuỗi kết nối) → **Region**: *Southeast Asia (Singapore)* → **Create**.
3. Chờ khoảng 2 phút → bấm **Connect** ở đầu trang → mục **Session pooler** → chép chuỗi kết nối
   (bắt đầu bằng `postgresql://postgres.` và có `pooler.supabase.com:5432`).
4. Trong chuỗi đó, thay chỗ `[YOUR-PASSWORD]` bằng mật khẩu ở bước 2 (bỏ cả dấu ngoặc vuông).

*C2. Tạo bot trên Render*
1. https://render.com → **New + → Web Service** → chọn kho `To-do-BOT` → **Instance Type: Free**.
   (Hoặc **New + → Blueprint** để Render đọc file `render.yaml` và tự điền.)
2. Tab **Environment** thêm: `TELEGRAM_BOT_TOKEN`, `ALLOWED_USER_ID`, `DATABASE_URL` (chuỗi ở C1).
   `ANTHROPIC_API_KEY` và biến Google có thể để trống.
3. **Save, rebuild, and deploy**. Trong **Logs** phải thấy `dữ liệu: Postgres (DATABASE_URL)`.
   Mở `https://<tên>.onrender.com` thấy chữ **OK** là bot đang chạy.

*C3. Giữ bot luôn thức bằng UptimeRobot (khuyên làm)*
1. https://uptimerobot.com → đăng ký miễn phí → **New monitor**.
2. Loại **HTTP(s)**, URL `https://<tên>.onrender.com`, chu kỳ **5 minutes** → **Create**.

*Muốn trả phí thay vì Supabase:* Render gói Starter (khoảng 7 USD/tháng) + tab **Disks** gắn ổ vào `/data`.

**Chạy thử trên máy tính:**
```bash
pip install -r requirements.txt
# trong .env đặt DB_PATH=todo.db và GOOGLE_SERVICE_ACCOUNT_FILE=data/service-account.json
python -m bot.main
```

### Bước 6: Dùng
Mở bot trên Telegram → `/start` → nhắn thử `5 phút nữa uống nước`.

---

## Cấu trúc code
```
bot/
  main.py      Telegram: lệnh, tin nhắn, nút bấm, việc định kỳ
  service.py   Nghiệp vụ: thêm/xong/hoãn/hủy, nhắc việc, tóm tắt
  parser.py    Claude hiểu câu tiếng Việt → JSON có cấu trúc
  rules.py     Hiểu câu bằng quy tắc (khi chưa có khóa Claude)
  schedule.py  Tính lần lặp kế tiếp, quyết định khi nào nhắc
  gcal.py      Đồng bộ Google Calendar
  web.py       Dashboard web: chỉ số, biểu đồ, gợi ý, danh sách việc
  stats.py     Tính tỉ lệ hoàn thành, đúng hạn, nhận xét tự động
  reports.py   Báo cáo cuối ngày và đánh giá tuần (AI hoặc tự tổng hợp)
  categories.py Nhóm việc, #tag và mức ưu tiên
  assistant.py Trả lời câu hỏi về việc/lịch/tiến độ (Claude hoặc quy tắc)
  db.py        SQLite
tests/         pytest (chạy: pip install -r requirements-dev.txt && pytest)
```

## Ghi chú
- Chỉ người có `ALLOWED_USER_ID` dùng được bot. Người khác nhắn sẽ chỉ thấy User ID của họ.
- Việc lặp lại hiện trên lịch là **một chuỗi sự kiện**. Bấm ✅ trong bot không đổi lịch, ⛔ Dừng lặp thì xóa cả chuỗi.
- Bot tự nhắc, nên sự kiện trên Google Calendar được tắt thông báo để điện thoại không báo hai lần.
