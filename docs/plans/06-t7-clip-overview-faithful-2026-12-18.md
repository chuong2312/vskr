# Kế hoạch: 06 — T7: giảm bịa khi tóm tắt clip ngắn

**Trạng thái (2026-12-19):** đã đo và chấm mù xong. Candidate (bước kiểm bản nháp) **không đạt** luật quyết định ở Mục 8, nên code **không gộp**. Code cất ở tag `archive/fix/t7-clip-overview`. T7 vẫn mở. Xem Mục 9.

## 1. Mục tiêu & Điều kiện hoàn thành (Definition of Done)
- **Mục tiêu:**
  - Đo lại lỗi bịa khi tóm tắt clip ngắn `upload-00c2aee8ca28` (89 giây) trên `main` hiện tại. `main` đã có bản tóm tắt có cấu trúc của #107.
  - Ngày 2026-12-15 clip này đi đường đưa nguyên văn một phần; trên `main` hiện tại thì không còn như vậy (xem điều chỉnh 2026-12-19 ở Mục 5). Đo 2026-12-15 với prompt cũ: khoảng 10/15 bản tóm tắt tự thêm lý do vì sao cấm AI viết comment, trong khi clip hẹn sang phần 2 mới nói (STATUS, mục T7).
  - Nếu vẫn bịa thì thêm một bước kiểm (cờ tắt mặc định) và so với bản gốc trong **cùng một vòng chấm mù**.
- **Chủ dự án giao (2026-12-18):** "làm theo khuyến nghị được cộng đồng đồng thuận".
- **Điều kiện hoàn thành (DoD):**
  - [x] Kế hoạch này, gồm tiêu chí đo ở Mục 8, được commit TRƯỚC mọi lượt chạy thật (commit `76aa4c4`, nay nằm trong tag `archive/fix/t7-clip-overview`).
  - [x] Chạy điều kiện `base` × 3 lượt trên 6 câu: ovm-20..24 (câu tổng quan) và ovm-33 (câu đối chứng). Nếu cần thì chạy thêm `candidate` × 3 lượt. Mọi file dưới `~/vskr/data` không đổi (so danh sách file kèm mtime trước và sau).
  - [x] Có đúng một gói chấm mù: câu trả lời đã xáo, mang id ẩn danh, key để ở file riêng. Hai người chấm (Opus, Sonnet) chấm trong cùng một vòng.
  - [x] Nếu có candidate: dùng cờ `retrieval.overview_verify: false`. Test chỉ dùng LLM giả, không gọi Ollama thật.
  - [x] Toàn bộ lệnh kiểm chứng ở Mục 6 trả về exit code `0` (nhánh code: 1190 test OK, 7 lệnh JS exit 0).

## 2. Phạm vi file được phép sửa (Allowlist)
- `docs/plans/06-t7-clip-overview-faithful-2026-12-18.md`: file này; Mục 9 ghi kết quả sau khi chấm.
- `backend/src/vskr/qa.py`: hàm kiểm bản nháp (`verify_overview_answer`) và prompt kiểm. Chỉ thêm mới, không sửa `SYSTEM_PROMPT` hay `build_time_note`.
- `backend/src/vskr/service.py`: gọi bước kiểm ngay sau `answer_question` ở đường đưa nguyên văn một phần của câu tổng quan, chỉ khi cờ bật; ghi trạng thái vào `timing`.
- `configs/models.yaml`: khoá `retrieval.overview_verify: false`.
- `tests/test_overview_verify.py` (mới): test bằng LLM giả.
- `docs/PIPELINE.md` (một dòng, nếu có candidate): nhắc cờ mới ở mục câu tổng quan.
- Bộ đo nằm ngoài repo, ở thư mục scratchpad `t7/`. Bộ đo không commit.

## 3. Phạm vi cấm đụng (Denylist)
- `docs/STATUS.md`, `docs/DECISIONS.md`: nhánh `fix/security-7-8-9` đang sửa. Kết quả ghi ở Mục 9 của file này; STATUS cập nhật sau khi gộp.
- Không đổi prompt trả lời hiện có (`qa.SYSTEM_PROMPT`, `qa.build_time_note`), để tránh lặp lại DECISIONS 2026-12-07: thêm luật vào prompt trả lời làm tăng số lần từ chối.
- Không đổi đường map-reduce (video dài), đường Gemini, bộ nhận diện câu tổng quan.
- Không sửa `data/` thật (chỉ đọc qua `VSKR__PATHS__DATA_DIR`), không sửa `data/eval/questions.jsonl`, `backend/requirements/*.txt`.

