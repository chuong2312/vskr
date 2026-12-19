# Kế hoạch: 07 — Gom luật "chủ sở hữu / quyền xem" về một chỗ (mục #16 của đợt rà soát 2026-12-18)

- **Nhánh:** `refactor/visibility-owner-rule`, từ main 1be8bc7, rebase lên 7021d28, rồi lên 1b531df (main đã gộp #110, #111).
- **Giao việc:** Chủ dự án giao 2026-12-18/19: làm theo khuyến nghị được cộng đồng đồng thuận (OWASP: tập trung kiểm tra quyền).
- **Nguồn khuyến nghị:** OWASP Authorization Cheat Sheet ("Enforce Least Privileges", "Deny by Default", "Validate the Permissions on Every Request", kiểm thử mọi điểm vào) và OWASP Authorization Patterns (đặt logic phân quyền ở một thành phần dùng chung). Bản sao luật viết mỗi nơi một kiểu sẽ lệch nhau dần và thành lỗi phân quyền.

## 1. Mục tiêu & Điều kiện hoàn thành (Definition of Done)
- **Mục tiêu:** Mọi chỗ đọc chủ sở hữu, so chủ với người xem và xét quyền xem đều gọi cùng các hàm ở `access/visibility.py`. Nhờ vậy thư viện, tìm kiếm, mở file và hỏi theo nguồn cho cùng một câu trả lời.
- **Điều kiện hoàn thành (DoD):**
  - [x] `access/visibility.py` có `owner_of(meta)` và `owned_by(owner, viewer_id)`. `is_visible` và `shareable_outside` dùng hai hàm này. `shareable_outside` nhận thêm `chunk_owner` cho đường gửi ra ngoài.
  - [x] Không còn biểu thức `meta.get("owner") or meta.get("owner_id")` hay `{viewer, f"u:{viewer}"}` viết tay trong `service.py`, `api/handlers/library.py`, `api/public.py`.
  - [x] Bỏ luật "meta thiếu chủ thì mượn `owner_id` của đoạn" khi xét quyền XEM. Vẫn giữ chủ ghi trên đoạn làm bằng chứng thêm ở đường gửi Gemini (§4, D1).
  - [x] `tests/access/test_owner_rule.py` kiểm từng điểm vào trên cùng bộ dữ liệu mẫu. Có một test kiểm thư viện, `indexed_and_visible` và tập nguồn của `Service.ask` luôn trùng nhau.
  - [x] Mỗi khác biệt hành vi (§4) có test ghim hành vi đã chọn.
  - [x] Toàn bộ lệnh kiểm chứng ở Mục 6 trả về exit code `0` sau mỗi bước.

## 2. Phạm vi file được phép sửa (Allowlist)
- `backend/src/vskr/access/visibility.py`: nơi duy nhất đặt luật.
- `tests/access/test_visibility.py`: test đơn vị cho hàm mới.
- `backend/src/vskr/service.py`: `_source_metadata`, vòng lọc nguồn trong `ask` (tách thành `_visible_sources`), hai lời gọi `shareable_outside`. Kèm mã chết #17 trong file này: `videos()`, `indexed_video_ids`, `indexed_document_ids`.
- `backend/src/vskr/api/handlers/library.py`: `indexed_and_visible`, `_owner_review_fields`, `public_videos`, `public_catalog`, alias `_meta_is_visible`.
- `backend/src/vskr/api/public.py`: chỉ `delete_my_content`, `request_visibility` và khối phạm vi trong `ask` (nhánh chết `elif shared_only:` #17). **Không đụng `public_ingest`** (PR #108 sửa).
- `tests/access/test_owner_rule.py` (mới): test theo từng điểm vào.
- `tests/access/test_accounts.py`: chỉ phần dữ liệu mẫu của `test_learner_retrieval_only_receives_shared_and_owned_chunks` (`:330-361`).
  - Test này có từ fdc9268, thời chủ chỉ ghi trên đoạn. Lúc thêm `visibility` (3828ba9), meta mẫu vẫn không có chủ, nên test đang ghim luật mượn chủ của đoạn.
  - Sửa: ghi chủ vào meta như dữ liệu thật để test vẫn kiểm đúng điều tên test nói. Trường hợp chủ chỉ ghi trên đoạn được ghim mới ở `test_owner_rule.py`.
  - Phát hiện ở bước 2, bổ sung vào kế hoạch.
- `docs/ACCESS_MATRIX.md`: chỉ mục "Quy tắc áp dụng", ghi luật chủ sở hữu.
- `docs/plans/07-visibility-owner-rule-2026-12-19.md`: kế hoạch này.

## 3. Phạm vi cấm đụng (Denylist)
- Không sửa ngoài danh sách Mục 2, không tự ý refactor hay đổi tên biến không liên quan.
- Không sửa `docs/STATUS.md`, `docs/DECISIONS.md` (tránh xung đột với #108/#109; cập nhật ở lần tổng kết sau khi gộp).
- Không sửa `data/eval/questions.jsonl`, `backend/requirements/*.txt`, `backend/pyproject.toml`, `configs/models.yaml`.
- Không đổi cách lấy danh tính người gọi (`user.get("owner") or user.get("user_id")` ở `public.py`). Đó là luật danh tính người gọi, đã ghi trong ACCESS_MATRIX theo từng route (khách chỉ xem phần dùng chung ở route đọc), không phải luật chủ của học liệu.
- Không đụng lớp kiểm thứ hai của `document_section`/`video_outline`/`uploaded_video_file`. Lớp này đọc meta trên đĩa và cố ý không dựa vào chỉ mục (`tests/api/test_video_outline.py:171-181`).
- Không đụng `admin.py:49,80` (đọc chủ để hiển thị và bắt buộc ghi lý do, không xét quyền xem), `pipeline/chapters.py:270` (cổng gửi Gemini của `vskr chapters`), `accounts.py:356` (migration một lần) và `retrieval/index.py:287,346` (chép `owner_id` của meta xuống đoạn lúc lập chỉ mục). Ba chỗ đầu ghi ở §10, mục "Việc để sau".

## 4. Kiểm kê các bản sao (đếm dòng ở main 1be8bc7) và khác biệt

| # | Vị trí | Làm gì | Khác các bản khác ở đâu |
|---|---|---|---|
| 1 | `service.py:337-343` `_source_metadata` | meta thiếu chủ thì mượn `owner_id` của đoạn (chỉ khi đoạn có chủ) | Dùng cho đường Gemini (`:348`, `:385`) |
| 2 | `service.py:461-471` vòng `visible_sources` trong `ask` | chép tay lại y hệt #1 rồi `is_visible` | Nguồn hiện nếu **bất kỳ** đoạn nào cho thấy |
| 3 | `library.py:389-405` `indexed_and_visible` | luật như #1 nhưng viết `has_owner` + `{**item, "owner_id": chunk.get("owner_id")}` (gán cả khi đoạn không có chủ) | Kết quả như #2 với mọi `viewer_id` thật |
| 4 | `library.py:451-501` `public_videos` | `item_owner` = chủ meta, không có thì lấy **một** chủ đầu tiên của tập `set` các chủ đoạn | Chọn một chủ theo thứ tự `set` (đổi giữa các lần chạy). "Của tôi" (`owned_only`) so **mọi chủ đoạn**, không so chủ meta |
| 5 | `library.py:504-549` `public_catalog` | bản sao của #4 cho tài liệu | Như #4 |
| 6 | `library.py:408-422` `source_is_visible` | meta (bộ nhớ với video, đĩa với tài liệu) phải cho thấy **và** `indexed_and_visible` | Luật mượn chủ của #3 thành vô tác dụng ở đây: thực chất chỉ xét meta |
| 7 | `library.py:241,350,373` lớp kiểm thứ hai khi mở mục tài liệu, dàn ý, file video | `is_visible` trên meta đọc từ đĩa | Chỉ xét meta, không mượn chủ (cố ý độc lập với chỉ mục) |
| 8 | `library.py:441-448` `_owner_review_fields`; `:480`, `:534` (`owned_only`) | so tay `owner not in {viewer, f"u:{viewer}"}` | Bản sao phép so của `is_visible` |
| 9 | `public.py:565`, `:582` (xoá nội dung của mình, đề nghị đổi quyền xem) | `(meta.get("owner") or meta.get("owner_id")) != người gọi` | So **bằng tuyệt đối**: không nhận chủ dạng cũ `u:<id>`, khác `is_visible` |
| 10 | `public.py:639-654` hỏi trên app người học | phạm vi một nguồn qua `source_is_visible` (#6) | `shared_only = False` cố định nên nhánh `elif shared_only:` là mã chết (#17) |
| 11 | `visibility.py:12`, `:30`, `:18` | hai chỗ đọc chủ, một chỗ so chủ | Bản gốc |

**Chủ trên đoạn từ đâu ra:** từ commit đầu tiên có chủ sở hữu (fdc9268, 2026-11-15), `retrieval/index.py:287,346` chép `owner_id` của meta xuống mọi đoạn của nguồn lúc lập chỉ mục. Không đoạn mã nào xoá chủ khỏi meta (`rg 'pop\("owner'` rỗng). Migration `legacy-visibility-v1` (2026-11-19, `accounts.py:348-361`) ghi chủ vào meta khi meta chưa có `visibility` và các đoạn chỉ có đúng một chủ. Vì vậy dữ liệu do code này sinh ra không có nguồn "meta thiếu chủ mà đoạn có chủ". Mọi khác biệt dưới đây chỉ lộ ra với dữ liệu cũ hoặc sửa tay. Lệnh đếm chỉ đọc ở §8 để chủ dự án kiểm trên `data/` thật.

### Khác biệt và cách chọn (đều là thay đổi hành vi, có test ghim)

- **D1. Mượn chủ (#1–#5) và không mượn (#6, #7).**
  - Ví dụ: meta `{"video_id": "v1", "visibility": "private"}` (không chủ), đoạn `[{"video_id": "v1", "owner_id": "u1"}]`, người xem `u1`.
  - Hôm nay: thư viện **liệt kê** v1, hỏi cả thư viện **tìm thấy** đoạn của v1, `indexed_and_visible` = `True`. Nhưng bấm vào thì `POST /api/conversations` và `/api/ask` phạm vi nguồn trả 404, còn `/api/videos/v1/file` và `/outline` cũng 404.
  - **Chọn:** khi xét quyền xem, chỉ đọc meta ở mọi điểm vào.
  - Lý do:
    - Docstring `visibility.py` ghi "Quy tắc quyền xem duy nhất, dùng chung cho thư viện, mở file và tìm kiếm".
    - ACCESS_MATRIX ("Quy tắc áp dụng") ghi dữ liệu cũ được xử lý bằng *migration một lần*. Không tài liệu nào ghi luật mượn chủ lúc xử lý request.
    - OWASP: từ chối mặc định.
  - Hệ quả: với dữ liệu như ví dụ, chỉ admin thấy v1 (thu hẹp quyền). Admin sửa meta là người học thấy lại.
  - **Đường gửi Gemini giữ chủ trên đoạn làm bằng chứng thêm:** `shareable_outside(meta, chunk_owner=...)` coi nguồn là có chủ nếu meta **hoặc** đoạn ghi chủ. Kết quả y như hôm nay, không nới đường gửi ra ngoài.
- **D2. Một chủ (#4, #5) và bất kỳ chủ nào (#2, #3).** Khác nhau khi các đoạn của một nguồn ghi từ hai chủ trở lên.
  - Ví dụ: meta `{"document_id": "d1", "visibility": "private"}`, các đoạn có chủ `u1` và `u2`. `Service.ask` cho cả hai thấy. Thư viện chỉ cho một người thấy, và người đó đổi theo `PYTHONHASHSEED` giữa các lần khởi động.
  - **Chọn:** theo D1 (chỉ đọc meta) nên không ai ngoài admin thấy, kết quả cố định.
- **D3. "Của tôi" (`owned_only`) so chủ đoạn, quyền xem so chủ meta.**
  - Ví dụ: meta `{"owner": "u1", "visibility": "private"}` (khoá cũ `owner`). `index.py` chỉ chép `owner_id` nên đoạn không có chủ. Hôm nay thư viện "Tất cả" hiện mục này là của u1, kèm trạng thái duyệt, nhưng tab "Của tôi" lại giấu đi.
  - **Chọn:** "Của tôi" = `owned_by(owner_of(meta), người xem)`, cùng nguồn sự thật với quyền xem.
- **D4. Thao tác của chủ (#9) không nhận chủ dạng `u:<id>`, còn `is_visible` thì nhận.**
  - Ví dụ: meta `{"owner_id": "u:1", "visibility": "private"}`, người học `user_id = "1"`. Hôm nay người này xem được nội dung riêng tư đó nhưng xoá hay rút về riêng tư thì bị 404.
  - **Chọn:** dùng `owned_by` như `is_visible`. Chủ xoá hoặc đổi quyền xem được nội dung của chính mình (nới quyền, nhưng chỉ cho đúng người mà luật quyền xem đã coi là chủ). Người khác vẫn 404.
- **D5.** #3 gán `owner_id: None` khi đoạn không có chủ, #1 thì không. Kết quả không khác với `viewer_id` thật nào. Hết khác biệt khi theo D1.

## 5. Interface / hàm dùng chung (`access/visibility.py`)
- `owner_of(meta) -> str | None`: chủ ghi trong meta (`owner`, rồi tới `owner_id`), đúng biểu thức cũ.
- `owned_by(owner, viewer_id) -> bool`: `owner is not None and owner in {viewer_id, f"u:{viewer_id}"}`, đúng biểu thức cũ của `is_visible`. Thêm sau soát bảo mật: người xem không có danh tính (`None` hoặc rỗng) luôn trả `False`. Biểu thức cũ để meta ghi chủ `"u:None"` khớp người xem `None`.
- `is_visible(meta, viewer_id=None, *, shared_only=False, admin=False)`: giữ nguyên chữ ký và kết quả, dùng hai hàm trên.
- `shareable_outside(meta, chunk_owner=None)`: thêm tham số tuỳ chọn. Chủ là `owner_of(meta) or chunk_owner`. Không truyền thì như cũ.
- Không thêm bảng "chủ theo nguồn" dựng sẵn trong `Service`. Nhiều test dựng service giả bằng `SimpleNamespace(meta, document_meta, index)` hoặc `object.__new__(Service)` không có thuộc tính mới. Lợi ích chỉ là tốc độ: không quét `index.chunks` mỗi request, kể cả `video_end` ở `service.py:116,203`. Để việc này ở đợt khác.

## 6. Lệnh kiểm chứng tổng thể trước khi commit
```bash
VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
```
Thêm sau mỗi bước: `PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests/access -t .`. Mốc trước khi sửa: 1175 test OK ở 1be8bc7.

## 7. Các bước thực thi (tối đa 1–2 file mỗi bước, mỗi bước một commit)

### Bước 1: Hàm dùng chung
- **File:** `access/visibility.py`, `tests/access/test_visibility.py`.
- **Thay đổi:** thêm `owner_of`, `owned_by`. `is_visible` và `shareable_outside` dùng chúng. `shareable_outside(meta, chunk_owner=None)`.
- **Test:** thứ tự `owner`/`owner_id`; `u:<id>`; người xem `None`; `chunk_owner` chặn gửi ra ngoài nhưng admin đã duyệt thì vẫn gửi.

### Bước 2: `service.py`
- **File:** `service.py`, `tests/access/test_owner_rule.py` (mới), và dữ liệu mẫu ở `tests/access/test_accounts.py:341-345` (xem Mục 2).
- **Thay đổi:**
  - `_source_metadata` trả meta gốc.
  - Tách `_visible_sources(owner_id, shared_only, admin, project_id)`: chỉ đọc meta, giữ lọc `project_id` theo đoạn.
  - Hai lời gọi `shareable_outside` truyền `chunk_owner=hit["chunk"].get("owner_id")`.
- **Test:** D1 ở tìm kiếm; meta có chủ, công khai, lọc dự án như cũ; đường Gemini vẫn chặn đoạn có chủ khi meta thiếu chủ.

### Bước 3: `api/handlers/library.py`
- **File:** `library.py`, `tests/access/test_owner_rule.py`.
- **Thay đổi:**
  - `indexed_and_visible` = có đoạn trong chỉ mục **và** `is_visible(meta)`.
  - Trong `public_videos`/`public_catalog`: `item_owner = owner_of(meta)`, xét quyền bằng `is_visible(meta)`, "Của tôi" = `owned_by(item_owner, người xem)`, "đã lập chỉ mục" = có đoạn.
  - `_owner_review_fields` dùng `owned_by`; bỏ alias `_meta_is_visible` (gọi thẳng `is_visible`).
- **Test:**
  - D1, D2, D3 ở thư viện, `indexed_and_visible` và `source_is_visible`.
  - Test nhất quán: với mọi người xem và mọi nguồn mẫu, kết quả của thư viện, `indexed_and_visible` và `Service._visible_sources` phải trùng nhau.

### Bước 4: `api/public.py`
- **File:** `public.py`, `tests/access/test_owner_rule.py`.
- **Thay đổi:** `delete_my_content`/`request_visibility` dùng `owned_by(owner_of(meta), người gọi)`.
- **Test:** D4. Chủ `u:1` với người học `1` thì 200; người khác vẫn 404.

### Bước 5: Mã chết #17
- **File:** `service.py`, `public.py`.
- **Thay đổi:**
  - Xoá `Service.videos()` (không nơi nào gọi; route admin dùng `handlers.library.videos`).
  - Xoá `indexed_video_ids`/`indexed_document_ids` (không ai đọc).
  - Gộp nhánh `elif shared_only:` chết trong `ask` thành `allowed_sources = {source_id} if scope_type == "source" else None`.

### Bước 6: Tài liệu
- **File:** `docs/ACCESS_MATRIX.md` (mục "Quy tắc áp dụng"), kế hoạch này (đánh dấu DoD, kết quả).

## 8. Kiểm trên dữ liệu thật (chỉ đọc; chủ dự án chạy, agent không đọc `data/`)
Đếm số nguồn bị ảnh hưởng bởi D1–D4. Lệnh chỉ in con số, không in id hay chủ:
```bash
~/vskr/.venv/bin/python -I - <<'PY'
import json, pathlib
root = pathlib.Path.home() / "vskr" / "data"
owners = {}
for c in json.loads((root / "index" / "chunks.json").read_text(encoding="utf-8")):
    sid = c.get("video_id") or c.get("document_id")
    if sid:
        owners.setdefault(sid, set()).add(c.get("owner_id"))
metas = {}
for kind, key in (("videos", "video_id"), ("documents", "document_id")):
    for p in (root / kind).glob("*/meta.json"):
        m = json.loads(p.read_text(encoding="utf-8"))
        metas[m.get(key) or p.parent.name] = m
own = lambda m: m.get("owner") or m.get("owner_id")
print({
    "D1_meta_thieu_chu_doan_co_chu": sum(1 for s, o in owners.items() if not own(metas.get(s, {})) and any(o)),
    "D2_doan_nhieu_chu": sum(1 for o in owners.values() if len({x for x in o if x}) > 1),
    "D3_chu_doan_khac_chu_meta": sum(1 for s, o in owners.items() if own(metas.get(s, {})) and o != {own(metas[s])}),
    "D4_chu_dang_u": sum(1 for m in metas.values() if str(own(m) or "").startswith("u:")),
})
PY
```
Cả bốn số bằng 0 nghĩa là hành vi trên dữ liệu thật không đổi.

## 9. Rủi ro & Cách rollback
- **Rủi ro chính:**
  - D1–D3 thu hẹp quyền xem với dữ liệu cũ (chỉ admin thấy cho tới khi sửa meta).
  - D4 nới thao tác xoá/đổi quyền xem cho chủ dạng `u:<id>`.
  - Đường Gemini không nới.
  - Không đổi chỉ mục, DB, cấu hình hay giao diện.
- **Mốc commit trước khi sửa:** `1be8bc7`.
- **Cách rollback:** `git revert <commit>` từng bước (mỗi bước một commit, độc lập theo thứ tự ngược).

## 10. Kết quả (2026-12-19)
- **Đã làm:** bước 1–6, mỗi bước một commit trên nhánh `refactor/visibility-owner-rule`.
- **Soát bảo mật độc lập 2026-12-19: không thấy lỗi.** Làm thêm theo góp ý của lần soát, mỗi việc một commit:
  - `owned_by` trả `False` khi người xem không có danh tính, kèm test (§5).
  - Test đầu-cuối đường gửi Gemini (`TestGeminiEgressEndToEnd`): chỉ mục thật, meta công khai thiếu chủ, đoạn ghi chủ. Câu bị local từ chối (`local_refused`), câu hỏi sâu (`deep`) và tóm tắt video (`_overview_by_gemini`) đều trả `not_public`; `gemini.generate` (giả, không gọi mạng) không được gọi. Mỗi test có đối chứng: meta có dấu admin đã duyệt thì `generate` được gọi đúng một lần.
  - Test khung video, file video và mục tài liệu với meta cũ thiếu chủ (`TestLegacyMetaContentRoutes`, D1). Qua route và gọi thẳng hàm xử lý: chủ ghi trên đoạn và người học khác đều nhận 404, giống hệt khi học liệu không tồn tại; admin nhận 200.
- **Kiểm chứng:**
  - Trên nền 1be8bc7: full verify từ 1175 lên 1194 test OK, 7 lệnh JS exit 0.
  - Sau rebase lên 7021d28: 1215 test OK. Sau ba commit bổ sung: 1221 test OK, 7 lệnh JS exit 0.
  - Sau rebase lên 1b531df (main đã có #110, #111): 1228 test OK, 7 lệnh JS exit 0. Đây cũng là lần chạy thử ba thay đổi cùng nhau.
  - `tests/access/test_owner_rule.py` có 20 test mới; `tests/access/test_visibility.py` có 5 test mới.
- **Test ghim thay đổi hành vi:** chạy lại các test D1–D4 trên mã cũ (chép tạm `library.py`/`public.py` của 1be8bc7) thì đỏ, trên mã mới thì xanh.
  - `TestLibraryEntryPoints`: 8 lỗi trên mã cũ.
  - `TestOwnerActions`: 1 lỗi trên mã cũ.
- **Test bổ sung có bắt được lỗi không (đột biến tạm, không commit):**
  - Bỏ chủ ghi trên đoạn khỏi `Service._shareable_outside`: cả 3 test đầu-cuối Gemini đỏ.
  - Cho thư viện mượn chủ của đoạn khi meta thiếu chủ: đúng 6 trường hợp của chủ ghi trên đoạn đỏ (3 route, 3 hàm xử lý).
- **Khác so với dự kiến:** `tests/access/test_accounts.py:330-361` ghim luật mượn chủ của đoạn qua dữ liệu mẫu. Đã sửa dữ liệu mẫu và bổ sung vào Mục 2.
- **Việc để sau (ngoài phạm vi kế hoạch này, chưa sửa):**
  - `api/admin.py:49,80`: đọc chủ viết tay (`meta.get("owner") or meta.get("owner_id")`) để hiện chủ trong danh sách duyệt (`:49-52`) và để bắt ghi lý do khi trả nội dung về cho chủ (`:80`). Chỉ phục vụ hiển thị, không xét quyền xem (admin thấy hết). Có thể đổi sang `owner_of` ở đợt sau.
    - Cùng chỗ, `:53` hiện `public` khi meta thiếu cả `visibility` lẫn chủ, còn `is_visible` coi thiếu `visibility` là `private`.
    - Các đường nạp tìm bằng `rg` đều ghi `visibility` (`pipeline/ingest.py`, `pipeline/documents.py`, `api/handlers/jobs.py`), nên hai bên chỉ lệch với meta cũ hoặc meta sửa tay.
  - `pipeline/chapters.py:270` (`_gemini_allowed`, dùng ở `:326`): gọi `shareable_outside(meta)` mà không truyền `chunk_owner`.
    - Với dữ liệu kiểu D1 nhưng công khai (meta thiếu chủ, đoạn ghi chủ), lệnh `vskr chapters` (chỉ gọi từ `cli.py:158`) có thể gửi lời giảng lên Gemini. Hỏi đáp và tóm tắt video thì đã chặn.
    - Dữ liệu do code hiện tại sinh ra không có trường hợp này (§4), và dữ liệu thật hiện cũng không có (§8: D1 = 0).
  - `access/accounts.py:356` (`_migrate_legacy_visibility`): đọc khoá chủ thô trong migration một lần. Cố ý giữ vì migration phải đọc đúng dạng dữ liệu cũ.
- **Kiểm trên dữ liệu thật (§8):** ngày 2026-12-19, Claude chạy lệnh §8 ở phiên chính. Lệnh chỉ đọc, chỉ in số, không in id hay chủ; agent viết code không đọc `data/`. Kết quả: 4 nguồn trong chỉ mục, 4 meta; D1 = D2 = D3 = D4 = 0, nên hành vi trên dữ liệu thật không đổi.
- **Chưa kiểm:** chưa chạy với server thật hay Gemini thật. Test dùng `generate` giả, không gọi mạng.
