# Bot Telegram 24/7 trên Cloudflare Workers (Miễn phí, không cần thẻ)

Webhook trả lời **tức thì `<1 giây`** ngay trong khung chat Telegram gốc (**không dùng Mini App**), lưu giao dịch kín trong **Cloudflare KV** (không ghi vào repo công khai).

## Cài đặt 1 lần qua GitHub Actions (đơn giản nhất)

1. Tạo tài khoản miễn phí tại https://dash.cloudflare.com/sign-up (không cần thẻ tín dụng).
2. Vào **Manage Account → Account API Tokens → Create Token** → chọn mẫu **Edit Cloudflare Workers** (hoặc quyền `Workers Scripts: Edit` + `Workers KV Storage: Edit`) → lưu **API Token** và **Account ID** (cột phải trang chủ Cloudflare).
3. Vào repo GitHub → **Settings → Secrets and variables → Actions → New repository secret**, thêm 2 secret:
   - `CLOUDFLARE_API_TOKEN`
   - `CLOUDFLARE_ACCOUNT_ID`
4. Vào tab **Actions → Deploy Cloudflare Telegram Bot → Run workflow**. Workflow sẽ tự:
   - Tạo Cloudflare KV namespace `TRADES_KV` (lưu kín giao dịch).
   - Triển khai Worker miễn phí 24/7.
   - Gắn secret `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` và `WEBHOOK_SECRET`.
   - Gọi Telegram `setWebhook` + `setChatMenuButton` (`commands`) + `setMyCommands`.
   - Gửi tin chào kèm **bàn phím cố định dưới đáy chat** về `@cr_tony_bot`.

## Lệnh dùng trực tiếp trong Telegram
- Chạm **`💵 Nhập mua`** → chọn coin (VD `NEAR`) → gõ **`100 60`** (hoặc bấm `$50 / $100 / $200 / Đợt 1–2`) → **`✅ Xác nhận lưu`**.
- Hoặc gõ thẳng 1 dòng bất kỳ lúc nào: `mua 100$ SOL 60`, `mua 5tr SOL 60`, `bán 20 NEAR 5.5`.
- `/danhmuc` (xem lãi/lỗ thật), `/baocao` (1D/4H), `/chuky` (tiềm năng bật tăng), `/va` (5 đợt VA), `/chotloi` (thang chốt lời), `/von 500tr` (đổi mức vốn), `/xoa` (xóa lệnh gần nhất), `/huy`.

## Chạy unit test cục bộ
```bash
node --test cloudflare-worker/tests/test_worker.mjs
```