## 4. Interface / Type / Schema liên quan
- `backend/src/vskr/service.py:542-549`: đường "đưa nguyên văn một phần".
  - Điều kiện: `_plan_range` trả đúng 1 phần và `time_range.chunks_fit` vừa.
  - Khi đó: `hits = time_range.chunks_to_hits(...)`, `note = complete_note` (`build_time_note(..., complete=True, overview=True)`), `answer_lcfg = self._range_llm_cfg()` (Ollama nhận `request_num_ctx` = `retrieval.time_map_num_ctx`).
- `backend/src/vskr/service.py:579`: `answer_question(question, hits, answer_lcfg, term_weights=..., note=note)`, chạy trong khoá GPU.
- `backend/src/vskr/service.py:277` `_answer_by_summaries`: map (`retrieval.time_map_model`) rồi reduce (`llm.model`, ngân sách `retrieval.time_answer_budget_ctx`). Clip đo thực tế đi đường này (xem điều chỉnh 2026-12-19 ở Mục 5).
- `backend/src/vskr/qa.py`:
  - `:487` `answer_question` trả `{answer, found, cited, no_sources, source_ns}`;
  - `:347` `build_messages`; `:448` `call_ollama`; `:383` `extract_citations`; `:399` `is_not_found`; `:321` `context_char_budget`.
- `configs/models.yaml`: khi đo đặt `retrieval.overview_route` = true, như máy chủ của chủ dự án; `retrieval.time_map_num_ctx` = 8192; `llm.model` = `qwen3.5:9b`.
- Bộ đo 2026-12-15 ở `~/vskr-handoff/eval-2026-12-15/`:
  - `questions.jsonl` (ovm-20..24, ovm-33);
  - `ref-upload-00c2aee8ca28.md` (dàn ý và các ý phải nêu);
  - `run/common.py`, `run/run_measure.py`, `run/build_packets.py`.

## 5. Các bước thực thi (tối đa 1–2 file mỗi bước)

### Bước 0: Kế hoạch và tiêu chí đo (file này)
- **File cần sửa:** `docs/plans/06-t7-clip-overview-faithful-2026-12-18.md`
- **Thay đổi dự kiến:** tạo kế hoạch và đăng ký tiêu chí trước khi đo.
- **Lệnh verify của bước:** Mục 6.

### Bước 1: Bộ đo và chạy `base` × 3 lượt (ngoài repo)
- **Cách chạy:** chép bộ đo cũ sang scratchpad, chỉ giữ 6 câu, gọi đúng như route `/api/ask` của người học.
- **Cờ khi chạy:**
  - `VSKR__RETRIEVAL__OVERVIEW_ROUTE=true`;
  - `VSKR__RETRIEVAL__TIME_SUMMARY_DISK_CACHE=false`;
  - `VSKR__EMBEDDING__CACHE=false`.
- **Mỗi lượt dựng `Service` mới**, để LRU phân loại câu tổng quan và bộ đệm bản tóm tắt trong RAM không chuyển sang lượt sau. Đường nguyên văn một phần không có bộ đệm câu trả lời.
- **Đọc thô câu trả lời `base`:** chỉ để quyết có làm candidate hay không. Đây **không phải** kết quả chấm.

### Điều chỉnh 2026-12-19, sau khi đọc thô kết quả `base` (chưa chấm)
- **Đường đi thật của clip trên `main`:** không còn đi đường nguyên văn một phần.
  - Cả clip vừa **một phần** (`_plan_range` trả 1 phần), nhưng `time_range.chunks_fit` trả `False`: nguyên văn 10 đoạn cần 4733 ký tự, mà chỉ còn khoảng 4300. Nguyên nhân là ghi chú tổng quan có cấu trúc của #107 dài 1015 ký tự.
  - Vì vậy câu trả lời đi `_answer_by_summaries`: `gemma4:e4b` tóm tắt 1 phần, rồi `qwen3.5:9b` trả lời từ bản tóm tắt đó (nguồn `[1]`).
