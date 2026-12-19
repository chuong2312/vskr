# Kế hoạch: 02 — Tóm tắt cả video qua Gemini bằng nguyên văn (một lần gọi, không rút gọn)

**Trạng thái:** đang làm 2026-12-19: bước 1–3 trên nhánh `feat/gemini-overview-full-context` (từ main 1be8bc7, rebase lên 7021d28); bước 4 đo thật xong (4 lượt, mục 8): luật đặt trước không đạt (độ phủ +10 điểm, cần +15) nên giữ `overview_num_ctx: 32768`; bước 5 (STATUS/DECISIONS) làm ở lần cập nhật tài liệu chung.

## 1. Mục tiêu & Điều kiện hoàn thành (Definition of Done)
- **Mục tiêu:** Đường Gemini Overview (kế hoạch 01) đưa **nguyên văn toàn bộ** đoạn của video vào một lần gọi khi vừa ngân sách, theo khuyến nghị "vừa cửa sổ ngữ cảnh thì đưa nguyên văn, không vừa mới map-reduce" (LangChain summarization tutorial; BooookScore, ICLR 2024: gộp tầng làm rơi chi tiết). Hiện `gemini.num_ctx: 32768` chỉ cho khoảng 65 nghìn ký tự, trong khi video PostgreSQL 99 phút (`OUlLQK_gN8k`, công khai, không có chủ) có 162 đoạn, khoảng 315 nghìn ký tự. Vì vậy chỉ khoảng 20% nội dung được gửi (bị `qa._pack_extract` rút gọn), mà ghi chú lại nói là "toàn bộ bài giảng".
- **Không làm:** tóm tắt sẵn lúc nạp video (T3 đã bỏ, 2026-12-18). Map theo chương để ở một kế hoạch sau, chỉ làm sau khi có `chapters.json` thật và mốc chương chuẩn.
- **Điều kiện hoàn thành (DoD):**
  - [x] Thêm `gemini.overview_num_ctx` và `gemini.overview_timeout_s` vào `configs/models.yaml`; tính năng vẫn sau cờ `gemini.overview: false`.
  - [x] `router.ask_gemini` nhận thêm `num_ctx=` và `timeout_s=`, ghi đè trên **bản sao** cấu hình (giống `max_output_tokens`).
  - [x] `Service._overview_by_gemini` dùng `overview_num_ctx`. Khi mọi phần gộp vừa ngân sách thì ghi chú nói "toàn bộ nội dung" (`complete=True`); không vừa thì ghi chú nói "lấy mẫu" (`complete=False`). `payload["gemini"]["complete"]` cho biết trường hợp nào đã xảy ra.
  - [x] Có test cho cả hai trường hợp vừa / không vừa và cho phần ghi đè cấu hình ở router.
  - [x] **Đo thật (cần chủ dự án duyệt riêng, xem Bước 4; kết quả ở mục 8):** so `num_ctx` 32768 với `overview_num_ctx` trên video 99 phút. Ghi `usage` token thật, thời gian, và chấm mù độc lập (grader-opus + grader-sonnet) theo dàn ý `~/vskr-handoff/eval-2026-12-15/ref-OUlLQK_gN8k.md`.
  - [ ] Toàn bộ lệnh kiểm chứng tổng thể ở Mục 6 trả về exit code `0`.

## 2. Phạm vi file được phép sửa (Allowlist)
- `configs/models.yaml` — 2 khoá mới dưới `gemini:`.
- `backend/src/vskr/llm/router.py` — tham số `num_ctx`, `timeout_s` cho `ask_gemini`.
- `backend/src/vskr/service.py` — `_overview_by_gemini` dùng ngân sách riêng, tính `complete`.
- `tests/test_gemini_router.py`, `tests/test_service_overview.py` — test mới.
- `docs/STATUS.md`, `docs/DECISIONS.md` — ghi kết quả đo thật (không bịa số).
- Script đo để ngoài repo (scratchpad). Kết quả đo lưu ở `~/vskr-handoff/eval-<ngày đo>-gemini-overview/`.

