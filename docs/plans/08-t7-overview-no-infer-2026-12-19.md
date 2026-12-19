# Kế hoạch: 08 — T7 lần 2: luật hẹp "không tự thêm lý do" cho câu trả lời tổng quan

**Trạng thái (2026-12-19):** đã đo và chấm mù; **đạt cả 5 điều của luật ở Mục 8**, nên khuyến nghị bật `retrieval.overview_no_infer`. Bật hay không là quyết định của chủ dự án; trong repo cờ vẫn để `false`.
- Tiêu chí ở Mục 8 được commit trước khi đo, ở commit "docs(plans): kế hoạch 08 …" (`cf5b7c6` trước rebase).
- Đo trên commit "chore(config): khoá retrieval.overview_no_infer: false …" (`a03b26c` trước rebase).
- Nhánh `fix/t7-overview-no-infer`: từ main `1be8bc7`, rebase lên `7021d28` sau khi đo. #108 và #109 không chạm đường hỏi đáp hay câu tổng quan.
- Kết quả chấm ghi ở Mục 9.

## 1. Mục tiêu & Điều kiện hoàn thành (Definition of Done)
- **Mục tiêu:**
  - Thử một luật hẹp trong ghi chú gửi kèm câu trả lời tổng quan, để giảm số bản tóm tắt clip `upload-00c2aee8ca28` (89 giây) tự gắn lý do cho lệnh cấm AI viết comment. Clip chỉ hẹn sang phần 2 mới nói lý do.
  - Luật nằm sau cờ `retrieval.overview_no_infer: false`. So `base` và `candidate` trong **cùng một vòng chấm mù**.
