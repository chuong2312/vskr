# Kế hoạch: 01 — Chuẩn hoá tóm tắt tổng quan có cấu trúc & tổng hợp qua Gemini API

## 1. Mục tiêu & Điều kiện hoàn thành (Definition of Done)
- **Mục tiêu:** Khắc phục tình trạng bản tóm tắt video bị dính thành một đoạn "tường chữ" kể lể theo dòng thời gian, sửa lỗi rò rỉ thực thể HTML `&#x27;` / `&quot;` trong câu trả lời và lỗi chép nhầm thuật ngữ ASR khi màn hình đã có chữ đúng; đồng thời bổ sung đường tổng hợp tóm tắt một lần qua Gemini API (`gemini-3.8-flash`) cho học liệu công khai (có cache đĩa, không gửi câu chữ riêng của người hỏi, tự quay về đường local khi tắt cờ/hết quota/lỗi/video riêng tư).
- **Điều kiện hoàn thành (DoD):**
  - [ ] Dấu nháy đơn `'` và nháy kép `"` trong ngữ cảnh nguồn/câu hỏi không còn bị biến thành `&#x27;` / `&quot;`, trong khi thẻ `<`, `>`, `&` (như `</source>`, `<script>`) vẫn bị escape an toàn 100%.
  - [ ] Khi `overview=True`, cả đường local (`qwen3.5:9b`) lẫn đường Gemini đều nhận chỉ dẫn tóm tắt bài giảng có cấu trúc Markdown (Tổng quan → Các phần nội dung chính → Thuật ngữ/lệnh quan trọng), trích dẫn từng nguồn `[1]`, `[2]` (không gộp `[1-3]`), không lặp khuôn *"Giảng viên bắt đầu... Sau đó... Tiếp theo..."*.
  - [ ] Pha map local (`time_range.MAP_SYSTEM_PROMPT`, tăng `PROMPT_VERSION = 2`) ưu tiên cách viết thuật ngữ/lệnh trên `[Trên màn hình]` / `[Mã trên màn hình]` khi lời giảng ASR nhận dạng sai âm.
  - [ ] Khi bật `gemini.enabled: true` và `gemini.overview: true` (mặc định trong repo là `false` theo quy tắc an toàn), câu hỏi tổng quan trên một video công khai (`shareable_outside`) gom toàn bộ đoạn của video thành tối đa `gemini.overview_max_sources` phần theo thứ tự thời gian, gọi Gemini với câu hỏi chuẩn cố định (không gửi văn bản người dùng gõ, trúng 100% cache đĩa `data/gemini/cache` cho mọi cách hỏi tổng quan và không giữ `_gpu_model_lock`), trả `answered_by: "gemini"`; nếu video riêng tư, hết lượt hoặc lỗi mạng thì tự rơi về đường local.
  - [ ] Toàn bộ lệnh kiểm chứng tổng thể ở Mục 6 trả về exit code `0`.

## 2. Phạm vi file được phép sửa (Allowlist)
- `backend/src/vskr/qa.py` — thêm hàm escape nội dung prompt `quote=False` (giữ escape `&`, `<`, `>`) và nhánh `overview=True` có cấu trúc Markdown trong `build_time_note`.
- `backend/src/vskr/time_range.py` — đồng bộ escape `quote=False`, cập nhật quy tắc chuẩn hoá thuật ngữ theo chữ màn hình ở `MAP_SYSTEM_PROMPT` + tăng `PROMPT_VERSION = 2`, thêm `group_overview_hits` gom các đoạn cả video thành tối đa `max_sources` phần liền nhau.
- `backend/src/vskr/llm/router.py` — hỗ trợ `note` và `max_output_tokens` trong `ask_gemini`, thêm `CANONICAL_OVERVIEW_QUESTION` và `overview_allowed(cfg, *, role)`.
- `backend/src/vskr/service.py` — truyền `overview=overview` vào `build_time_note` / `_answer_by_summaries`; thêm `_overview_by_gemini` chạy trước khi giữ khoá GPU / chặn `time_max_windows` đối với video công khai, tự fallback về local khi không đủ điều kiện hoặc lỗi.
- `configs/models.yaml` — thêm các khóa cấu hình dưới `gemini`: `overview: false`, `overview_roles: [admin, user]`, `overview_max_sources: 24`, `overview_max_output_tokens: 4096`. Mặc định `overview_roles` bỏ `guest` theo review độc lập 2026-12-18, cho khớp luật "khách không kích hoạt Gemini" trong khối `gemini`.
- `tests/test_qa.py` — kiểm thử giữ nguyên dấu `'`, `"` không sinh `&#x27;` nhưng vẫn chặn `</source>`, và kiểm thử `build_time_note(..., overview=True)`.
- `tests/test_time_range.py` — kiểm thử `PROMPT_VERSION = 2`, escape `quote=False` trong map/merge, và `group_overview_hits`.
- `tests/test_service_time.py` — (bổ sung 18-12-2026, chủ dự án duyệt) sửa dữ liệu giả của test bộ đệm đĩa: cụm từ đổi transcript phải cùng độ dài thật (13 ký tự) để giữ ranh giới cửa sổ khi prompt map dài hơn.
- `tests/test_gemini_router.py` — kiểm thử cấu hình mặc định `gemini.overview: false` và `ask_gemini` kèm `note` / `max_output_tokens`.
- `tests/test_service_overview.py` — kiểm thử tổng hợp tổng quan qua Gemini trên video công khai (kể cả video vượt `time_max_windows`), không gửi chữ riêng của người hỏi, chặn tuyệt đối video riêng tư/chưa duyệt và fallback về local khi Gemini lỗi/hết quota.
- `docs/STATUS.md` — cập nhật mục nâng cấp sau khi hoàn tất và kiểm chứng.