## 3. Phạm vi cấm đụng (Denylist)
- Không sửa ngoài Mục 2; không đổi `gemini.num_ctx` của đường "Hỏi sâu"/từ chối (vẫn 32768).
- Không sửa `data/eval/questions.jsonl`, `backend/requirements/*.txt`, `backend/pyproject.toml`, `web/*`.
- Không ghi vào `~/vskr/data` thật: lần đo chạy trên **bản sao** `data/index` + `data/videos/OUlLQK_gN8k` trong scratchpad (bộ đếm lượt và cache của Gemini nằm ở `<data_dir>/gemini/`).
- Không gửi video có chủ chưa được admin duyệt (ví dụ `user-4a6f11cb6615`): `visibility.shareable_outside` giữ nguyên.

## 4. Interface / Type / Schema liên quan
- `backend/src/vskr/llm/router.py:49` — `ask_gemini(cfg, question, hits, *, term_weights=None, note=None, max_output_tokens=None, generate=None)`.
- `backend/src/vskr/llm/gemini.py:171,231` — `maxOutputTokens` và `timeout=float(gcfg["timeout_s"])` đọc từ `cfg["gemini"]`. Kết quả `generate` có `usage` (để ghi số token thật).
- `backend/src/vskr/qa.py:321,342` — `context_char_budget(num_ctx)` (ước 2 ký tự/token), `source_chars_left(question, n_sources, num_ctx, note)`, `_escape_prompt_text`.
- `backend/src/vskr/service.py:371` — `_overview_by_gemini(...)`; `backend/src/vskr/time_range.py:443` — `group_overview_hits`; `backend/src/vskr/time_range.py:437` — `chunks_fit` (đúng phép so "tổng độ dài nguyên văn sau escape ≤ `source_chars_left`" mà đường local đang dùng).
- Khoá mới (giá trị đề xuất, chỉnh lại theo số đo):
  - `gemini.overview_num_ctx: 180000`: khoảng 360 nghìn ký tự theo ước 2 ký tự/token, vừa video 99 phút. Theo báo cáo cộng đồng (Google không công bố chính thức), gói miễn phí Flash cho khoảng 250 nghìn token đầu vào mỗi phút, 5 lượt mỗi phút, 20 lượt mỗi ngày. Chủ dự án nên xem số thật trong AI Studio.
  - `gemini.overview_timeout_s: 180`: yêu cầu khoảng 100–160 nghìn token có thể mất hơn 60 giây.

## 5. Các bước thực thi (tối đa 1–2 file mỗi bước, trên nhánh `feat/gemini-overview-full-context`, worktree `.agents/worktrees/gemini-overview-full`, chưa push)

### Bước 1: Cấu hình + router
- **File cần sửa:** `configs/models.yaml`, `backend/src/vskr/llm/router.py`
- **Thay đổi dự kiến:** thêm 2 khoá. `ask_gemini(..., num_ctx=None, timeout_s=None)`: `build_messages(num_ctx=num_ctx or gemini.num_ctx)`, rồi ghi đè `max_output_tokens` và `timeout_s` trên bản sao `cfg["gemini"]`.
- **Lệnh verify của bước:** `python3 scripts/verify_edit.py backend/src/vskr/llm/router.py && VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest tests.test_gemini tests.test_gemini_router`

### Bước 2: Service dùng ngân sách riêng và ghi chú đúng sự thật
- **File cần sửa:** `backend/src/vskr/service.py`, `tests/test_service_overview.py`
- **Thay đổi dự kiến:** trong `_overview_by_gemini`:
  - lấy `num_ctx = int(gcfg["overview_num_ctx"])`;
  - tính `complete = tổng độ dài các phần gộp (sau _escape_prompt_text) <= qa.source_chars_left(câu chuẩn, số phần, num_ctx, ghi chú)`;
  - dựng ghi chú bằng `build_time_note(..., complete=complete, overview=True)`;
  - gọi `ask_gemini(num_ctx=..., timeout_s=...)`;
  - ghi `info["complete"]`.

  Test: video nhỏ với ngân sách lớn thì `complete` đúng và mọi đoạn có nguyên văn trong yêu cầu gửi đi. Ngân sách rất nhỏ thì `complete` sai và ghi chú không nói "toàn bộ".
- **Lệnh verify của bước:** `python3 scripts/verify_edit.py backend/src/vskr/service.py && VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest tests.test_service_overview tests.test_gemini_router`

### Bước 3: Test router
- **File cần sửa:** `tests/test_gemini_router.py`
- **Thay đổi dự kiến:** `ask_gemini(num_ctx=, timeout_s=)` ghi đè trên bản sao, không làm đổi `cfg`. Kiểm tra mặc định của 2 khoá mới trong `configs/models.yaml`.
- **Lệnh verify của bước:** `VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest tests.test_gemini_router`