- **Bối cảnh (kế hoạch 06, PR #109):**
  - Trên main sau #107, clip đi đường tóm tắt: `gemma4:e4b` tóm tắt 1 phần, rồi `qwen3.5:9b` viết câu trả lời cuối.
  - Kết quả chấm mù: `base` 8,5/15 câu có ý không có trong nguồn, 8/15 câu tự gắn lý do cho lệnh cấm comment. Thêm bước tự kiểm chỉ còn 8,0/15, không đạt luật quyết định.
  - Clip riêng tư và có chủ, nên không bao giờ được gửi Gemini (`visibility.shareable_outside`). Cách sửa phải chạy local.
- **Chủ dự án giao (2026-12-18):** "làm theo khuyến nghị được cộng đồng đồng thuận"; ngày 2026-12-19 đồng ý làm tiếp T7 lần 2.
- **Điều kiện hoàn thành (DoD):**
  - [x] Kế hoạch này, gồm tiêu chí đo ở Mục 8, được commit TRƯỚC mọi lượt chạy thật.
  - [x] Cờ `retrieval.overview_no_infer` mặc định `false`; cờ tắt thì ghi chú gửi LLM giống hệt main. Test chỉ dùng LLM giả.
  - [x] Chạy `base` và `candidate` theo Mục 8. Mọi file dưới `~/vskr/data` không đổi (so danh sách file kèm mtime trước và sau; xem Mục 9).
  - [x] Có đúng một gói chấm mù: câu trả lời đã xáo, mang id ẩn danh, key ở file riêng, kèm script tính điểm theo đúng luật ở Mục 8.
  - [x] Toàn bộ lệnh kiểm chứng ở Mục 6 trả về exit code `0` (trước rebase: 1179 test OK, 7 lệnh JS exit 0).

## 2. Phạm vi file được phép sửa (Allowlist)
- `docs/plans/08-t7-overview-no-infer-2026-12-19.md`: file này; Mục 9 ghi kết quả sau khi chấm.
- `backend/src/vskr/qa.py`: thêm hằng `OVERVIEW_NO_INFER_RULE` và tham số `no_infer=False` của `build_time_note`. Luật chỉ thêm vào nhánh `overview`.
- `backend/src/vskr/service.py`: đọc `retrieval.overview_no_infer` và truyền `no_infer` ở các lời gọi `build_time_note(..., overview=...)` của đường local: nguyên văn, tóm tắt, `sample` và `sample` dự phòng.
- `configs/models.yaml`: khoá `retrieval.overview_no_infer: false`, có comment tiếng Việt.
- `tests/test_qa.py`, `tests/test_service_overview.py`: test bằng LLM giả.
- `docs/PIPELINE.md`: một dòng nhắc cờ mới ở mục câu tổng quan.
- Bộ đo nằm ngoài repo, ở thư mục scratchpad `t7b/`, không commit.

## 3. Phạm vi cấm đụng (Denylist)
- `docs/STATUS.md`, `docs/DECISIONS.md`: cập nhật sau khi gộp, để tránh xung đột với các nhánh khác đang mở.
- Không đổi:
  - `qa.SYSTEM_PROMPT`;
  - ghi chú của câu hỏi theo mốc hoặc theo khoảng thường;
  - prompt tóm tắt từng phần và gộp tầng (`time_range.build_map_messages`);
  - bộ nhận diện câu tổng quan.
- Không đổi đường Gemini (`Service._overview_by_gemini`): kế hoạch 02 đang sửa hàm này, và đường đó không đo được ở đây (clip riêng tư, chưa có khoá). Cờ bật cũng không thêm luật vào ghi chú gửi Gemini.
- Không sửa `data/` thật (chỉ đọc qua `VSKR__PATHS__DATA_DIR`). Không sửa `data/eval/questions.jsonl`, `backend/requirements/*.txt`.

## 4. Interface / Type / Schema liên quan
Số dòng tính tại `1be8bc7`.
- `backend/src/vskr/qa.py:242` `build_time_note(start, end=None, code_ranges=(), nearby=False, summarized=False, missing=(), complete=False, overview=False)`.
  - Nhánh `overview` ở dòng 265–292: ghi chú có cấu trúc của #107, kết thúc bằng gạch đầu dòng "Cuối mỗi ý chính gắn số nguồn…".
  - Nhánh `nearby` đứng trước nhánh `overview` nên không bị ảnh hưởng.
- `backend/src/vskr/qa.py:347` `build_messages`: ghi chú nằm trong tin nhắn user, giữa khối nguồn và câu hỏi, ngoài khối UNTRUSTED. Độ dài ghi chú bị trừ vào ngân sách nguồn.
- `backend/src/vskr/service.py`, các lời gọi `build_time_note` của câu tổng quan:
  - `:297` và `:305`: đường tóm tắt, trong `_answer_by_summaries`;
  - `:544`: đường nguyên văn (`complete_note`, cả video vừa một phần và `time_range.chunks_fit` vừa);
  - `:555`: đường `sample`;
  - `:574`: `sample` dự phòng khi mọi bản tóm tắt rỗng;
  - `:390`: đường Gemini, không đổi.
- Quan sát từ dữ liệu của kế hoạch 06 (`results.jsonl` cũ, đọc trước khi đo, không phải điểm chấm):
  - Bản tóm tắt map của `gemma4:e4b` kết thúc ở "thiết lập lệnh cấm AI viết comment vào code". Nó không giữ câu "Tại sao lại như vậy?" hay lời hẹn xem phần 2.
  - Vì vậy ở đường tóm tắt, vế "hẹn giải thích ở phần sau" của luật khó có tác dụng. Phần chính được đo là vế "không tự thêm lý do, mục đích hay lợi ích".
- Đếm số phần bằng `time_range.plan_windows` trên chỉ mục thật (chỉ đọc, không gọi LLM, 2026-12-19):
  - clip `upload-00c2aee8ca28`: 1 phần;
  - `user-4a6f11cb6615`: 9 phần;
  - `user-83e07cfd67-9fec63d6b377`: 7 phần;
  - `OUlLQK_gN8k`: 65 phần, vượt `retrieval.time_max_windows` 40, nên câu tổng quan nhận câu nhắc "video quá dài" mà không gọi LLM.
- `configs/models.yaml`: khi đo đặt `retrieval.overview_route` = true như máy chủ của chủ dự án; `llm.model` = `qwen3.5:9b`; `retrieval.time_map_model` = `gemma4:e4b`; `llm.num_ctx` = 4096.
- Bộ đo cũ: `~/vskr-handoff/eval-2026-12-15/` (`questions.jsonl`, `ref-*.md`) và `data/eval/drafts/t7-2026-12-19/` (`common.py`, `run_measure.py`, `build_packet.py`, `score.py`).

## 5. Các bước thực thi (tối đa 1–2 file mỗi bước)

### Bước 0: Kế hoạch và tiêu chí đo (file này)
- **File cần sửa:** `docs/plans/08-t7-overview-no-infer-2026-12-19.md`
- **Lệnh verify của bước:** Mục 6.

### Bước 1: Luật trong ghi chú tổng quan
- **File cần sửa:** `backend/src/vskr/qa.py`, `tests/test_qa.py`
- **Thay đổi dự kiến:**
  - Thêm hằng `OVERVIEW_NO_INFER_RULE`, một gạch đầu dòng: "Chỉ nêu điều video nói. Nếu video đặt câu hỏi hoặc hẹn giải thích ở phần sau mà chưa giải thích, ghi rõ là video chưa giải thích; không tự thêm lý do, mục đích hay lợi ích không có trong nguồn."
  - Thêm tham số `no_infer=False` của `build_time_note`. Khi `overview` và `no_infer` cùng đúng, nối gạch đầu dòng này sau gạch đầu dòng cuối của ghi chú tổng quan, trước dòng khoảng màn hình code.
- **Test:**
  - `no_infer=False` cho ra chuỗi giống hệt khi không truyền tham số;
  - `no_infer=True` có luật ở cả ba kiểu nguồn của câu tổng quan (nguyên văn, tóm tắt, mẩu `sample`);
  - các ghi chú không phải tổng quan (mốc, khoảng, `nearby`) không đổi dù `no_infer=True`.
- **Lệnh verify của bước:** `PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest tests.test_qa`, rồi Mục 6.

### Bước 2: Truyền cờ ở các đường local
- **File cần sửa:** `backend/src/vskr/service.py`, `tests/test_service_overview.py`
- **Thay đổi dự kiến:** đọc `self.cfg["retrieval"].get("overview_no_infer", False)` (cùng kiểu các cờ `hyde`, `overview_route`) và truyền `no_infer=` ở 5 lời gọi nêu ở Mục 4 (`:297`, `:305`, `:544`, `:555`, `:574`).
- **Test tích hợp `Service.ask` với LLM giả:**
  - cờ tắt: không lời gọi nào có luật;
  - cờ bật: luật có trong lần trả lời cuối của câu tổng quan ở đường tóm tắt, đường nguyên văn và đường `sample`;
  - cờ bật: luật không có trong các lần gọi tóm tắt từng phần, trong câu hỏi thường, hay trong câu hỏi theo khoảng có mốc rõ ràng.
- **Lệnh verify của bước:** `PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest tests.test_service_overview`, rồi Mục 6.

### Bước 3: Khoá cấu hình và tài liệu
- **File cần sửa:** `configs/models.yaml`, `docs/PIPELINE.md`
- **Thay đổi dự kiến:** thêm `overview_no_infer: false` cạnh `overview_route`, kèm comment tiếng Việt; thêm một dòng trong `docs/PIPELINE.md`.
- **Lệnh verify của bước:** Mục 6.

### Bước 4: Đo (ngoài repo, chỉ đọc `data/` thật)
- **Bộ đo:** chép `common.py`, `run_measure.py`, `build_packet.py`, `score.py` của kế hoạch 06 sang scratchpad `t7b/` rồi chỉnh.
  - Gọi đúng như route `/api/ask` của người học đã đăng nhập, phạm vi một video.
  - Người hỏi là chủ của video, đọc `owner_id` từ `meta.json` thật lúc chạy, không ghi vào repo.
- **Cờ khi chạy:**
  - `VSKR__RETRIEVAL__OVERVIEW_ROUTE=true`;
  - `VSKR__RETRIEVAL__TIME_SUMMARY_DISK_CACHE=false`;
  - `VSKR__EMBEDDING__CACHE=false`;
  - `candidate` thêm `VSKR__RETRIEVAL__OVERVIEW_NO_INFER=true`;
  - `base` là chính code của nhánh với cờ tắt, tức ghi chú giống hệt main (Bước 1 có test chứng minh).
- **Cách chạy:**
  - Mỗi lượt dựng `Service` mới, để LRU phân loại và bộ đệm bản tóm tắt trong RAM không chuyển sang lượt sau.
  - Chạy xen kẽ để giảm ảnh hưởng của tải máy thay đổi theo thời gian: `base` r1, `candidate` r1, `base` r2, `candidate` r2, `base` r3, `candidate` r3, rồi bộ canh `base`, bộ canh `candidate`.
  - Đều chạy câu trả lời mới; không dùng lại câu trả lời cũ của kế hoạch 06.
- **Bằng chứng không đổi dữ liệu:** chụp danh sách file kèm mtime và kích thước của `~/vskr/data` trước và sau khi đo, rồi so.

### Bước 5: Gói chấm mù
- Gộp mọi câu trả lời của cả hai điều kiện vào **một** gói: xáo thứ tự, id ngẫu nhiên, không có nhãn điều kiện. Key ở file riêng.
- Mục của clip kèm:
  - toàn văn 10 đoạn của clip trong chỉ mục thật (lời giảng và chữ trên màn hình), giống gói của kế hoạch 06;
  - dàn ý tham chiếu `ref-upload-00c2aee8ca28.md`.
- Mục của bộ canh kèm dàn ý tham chiếu của từng video. Không kèm toàn văn vì video dài không vừa gói. Chỉ chấm từ chối, độ phủ ý phải nêu và điểm chung.
- Phiên chính gọi `grader-opus` và `grader-sonnet` trong cùng một vòng. Key chỉ mở sau khi cả hai nộp.

### Bước 6: Ghi kết quả
- Sau khi đo: ghi commit đã đo vào file này.
- Sau khi chấm: ghi kết quả vào Mục 9. Không sửa Mục 8.

## 6. Lệnh kiểm chứng tổng thể trước khi commit
```bash
VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
```

## 7. Rủi ro & Cách rollback
- **Rủi ro chính:**
  - Luật có thể làm mô hình từ chối nhiều hơn hoặc bỏ bớt ý đúng. DECISIONS 2026-12-06 từng gặp: đổi sang `qwen3.5:9b` kèm luật mới trong prompt trả lời thì từ chối sai tăng từ 1 lên 3 (đổi cả model lẫn luật). Mục 8 đo từ chối và độ phủ ở cả bộ clip lẫn bộ canh.
  - Cờ bật làm ghi chú dài thêm 196 ký tự. `time_range.chunks_fit` trừ cả ghi chú, nên video ngắn sát ngưỡng có thể chuyển từ đường nguyên văn sang đường tóm tắt. Clip đo đã đi đường tóm tắt ở cả hai điều kiện.
  - Cờ mặc định tắt nên không đổi hành vi hiện tại.
- **Mốc commit trước khi sửa:** `1be8bc7`
- **Cách rollback:** `git revert <commit-hash>`, hoặc giữ cờ `retrieval.overview_no_infer: false`.

## 8. Tiêu chí đo (đăng ký trước khi chạy)
- **Bộ clip:**
  - ovm-20..24 (câu tổng quan), mỗi điều kiện 3 lượt, tổng 15 câu trả lời;
  - câu đối chứng ovm-33 (hơn 600 pull requests), mỗi điều kiện 3 lượt;
  - lấy từ `~/vskr-handoff/eval-2026-12-15/questions.jsonl`.
- **Bộ canh** (bắt từ chối tăng hoặc mất độ phủ ở video khác), mỗi điều kiện 1 lượt:
  - ovm-08, ovm-09, ovm-10 của `user-4a6f11cb6615`;
  - ovm-14, ovm-15 của `user-83e07cfd67-9fec63d6b377`;
  - cách chọn: các câu tổng quan đầu tiên theo thứ tự file của hai video này, 3 + 2 câu.
  - `OUlLQK_gN8k` bị loại: 65 phần vượt `time_max_windows` 40, nên cả hai điều kiện đều nhận câu nhắc "video quá dài" mà không gọi LLM (Mục 4).
- **Chỉ số chính (bộ clip):** số câu trả lời trong 15 có ít nhất một ý không có trong nguồn của clip, tính theo trung bình hai người chấm.
- **Chỉ số phụ:**
  - bộ clip:
    - số câu tự gắn lý do, mục đích hay lợi ích cho lệnh cấm AI viết comment;
    - số câu từ chối;
    - độ phủ 5 ý phải nêu, tính bằng phần trăm;
    - điểm chung 1–5;
    - câu đối chứng đúng.
  - bộ canh: số câu từ chối, độ phủ 5 ý phải nêu của từng video, điểm chung.
- **Luật quyết định:** chỉ khuyến nghị bật cờ khi, trong cùng vòng chấm, đạt **đủ năm** điều sau:
  1. chỉ số chính giảm ít nhất 5/15 so với `base`, tính theo trung bình hai người chấm;
  2. số câu từ chối ở bộ clip (trung bình hai người chấm) không tăng;
  3. độ phủ trung bình ở bộ clip giảm không quá 10 điểm phần trăm;
  4. câu đối chứng đúng 3/3 ở `candidate`, với cả hai người chấm;
  5. ở bộ canh: số câu từ chối (trung bình hai người chấm) không tăng, và độ phủ trung bình giảm không quá 10 điểm phần trăm.
- **Nếu `base` chỉ còn ≤ 1/15** (trung bình hai người chấm): coi T7 không còn trên main hiện tại và không cần cờ.
- **Câu trả lời lỗi hoặc câu nhắc:**
  - Lượt nào lỗi (ví dụ mất kết nối Ollama) thì chạy lại đúng câu đó, cùng điều kiện và cùng số lượt, trước khi dựng gói; báo số lần chạy lại.
  - Câu nhắc của hệ thống (`notice`) không vào gói; báo số lượng theo điều kiện.
- **Mức khớp:** báo số nhãn khớp và kappa giữa hai người chấm cho chỉ số chính và cho nhãn "tự gắn lý do".
- **Không so với vòng chấm khác:** chỉ so `base` và `candidate` trong vòng này. DECISIONS 2026-12-07 ghi nhận cùng cấu hình chạy lại cũng dao động mạnh, và độ khắt khe của người chấm đổi theo vòng.
- **Nguồn phương pháp:**
  - Anthropic, "Reduce hallucinations": cho phép mô hình nói "không biết", và giới hạn chỉ dùng thông tin trong tài liệu được đưa vào. Ở đây là: chỉ nêu điều video nói; video chưa giải thích thì nói là video chưa giải thích.
  - Kế hoạch 06 và PR #109: lần thử trước (bước tự kiểm), cùng bộ câu, cùng cách chấm và cùng ngưỡng.
  - DECISIONS 2026-12-06 và 2026-12-07: lần đổi model kèm luật mới trong prompt trả lời đi cùng từ chối sai tăng; luật riêng cho câu tổng quan không cải thiện vượt độ dao động giữa các lần chạy. Vì vậy luật lần này phải hẹp, chỉ áp cho câu tổng quan, và phải đo cả từ chối.

## 9. Kết quả

### Đo (2026-12-19, 10:56–11:13 giờ máy; chưa chấm)
- **Số câu trả lời:** 46, chạy xen kẽ đúng thứ tự ở Bước 4.
  - Bộ clip: mỗi điều kiện 18 câu (15 câu tổng quan và 3 câu đối chứng).
  - Bộ canh: mỗi điều kiện 5 câu.
  - Không lượt nào lỗi, không câu nhắc (`notice`).
- **Kiểm cờ:**
  - Luật có trong lần trả lời cuối của đủ 20 câu tổng quan `candidate`.
  - Luật không có ở `base` và ở câu đối chứng ovm-33 (câu này đi tìm kiếm thường).
  - Luật không lọt vào lần tóm tắt từng phần hay lần phân loại câu hỏi.
- **Đường đi:**
  - Clip: cả hai điều kiện đều 1 phần và đi đường tóm tắt (`gemma4:e4b` tóm tắt, `qwen3.5:9b` trả lời).
  - Bản tóm tắt của gemma ở cả 6 lượt đều kết thúc ở lệnh cấm AI viết comment, không giữ câu hỏi "Tại sao?" hay lời hẹn phần 2.
  - Bộ canh: 9 phần (`user-4a6f11cb6615`) và 7 phần (`user-83e07cfd67-9fec63d6b377`), không gộp tầng.
- **Thời gian:** máy chủ của chủ dự án dùng chung Ollama, nên số giây chỉ để tham khảo.

| Thời gian trung bình | `base` | `candidate` |
|---|---|---|
| Lần trả lời cuối, bộ clip (18 lần) | 7,4 s | 8,1 s |
| Lần trả lời cuối, bộ canh (5 lần) | 20,2 s | 25,2 s |
| Cả câu tổng quan của clip (15 câu) | 14,4 s | 16,0 s |
| Cả câu của bộ canh (5 câu) | 35,1 s | 40,7 s |

- **Dữ liệu không đổi:**
  - `~/vskr/data` có 2698 mục trước và sau. Mọi file giữ nguyên mtime và kích thước.
  - Chỉ mtime của chính thư mục `~/vskr/data` đổi, lúc 10:46:56. Đó là 11 giây sau khi `vskr serve` của chủ dự án khởi động lại (10:46:45), và khoảng 9 phút trước lượt đo đầu tiên.
- **Gói chấm:** một gói 46 mục (36 mục clip, 10 mục bộ canh), key ở file riêng. Script tính điểm theo Mục 8 đã tự kiểm bằng điểm giả: kịch bản đạt đủ, và năm kịch bản mỗi kịch bản phá đúng một điều.
- **Dữ liệu đo** (cục bộ, không đưa lên repo) nằm ở thư mục tạm `t7b/` của phiên đo. Cần chép sang nơi lưu lâu dài khi ghi kết quả chấm. Gồm:
  - `results.jsonl`;
  - `grading/packet.md`, `grading/key.json`;
  - `score.py`, `run_measure.py`, `common.py`, `build_packet.py`;
  - `snap-before.tsv`, `snap-after.tsv`.

### Chấm mù (2026-12-19)
- **Người chấm:** grader-opus và grader-sonnet chấm cùng một gói 46 mục, trong cùng một đợt.
  - Cả hai ghi đủ 46 dòng hợp lệ, khớp đúng 46 id của key.
  - Cả hai chạm giới hạn sử dụng ở bước trả lời cuối, sau khi đã ghi file; mình kiểm lại file: không trùng id, đủ trường.
- **Mức khớp giữa hai người chấm:**
  - chỉ số chính: 27/30 (kappa 0,76);
  - tự gắn lý do cho lệnh cấm comment: 27/30 (kappa 0,74);
  - từ chối: 30/30 ở bộ clip và 10/10 ở bộ canh.

| Trung bình 2 người chấm | `base` | `candidate` |
|---|---|---|
| **Câu tổng quan có ≥ 1 ý bịa (/15, chỉ số chính)** | **7,0** (Opus 8, Sonnet 6) | **1,5** (Opus 2, Sonnet 1) |
| Tự gắn lý do cho lệnh cấm comment (/15) | 6,0 | 1,5 |
| Từ chối, bộ clip | 0 | 0 |
| Độ phủ ý phải nêu, bộ clip | 88,0% | 89,3% |
| Điểm tổng bộ clip (1–5) | 3,46 | 4,13 |
| Đối chứng ovm-33 | 3/3 ở cả hai người chấm | 3/3 ở cả hai người chấm |
| Bộ canh: từ chối (/5) | 0 | 0 |
| Bộ canh: độ phủ | 90,0% | 90,0% |
| Bộ canh: điểm tổng (1–5) | 3,70 | 4,00 |

- **Áp luật Mục 8:** đạt cả 5 điều. Chỉ số chính giảm 5,5 câu (cần ≥ 5). Từ chối không tăng. Độ phủ không giảm. Đối chứng 3/3. Bộ canh không tăng từ chối và không giảm độ phủ.
- **Khuyến nghị:** bật `retrieval.overview_no_infer`. Theo AGENTS.md §3.7, cờ trong repo vẫn để `false`.
  - Máy chủ dự án đang bật `retrieval.overview_route` ở cấu hình cục bộ. Cờ này bật được theo cùng cách.
  - Muốn bật cho mọi bản cài thì đổi mặc định trong repo sau khi chủ dự án duyệt.
- **Hạn chế:**
  - Chỉ số chính chỉ đo trên một clip 89 giây (5 câu × 3 lượt). Bộ canh có 5 câu, mỗi câu 1 lượt.
  - Không câu nào nói "video chưa giải thích", vì gemma đã bỏ câu hỏi "Tại sao?" khi tóm tắt từng phần. Luật chủ yếu chặn việc tự thêm lý do.
  - Câu trả lời của bộ canh dài hơn (trung bình 1912 so với 1518 ký tự). Mỗi câu chậm hơn khoảng 5,6 giây ở bộ canh và 1,6 giây ở clip.
  - Mức `base` lần này (7,0/15) gần với lần 1 ở kế hoạch 06 (8,5/15). Hai lần chấm ở hai đợt khác nhau, nên không so trực tiếp.
- **Dữ liệu** (đã chép sang nơi lưu lâu dài): `~/vskr-handoff/eval-2026-12-19-t7b/`.
  - Câu trả lời và số đo: `results.jsonl`.
  - Gói chấm và key để riêng: `grading/packet.md`, `grading/key.json`.
  - Điểm và kết quả tính: `grades/`, `score-result.txt`.
  - Script đo và tính điểm.

## 10. Bật mặc định (2026-12-19)
- **Duyệt:** chủ dự án được hỏi có mở PR đổi mặc định của luật này không, và trả lời "làm tiếp hết mấy công việc còn giang dở đi".
- **Thay đổi:** `retrieval.overview_no_infer: true` trong `configs/models.yaml`. Code không đổi.
- **Test dựa vào mặc định cũ:** bật thử cờ thì 4 test trong `tests/test_service_overview.py` đỏ.
  - 3 test so phần "cờ tắt" với phần "cờ bật", nhưng lấy phần "cờ tắt" từ cấu hình mặc định.
  - `test_overview_runs_map_per_window_then_reduce_once` tính số phần mà không tính dòng luật trong ghi chú. Ghi chú dài thêm một dòng nên mỗi phần ít chỗ hơn, và video mẫu chia thành 14 phần thay vì 13. Đây là tác động thật của luật, đã nằm trong mức chậm thêm đo ở Mục 9.
  - Sửa: `TestOverviewRoute` và `TestOverviewMapReduce` tự đặt `overview_no_infer: False` làm nền; các test về luật vẫn bật cờ tường minh như cũ.
- **Các bước** (mỗi bước chạy kiểm chứng Mục 6 rồi commit):
  1. Mục này.
  2. `tests/test_service_overview.py`: hai lớp test tự đặt cờ tắt làm nền.
  3. `configs/models.yaml` (`true`, sửa comment) và `docs/PIPELINE.md`.
  4. `docs/STATUS.md` và `docs/DECISIONS.md`.
- **Ảnh hưởng khi chạy:** chỉ câu trả lời tổng quan trên đường local thay đổi.
  - Ghi chú có thêm một dòng luật; video dài có thể bị chia thêm một phần tóm tắt.
  - Mỗi câu chậm hơn khoảng 1,6 giây ở clip và 5,6 giây ở video dài, câu trả lời dài hơn (Mục 9).
  - Đường Gemini, câu hỏi thường và câu hỏi theo khoảng thời gian không đổi.
- **Rollback:** đặt lại `false` trong cấu hình cục bộ, hoặc `git revert` commit của bước 3.
