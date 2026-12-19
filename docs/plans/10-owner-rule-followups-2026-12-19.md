# Kế hoạch: 10 — Việc để sau của kế hoạch 07 (chủ sở hữu / quyền xem)

- **Nhánh:** `fix/owner-rule-followups`, xếp chồng lên `refactor/visibility-owner-rule` (PR #112, HEAD 87c5d7e, chưa gộp).
- **Nguồn:** `docs/plans/07-visibility-owner-rule-2026-12-19.md` §10, mục "Việc để sau".

## 1. Mục tiêu & Điều kiện hoàn thành (Definition of Done)
- **Mục tiêu:** Đóng hai việc còn sót sau khi gom luật vào `access/visibility.py`: (a) cổng gửi Gemini của `vskr chapters` phải xét cả chủ ghi trên đoạn như `Service._shareable_outside`; (b) trang duyệt admin dùng `owner_of` và hiển thị quyền xem khớp `is_visible`.
- **Điều kiện hoàn thành (DoD):**
  - [ ] `pipeline/chapters.py::_gemini_allowed` truyền chủ ghi trên các đoạn của đúng video đó vào `shareable_outside(meta, chunk_owner=...)`. Chỉ chặt hơn, không nới.
  - [ ] Test hồi quy đỏ trên code cũ, xanh sau khi sửa; có ca đối chứng `visibility_set_by: "admin"` vẫn được gửi.
  - [ ] `api/admin.py` không còn biểu thức đọc chủ viết tay; meta thiếu `visibility` hiện `private` (khớp `is_visible`), không còn `public`.
  - [ ] Toàn bộ lệnh kiểm chứng ở Mục 6 trả về exit code `0` sau mỗi bước.

## 2. Phạm vi file được phép sửa (Allowlist)
- `backend/src/vskr/pipeline/chapters.py` — `_gemini_allowed` và chỗ gọi.
- `tests/pipeline/test_chapters.py` — test hồi quy cổng Gemini.
- `backend/src/vskr/api/admin.py` — `content()` và `set_content_visibility`.
- `tests/api/test_admin_moderation.py` — test hiển thị chủ và quyền xem.

## 3. Phạm vi cấm đụng (Denylist)
- `access/accounts.py:356` (migration một lần, cố ý đọc khoá chủ thô) và `retrieval/index.py` (chép `owner_id` xuống đoạn lúc lập chỉ mục).
- `web/admin/admin.js` (đã coi giá trị lạ là `private` ở `:603`, không cần sửa), `docs/STATUS.md`, `docs/DECISIONS.md`.
- Không sửa ngoài danh sách Mục 2, không refactor/đổi tên không liên quan; không đọc `data/` thật.

## 4. Interface / Type / Schema liên quan
- `access/visibility.py`: `owner_of(meta)`, `shareable_outside(meta, chunk_owner=None)`.
- `service.py::Service._shareable_outside`: mẫu cần theo (chủ ghi trên đoạn là bằng chứng thêm).
- `pipeline/chapters.py:268` `_gemini_allowed(cfg, meta)`, dùng ở `llm_chapters` (`:326`), gọi từ `run`.
- Chủ trên đoạn nằm ở `<data_dir>/index/chunks.json` (`config.index_dir`), mỗi đoạn có `video_id`, `owner_id`.
- `api/admin.py:49,53,80` (đọc chủ, `visibility` mặc định, bắt lý do trả lại).

## 5. Các bước thực thi
### Bước 1: Cổng Gemini của `vskr chapters`
- **File:** `pipeline/chapters.py`, `tests/pipeline/test_chapters.py`.
- **Thay đổi:** thêm hàm đọc `chunks.json` (thiếu hoặc hỏng thì coi như không có chủ trên đoạn, bằng hành vi cũ), lấy `owner_id` của đoạn có `video_id` khớp; `_gemini_allowed` nhận thêm `chunk_owner`. `llm_chapters` giữ chữ ký, tìm chủ qua `cfg` và `meta["video_id"]`. Test: meta công khai thiếu chủ + đoạn ghi `u1` thì không gọi `gemini.generate`; đối chứng `visibility_set_by: "admin"` thì gọi; meta công khai không chủ, đoạn không chủ thì gọi như cũ.
- **Verify:** `python -m unittest tests.pipeline.test_chapters`, rồi lệnh Mục 6.

### Bước 2: Trang duyệt admin
- **File:** `api/admin.py`, `tests/api/test_admin_moderation.py`.
- **Thay đổi:** `:49` và `:80` dùng `owner_of(meta)`; `:53` mặc định `visibility` là `private`. Đã kiểm nơi dùng: `admin.js:602-603` đã đưa giá trị lạ về `private`, `:679` chỉ so `!== "public"`, hàng chờ lọc theo `pending`, sắp xếp chỉ ưu tiên `pending`; mọi đường nạp đều ghi `visibility` nên chỉ meta cũ/sửa tay bị ảnh hưởng.
- **Verify:** test mục tiêu rồi lệnh Mục 6.

## 6. Lệnh kiểm chứng tổng thể trước khi commit
```bash
VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
```

## 7. Rủi ro & Cách rollback
- **Rủi ro chính:** Bước 1 chặn thêm một số video công khai thiếu chủ nhưng đoạn có chủ (hành vi mong muốn; `vskr chapters` quay về Ollama hoặc báo lỗi khi `--llm gemini`). Bước 2 đổi nhãn hiển thị của meta cũ thiếu `visibility` từ `public` sang `private`; không đổi quyền xem thật.
- **Mốc commit trước khi sửa:** `87c5d7e`.
- **Cách rollback:** `git revert <commit-hash>` từng bước.
