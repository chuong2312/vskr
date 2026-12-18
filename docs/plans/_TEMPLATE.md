# Kế hoạch: NN — <Tên ngắn gọn của tác vụ>

## 1. Mục tiêu & Điều kiện hoàn thành (Definition of Done)
- **Mục tiêu:** <Mô tả 1–2 câu rõ ràng kết quả cần đạt>
- **Điều kiện hoàn thành (DoD):**
  - [ ] <Tiêu chí kiểm chứng được bằng mắt hoặc bằng lệnh>
  - [ ] Toàn bộ lệnh kiểm chứng tổng thể ở Mục 6 trả về exit code `0`.

## 2. Phạm vi file được phép sửa (Allowlist)
- `path/to/file_1` — <lý do ngắn>
- `path/to/file_2` — <lý do ngắn>

## 3. Phạm vi cấm đụng (Denylist)
- Không sửa ngoài danh sách Mục 2, không tự ý refactor/đổi tên biến không liên quan.
- Không sửa `data/eval/questions.jsonl`, `backend/requirements/*.txt`, `backend/pyproject.toml` (trừ khi được duyệt riêng).
- <Các file/module nhạy cảm cụ thể cần tránh với tác vụ này>

## 4. Interface / Type / Schema liên quan
- `<đường-dẫn-file:dòng>` — <tên hàm, class, route `/api/*`, khóa trong `configs/models.yaml` hoặc schema DB liên quan>

## 5. Các bước thực thi (tối đa 1–2 file mỗi bước)

### Bước 1: <Tên bước>
- **File cần sửa:** `path/to/file_1`
- **Thay đổi dự kiến:** <Mô tả cụ thể thay đổi>
- **Lệnh verify của bước:** `<lệnh fast check / unit test mục tiêu>`

### Bước 2: <Tên bước>
- **File cần sửa:** `path/to/file_2`
- **Thay đổi dự kiến:** <Mô tả cụ thể thay đổi>
- **Lệnh verify của bước:** `<lệnh fast check / unit test mục tiêu>`

## 6. Lệnh kiểm chứng tổng thể trước khi commit
```bash
VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
```

## 7. Rủi ro & Cách rollback
- **Rủi ro chính:** <Tác động có thể xảy ra lên chỉ mục, DB, cache UI hoặc tương thích ngược>
- **Mốc commit trước khi sửa:** `<git rev-parse --short HEAD>`
- **Cách rollback:** `git revert <commit-hash>` (hoặc `git checkout <mốc-commit> -- <file>` nếu chưa commit).
