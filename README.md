# Crypto Cycle Tracker 2027 – 2029 (Web App + Telegram Bot)

Ứng dụng web độc lập (triển khai miễn phí trên **GitHub Pages**) kết hợp **GitHub Actions** tự động lấy giá thị trường và gửi báo cáo **Ngày / Tuần / Tháng** qua **Telegram** cho chiến lược Mua & Nắm giữ (Value Averaging) chu kỳ 2027 – 2029.

- **Danh mục trọng tâm**: `BTC`, `ETH` (40% Core) + 9 Altcoin chọn lọc `SOL, LINK, HYPE, XRP, SUI, NEAR, HBAR, RAY, ZEC` (60% — có nút chuyển 1 chạm sang chế độ **100% chỉ 9 Altcoin**).
- **Bảo mật dữ liệu cá nhân**: Repository là Public để chạy GitHub Pages & GitHub Actions miễn phí, nhưng **vốn thật & nhật ký giao dịch lưu riêng trong trình duyệt (`localStorage`)** của bạn; Token Telegram và dữ liệu đồng bộ riêng tư nằm trong **GitHub Secrets được mã hóa**.

---

## 1. Lịch Gửi Báo Cáo Tự Động Qua Telegram (Giờ Việt Nam — ICT)

| Loại báo cáo | Lịch chạy tự động | Nội dung chính |
| :--- | :--- | :--- |
| **Hằng ngày** (`daily-report.yml`) | **08:00 sáng mỗi ngày** | Giá trực tiếp & biến động 24h của BTC, ETH và 9 Altcoin, Fear & Greed Index, cảnh báo chạm vùng mua Value Averaging & mốc chốt lời |
| **Hằng tuần** (`weekly-report.yml`) | **08:30 sáng Chủ nhật** | Bảng xếp hạng hiệu suất 7 ngày, tỷ giá `ETH/BTC`, `BTC.D`, cảnh báo tái cân bằng (`>= 5%`), nhắc rủi ro unlock `HYPE`/`SUI`, tương quan `SOL+RAY` và trần `ZEC` |
| **Hằng tháng** (`monthly-report.yml`) | **09:00 sáng ngày mùng 1** | Hiệu suất 30 ngày, rà soát hạn **Time-based Fallback (30/09/2027)**, 4 chỉ báo đỉnh chu kỳ, và nhắc kiểm tra mốc cấp phép sàn nội địa VN (**NQ 05/2025 & NĐ 284/2026**) |

---

## 2. Hướng Dẫn Kích Hoạt Bot Telegram Trong 3 Phút

### Bước 1: Tạo Bot Telegram & lấy Chat ID
1. Mở Telegram, tìm **`@BotFather`** → gửi `/newbot`, đặt tên bot để nhận **`TELEGRAM_BOT_TOKEN`**.
2. Bấm vào đường link bot vừa tạo và nhấn **Start** (hoặc gửi `/start`) để bot có quyền nhắn tin cho bạn.
3. Tìm **`@userinfobot`** trên Telegram → gửi `/start` để lấy **`TELEGRAM_CHAT_ID`** (dãy số ID của bạn).

### Bước 2: Lưu Secret trên GitHub
Vào repository này trên GitHub → **Settings** → **Secrets and variables** → **Actions** → **New repository secret** và thêm:

| Tên Secret | Bắt buộc? | Giá trị |
| :--- | :---: | :--- |
| `TELEGRAM_BOT_TOKEN` | Bắt buộc | Token lấy từ `@BotFather` |
| `TELEGRAM_CHAT_ID` | Bắt buộc | Số Chat ID lấy từ `@userinfobot` |
| `PORTFOLIO_OVERRIDE_JSON` | Tùy chọn | Dán chuỗi JSON sao chép từ Tab **5. Telegram & GitHub Sync** trên Web App nếu muốn báo cáo Telegram tự tính PnL & cảnh báo chốt lời theo **số lượng nắm giữ thật** của bạn mà không lộ ra repo công khai |

### Bước 3: Chạy thử ngay lập tức
1. Vào tab **Actions** trên GitHub.
2. Chọn workflow **`Daily Crypto Telegram Report (08:00 ICT)`** → bấm **Run workflow** → kiểm tra tin nhắn Telegram đổ về sau ~15 giây!

---

## 3. Chạy Kiểm Thử Cục Bộ (Nếu Muốn Chỉnh Sửa)

```bash
# Chạy unit test (Python 3.12, không cần cài thêm thư viện ngoài)
python3 -m unittest discover -s tests -v

# Xem trước báo cáo Telegram mà không gửi thật
python3 scripts/report.py --type daily --dry-run
python3 scripts/report.py --type weekly --dry-run
python3 scripts/report.py --type monthly --dry-run
```

> **Miễn trừ trách nhiệm**: Công cụ này phục vụ theo dõi danh mục, mô phỏng kịch bản và duy trì kỷ luật cá nhân — không phải lời khuyên đầu tư tài chính hay tư vấn pháp lý.
