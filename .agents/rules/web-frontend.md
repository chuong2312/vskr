---
trigger: glob
globs: "web/**/*.{js,html,css},tests/web/**/*.cjs"
---

# Quy ước kỹ thuật Web Frontend (VSKR)

## Kiến trúc & Bảo mật DOM
- Toàn bộ giao diện viết bằng Vanilla HTML/CSS/JS thuần, không có bước build và không thêm bundler hay `package.json`.
- Trang người học (`web/user/`): tạo phần tử bằng DOM API (`document.createElement`, `textContent`); chỉ gán `innerHTML` cho SVG tĩnh khai báo sẵn trong `web/user/app.js`, không bao giờ cho dữ liệu từ API hoặc người dùng. Giữ CSP an toàn.
- Trang quản trị (`web/admin/admin.js`) đang dựng bằng template `innerHTML`: mọi giá trị động bắt buộc đi qua `esc()`; đã có test chặn hồi quy (`tests/web/test_admin_feedback_escape.py`, `tests/web/test_admin_moderation_render.py`). Không viết lại sang DOM API khi chưa có kế hoạch được duyệt.
- Mọi xử lý/kiểm tra URL phía quản trị phải đi qua `web/admin/url-safety.js` và giữ xanh kiểm thử `node tests/web/test_admin_url_safety.cjs`.

## Đồng bộ Cache UI người học
- Bất kỳ chỉnh sửa nào trong `web/user/app.js`, `web/user/styles.css` hoặc `web/user/index.html` bắt buộc tăng đồng bộ hai phiên bản cache `chat-shell-r*` và `vskr-user-shell-v*` tại cả 3 file:
  1. `web/user/index.html`
  2. `web/user/sw.js`
  3. `tests/web/test_user_bundle.py`
- Mọi file `.js` sau khi sửa phải vượt qua `node --check <file.js>`.