### Bước 4: Đo thật — **chỉ chạy sau khi chủ dự án duyệt riêng** (gọi Google bằng khoá trong `.env`, gửi nội dung video công khai `OUlLQK_gN8k`)
- Bản sao dữ liệu trong scratchpad, cache Gemini tắt khi đo, `gemini.overview: true` chỉ qua biến môi trường của lần chạy.
- 2 điều kiện × 2 lượt = **4 lượt gọi** (gói miễn phí cho 20 lượt/ngày theo dự án Google):
  - C0: `overview_num_ctx = 32768` (như hiện tại);
  - C1: `overview_num_ctx = 180000`.
- Ghi lại: `usage` token đầu vào/ra, thời gian, `complete`, câu trả lời.
- Chấm mù độc lập bằng grader-opus và grader-sonnet theo `ref-OUlLQK_gN8k.md`: số ý phải nhắc được phủ, số câu không có trong nguồn, cấu trúc. Người chấm không biết điều kiện nào là C0 hay C1.
- Nếu token thật vượt hạn mức mỗi phút, Google trả 429, hệ thống quay về local (video này sẽ nhận câu báo "quá dài"). Khi đó hạ `overview_num_ctx` theo số đo.
- **Luật quyết định (viết 2026-12-19, trước lần gọi thật đầu tiên; không sửa sau khi có số):**
  - Chỉ số chính: tỉ lệ ý phải nhắc trong `ref-OUlLQK_gN8k.md` được câu trả lời phủ, lấy trung bình 2 người chấm × 2 lượt cho mỗi điều kiện.
  - Chốt `overview_num_ctx: 180000` (C1) khi đủ **cả 4** điều kiện:
    1. Cả 2 lượt C1 chạy xong: không gặp 429 sau 1 lần thử lại, không quá `overview_timeout_s`. Cả 2 lượt C1 có `complete = true`, cả 2 lượt C0 có `complete = false`.
    2. Độ phủ của C1 cao hơn C0 ít nhất 15 điểm phần trăm.
    3. Trung bình số ý không có trong nguồn mỗi câu trả lời của C1 không vượt C0 quá 0,5.
    4. Điểm tổng (1–5) trung bình của C1 không thấp hơn C0.
  - Thiếu một điều kiện thì đặt `overview_num_ctx: 32768`, tức giữ hành vi cũ. Ghi kết quả vào STATUS và Engram (`eval/failed-experiments`).
  - Mỗi điều kiện chỉ có 2 lượt, nên kết quả chỉ dùng để chọn cấu hình, chưa đủ để kết luận thống kê.
  - Dù kết quả thế nào, cờ `gemini.overview` vẫn tắt. Bật cho người dùng là quyết định riêng của chủ dự án.

### Bước 5: Ghi kết quả
- **File cần sửa:** `docs/STATUS.md`, `docs/DECISIONS.md`
- **Thay đổi dự kiến:** số đo thật của Bước 4 (C0 so với C1) và giá trị `overview_num_ctx` chốt. Nếu Bước 4 chưa được duyệt thì ghi "chưa đo".

## 6. Lệnh kiểm chứng tổng thể trước khi commit
```bash
VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
```

## 7. Rủi ro & Cách rollback
- **Rủi ro chính:**
  - Một lần gọi khoảng 100–160 nghìn token có thể chạm hạn mức token mỗi phút của gói miễn phí (429), nhất là khi hai video được tóm tắt liền nhau. Cache đĩa của Gemini giúp mỗi video chỉ tốn một lượt.
  - Ước 2 ký tự/token là ước dè dặt; số token thật lấy từ `usage` ở Bước 4.
  - Đổi ngân sách làm đổi nội dung yêu cầu, nên bản cache Gemini cũ (nếu có) không còn trúng. Không ảnh hưởng chỉ mục hay `summary_cache.sqlite3`.
