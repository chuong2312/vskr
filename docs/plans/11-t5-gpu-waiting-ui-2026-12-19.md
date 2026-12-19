# Kế hoạch: 11 — T5 phần giao diện: hiện hàng chờ GPU và tự thử lại khi 503 (kèm mục #21)

## 1. Mục tiêu & Điều kiện hoàn thành (Definition of Done)
- **Mục tiêu:** người học thấy "Đang chờ máy xử lý video…" thay vì lỗi khi `/api/ask` trả 503 do máy bận GPU, và app tự thử lại đúng 1 lần; trang admin hiện số câu hỏi/bước nền đang chờ GPU; `admin.js` dùng chung cách đọc `Retry-After` với `web/shared/api.js` thay vì chép logic.
- **Điều kiện hoàn thành (DoD):**
  - [ ] Trang admin, thẻ GPU ở Tổng quan hiện "Chờ: N câu hỏi · M bước nền" (từ `gpu_waiting`).
  - [ ] Trang người học: 503 có `Retry-After` hợp lệ (1–30 s) thì hiện "Đang chờ máy xử lý video…", tự gửi lại đúng 1 lần; lần 2 vẫn 503 thì hiện đếm ngược + nút "Thử lại" như cũ.
  - [ ] 503 không có `Retry-After` thì không tự thử lại, hiện lỗi như cũ.
  - [ ] Không gửi lại nếu người dùng đã gửi câu khác, đổi cuộc hội thoại/nguồn, hoặc lượt chờ đã bị gỡ.
  - [ ] Test Node cho hàm thuần (đọc `Retry-After`, tính thời gian chờ tự thử lại) và bản PWA tăng đồng bộ.
  - [ ] Toàn bộ lệnh kiểm chứng ở Mục 6 trả về exit code `0`.

## 2. Phạm vi file được phép sửa (Allowlist)
- `web/shared/api.js` — thêm hàm thuần `retryAfterSeconds`, `gpuAutoRetryDelayMs`; `request()` dùng `retryAfterSeconds`.
- `tests/web/test_retry_after.cjs` (mới) — test Node cho hai hàm trên; thêm lệnh vào `.github/workflows/tests.yml`.
- `web/user/app.js` — trạng thái chờ GPU và tự thử lại 1 lần trong `submitQuestion`.
- `tests/web/test_user_overview_button.py` — bộ nạp `app.js` trong Node cần thêm `setTimeout`/`gpuAutoRetryDelayMs`; kịch bản 503 cũ đổi sang `Retry-After` 0 (đường thủ công), thêm kịch bản tự thử lại.
- `web/user/sw.js`, `web/user/index.html`, `tests/web/test_user_bundle.py` — tăng đồng bộ phiên bản PWA (`app.js`, `api.js` đổi).
- `web/admin/admin.js` — hiện `gpu_waiting`; `adminFetch` dùng `retryAfterSeconds` của `shared/api.js` cho 429/503.
- `web/admin/index.html` — chỉ nếu cần thêm một phần tử hiển thị `gpu_waiting`.
- `.github/workflows/tests.yml` — thêm lệnh chạy test Node mới.

## 3. Phạm vi cấm đụng (Denylist)
- Không sửa ngoài Mục 2, không tách `app.js`/`admin.js` (DECISIONS 2026-11-20 "Hoãn tách"), không thêm `package.json`/thư viện/bước build.
- Không sửa `AGENTS.md`, `docs/STATUS.md`, `docs/DECISIONS.md`, `configs/models.yaml`, mã backend.
- **Ngoài phạm vi (T5b):** chọn lại `limits.ask_gpu_wait_s` (10 / 30 / 60 s). Cần server tạm cổng 8001 (bản sao dữ liệu + 1 video thử) và GPU; làm sau, riêng.

## 4. Interface / Type / Schema liên quan
- `backend/src/vskr/api/handlers/gpu_lock.py:96` — `PriorityGpuLock.waiting()` trả `{"interactive": n, "batch": m}`.
- `backend/src/vskr/api/handlers/runtime.py:130` — `/api/admin/status` có `gpu_busy` và `gpu_waiting`.
- `backend/src/vskr/api/handlers/ask.py:71,126,136-143` — `/api/ask` chờ khoá tối đa `limits.ask_gpu_wait_s` (hiện 10 s), quá hạn trả 503 kèm `Retry-After: 10` (`ModelBusyError`).
- `web/shared/api.js` — `ApiError(message, status, retryAfter)`, `request()`.
- `web/admin/admin.js:25-37` — `adminFetch` (hiện chỉ xử lý 401); trang admin nạp script thường (`defer`), không phải module, nên dùng `import("/shared/api.js")` động (đường `/shared/*` do `public.py:276` phục vụ, không cần build).
- `web/user/app.js` — `submitQuestion`, `waitBeforeRetry`, `clearRetry`.