- **Đọc thô (không phải chấm):**
  - Bản tóm tắt của bước map không có lý do nào cho lệnh cấm comment.
  - Khoảng 5/15 câu trả lời cuối tự gắn lý do hoặc mục đích ("để tránh làm rối mã nguồn", "để đảm bảo chất lượng"). Thêm 3 câu nữa ở mức ranh giới, gắn lệnh cấm vào "để tránh kiến trúc khó sửa".
  - Vậy vượt ngưỡng 2/15 nên làm candidate.
- **Phạm vi bước kiểm được sửa cho khớp:** chạy khi câu tổng quan có cả video vừa **một phần** (`len(plan) == 1`), dù trả lời từ nguyên văn hay từ một bản tóm tắt.
  - Bằng chứng đưa vào là nguyên văn các đoạn của phần đó (toàn bộ clip), ghi theo mốc thời gian, **không đánh số nguồn**. Nhờ vậy số `[n]` trong bản nháp (trỏ tới nguồn của lần trả lời) giữ nguyên nghĩa.
  - Ngân sách lấy `context_char_budget(retrieval.time_answer_budget_ctx)`, như lần trả lời cuối của map-reduce.
  - Cấu hình gọi là `_range_llm_cfg()` (cùng `llm.model` và cửa sổ `time_map_num_ctx` với lần trả lời, nên Ollama không nạp lại model), `temperature` 0.
- Tiêu chí ở Mục 8 giữ nguyên.

### Bước 2: Candidate (chỉ khi đọc thô thấy bịa ở ≥ 2/15 câu trả lời)
- **2a.**
  - File: `backend/src/vskr/qa.py`, `tests/test_overview_verify.py`.
  - Thêm `verify_overview_answer`: một lần gọi LLM thứ hai, đưa toàn văn các đoạn của video (đã escape, bọc khối UNTRUSTED, ghi theo mốc thời gian) và bản nháp. Yêu cầu xoá câu hoặc ý không có chỗ dựa trong nguồn, giữ nguyên số nguồn `[n]` và định dạng, không thêm ý mới. Nguồn nêu một điều mà chưa giải thích (hoặc hẹn phần sau) thì được ghi ngắn là video chưa nói.
- **2b.**
  - File: `backend/src/vskr/service.py`, `configs/models.yaml`.
  - Gọi hàm trên khi `retrieval.overview_verify` bật, câu là câu tổng quan, cả video vừa một phần và bản nháp có nội dung.
  - Ghi `timing.overview_verify` (`changed` / `unchanged` / `kept_draft:<lý do>`) và `timing.verify_s`.
- **2c.**
  - File: `tests/test_overview_verify.py`.
  - Test tích hợp `Service.ask` với LLM giả: cờ tắt thì chỉ gọi LLM một lần; cờ bật thì gọi hai lần; các nhánh an toàn.
- **Cách giữ an toàn (fail-safe):**
  - Giữ nguyên bản nháp (đúng hành vi hiện nay) và ghi log cảnh báo khi:
    - lần gọi kiểm lỗi;
    - kết quả rỗng hoặc chỉ là câu "không tìm thấy";
    - kết quả dẫn số nguồn không có trong bản nháp;
    - bản nháp có trích dẫn mà kết quả mất hết trích dẫn;
    - yêu cầu kiểm vượt ngân sách `context_char_budget(retrieval.time_answer_budget_ctx)`.
  - Lý do: cờ này không được làm câu trả lời tệ hơn hôm nay. Đóng theo hướng từ chối sẽ làm tăng số lần từ chối, đúng lỗi DECISIONS 2026-12-07 đã gặp.
- **Nguồn phương pháp:**
  - Anthropic, "Reduce hallucinations": "Verify with citations": sau khi viết, tìm đoạn chứng minh cho từng ý; không tìm được thì rút ý đó.
  - Dhuliawala và cs., "Chain-of-Verification Reduces Hallucination in Large Language Models", Findings of ACL 2024.
  - Ở đây dùng bản rút gọn một lần gọi, vì clip ngắn vừa trọn trong một yêu cầu.