- **Mốc commit trước khi sửa:** `1be8bc7` (main sau khi gộp #107), rebase lên `7021d28` (main sau #108, #109).
- **Cách rollback:** `git revert <commit>`; hoặc đặt `overview_num_ctx` bằng `num_ctx` để quay về hành vi cũ.

## 8. Kết quả Bước 4 (đo thật 2026-12-19)
- **Cách chạy:**
  - 4 lượt gọi Gemini thật theo thứ tự C0, C1, C0, C1, cách nhau 75 giây.
  - Chỉ dùng video công khai `OUlLQK_gN8k`, trên bản sao dữ liệu, cache Gemini tắt.
  - Kiểm `shareable_outside` cho meta và cho từng đoạn trước khi gọi. Dữ liệu thật không đổi.
- **Chấm mù:**
  - grader-opus và grader-sonnet chấm cùng một gói 4 câu đã xáo, không lộ điều kiện, theo `ref-OUlLQK_gN8k.md`.
  - Mức khớp giữa 2 người chấm: có/không ý ngoài nguồn khớp 3/4, chênh điểm tổng trung bình 0,25.

| | C0 (32768) | C1 (180000) |
|---|---|---|
| Phần nguyên văn được gửi | 19% (`complete = false` cả 2 lượt) | 100% (`complete = true` cả 2 lượt) |
| Token vào / ra (thật, `usageMetadata`) | 17.843 / 1.797 | 98.799 / 2.190 |
| Thời gian mỗi lượt | 86 và 56 giây | 58 và 59 giây |
| Độ phủ ý phải nhắc (TB 2 người chấm) | 0,90 | 1,00 |
| Số phần nói tới (/12) | 9 | 10,5 |
| Ý ngoài nguồn mỗi câu, theo người chấm | 0,5 | 1,0 |
| Ý ngoài nguồn sau khi đối chiếu nguồn | 0 | 0 |
| Cấu trúc (1–5) | 4,5 | 5 |
| Điểm tổng (1–5) | 3,75 | 5,0 |

- **Đối chiếu ý bị đánh dấu ngoài nguồn:** làm trước khi mở key. Cả 4 ý đều có trong chữ trên màn hình của video, người chấm chỉ có dàn ý 5,7 KB nên đánh dấu nhầm:
  - file 1 GB đầy thì tạo file mới (slide lúc 87:44);
  - DBeaver bản Community miễn phí và PRO trả phí (trang web lúc 82:07);
  - backup định dạng Custom/Tar (hộp thoại lúc 73:21 và 74:34);
  - file `.sql` với bộ lọc `*.bak;*.sql` (lúc 74:34).
- **Áp luật đặt trước:**
  - Điều kiện 1 (chạy xong, `complete` đúng): đạt.
  - Điều kiện 2 (độ phủ +15 điểm): **không đạt**, chỉ +10 điểm.
  - Điều kiện 3 (ý ngoài nguồn): đạt. Theo số của người chấm thì chênh 0,5, vừa đúng ngưỡng; sau đối chiếu thì 0 so với 0.
  - Điều kiện 4 (điểm tổng): đạt.
  - Kết luận: **giữ `overview_num_ctx: 32768`**.
- **Hạn chế của luật:**
  - Dàn ý chỉ có 5 ý phải nhắc, và C0 đã phủ 0,90, nên mức +15 điểm không thể đạt trên video này. Ngưỡng đặt lúc chưa biết C0 mạnh tới đâu.
  - Các chỉ số khác nghiêng về C1, nhưng mỗi điều kiện chỉ có 2 lượt. Không đổi kết luận sau khi đã thấy số.
  - Muốn xét lại 180000 thì cần một lần đo mới có luật đặt trước khác, ví dụ nhiều video hơn, chỉ số không bị trần, 3 lượt mỗi điều kiện. Lần đo đó cần chủ dự án duyệt thêm lượt gọi Gemini.
- **Hai phát hiện phụ giữ lại trong nhánh:**
  - Ghi chú gửi Gemini giờ nói đúng sự thật. Trước nhánh này, ghi chú luôn nói "toàn bộ nội dung" dù chỉ gửi 19%; giờ nói "lấy mẫu" khi `complete = false`.
  - `overview_timeout_s: 180` vẫn cần, vì một lượt C0 mất 86 giây, quá `timeout_s` chung (60 giây). Với thời gian chờ cũ, lượt đó đã quay về local.
- **Dữ liệu:** `~/vskr-handoff/eval-2026-12-19-gemini-overview/`.
  - `results.jsonl` và `answers/`: câu trả lời và số đo từng lượt.
  - `grading/packet.md`: gói chấm mù.
  - `key/key.json`: key, để riêng.
  - `grades/`: điểm của 2 người chấm.
  - `score-result.txt`: tổng hợp.
  - `harness/`: bộ đo.