## 3. Phạm vi cấm đụng (Denylist)
- Không sửa ngoài danh sách Mục 2, không tự ý refactor/đổi tên biến không liên quan.
- Không sửa `data/eval/questions.jsonl`, `backend/requirements/*.txt`, `backend/pyproject.toml`.
- Không sửa bất kỳ file giao diện `web/*` nào (`web/user/app.js` đã hỗ trợ sẵn Markdown heading, danh sách gạch đầu dòng, inline code, chip trích dẫn `[n]` và nhãn `answered_by === "gemini"`).
- Không đụng `retrieval/index.py` (không làm đổi `chunk_signature` của chỉ mục 218 đoạn).

## 4. Interface / Type / Schema liên quan
- `backend/src/vskr/qa.py:32-46,147-226,236-282,291-343` — `_escape_prompt_text(text)` (`html.escape(str(text), quote=False)`), `build_time_note(..., overview=False)`.
- `backend/src/vskr/time_range.py:36-47,96-106,389-454` — `PROMPT_VERSION`, `MAP_SYSTEM_PROMPT`, `group_overview_hits(found, max_sources)`.
- `backend/src/vskr/llm/router.py:26-70` — `CANONICAL_OVERVIEW_QUESTION`, `overview_allowed(cfg, *, role)`, `ask_gemini(cfg, question, hits, *, term_weights=None, note=None, max_output_tokens=None, generate=None)`.
- `backend/src/vskr/service.py:277-321,345-370,470-533` — `Service._answer_by_summaries(..., overview=False)`, `Service._overview_by_gemini(time_video_id, start, end, ranges, allowed_sources, role)`.
- `configs/models.yaml:305-323` — `gemini.overview` (`bool`, mặc định `false`), `gemini.overview_roles` (`list[str]`), `gemini.overview_max_sources` (`int`), `gemini.overview_max_output_tokens` (`int`).

## 5. Các bước thực thi (tối đa 1–2 file mỗi bước, làm trong worktree cô lập)

> Lưu ý vận hành: tạo worktree riêng `.agents/worktrees/structured-overview-gemini` (nhánh `feat/structured-overview-gemini`) để không ảnh hưởng tiến trình `vskr serve` đang chạy ở repo chính.

### Bước 1: Sửa lỗi `&#x27;` và nâng cấp prompt tóm tắt có cấu trúc cho `qa.py` & `time_range.py`
- **File cần sửa:** `backend/src/vskr/qa.py`, `backend/src/vskr/time_range.py`
- **Thay đổi dự kiến:**
  - Dùng `_escape_prompt_text(text)` (`html.escape(str(text), quote=False)`) cho thân nguồn và câu hỏi để loại bỏ `&#x27;` / `&quot;` mà vẫn chặn thoát thẻ `</source>`.
  - Bổ sung tham số `overview=False` cho `qa.build_time_note`: khi `overview=True`, yêu cầu tổng hợp thành bản tóm tắt bài giảng có cấu trúc Markdown (1. Tổng quan mục tiêu bài giảng; 2. Các phần nội dung chính theo mục/gạch đầu dòng, gộp các đoạn cùng chủ đề thay vì nối từng khúc *"Giảng viên bắt đầu... Sau đó..."*; 3. Thuật ngữ, câu lệnh hoặc cấu hình quan trọng), trích dẫn `[1]`, `[2]` riêng lẻ và dựa trên chữ màn hình để chuẩn hoá từ ASR bị trại âm.
  - Cập nhật quy tắc 4 của `time_range.MAP_SYSTEM_PROMPT` ưu tiên thuật ngữ đúng trên `[Trên màn hình]` / `[Mã trên màn hình]`, tăng `PROMPT_VERSION = 2`, và thêm hàm `group_overview_hits(found, max_sources)`.