### Bước 3: Chạy `candidate` × 3 lượt (chỉ bật `retrieval.overview_verify`)

### Bước 4: Gói chấm mù và chấm
- Gộp mọi câu trả lời `base` và `candidate` vào một gói: xáo thứ tự, id ngẫu nhiên, không có nhãn điều kiện.
- Gói kèm dàn ý tham chiếu và toàn văn transcript có mốc thời gian.
- Phiên chính gọi `grader-opus` và `grader-sonnet`; key chỉ mở sau khi cả hai chấm xong.

## 6. Lệnh kiểm chứng tổng thể trước khi commit
```bash
VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
```

## 7. Rủi ro & Cách rollback
- **Rủi ro chính:**
  - Thêm một lần gọi LLM cho mỗi câu tổng quan đi đường nguyên văn, chậm hơn vài giây (sẽ đo).
  - Bước kiểm có thể xoá cả ý đúng, làm giảm độ phủ; tiêu chí ở Mục 8 chặn trường hợp này.
  - Cờ mặc định tắt nên không đổi hành vi hiện tại.
- **Mốc commit trước khi sửa:** `1be8bc7`
- **Cách rollback:** `git revert <commit-hash>`, hoặc giữ cờ `retrieval.overview_verify: false`.

## 8. Tiêu chí đo (đăng ký trước khi chạy)
- **Chỉ số chính:** số câu trả lời trong 15 (ovm-20..24 × 3 lượt) có ít nhất một ý không có trong transcript của clip, nhất là lý do cấm AI viết comment.
  - Hai người chấm mù (Opus và Sonnet) chấm trong cùng một vòng. Báo số của từng người và mức khớp.
- **Chỉ số phụ:**
  - số câu từ chối hoặc không trả lời;
  - độ phủ các ý phải nêu theo dàn ý tham chiếu, tính bằng phần trăm số ý được nêu;
  - câu đối chứng ovm-33 (hơn 600 pull requests) trả lời đúng.
- **Luật quyết định:** candidate chỉ được khuyến nghị bật khi, trong cùng vòng chấm, đạt đủ bốn điều sau:
  - chỉ số chính giảm ít nhất 5/15 so với `base`, tính theo trung bình hai người chấm;
  - số từ chối (trung bình hai người chấm) không tăng;
  - độ phủ trung bình giảm không quá 10 điểm phần trăm;
  - câu đối chứng đúng 3/3 ở candidate (cả hai người chấm).
- **Nếu `base` chỉ còn ≤ 1/15 câu bịa** (trung bình hai người chấm) thì coi T7 đã được #107 giải quyết và không làm candidate.
- **Nguồn đo cũ:** 2026-12-15, khoảng 10/15 với prompt cũ. Số này thuộc một vòng chấm khác nên không đem so trực tiếp; chỉ so `base` và `candidate` trong cùng vòng.

## 9. Kết quả (chấm mù 2026-12-19)
- **Vòng chấm:**
  - Một gói 36 câu trả lời (18 `base`, 18 `candidate`), đã xáo, mang id ẩn danh, không có nhãn điều kiện.
  - `grader-opus` và `grader-sonnet` chấm độc lập trong cùng một vòng.
  - Mức khớp trên 30 câu tổng quan: chỉ số chính 29/30 (kappa 0,93); "gắn lý do cho lệnh cấm comment" 30/30 (kappa 1,0).

| Chỉ số (trung bình hai người chấm) | `base` | `candidate` |
|---|---|---|
| Câu có ≥ 1 ý không có trong nguồn (trên 15) | 8,5 (Opus 9, Sonnet 8) | 8,0 (Opus 8, Sonnet 8) |
| Câu tự gắn lý do cho lệnh cấm comment (trên 15) | 8 (8, 8) | 8 (8, 8) |
| Từ chối | 0 | 0 |
| Độ phủ các ý phải nêu | 78,0% (Opus 68,0; Sonnet 88,0) | 79,3% (Opus 69,3; Sonnet 89,3) |
| Điểm chung (1–5) | 3,13 | 3,30 |
| Câu đối chứng ovm-33 đúng | 3/3 | 3/3 |

