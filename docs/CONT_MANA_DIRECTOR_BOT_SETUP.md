# Container Á Châu — Telegram Ban Giám đốc, Đợt 1

## Mode A (Mặc định — Khuyên dùng): Dùng luôn kênh Telegram sẵn có trên Javis OS

Không cần token BotFather mới hay Chatbot riêng. Bật kênh Telegram hiện có trong Javis OS (`settings.telegram`) và cấu hình môi trường:

```text
CONT_MANA_DIRECTOR_TELEGRAM_USER_IDS=<telegram_user_id_1>,<telegram_user_id_2>
CONT_MANA_MCP_URL=https://<cont-mana-host>/<mcp-endpoint>
CONT_MANA_MCP_TOKEN=<bearer token của cont-mana-exec>
# Tùy chọn: CONT_MANA_DIRECTOR_MODEL=<model ID của Codex Fosta>
```

Trong Models, đặt Base URL OpenAI Compatible và API key. Chọn model OpenAI Compatible hoặc đặt `openai_compat_model` / biến model trên. Provider chính của owner vẫn có thể là Claude, Gemini hay OpenRouter. System prompt được đọc tự động từ tài liệu đi kèm.

Khởi động lại dịch vụ để nhận biến môi trường. Giám đốc mở chat riêng và dùng `/start`, `/menu`, `/briefing`, `/settings` hoặc hỏi trực tiếp. `/reset` chỉ xóa hội thoại của chính người đó. Không thêm ID Giám đốc vào `telegram.chat_id` nếu chỉ muốn quyền báo cáo. Tệp đính kèm, lệnh quản trị và nút Javis bị chặn cho Giám đốc không phải owner; Q&A chỉ truy cập MCP `cont-mana-exec`.

Owner đồng thời thuộc whitelist dùng `/menu`, `/briefing`, `/settings`, `/cm <câu hỏi>` cho Cont Mana. `/start`, `/reset`, câu hỏi tự do và nút Javis khác giữ luồng owner. Thông báo dùng token Telegram đang bật; token dedicated nếu có được ưu tiên. Không chạy hai poller cùng token.

## Mode B (Tùy chọn): Dedicated Chatbot

Thiết lập các biến trong môi trường chạy dịch vụ, không đưa token thật vào Git:

```text
CONT_MANA_DIRECTOR_BOT_ID=<id dedicated chatbot trong Javis>
CONT_MANA_DIRECTOR_TELEGRAM_BOT_TOKEN=<token BotFather của chính chatbot đó>
CONT_MANA_DIRECTOR_TELEGRAM_USER_IDS=<telegram_user_id_1>,<telegram_user_id_2>
CONT_MANA_MCP_URL=https://<cont-mana-host>/<mcp-endpoint>
CONT_MANA_MCP_TOKEN=<bearer token của cont-mana-exec>
JAVIS_STATE_DIR=<thư mục trạng thái ghi được, lưu bền>
```

1. Tạo bot bằng `/newbot` trong BotFather. Lưu token vào tài khoản kênh Telegram của dedicated chatbot và biến môi trường trên. Không chạy hai tiến trình polling cùng token.
2. Mỗi Giám đốc mở chat riêng với bot và bấm Start. Lấy **user ID dạng số** từ Telegram; điền danh sách trắng phía trên. Không dùng username hoặc group ID. Bot chỉ phục vụ chat riêng có sender ID trùng chat ID và thuộc danh sách trắng.
3. Trong Models chọn **OpenAI Compatible**, đặt Base URL của Codex Fosta (kết thúc `/v1`), API key của Fosta và model ID thực tế do Fosta cung cấp. Các khóa cấu hình hiện có: `model.openai_compat_base`, `model.openai_compat_key`. Chọn provider `openai-compat` và model đó cho Agent của bot. Fosta phải hỗ trợ Chat Completions tool calling; cấu hình provider khác bị từ chối cho bot có scope.
4. Dán [system prompt](CONT_MANA_DIRECTOR_SYSTEM_PROMPT.md) vào Agent của dedicated chatbot.
5. Hai biến MCP trên tạo kết nối HTTP riêng có ID cố định `cont-mana-exec` cho luồng scoped, không cần sửa ID sinh tự động trong kho kết nối. Cấu hình môi trường này được ưu tiên hơn bản ghi trùng ID trong kho. Scope của các MCP khác so sánh connection ID, không so sánh nhãn/namespace/connector ID.
6. Đặt `allowed_mcp_ids: ["cont-mana-exec"]` cho bot. API hiện có nhận form field `allowed_mcp_ids` dưới dạng JSON ở `POST /chatbots` và `POST /chatbots/{bot_id}/update`. Ví dụ giá trị form là `["cont-mana-exec"]`; `null` hoặc `[]` giữ hành vi bot thông thường, vì vậy không dùng cho bot Giám đốc. Các yêu cầu API dashboard vẫn cần xác thực hiện có.
7. Bật bot trong Javis, khởi động lại dịch vụ để nhận biến môi trường. Kiểm tra `/menu`, `/briefing`, `/settings`, rồi một câu hỏi tự nhiên để kiểm tra đường Fosta. Không cần sửa webhook Zalo hoặc thông tin nhóm Note Công Việc.