- **Lệnh verify của bước:**
  `python3 scripts/verify_edit.py backend/src/vskr/qa.py && python3 scripts/verify_edit.py backend/src/vskr/time_range.py && VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest tests/test_qa.py tests/test_time_range.py tests/test_risk_probes.py`

### Bước 2: Bổ sung kiểm thử cho Bước 1
- **File cần sửa:** `tests/test_qa.py`, `tests/test_time_range.py`
- **Thay đổi dự kiến:** Thêm test xác nhận dấu `'` / `"` giữ nguyên trong SQL/code, thẻ `</source>` vẫn bị escape, `build_time_note(..., overview=True)` sinh đúng hướng dẫn có cấu trúc và `group_overview_hits` gom đoạn đúng mốc đầu–cuối.
- **Lệnh verify của bước:**
  `VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest tests/test_qa.py tests/test_time_range.py`

### Bước 3: Mở rộng `llm/router.py` và cấu hình `configs/models.yaml` cho tóm tắt Gemini
- **File cần sửa:** `backend/src/vskr/llm/router.py`, `configs/models.yaml`
- **Thay đổi dự kiến:**
  - Khai báo `gemini.overview: false`, `gemini.overview_roles: [admin, user]`, `gemini.overview_max_sources: 24`, `gemini.overview_max_output_tokens: 4096` trong `configs/models.yaml`.
  - Trong `router.py`: thêm `CANONICAL_OVERVIEW_QUESTION`, `overview_allowed(cfg, *, role)` và cho phép `ask_gemini` nhận `note=None`, `max_output_tokens=None` (ghi đè bản sao `cfg["gemini"]` khi gọi `gemini.generate`).
- **Lệnh verify của bước:**
  `python3 scripts/verify_edit.py backend/src/vskr/llm/router.py && VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest tests/test_gemini.py tests/test_gemini_router.py`

### Bước 4: Nối đường tổng hợp tổng quan Gemini + structured local vào `service.py`
- **File cần sửa:** `backend/src/vskr/service.py`
- **Thay đổi dự kiến:**
  - Truyền `overview=overview` xuống `build_time_note` và `_answer_by_summaries` cho đường local.
  - Khi `overview=True`, thử `_overview_by_gemini` trước khi chặn `time_max_windows` và trước khi lấy `llm_lock`: kiểm tra `router.overview_allowed`, kiểm tra video và toàn bộ đoạn đạt `shareable_outside`, gom đoạn bằng `time_range.group_overview_hits`, gọi `router.ask_gemini` với `CANONICAL_OVERVIEW_QUESTION` và `overview_max_output_tokens`. Thành công thì trả kết quả `answered_by="gemini"` (không tốn thời gian giữ GPU local); thất bại/không công khai/hết lượt thì tự đi tiếp đường local như cũ.
- **Lệnh verify của bước:**
  `python3 scripts/verify_edit.py backend/src/vskr/service.py && VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest tests/test_service_overview.py tests/test_service_time.py tests/test_gemini_router.py`

### Bước 5: Bổ sung kiểm thử tích hợp Gemini Overview & cập nhật `docs/STATUS.md`
- **File cần sửa:** `tests/test_gemini_router.py`, `tests/test_service_overview.py`, `docs/STATUS.md`
- **Thay đổi dự kiến:**
  - Kiểm thử đầy đủ các ca: video công khai gọi Gemini 1 lần với câu chuẩn (không rò câu chữ riêng của người hỏi, vượt được ngưỡng 40 phần của local), video riêng tư/chưa duyệt không bao giờ gọi Gemini, lỗi mạng/hết quota/cờ tắt tự rơi về đường local có cấu trúc, câu hỏi theo mốc thời gian thường (`time_from`) vẫn không gọi Gemini.
  - Ghi nhận thay đổi vào `docs/STATUS.md`.
- **Lệnh verify của bước:** chạy toàn bộ Mục 6.

## 6. Lệnh kiểm chứng tổng thể trước khi commit
```bash
VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
```

## 7. Rủi ro & Cách rollback
- **Rủi ro chính:**
  - Tăng `time_range.PROMPT_VERSION` từ `1` lên `2` sẽ làm các bản tóm tắt nhánh lá cũ trong `summary_cache.sqlite3` được tạo lại ở lần hỏi map-reduce kế tiếp trên local (chủ đích để xoá triệt để các bản cache cũ bị dính `&#x27;` và lỗi thuật ngữ ASR). Chỉ mục `data/index/` không bị ảnh hưởng.
  - Đường Gemini chỉ gửi học liệu qua `shareable_outside` và dùng câu hỏi chuẩn cố định nên không làm rò rỉ nội dung riêng tư hay câu chữ người học.
- **Mốc commit trước khi sửa:** `23aa4eb` (trên `docs/pipeline-api-contract`) / `6eab410` (trên `main`).
- **Cách rollback:** xoá worktree/nhánh `feat/structured-overview-gemini` hoặc `git revert <commit-hash>`.