## 5. Các bước thực thi (tối đa 1–2 file mỗi bước)

### Quyết định thiết kế
- **Hàm thuần trong `shared/api.js`:**
  - `retryAfterSeconds(raw)`: chỉ nhận số giây nguyên không âm; thiếu/rỗng/ngày HTTP/âm/NaN thì trả 0 (thay `Number(header || 0)` có thể ra `NaN`).
  - `gpuAutoRetryDelayMs(retryAfter)`: trả `null` nếu `retryAfter` ngoài `1..30`, ngược lại `retryAfter*1000`.
- **Giới hạn trên 30 s — lý do:** server hiện báo 10 s và T5b sẽ thử 10/30/60 s; 30 s là mức người dùng còn chấp nhận chờ khi đã thấy dòng trạng thái mà chưa cần bấm gì, và đủ cho `ask_gpu_wait_s` 10–30 s. `Retry-After` lớn hơn 30 s (ví dụ 60 s) thì không tự thử lại mà dùng đếm ngược thủ công cũ, tránh để khung chat treo lâu không có phản hồi. Không kẹp xuống 30 s vì như vậy gửi sớm hơn thời điểm server dặn.
- **Chống gửi nhầm:** hẹn giờ lưu ở `state.retryTimer`, `clearRetry()` xoá nó; `clearRetry()` đã được gọi khi gửi câu mới và khi mở/đổi cuộc hội thoại. Khi hẹn giờ nổ còn kiểm: lượt chờ vẫn nằm trong trang, không có câu đang gửi, `activeConversationId` và nguồn hội thoại giống lúc gửi.
- **Chỉ 1 lần:** tuỳ chọn nội bộ `autoRetried` truyền vào lần gửi lại; lần đó mà 503 tiếp thì rơi về `waitBeforeRetry` thủ công.
- Mọi 503 có `Retry-After` của `/api/ask` đều dùng trạng thái này (kể cả "đang cập nhật học liệu"); chữ "máy xử lý video" hơi rộng nhưng vẫn đúng ý chờ máy bận.
- **Mục #21 / admin:** admin là script thường nên không `import` tĩnh được; chuyển sang module sẽ đổi phạm vi biến toàn cục của ~3000 dòng. Dùng `import("/shared/api.js")` động trong `adminFetch`: gặp 429/503 thì ghép "Thử lại sau N giây." vào `detail` (bằng `retryAfterSeconds`) rồi trả `Response` mới cùng mã trạng thái, để cả ~24 chỗ gọi tự hiện thông báo. Nếu import lỗi thì trả response gốc, không làm hỏng trang.

### Bước 1: Hàm thuần dùng chung + test
- **File cần sửa:** `web/shared/api.js`, `tests/web/test_retry_after.cjs` (+ `.github/workflows/tests.yml`)
- **Thay đổi dự kiến:** như trên; test nạp module bằng `data:` URL để chạy được trên Node 20 mà không cần `package.json`.
- **Lệnh verify:** `node tests/web/test_retry_after.cjs && node --check web/shared/api.js`

### Bước 2: Admin hiện `gpu_waiting` và dùng chung `Retry-After`
- **File cần sửa:** `web/admin/admin.js` (và `web/admin/index.html` nếu cần)
- **Lệnh verify:** `node --check web/admin/admin.js` + test admin trong `tests/web`.

### Bước 3: Người học chờ GPU và tự thử lại 1 lần
- **File cần sửa:** `web/user/app.js`
- **Lệnh verify:** `node --check web/user/app.js`.

### Bước 4: Tăng phiên bản PWA
- **File cần sửa:** `web/user/sw.js`, `web/user/index.html`, `tests/web/test_user_bundle.py` (cùng cách đợt T4 đã làm: `CACHE_NAME` v39→v40, `chat-shell-r22`→`r23`).
- **Lệnh verify:** `python -m unittest tests.web.test_user_bundle`.

## 6. Lệnh kiểm chứng tổng thể trước khi commit
```bash
VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
```
(Cộng thêm `node tests/web/test_retry_after.cjs`.)

## 7. Rủi ro & Cách rollback
- **Rủi ro chính:** tự gửi lại nhầm câu (đã chặn bằng `clearRetry` + kiểm điều kiện); máy người học giữ `app.js`/`api.js` cũ trong bộ nhớ đệm PWA (đã tăng phiên bản); `adminFetch` đổi body lỗi 429/503 (chỉ thêm câu vào `detail`).
- **Chưa kiểm:** giao diện chưa chạy trên trình duyệt thật; đo `ask_gpu_wait_s` để T5b.
- **Mốc commit trước khi sửa:** `fa36870`
- **Cách rollback:** `git revert <commit-hash>` từng bước.