## Hợp đồng báo cáo MCP

Endpoint MCP HTTP nhận initialize, tools/list, tools/call theo giao thức MCP. Các báo cáo dùng session pool MCP hiện có (hỗ trợ JSON/SSE và session ID), đọc `result.content[].text` chứa JSON. Tên công cụ cần cung cấp:

| Lệnh | Công cụ |
| --- | --- |
| `/briefing` | `get_executive_briefing` |
| `/cashflow` | `get_cashflow` |
| `/debts` | `get_overdue_debts` |
| `/stock` | `get_container_stock` |
| `/shipping` | `get_shipping_report` |
| `/expiring` | `get_expiring_contracts` |
| `/kpi` | `get_monthly_kpi` |

Tham số báo cáo: `overdue_days_gt=15`, `expiring_days_lte=7`, `idle_days_gt=30`, `negative_margin_gt=0`. Drill-down thêm `limit=10`, `loss_only=true` hoặc `idle_only=true`. Đối chiếu schema thực tế của Cont Mana trước khi bật; endpoint phải chấp nhận các bộ lọc này. Giá trị số tiền trả về bằng VND, tổng hợp do phía Cont Mana tính.

## Thông báo và trạng thái

- Lệnh: `/start`, `/menu`, `/briefing`, `/cashflow`, `/debts`, `/stock`, `/shipping`, `/expiring`, `/kpi`, `/settings`, `/reset`. `/reset` xóa phiên hội thoại cá nhân.
- Mỗi ID có bốn công tắc mặc định bật: morning briefing, weekly summary, large transaction, anomaly. Đợt 1 chỉ phát lịch briefing sáng và webhook giao dịch lớn; hai công tắc còn lại lưu sẵn cho giai đoạn sau.
- `cont_mana_director_preferences.json` lưu thiết lập trong state dir. Không thêm người nhận ngoài danh sách trắng bằng cách sửa file này.
- Briefing chạy 08:00 Thứ Hai–Thứ Bảy, `Asia/Ho_Chi_Minh`; tick 30 giây, bắt kịp nếu dịch vụ khởi động sau 08:00 cùng ngày. File `cont_mana_director_dedup/YYYY-MM-DD-USER.sent` được tạo độc quyền trước khi gửi. Chống gửi trùng khi restart, nhưng lỗi mạng/crash sau khi claim có thể bỏ lỡ bản tin ngày đó. Kiểm tra log; dùng `/briefing` để lấy lại thủ công.
- Webhook thu chi hiện có tiếp tục gửi Zalo như trước. Telegram chạy task độc lập sau khi payload hợp lệ, trước bộ lọc riêng của Zalo; Zalo không chờ Telegram. Nếu toàn bộ integration bị tắt thì webhook bỏ qua cả hai. Telegram chỉ gửi cho ID đang bật `large_tx_alert` với `abs(amount) >= 30.000.000`. Task chưa hoàn thành có thể mất khi dừng tiến trình.
- Scope được bind bằng ContextVar phía máy chủ trước discovery; không đọc scope từ HTTP header. Token hub theo bot chỉ được tạo trong máy chủ qua `chatbot_scope.issue_token(bot_id)`, tra lại scope trong kho bot mỗi request. Không phát token hub cá nhân cho bot. Token scope chỉ sống trong tiến trình và bị vô hiệu khi restart. Luồng Fosta gọi hub in-process nên không cần token hub HTTP.

## Kiểm tra

```powershell
.venv/Scripts/python.exe -m pytest tests/python/test_cont_mana_director.py tests/python/test_chatbot_muc_quyen.py server/test_cont_mana_webhook.py -q
```

Các test dùng mock và thư mục tạm, không gửi tin thật. Không push, deploy hay lưu credentials là một phần của thay đổi này.
