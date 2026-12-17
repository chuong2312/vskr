---
trigger: glob
globs: "web/**/*.{js,html,css},tests/web/**/*.cjs"
---

# Quy ước kỹ thuật Web Frontend (VSKR)

## Kiến trúc & Bảo mật DOM
- Toàn bộ giao diện viết bằng Vanilla HTML/CSS/JS thuần, không có bước build và không thêm bundler hay `package.json`.
- Cấm dùng `innerHTML` (kể cả khi hiển thị phản hồi, nội dung kiểm duyệt hoặc dữ liệu từ API); tạo phần tử bằng DOM API (`document.createElement`, `textContent`) và giữ CSP an toàn.
- Mọi xử lý/kiểm tra URL phía quản trị phải đi qua `web/admin/url-safety.js` và giữ xanh kiểm thử `node tests/web/test_admin_url_safety.cjs`.

## Đồng bộ Cache UI người học
- Bất kỳ chỉnh sửa nào trong `web/user/app.js`, `web/user/styles.css` hoặc `web/user/index.html` bắt buộc tăng đồng bộ hai phiên bản cache `chat-shell-r*` và `vskr-user-shell-v*` tại cả 3 file:
  1. `web/user/index.html`
  2. `web/user/sw.js`
  3. `tests/web/test_user_bundle.py`
- Mọi file `.js` sau khi sửa phải vượt qua `node --check <file.js>`.
