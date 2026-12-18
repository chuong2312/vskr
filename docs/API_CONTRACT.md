# Hợp đồng API & Giao diện Frontend VSKR

Tóm tắt toàn bộ endpoint FastAPI, cơ chế phân quyền 3 vai trò và luồng gọi API Vanilla JS thực tế. Chi tiết quyền từng route xem [ACCESS_MATRIX.md](ACCESS_MATRIX.md); ghi chú bảo mật xem [SECURITY-REVIEW.md](SECURITY-REVIEW.md).

## 1. Kiến trúc ứng dụng & Middleware (`backend/src/vskr/api/__init__.py`)
- Tắt hoàn toàn tài liệu tự sinh (`/docs`, `/redoc`, `/openapi.json`).
- **UploadBodyLimitMiddleware (ASGI thuần):** Chặn dung lượng body theo vai trò trước khi Starlette ghi file tạm (`/api/ingest`, `/api/documents`, `/api/eval/questions/import` — vượt ngưỡng trả `413`). Mọi route còn lại (JSON như `/api/ask`, lưu câu hỏi đánh giá) bị chặn ở `limits.max_json_body_bytes` (1 MiB), vượt thì `413`.
- **SecurityHeadersMiddleware (ASGI thuần):** Gắn `Content-Security-Policy` (chặn inline script, chỉ cho phép YouTube/self), `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Cache-Control: no-store` cho `/api/*` và `/admin*`, `X-Robots-Tag: noindex, nofollow` cho `/admin*`.

## 2. Cơ chế 3 vai trò & Quyền truy cập
- **Admin (`access/auth.py`):** Phiên lưu SQLite `data/admin_sessions.sqlite3` (chỉ lưu SHA-256 token), bắt buộc CSRF trên request ghi, chống brute-force trong RAM. Xem toàn bộ học liệu, chọn mọi chế độ truy xuất trên `/api/admin/ask`, duyệt quyền xem và ghi `data/audit.jsonl`.
- **Learner (`access/accounts.py`):** Phiên + tài khoản + hội thoại + feedback lưu tại `data/accounts.sqlite3`, kiểm tra same-origin & `X-CSRF-Token` cho thao tác ghi. Hạn mức `limits.user` (video 1 GiB / 2h, tài liệu 100 MB, 2 job chạy / 20 job/ngày). Nạp bằng URL cần `VSKR_EGRESS_FIREWALL_CONFIRMED=true` (không thì `403`), trừ khi `ingest.learner_url_ingest_without_firewall: true`.
- **Guest:** Cookie danh tính khách tự hết hạn sau 30 ngày không gia hạn; hạn mức thấp hơn `limits.guest` (video 100 MB / 15 phút, tài liệu 20 MB, 1 job chạy / 3 job/ngày, `time_max_windows: 8`; `guest_url_ingest_enabled: false`).
- **Hiển thị & chế độ tìm kiếm:** `visibility.is_visible` là quy tắc duy nhất (`private` → chủ gửi `pending` → admin duyệt `public`; học liệu cũ không chủ là `public`). Learner và Guest luôn bị ép dùng `hybrid`; tham số `mode` từ client chỉ có tác dụng ở `/api/admin/ask`.

## 3. Endpoint công khai & người học (`backend/src/vskr/api/public.py`)
- **Trang & tài nguyên PWA:** `GET /`, `/login`, `/register`, `/favicon.ico`, `/manifest.webmanifest`, `/sw.js`, `/user/assets/{asset_path}`, `/shared/{asset_path}`, `/admin/login`, `/admin/login/assets/{asset_path}`.
- **Xác thực người học:** `GET /api/user/auth/config`, `POST /api/user/auth/register` (alias `/api/user/register`), `POST /api/user/auth/login` (alias `/api/user/login`), `POST /api/user/auth/logout` (alias `/api/user/logout`), `GET /api/user/auth/me` (bắt buộc đăng nhập), `GET /api/user/me` (khách nhận `user: null` + hạn mức).
- **Xác thực admin:** `GET /api/auth/me`, `POST /api/auth/login`, `POST /api/auth/logout`.
- **Thư viện, dự án & nạp học liệu:** `GET /api/videos`, `GET /api/catalog`, `GET /api/projects`, `POST /api/projects`, `POST /api/ingest` (`202`), `POST /api/documents` (`202`), `GET /api/jobs/{job_id}`, `GET /api/status`, `GET /api/videos/{video_id}/file`, `GET /api/videos/{video_id}/outline`, `GET /api/documents/{document_id}/sections/{section}`.
- **Hội thoại, đánh giá & nội dung của tôi:** `GET/POST /api/conversations`, `GET/PATCH/DELETE /api/conversations/{conversation_id}`, `PUT /api/feedback`, `GET /api/my/jobs`, `DELETE /api/my/content/{kind}/{item_id}`, `POST /api/my/content/{kind}/{item_id}/visibility`.
- **Hỏi đáp:** `POST /api/ask` (nhận câu hỏi tối đa `max_question_chars: 500`, phạm vi nguồn/dự án, `time_from`/`time_to`, và tùy chọn `intent: "overview"` cho nút Tóm tắt video; giới hạn 10 câu/phút, 100 câu/giờ/IP, tối đa 3 câu đồng thời).

