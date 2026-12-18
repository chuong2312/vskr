# Kế hoạch: 03 — Sửa các lỗi tìm thấy trong đợt rà soát 2026-12-18

## 1. Mục tiêu & Điều kiện hoàn thành (Definition of Done)
- **Mục tiêu:** sửa các lỗi đã kiểm chứng trong đợt rà soát toàn dự án ngày 2026-12-18. Chủ dự án duyệt: "Chia agent ra mà tự làm tự test, làm mấy cái bạn phát hiện lỗi trước, rồi dừng lại."
- **Điều kiện hoàn thành (DoD):**
  - [ ] Mỗi lỗi có test hồi quy: test fail trên code cũ, pass trên code mới.
  - [ ] Toàn bộ lệnh kiểm chứng ở Mục 6 trả về exit code `0` trên nhánh gộp `fix/review-bugs-2026-12-18`.
  - [ ] `docs/SECURITY-REVIEW.md` và `docs/STATUS.md` ghi lại thay đổi; không bịa số đo.
  - [ ] Không push, không mở PR khi chủ dự án chưa đồng ý.

## 2. Phạm vi file được phép sửa (Allowlist)
Ba nhóm việc, mỗi nhóm do một agent làm trong worktree riêng tách từ `main` (6eab410). Sau đó gộp vào nhánh `fix/review-bugs-2026-12-18`.

| Nhóm | Lỗi (mã trong báo cáo rà soát) | File |
|---|---|---|
| A — `fix/index-reload` | #1: nạp lại chỉ mục lỗi nhưng vẫn báo thành công. #2: tiến trình chết giữa hai lần `os.replace` thì mất `index/` | `backend/src/vskr/api/handlers/runtime.py`, `api/handlers/jobs.py` (vùng nạp lại, `_rebuild_index`, `restore_jobs`), `api/handlers/library.py` (`_rebuild_or_clear` và hàm xoá), `api/admin.py` (route `/api/reload`), test |
| B — `fix/ingest-private-login` | #8: nội dung mới bị ghi `public` trước rồi mới đổi `private`. #7: đăng nhập admin thiếu `username` trả 500 | `backend/src/vskr/pipeline/ingest.py`, `pipeline/documents.py`, `api/handlers/jobs.py` (chỉ vùng gọi ingest), `api/public.py` (`LoginRequest`, `auth_login`), `access/auth.py` (nếu cần), test |
| C — `fix/request-limits` | #5: route JSON không giới hạn kích thước body. #4: middleware tra phiên với mọi request, `_connect()` chạy lại DDL mỗi lần mở, ghi `last_seen` mỗi request | `backend/src/vskr/api/__init__.py` (`UploadBodyLimitMiddleware`), `access/accounts.py` (`_connect`, `get_session`), `configs/models.yaml` (1 khoá mới trong `limits`), test |
| Gộp | #11: CI chỉ kiểm cú pháp 1/7 file JS. #12: SECURITY-REVIEW ghi "chưa có CI" | `.github/workflows/tests.yml`, `docs/SECURITY-REVIEW.md`, `docs/STATUS.md`, file kế hoạch này |

## 3. Phạm vi cấm đụng (Denylist)
- Không sửa ngoài danh sách Mục 2, không refactor hay đổi tên phần không liên quan.
- Không sửa `backend/requirements/*.txt`, không cài thư viện. Việc nâng yt-dlp, yt-dlp-ejs và av (mục #3, #13, #14 của báo cáo) chờ chủ dự án duyệt riêng.
- Không đụng `data/`, `cache/`, `.venv*` thật; không bật/tắt `vskr serve` hay `ollama serve`.
- Ngoài phạm vi đợt này:
  - #6: cổng tường lửa cho người học nạp URL. Chủ dự án quyết định.
  - #9: giới hạn trang/giải nén PDF/DOCX. Chưa kiểm chứng tác động.
  - #10: cảnh báo sao lưu sang `/mnt/*`. Chưa kiểm chứng.
  - Các mục dễ bảo trì #16–#25.

## 4. Interface / Type / Schema liên quan
- `api/handlers/runtime.py:96` `_init_service(*, force=False)`. Sau khi sửa, hàm trả về `bool`.
- `api/handlers/jobs.py:363` `_rebuild_index` (thay thư mục qua `.index.staging-*` / `.index.backup-*`), `restore_jobs` (chạy lúc khởi động, trước `_init_service`).
- `pipeline/ingest.py` `ingest`, `ingest_file`; `pipeline/documents.py` `ingest_document`: thêm tham số keyword-only cho chủ sở hữu.
- `api/__init__.py` `UploadBodyLimitMiddleware._limit_for_scope`; khoá mới `limits.*` cho giới hạn body mặc định.
- `access/accounts.py` `_connect`: khởi tạo schema theo `PRAGMA user_version`; `get_session` ghi `last_seen` theo khoảng như phiên admin (`access/auth.py:29` `LAST_SEEN_WRITE_INTERVAL`).

## 5. Các bước thực thi (tối đa 1–2 file mỗi bước)
- **Ba nhóm A, B, C chạy song song**, mỗi nhóm trong worktree riêng.
  - Mỗi lỗi: viết test hồi quy trước, chạy để thấy fail, sửa, chạy để thấy pass.
  - Mỗi commit gồm code và test của nó, chạy bộ test đầy đủ trước khi commit.
- **Gộp:** cherry-pick commit của A, B, C vào `fix/review-bugs-2026-12-18`, giải quyết xung đột nếu có (A và B cùng sửa `jobs.py` nhưng ở hai vùng khác nhau), rồi chạy lại toàn bộ kiểm chứng.
- **Tài liệu:** cập nhật `docs/SECURITY-REVIEW.md` (dòng CI và các lỗi đã sửa) và `docs/STATUS.md`.

## 6. Lệnh kiểm chứng tổng thể trước khi commit
```bash
VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
```

## 7. Rủi ro & Cách rollback
- **Rủi ro chính:**
  - Phản hồi của route xoá và route tải lại chỉ mục có thêm trường mới. Giao diện cũ vẫn chạy vì chỉ thêm trường, không bỏ trường nào.
  - Request JSON lớn hơn giới hạn mới bị trả 413.
  - DB tài khoản cũ sẽ chạy migration một lần rồi ghi `user_version`.
- **Mốc commit trước khi sửa:** `6eab410` (`main`).
- **Cách rollback:** `git revert <commit-hash>` từng commit; nhánh chưa gộp vào `main`.