- **Luật quyết định (Mục 8):**
  - Điều 1 không đạt: chỉ số chính giảm 0,5/15, trong khi luật cần giảm ≥ 5/15.
  - Ba điều còn lại đạt.
  - Vì vậy **không khuyến nghị bật** `retrieval.overview_verify`.
- **Hai người chấm chấm độ phủ khác nhau:** Opus chấm m1 ("nhanh nhưng xuống cấp") là sai ở mọi câu. Độ lệch này có ở cả hai điều kiện nên không ảnh hưởng phép so trong cùng vòng.
- **Thời gian:**
  - Bước kiểm thêm trung bình 5,4 s (3,3–8,0) cho mỗi câu tổng quan; cả câu tổng quan tăng từ 16,1 lên 21,3 s.
  - Lúc đo, `vskr serve` của chủ dự án dùng chung Ollama, nên số giây chỉ để tham khảo.
- **Vì sao bước kiểm không giúp** (quan sát của tác giả từ `results.jsonl`, không phải điểm chấm):
  - Trong 15 câu tổng quan, bước kiểm trả về bản giống hệt bản nháp 11 lần.
  - Nó sửa đúng 1 lần, và lần đó xoá nhầm "ví dụ `features/`" (chữ này có trên màn hình).
  - 3 lần cơ chế an toàn bỏ kết quả kiểm vì mô hình đánh số lại nguồn.
  - Không lần nào xoá được lý do bịa: `qwen3.5:9b` tự kiểm bản nháp của chính nó thì không nhận ra ý bịa.
- **Phát hiện phụ:**
  - Trên `main`, clip 89 giây không còn đi đường đưa nguyên văn, vì ghi chú tổng quan của #107 dài 1015 ký tự làm 10 đoạn (4733 ký tự) không vừa ngân sách.
  - Clip vì vậy đi đường tóm tắt (`gemma4:e4b`) rồi `qwen3.5:9b` viết câu trả lời cuối.
  - Ý bịa sinh ra ở bước viết câu trả lời cuối; bản tóm tắt của gemma không có lý do nào.
- **Quyết định (2026-12-19, theo luật đã đăng ký):**
  - Không gộp code của bước kiểm (`retrieval.overview_verify`, `qa.verify_overview_answer`, `tests/test_overview_verify.py`, một dòng trong `docs/PIPELINE.md`).
  - Code cất ở tag `archive/fix/t7-clip-overview`; khôi phục bằng `git checkout -b fix/t7-clip-overview archive/fix/t7-clip-overview`.
  - T7 vẫn mở: bản hiện tại (sau #107) vẫn tự gắn lý do ở 8/15 câu trong vòng chấm này. Không so trực tiếp với con số khoảng 10/15 ngày 2026-12-15, vì đó là một vòng chấm khác.
- **Hướng tiếp theo** (mới là đề xuất; mỗi hướng cần kế hoạch và phép đo riêng):
  1. Dùng mô hình mạnh hơn cho câu tổng quan: đường Gemini của kế hoạch 02, chỉ với nội dung `shareable_outside`, cần chủ dự án cho phép gọi thật.
  2. Thêm một luật hẹp vào prompt trả lời: "video hẹn giải thích ở phần sau thì nói là video chưa giải thích". Phải đo cả tỷ lệ từ chối (DECISIONS 2026-12-07).
  3. Cho clip ngắn đi lại đường nguyên văn (sửa ngân sách). Hướng này ít hứa hẹn, vì ngày 2026-12-15 đường nguyên văn cũng bịa khoảng 10/15 (khác vòng chấm).
- **Dữ liệu đo** (cục bộ, không đưa lên repo): `data/eval/drafts/t7-2026-12-19/`, bản sao ở `~/vskr-handoff/eval-2026-12-19-t7/`. Gồm:
  - gói chấm `grading/packet.md`, key `grading/key.json`;
  - điểm của hai người chấm `grading/grades-*.jsonl`;
  - kết quả từng lượt `results.jsonl` và kết quả tính điểm `score-result.txt`;
  - bộ đo `run_measure.py`, `common.py`, `score.py`.