## 4. Endpoint quản trị (`backend/src/vskr/api/admin.py`, yêu cầu `auth.require_admin`)
- **Trang & tài nguyên admin:** `GET /admin` (và `/admin/`, chưa đăng nhập chuyển `303` về `/admin/login`), `GET /admin/assets/{asset_path}`.
- **Duyệt nội dung & người dùng:** `GET /api/admin/content`, `POST /api/admin/content/{kind}/{item_id}/visibility` (trả về `private` nội dung có chủ bắt buộc kèm `note` ≤ 500 ký tự), `GET /api/admin/users`, `POST /api/admin/users/{user_id}/disable`, `POST /api/admin/users/{user_id}/enable`, `GET /api/admin/feedback`.
- **Thư viện, tác vụ & hệ thống:** `GET /api/library`, `GET /api/admin/jobs`, `POST /api/jobs/{job_id}/retry` (`202`), `DELETE /api/jobs/{job_id}`, `DELETE /api/videos/{video_id}`, `DELETE /api/documents/{document_id}`, `POST /api/reload`, `GET /api/admin/status`, `GET /api/audit`.
- **Hỏi đáp, đồ thị & đánh giá:** `POST /api/admin/ask`, `GET /api/graph`, `GET/POST /api/eval/questions`, `POST /api/eval/questions/import`, `DELETE /api/eval/questions/{question_id}`, `GET /api/eval/results`, `POST /api/eval/run`.

## 5. Luồng gọi API bên Frontend (Vanilla JS, không build step)
- **Lớp dùng chung (`web/shared/api.js`):** Export `request(path, options)` và `ApiError(message, status, retryAfter)`. Mọi gọi dùng `credentials: "same-origin"`, tự gắn `X-CSRF-Token` từ `sessionStorage["vskr-user-csrf"]` cho method ghi, và lấy `body.detail` tiếng Việt khi lỗi HTTP.
- **App người học (`web/user/app.js`, `web/user/login.js`):** Khởi động gọi `/api/user/me`, `/api/auth/me`, `/api/projects`, `/api/catalog`, `/api/status`, `/api/conversations`; hỏi đáp qua `/api/ask` (kèm `intent: "overview"` cho nút Tóm tắt video); quản lý nạp & đề xuất công khai qua `/api/ingest`, `/api/documents`, `/api/my/jobs`, `/api/my/content/{kind}/{id}/visibility`, `/api/feedback`, `/api/videos/{id}/outline`. Nội dung từ server luôn gán bằng `textContent`/DOM API; `innerHTML` chỉ dùng cho biểu tượng SVG tĩnh do chính mã giao diện định nghĩa; mọi sửa đổi giao diện phải tăng đồng bộ shell version (`chat-shell-r*` / `vskr-user-shell-v*`).
- **Trang quản trị (`web/admin/admin.js`, `web/admin/login-assets/login.js`):** Đăng nhập qua `/api/auth/login`; gọi `/api/admin/status`, `/api/library`, `/api/admin/jobs`, `/api/admin/content`, `/api/admin/users`, `/api/admin/ask`, `/api/eval/*`, `/api/audit`, `/api/videos/{id}/{file,outline}`, `/api/documents/{id}/sections/{n}`.

