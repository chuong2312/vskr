# Trạng thái dự án (cập nhật 2026-12-19)

## Đang làm dở (đọc trước khi bắt đầu phiên mới)
**Việc hiện tại (2026-12-19, tối): gộp #114–#117 (bật luật chống bịa, kế hoạch 10, giao diện T5, kế hoạch 09).** Chủ dự án giao "làm tiếp hết mấy công việc còn giang dở đi". Ba agent làm song song kế hoạch 09, 10, 11 trong worktree riêng. Claude soát từng nhánh, sửa lỗi tìm thấy, thử gộp chung rồi mở PR. Chủ dự án gộp cả 4 lúc 10:25 UTC (`main` `2386af6`, CI xanh).
1. **#114 bật `retrieval.overview_no_infer` mặc định (kế hoạch 08 §10).**
   - Câu tổng quan có ý bịa giảm 7,0 → 1,5/15, không tăng từ chối (số đo ở dòng T7 bên dưới).
   - Đổi lại, mỗi câu chậm thêm khoảng 1,6–5,6 giây, và video dài có thể bị chia thêm một phần tóm tắt.
   - Hai lớp test trong `tests/test_service_overview.py` ghim cờ `false` để giữ mốc so sánh.
   - Muốn tắt: đặt `overview_no_infer: false` hoặc biến `VSKR__RETRIEVAL__OVERVIEW_NO_INFER=false`.
2. **#115 việc để sau của kế hoạch 07 (kế hoạch 10).**
   - `vskr chapters` chỉ gửi Gemini khi `shareable_outside(meta, chunk_owner)` đạt. Chủ ghi trên đoạn đọc từ `index/chunks.json` theo mã của video đang xử lý, nên meta cũ thiếu trường `video_id` cũng được xét. Trước đây lệnh này chỉ xét meta.
   - Trang duyệt admin đọc chủ bằng `owner_of`. Meta thiếu `visibility` giờ hiện `private` giống `is_visible` (trước hiện `public` nếu meta thiếu cả chủ).
   - Dữ liệu thật không có trường hợp nào bị ảnh hưởng (kế hoạch 07 §8: D1 = 0).
3. **#116 giao diện T5 và mục #21 (kế hoạch 11).**
   - Người học: khi `/api/ask` trả 503 kèm `Retry-After` 1–30 giây, app hiện "Đang chờ máy xử lý video…" và tự gửi lại đúng 1 lần.
     - Gửi câu khác hoặc đổi hội thoại trong lúc chờ thì huỷ lần gửi lại, lượt cũ hiện lại lời báo bận của server.
     - Lần tự gửi lại vẫn 503, thiếu header hoặc `Retry-After` quá 30 giây: dùng đếm ngược và nút "Thử lại" như cũ.
   - Admin: thẻ GPU ở Tổng quan hiện "Đang chờ GPU: N câu hỏi · M bước nền". `adminFetch` nối "Thử lại sau N giây." vào lỗi 429/503, dùng chung `retryAfterSeconds` của `web/shared/api.js`.
   - PWA `v39 → v40`, `chat-shell-r22 → r23`. Test Node mới `tests/web/test_retry_after.cjs` chạy trong CI.
   - Chưa kiểm trên trình duyệt thật. T5b (chọn `limits.ask_gpu_wait_s`) còn mở, xem dòng T5 bên dưới.
4. **#117 chuỗi nhà cung cấp LLM phụ cho Gemini (kế hoạch 09), tắt mặc định.**
   - Khi Gemini lỗi, hết lượt hoặc chưa sẵn sàng, `llm/fallback.py` thử Groq (`openai/gpt-oss-120b`) rồi OpenRouter (`openai/gpt-oss-120b:free`) qua API tương thích OpenAI. Hết mọi bên thì giữ câu trả lời của Ollama.
   - Cờ chung `llm_fallback.enabled` và cờ của từng bên đều `false`.
   - Mỗi nhà cung cấp đúng một khoá (`GROQ_API_KEY`, `OPENROUTER_API_KEY` trong `.env`). Không xoay vòng nhiều khoá hay nhiều project của cùng một bên: Google APIs ToS 2(d) cấm lách giới hạn, còn OpenRouter ghi rõ thêm khoá không tăng hạn mức.
   - Riêng tư như Gemini: chỉ gửi nguồn qua được `shareable_outside`, khách không kích hoạt.
   - Hiển thị: người học chỉ thấy "dịch vụ AI ngoài máy"; admin thấy tên bên và model. `vskr doctor` có dòng "LLM phụ", chỉ báo có hay chưa có khoá.
   - Thời gian nghỉ của từng bên:
     - 429: theo `Retry-After`;
     - hết lượt trong ngày hoặc 401/402/403: tới nửa đêm;
     - 5xx hoặc quá thời gian chờ: `cooldown_error_s`.
   - Giới hạn đã biết: cooldown chỉ lưu trong bộ nhớ, không cache phản hồi của bên phụ, lỗi 400/404 không cho nghỉ.
   - Khi cờ tắt, đường Gemini chạy y như cũ. Khác biệt duy nhất: payload của admin có thêm `answered_model`.
5. **Kiểm chứng.**
   - Trước khi gộp, đã thử gộp chung 4 nhánh lên `fa36870` trong một cây tạm: 1262 test OK (1228 + 34 test mới), 7 lệnh kiểm JS và test Node mới đều exit 0.
   - Đã mô phỏng `git pull --autostash` với `configs/models.yaml` sửa cục bộ của máy chủ dự án: không xung đột.
   - Sau khi gộp, CI trên `main` xanh.
   - Khi soát tích hợp đã sửa 2 lỗi và 1 test luôn đúng (chi tiết trong mô tả các PR):
     - #115: meta thiếu `video_id` lọt qua cổng chặn;
     - #116: lượt chờ treo mãi "Đang chờ…" khi lần gửi lại bị huỷ;
     - #116: test "chỉ tự gửi lại 1 lần" so một giá trị với chính nó.
6. **Máy chủ dự án:** đã kéo `main` `2386af6` bằng `git pull --autostash` (10:26 UTC) rồi khởi động lại `vskr serve`. Cấu hình sửa cục bộ giữ nguyên, nên code của #114–#117 đã có hiệu lực.
7. **Chờ chủ dự án:**
   - Xem giao diện của #116 trên trình duyệt: thẻ GPU ở Tổng quan (admin), câu "Đang chờ máy xử lý video…", và nút "Thử lại" khi lần tự gửi lại vẫn gặp máy bận.
   - Muốn bật kế hoạch 09 thì làm theo thứ tự:
     - tạo khoá Groq và OpenRouter trong `.env`;
     - tắt cài đặt cho phép định tuyến tới bên có thể huấn luyện của OpenRouter;
     - kiểm model `openai/gpt-oss-120b:free` còn tồn tại;
     - đo mù theo §5 của kế hoạch (luật đặt trước), rồi mới bật từng bên.
   - Cân nhắc thêm `node tests/web/test_retry_after.cjs` vào lệnh kiểm JS ở `AGENTS.md` §2. CI đã chạy lệnh này; agent không tự sửa `AGENTS.md`.
   - Duyệt xoá 10 worktree (kèm nhánh cục bộ) trong `.agents/worktrees/` và 10 nhánh trên GitHub của #108–#117, cùng nhánh của PR tài liệu này (đều đã gộp).
8. **Còn lại:**
   - `python-multipart` 0.0.37 từ 2026-12-25;
   - T5b, T6, T8 bên dưới;
   - các mục dễ bảo trì #17–#24, làm khi chạm tới file (#17 đã làm một phần ở PR #112, #21 xong ở PR #116).

**Việc trước (2026-12-19, chiều): gộp kế hoạch 02, T7 lần 2 và #16; bật luật chống bịa mặc định.** Chủ dự án bảo làm tiếp ("tiếp tục làm đi", rồi "làm tiếp hết mấy công việc còn giang dở đi") theo khuyến nghị được cộng đồng đồng thuận; agent mở PR, chủ dự án tự gộp. #108 và #109 gộp 2026-12-18 (17:40 và 17:45 UTC); #110 và #111 gộp 2026-12-19 lúc 09:39 UTC; #112 và #113 gộp lúc 09:52 UTC (`main` `fa36870`).
1. **Kế hoạch 02, Gemini đọc trọn video khi tóm tắt (PR #110, đã gộp; `docs/plans/02-gemini-overview-full-context.md`).** Tóm tắt cả video có ngân sách và thời gian chờ riêng (`gemini.overview_num_ctx`, `gemini.overview_timeout_s: 180`). Ghi chú gửi Gemini chỉ nói "toàn bộ bài giảng" khi mọi đoạn thật sự vừa ngân sách.
   - Đo thật 2026-12-19: 4 lần gọi Gemini trên video công khai 99 phút, xen kẽ 32768 và 180000, chấm mù Opus + Sonnet. 180000 gửi trọn video (98.799 token thật, khoảng 58 giây); không lần nào bị báo hết lượt.
   - Độ phủ ý chính 0,90 → 1,00, điểm tổng 3,75 → 5,0. Luật đặt trước cần độ phủ tăng ≥ 15 điểm, đo được +10, nên **giữ `overview_num_ctx: 32768`** (DECISIONS 2026-12-19). Ngưỡng này không thể đạt vì mức gốc đã 0,90; lần sau đặt ngưỡng phải tính trần.
   - Một lượt 32768 mất 86 giây, quá `gemini.timeout_s` chung (60 giây), nên cần thời gian chờ riêng.
   - Người chấm chỉ có lời giảng báo 4 ý "không có trong nguồn"; dò lại thì cả 4 đều có trên slide.
   - Cờ `gemini.enabled` và `gemini.overview` vẫn tắt. Dữ liệu đo ở `~/vskr-handoff/eval-2026-12-19-gemini-overview/` (ngoài repo).
2. **T7 lần 2, luật hẹp "không tự thêm lý do" (kế hoạch 08, PR #111, đã gộp).** Cờ `retrieval.overview_no_infer` thêm một dòng luật vào câu trả lời tổng quan trên đường local. Đạt cả 5 điều của luật đặt trước; số đo ở dòng T7 bên dưới. **Bật mặc định từ 2026-12-19** (chủ dự án duyệt; kế hoạch 08 §10). Đổi lại, mỗi câu tổng quan chậm thêm khoảng 1,6–5,6 giây.
3. **#16 gom luật chủ sở hữu/quyền xem về một chỗ (kế hoạch 07, PR #112, đã gộp).**
   - Mọi chỗ xét chủ và quyền xem gọi chung `access/visibility.py` (`owner_of`, `owned_by`, `is_visible`, `shareable_outside(meta, chunk_owner)`).
   - Bỏ luật "meta thiếu chủ thì mượn chủ của đoạn" khi xét quyền xem. D1–D3 thu hẹp quyền xem với dữ liệu cũ; D4 cho chủ dạng `u:<id>` xoá hoặc đổi quyền xem nội dung của mình. Đường gửi Gemini không nới.
   - Dữ liệu thật (lệnh chỉ đọc ở §8 của kế hoạch): D1 = D2 = D3 = D4 = 0, nên người dùng không thấy khác.
   - 1228 test OK (thêm 25) trên nền `1b531df`, tức chạy chung với #110 và #111; CI xanh. Soát bảo mật độc lập: không thấy lỗi.
   - Việc để sau (đã làm ở kế hoạch 10, PR #115): `pipeline/chapters.py:270` (`vskr chapters` gửi Gemini mà chưa xét chủ ghi trên đoạn), `api/admin.py:49,53,80` (đọc chủ viết tay để hiển thị).
4. **Để code mới có hiệu lực:** `~/vskr` còn ở `7021d28`, có cấu hình cục bộ chưa commit trong `configs/models.yaml`. Các PR mới cũng sửa file này nên `git pull` thường sẽ dừng; dùng `git pull --autostash` (đã thử gộp ba bên file này: không xung đột), rồi khởi động lại `vskr serve`. Đã làm lúc 10:26 UTC, sau khi gộp #114–#117 (khối ở trên).
5. **Chờ chủ dự án và việc còn lại:** chuyển lên khối "Việc hiện tại (2026-12-19, tối)" ở trên. Kế hoạch 09 đã làm ở PR #117.

**Việc trước (2026-12-18, khuya): chốt các việc còn lại theo khuyến nghị được cộng đồng đồng thuận.** Chủ dự án giao: "mọi người đề xuất như nào thì bạn làm như thế". Thứ tự: sửa lỗi trước khi làm tính năng mới (Joel Test, mục 5); dọn code khi chạm tới chứ không mở đợt dọn riêng (Fowler, "Opportunistic Refactoring").
1. **PR bảo mật** (nhánh `fix/security-7-8-9`, kế hoạch `docs/plans/05-security-7-8-9-2026-12-18.md`): đóng SECURITY-REVIEW #7, #8, #9.
   - #7: người học nạp URL cũng cần `VSKR_EGRESS_FIREWALL_CONFIRMED=true` như khách (OWASP SSRF: phòng thủ cả hai lớp); chủ dự án có thể chấp nhận rủi ro bằng `ingest.learner_url_ingest_without_firewall: true`. **Sau khi gộp, người học không dán được link YouTube** cho tới khi bật tường lửa (`sudo bash scripts/ops/egress-firewall.sh apply`, kiểm bằng `vskr doctor --egress`, rồi đặt biến xác nhận) hoặc bật khoá trên; upload file vẫn chạy.
   - #8: giới hạn đọc tài liệu `ingest.document_limits` (PDF 2000 trang, 10 triệu ký tự, DOCX 5000 thành phần / 64 MiB mỗi thành phần / 256 MiB cả tệp; chưa đo trên file thật); người học thấy lý do khi bị từ chối.
   - #9: `vskr backup --include-env` từ chối đích không giữ được quyền 0600 (ổ `/mnt/*` chưa bật `metadata`).
2. **T7** (giảm bịa trong tóm tắt clip ngắn): đã đo 2026-12-19. Bước kiểm bản nháp không đạt luật đặt trước (8,5 → 8,0/15 câu có ý bịa, cần giảm ≥ 5) nên không gộp code; T7 còn mở. Kết quả ở kế hoạch 06 (PR #109) và ở dòng T7 bên dưới.
3. **Cất nhánh cũ** (DECISIONS 2026-12-18): 9 nhánh còn commit riêng hoặc việc dở được cất thành tag `archive/<tên nhánh>` rồi xoá nhánh và worktree: `chore/codebase-cleanup` (không gộp), `docs/sync-rounds-1-2-3`, `feat/senocr-eval`, `worktree-agent-a58f73e1b9188b379`, `feat/overview-summary-tree`, `feat/prompt-grounding`, `fix/term-questions`, `feat/contextual-hyde`, `feat/answer-verify`. Ba nhánh có việc chưa commit (`feat/senocr-eval`, `feat/overview-summary-tree`, `fix/term-questions`) được commit "wip" trước khi gắn tag. Hai nhánh cuối cũng được cất thành tag trên GitHub. Khôi phục: `git checkout -b <nhánh> archive/<nhánh>`.
4. **`python-multipart` 0.0.37:** nâng từ 2026-12-25 (chờ 7 ngày sau ngày phát hành theo hướng dẫn "cooldown" của Dependabot/Datadog), chạy lại test upload.
5. **Để sau:** #16 gom luật chủ sở hữu/quyền xem về một chỗ (OWASP khuyên tập trung kiểm tra quyền), T5, T6, T8 bên dưới, và kế hoạch 02 (cần chủ dự án cho phép gọi Gemini thật). Các mục dễ bảo trì #17–#24 làm khi chạm tới file đó.

**Việc trước (2026-12-18, tối): đưa các nhánh còn lại lên PR, nâng thư viện, dọn repo — đã gộp.** Kế hoạch `docs/plans/04-merge-upgrade-cleanup-2026-12-18.md` (ở PR #106). Chủ dự án duyệt: "Oke bạn tự chia công việc và tự làm đến hết công việc này đi nhá, đừng hỏi mình". Agent không tự gộp PR (bộ phân loại an toàn chặn; `AGENTS.md` §3.6); chủ dự án đã gộp cả 3 PR dưới đây theo đúng thứ tự #105 → #107 → #106 ngày 2026-12-18 lúc 16:36–16:37 UTC (`main` `1be8bc7`).
1. **#105** `docs/pipeline-api-contract`: `AGENTS.md`, `GEMINI.md`, `.agents/rules/`, `.agents/hooks.json`, `docs/PIPELINE.md`, `docs/API_CONTRACT.md`, `docs/plans/_TEMPLATE.md`, `scripts/verify_edit.py` (Antigravity viết 2026-12-18). Review độc lập tìm 4 chỗ cần sửa (luật `innerHTML` trái code thật, thiếu giới hạn body 1 MiB của #104, trỏ tới file bị `.gitignore` chặn) và vài chỗ nhỏ; đã sửa. CI xanh.
2. **#107** `feat/structured-overview-gemini`: tóm tắt tổng quan có cấu trúc + Gemini Overview (khối bên dưới); đã gộp `main` vào nhánh.
3. **#106** `chore/libs-2026-12-18`: `yt-dlp` 2026.12.12, `yt-dlp-ejs` 0.9.0, `av` 18.1.1; file khoá khớp `.venv` (thêm `pydantic` 2.14.3, `pydantic-core` 2.50.4, `pycryptodomex` 3.24.2, `threadpoolctl` 3.8.0). `.venv` trên máy đã cài các bản này.
   - Lấy metadata (không tải) video công khai `OUlLQK_gN8k` qua đường code `pipeline/ingest.py` được 49 định dạng; bản cũ hỏng ở bước giải thử thách JS (ghi nhận 2026-12-14).
   - `faster_whisper.audio.decode_audio` chạy được qua `av` 18.1.1. Chưa chạy ASR thật trên GPU.
- `~/vskr` đã chuyển về `main` và tiến lên `1be8bc7` (giữ 3 cờ T2 chưa commit). Cần khởi động lại `vskr serve` để code của #104–#107 có hiệu lực.
- Dọn repo: xoá 61 worktree (43 cái trong thư mục tạm của các phiên cũ), 68 nhánh cục bộ và 53 nhánh trên GitHub. Mỗi mục đều đã kiểm: không có file chưa commit, nội dung đã nằm trong `main` (là tổ tiên, hoặc `git cherry` toàn dấu `-`). Danh sách ref kèm SHA trước khi dọn lưu ngoài repo ở `~/vskr-handoff/refs-before-cleanup-2026-12-18.txt`. Giữ lại vì còn commit riêng hoặc file làm dở: `chore/codebase-cleanup`, `docs/sync-rounds-1-2-3`, `feat/answer-verify`, `feat/contextual-hyde`, `feat/prompt-grounding`, `worktree-agent-a58f73e1b9188b379` (kiểm chi tiết, kết quả âm), `feat/overview-summary-tree` và `fix/term-questions` (có thay đổi chưa commit), `feat/senocr-eval` (2 file chưa commit), và worktree Antigravity của Gemini.
- Việc còn lại chuyển lên khối "Việc trước (2026-12-18, khuya)" ở trên.

**Tóm tắt tổng quan có cấu trúc + tóm tắt cả video qua Gemini (PR #107, đã gộp 2026-12-18, nhánh `feat/structured-overview-gemini`, kế hoạch `docs/plans/01-structured-overview-gemini.md`).**
- **Bước 1–3 (Gemini trên Antigravity làm, hết quota ở bước 4):**
  - `b85d7a5`: `qa._escape_prompt_text` escape `&`, `<`, `>` nhưng giữ `'`/`"` (hết `&#x27;`/`&quot;` trong câu SQL/code gửi LLM); `build_time_note(..., overview=True)` yêu cầu bản tóm tắt Markdown (mở đầu, các phần `###`, thuật ngữ/lệnh, trích dẫn `[1]`, `[2]` riêng lẻ); `time_range.MAP_SYSTEM_PROMPT` ưu tiên chữ trên màn hình khi lời giảng nhận dạng sai âm, `PROMPT_VERSION` 1 → 2; thêm `time_range.group_overview_hits`.
  - `f08fa29`: test cho bước 1. `019bcd5`: `router.CANONICAL_OVERVIEW_QUESTION`, `router.overview_allowed`, `ask_gemini(note=, max_output_tokens=)`; cờ mới `gemini.overview: false`, `overview_roles`, `overview_max_sources: 24`, `overview_max_output_tokens: 4096`.
- **Bước 4–5 (Claude làm tiếp 2026-12-18):**
  - `15fab59`: `Service._overview_by_gemini` — câu tổng quan trên video mà mọi đoạn qua `visibility.shareable_outside` thì gom đoạn, hỏi Gemini một lần bằng câu hỏi chuẩn (không gửi chữ người hỏi gõ), chạy trước khi chặn `time_max_windows` và không giữ khoá GPU; cờ tắt/không công khai/hết lượt/lỗi thì quay về map-reduce local (đường local cũng nhận ghi chú có cấu trúc).
  - `cd0e444`: sửa dữ liệu giả của test bộ đệm đĩa (`tests/test_service_time.py`): cụm đổi transcript dài 14 ký tự thay vì 13 như comment ghi; prompt map dài hơn làm lộ lỗi này.
  - `7b5da12`: test service + router cho đường Gemini Overview.
- **Review độc lập (agent khác, 2026-12-18):** không có lỗi chặn gộp. Thử 3 đột biến (bỏ kiểm `shareable_outside`, trả lại `quote=True`, bỏ kiểm vai trò) thì test bắt cả 3. Không có XSS: đổi escape chỉ ở prompt gửi LLM, còn web người học hiển thị bằng `textContent`, trang admin qua `esc()`.
  - Đã sửa theo review: `71979cb` cho `gemini.overview_roles` mặc định `[admin, user]` (bỏ `guest`, khớp luật "khách không kích hoạt Gemini"; muốn cho khách thì thêm `guest`); `70b0580` cập nhật kế hoạch 01 và thêm bản nháp kế hoạch 02.
  - Rủi ro còn lại (cờ đang tắt nên chưa ảnh hưởng): khi Gemini trả lời thì không áp giới hạn `time_max_windows`; phản hồi bị cắt (`MAX_TOKENS`) không vào cache nên mỗi lần hỏi lại tốn 1 lượt `daily_budget`; Gemini lỗi chậm thì phải chờ tới `gemini.timeout_s` rồi mới chạy local; chưa có test cho trường hợp Gemini trả `truncated`/`no_citation` trên đường tổng quan.
- **Kiểm chứng:** bộ test đầy đủ trên nhánh đã gộp `main` (code `main` + #105 + nhánh này, thư viện mới của #106 trong `.venv`): `Ran 1175 tests ... OK` (`main` có 1160 test; nhánh thêm 15); 7 lệnh kiểm JS xanh.
- **Chưa đo thực nghiệm** (chưa chấm mù chất lượng tóm tắt, chưa gọi Gemini thật); cờ `gemini.overview` vẫn tắt. `PROMPT_VERSION` 2 làm các bản tóm tắt lá cũ trong `summary_cache.sqlite3` được tạo lại ở lần hỏi map-reduce kế tiếp; chỉ mục không đổi.
- **Lưu ý trước khi bật cờ:** `gemini.num_ctx: 32768` (~65k ký tự) nên video dài bị `qa._pack_extract` rút gọn từng phần gộp, trong khi ghi chú gửi Gemini nói các nguồn là toàn bộ bài giảng — cần đo trên video dài nhất. Đã xử lý ở kế hoạch 02 (PR #110, 2026-12-19): ghi chú chỉ nói toàn bộ bài giảng khi mọi đoạn vừa ngân sách, và đã đo trên video dài nhất (khối "Việc hiện tại (2026-12-19)").

**Việc trước (2026-12-18, chiều): rà soát toàn dự án và sửa các lỗi đã kiểm chứng.** Nhánh `fix/review-bugs-2026-12-18` (tách từ `main` `6eab410`), PR #104 đã gộp (2026-12-18). Ba worktree/nhánh agent đã xoá sau khi gộp bằng cherry-pick (chủ dự án duyệt). Kế hoạch: `docs/plans/03-review-bugfixes-2026-12-18.md`. Chủ dự án duyệt: "Chia agent ra mà tự làm tự test, làm mấy cái bạn phát hiện lỗi trước, rồi dừng lại."
- Ba agent sửa song song trong ba worktree (`fix/index-reload`, `fix/ingest-private-login`, `fix/request-limits`), rồi gộp bằng cherry-pick. Mỗi lỗi có test hồi quy, đã thấy fail trên code cũ trước khi sửa.
- **Đã sửa:**
  - Nạp lại chỉ mục bị lỗi không còn báo thành công: job nạp chuyển sang lỗi; route xoá trả `reload_warning`; `POST /api/reload` trả 500 và audit ghi `error` (`api/handlers/runtime.py`, `jobs.py`, `library.py`, `api/admin.py`).
  - Server khởi động thì tự khôi phục `index/` nếu tiến trình chết giữa hai lần thay thư mục chỉ mục (`jobs._recover_index_dir`, gọi trong `restore_jobs`).
  - Nội dung của người học/khách ghi `private` kèm chủ ngay lần ghi `meta.json` đầu tiên (`pipeline/ingest.py`, `pipeline/documents.py`).
  - Đăng nhập admin thiếu tên đăng nhập trả 422 thay vì 500.
  - Giới hạn body 1 MiB cho mọi route không phải upload (khoá mới `limits.max_json_body_bytes`); middleware chỉ tra phiên cho ba route upload.
  - DB tài khoản chỉ chạy khối tạo bảng/migration một lần (`PRAGMA user_version`); `last_seen` của phiên người học ghi tối đa 60 giây một lần.
  - CI kiểm cú pháp đủ 7 file JS (trước đó chỉ `web/admin/admin.js`).
- **Kiểm chứng:** bộ test đầy đủ `Ran 1160 tests ... OK` (`main` có 1129 test; thêm 31 test mới), 7 lệnh kiểm JS xanh. Chưa đo tốc độ trước–sau của thay đổi middleware/DB; chưa chạy thử trên server thật.
- **Chưa làm (chờ chủ dự án):**
  - Nâng `yt-dlp` 2026.12.12 + `yt-dlp-ejs` 0.9.0 + `av` 18.1.1: làm ở PR #106 (2026-12-18, tối).
  - SECURITY-REVIEW #7 (người học nạp URL không qua cổng tường lửa): cần chủ dự án quyết.
  - SECURITY-REVIEW #8, #9: chưa kiểm chứng tác động.
  - Các mục dễ bảo trì của báo cáo rà soát (luật chủ sở hữu bị chép nhiều nơi, code chết, số mặc định cài cứng trong code, `Service.ask` quá dài).

**Việc trước (2026-12-15 → 2026-12-16): đã gộp xong loạt PR #92–#101 vào `main` (`b658988`); chuyển sang danh sách việc tồn đọng T2–T8.**
- **Đã gộp (2026-12-14 → 2026-12-15):**
  - `#92`–`#95`: hoàn tất gói giao diện xanh trời–trắng và kiểm duyệt/thư viện (xem mục "Việc trước (2026-12-14, phiên chiều)" bên dưới).
  - `#96`: yt-dlp dùng `node`/`deno` (`ingest.js_runtimes: [deno, node]`, `remote_components = []`), giải thích tiếng Việt khi YouTube chặn tải; PWA v38/r21.
  - `#97`: thay dữ liệu giống thật trong test bằng dữ liệu giả.
  - `#98`: lệnh `vskr backup` (`--verify`, `--keep`, `--include-env`, `--force`) sao lưu an toàn khi máy chủ đang chạy; `vskr doctor` hiện lần sao lưu cuối (lệnh mới, không tự chạy).
  - `#99`: cache vector nhúng theo nội dung (`vector_cache.npz`), thêm video chỉ nhúng đoạn mới — đo trên bản sao: `364,7 s → 5,6 s`. Cờ `embedding.cache: false` (mặc định tắt).
  - `#100`: khoá GPU có ưu tiên (`PriorityGpuLock`, `api/handlers/gpu_lock.py`), câu hỏi xếp trước bước job; chạy ngay với `limits.ask_gpu_wait_s: 10`, `limits.gpu_interactive_burst: 5`; `/api/admin/status` thêm `gpu_waiting: {interactive, batch}`.
  - `#101`: định tuyến câu hỏi tổng quan sang đường tóm tắt cả video (chuỗi `intent: "overview"` → luật không dấu → cổng cosine `0.52` → LLM một từ `TONGQUAN`/`CUTHE`). Cờ `retrieval.overview_route: false` (mặc định tắt).
    - Nhận diện trên bộ held-out 86 câu (đã dùng **3 lần**, không đưa cho người chỉnh code): 36/38 câu tổng quan 1 video, 7/8 câu thư viện, 1/40 câu cụ thể bị nhận nhầm; trên 229 câu bộ chính nhận nhầm 1 câu.
    - Chất lượng trả lời (chấm mù Opus và Sonnet trên 3 video, 51 lượt mỗi bên): cờ tắt 0/51 đạt tốt (27 từ chối) → cờ bật 39–41/51 đạt tốt (0 từ chối), nêu ý phải nhắc 36% → 92%, điểm TB 2,2 → 4,0.
    - Dữ liệu đo (câu hỏi, dàn ý `ref-*.md`, held-out, script đo và kết quả chấm) lưu ngoài repo ở `~/vskr-handoff/eval-2026-12-15/`.
- **Danh sách việc tiếp theo (theo thứ tự ưu tiên):**
  - **T1 (hoàn tất ở PR tài liệu này):** cập nhật `docs/STATUS.md` và thêm 3 quyết định (#99, #100, #101) vào `docs/DECISIONS.md`.
  - **T2 (chủ dự án tự quyết):** cân nhắc bật `embedding.cache: true`, `retrieval.overview_route: true` và `retrieval.time_summary_disk_cache: true` trong `configs/models.yaml` rồi tự khởi động lại `vskr serve`.
  - **T3 (4c) — đã bỏ (2026-12-18, chủ dự án quyết định):** không tóm tắt sẵn cả video lúc nạp (bước nạp đã nặng GPU, đổi prompt tóm tắt thì bản làm sẵn hỏng). Lần hỏi tóm tắt sau dùng bộ đệm đĩa (`retrieval.time_summary_disk_cache`); video dài công khai có thể đi đường Gemini Overview (cờ `gemini.overview`, nhánh `feat/structured-overview-gemini`), video riêng tư vẫn giới hạn `time_max_windows`.
  - **T4 (4d) — xong ở #103 (gộp 2026-12-17):** nút "Tóm tắt video" ở khung video người học và gắn `intent: "overview"` cho 3 gợi ý chào mừng (`web/user/index.html:122`) khi đang chọn đúng 1 video; ẩn nút khi tắt cờ; tăng đồng bộ phiên bản PWA (`v38 → v39`, `chat-shell-r21 → r22` ở `sw.js`, `index.html`, `tests/web/test_user_bundle.py`).
  - **T5 (5d):** phần giao diện xong ở #116 (gộp 2026-12-19, kế hoạch 11). Admin hiện `gpu_waiting` ở thẻ GPU. Trang người học gặp 503 kèm `Retry-After` 1–30 giây thì hiện "Đang chờ máy xử lý video…" và tự gửi lại 1 lần. PWA `v39 → v40`, `chat-shell-r22 → r23`. **Còn T5b:** đo trên server tạm cổng 8001 (bản sao dữ liệu + 1 video thử) để chọn `limits.ask_gpu_wait_s` (10 / 30 / 60 s).
  - **T6 (5c):** bước ASR nhường khoá GPU giữa các đoạn 900 s khi có câu hỏi đang chờ — **phải đo VRAM trước** (`large-v3-turbo` fp16 + `qwen3.5:9b` trên 8 GB VRAM) và đo thời gian nạp lại Whisper nếu phải giải phóng; chỉ làm sau khi có số đo. (T6b để sau: chạy ASR trong tiến trình con qua `pipeline.steps.run_step`.)
  - **T7:** giảm lỗi bịa trong tóm tắt clip ngắn (`upload-00c2aee8ca28`, 89 s, đi đường 1 phần nguyên văn: ~10/15 bản tóm tắt tự thêm lý do video hẹn nói ở phần 2). Phải đo đồng thời tỷ lệ bịa và tỷ lệ từ chối (5 câu × 3 lượt, chấm mù; tránh lặp lại việc làm tăng từ chối ở DECISIONS 2026-12-07).
    - **Đo 2026-12-19** (kế hoạch `docs/plans/06-t7-clip-overview-faithful-2026-12-18.md`; chấm mù Opus + Sonnet cùng vòng, kappa 0,93):
      - Trên `main` sau #107, clip đi đường tóm tắt (gemma) rồi qwen trả lời. Vẫn có 8/15 câu tự gắn lý do cho lệnh cấm comment, 0 câu từ chối.
      - Bước kiểm bản nháp (CoVe rút gọn, cờ `retrieval.overview_verify`) chỉ đưa số câu có ý bịa từ 8,5 xuống 8,0/15, trong khi luật đặt trước cần giảm ≥ 5. Vì vậy **không gộp code**; code cất ở tag `archive/fix/t7-clip-overview`.
      - Sau lần này T7 còn mở. Hướng tiếp lúc đó: mô hình mạnh hơn (kế hoạch 02) hoặc một luật prompt hẹp có đo tỷ lệ từ chối. Gemini không dùng được cho clip này: clip riêng tư, có chủ, nên không bao giờ được gửi ra ngoài.
    - **Lần 2, đo 2026-12-19** (kế hoạch `docs/plans/08-t7-overview-no-infer-2026-12-19.md`, PR #111 đã gộp; luật quyết định commit trước lượt đo đầu; 46 câu, chấm mù Opus + Sonnet cùng gói, kappa chỉ số chính 0,76):
      - Luật hẹp sau cờ `retrieval.overview_no_infer`: "Chỉ nêu điều video nói. Nếu video đặt câu hỏi hoặc hẹn giải thích ở phần sau mà chưa giải thích, ghi rõ là video chưa giải thích; không tự thêm lý do, mục đích hay lợi ích không có trong nguồn."
      - Câu tổng quan có ≥ 1 ý bịa 7,0 → 1,5/15; tự thêm lý do cho lệnh cấm comment 6,0 → 1,5/15; từ chối 0 → 0; độ phủ clip 88,0% → 89,3%; điểm tổng clip 3,46 → 4,13; bộ canh (5 câu tổng quan trên 2 video khác) 3,70 → 4,00 điểm; đối chứng 3/3.
      - Đạt cả 5 điều của luật đặt trước. Chậm thêm khoảng 1,6 giây ở clip và 5,6 giây ở video dài. Hạn chế: chỉ số chính chỉ đo trên một clip.
      - Bật mặc định từ 2026-12-19 (chủ dự án duyệt, kế hoạch 08 §10), nên T7 xong. Dữ liệu đo ở `~/vskr-handoff/eval-2026-12-19-t7b/` (ngoài repo).
  - **T8 (tuỳ chọn):** cải thiện nhận diện câu tổng quan (còn sót câu không dấu viết tắt như "tom tat bai postgre 1h30 nay dum", "vid nay day j z ae"; nhận nhầm "tổng quan về tablespace là gì"). Chỉ chỉnh khi đã soạn **bộ held-out mới** do agent độc lập viết (bộ 86 câu cũ đã dùng 3 lần).

**Việc trước (2026-12-14, phiên chiều): làm lại giao diện theo bản demo xanh trời–trắng và chặt quy tắc riêng tư (chủ dự án duyệt kế hoạch: "Bạn cứ làm giống với bản demo là được").** Kế hoạch gồm A1–A4 (giao diện) và B1–B5 (quyền xem, duyệt). Mỗi PR có một agent độc lập review; tác giả không tự review.
- Đã gộp:
  - #82 (B1): admin mở được video và mục tài liệu chưa công khai; mỗi lần mở ghi `content.view` vào nhật ký, một lần trong `audit.view_window_s` giây.
  - #83 (B2): `/api/my/jobs` lọc trước khi cắt; dọn job xong sau `jobs.keep_done_days` ngày.
  - #84 (A1): màu xanh trời, font Be Vietnam Pro tự host ở `web/shared/fonts/`.
  - #85 (A2): bố cục máy tính.
  - #86 + #88 (A3): bố cục điện thoại và sửa theo review.
  - #87 + #89 (B3): trả lại hoặc gỡ công khai nội dung có chủ phải ghi lý do (`review_note`); chỉ chủ và admin thấy lý do; audit có `has_note`.
  - #90 (A4): trang "Học liệu" của admin thành trang kiểm duyệt (bộ lọc theo trạng thái, hàng chờ, khung xem xét, ô lý do), số chờ duyệt ở menu. `/api/admin/content` thêm thời lượng, nguồn, loại file và `submitted_at`; chủ gửi duyệt thì ghi `submitted_at`. Bản sửa theo review độc lập đã vào trước khi gộp.
  - #91 (B4): hộp Thư viện của người học hiện trạng thái duyệt, lý do admin trả lại, nút gửi duyệt. "Thư viện chung" không lọc theo dự án.
  - #92: bản sửa theo review của #91 (giữ đúng tab khi tải chồng và khi gửi duyệt xong; khách được mời đăng nhập; PWA v35/r18).
  - #93: cập nhật `docs/STATUS.md` cho B5 (#94) và trang Thư viện (#95).
  - #94 (B5, chủ dự án: "làm cho nó giống với demo đi"):
    - route `GET /api/videos/{id}/outline` (quyền như file video);
    - ba tab Chương / Lời giảng / Chữ trên màn hình ở khung video;
    - "Chương tự động" ở trang kiểm duyệt của admin;
    - bật lại ô chọn "Dự án" (ẩn từ fe21c07, 2026-11-16);
    - PWA v36/r19.
    Chữ màn hình lấy đúng phần chữ mà chỉ mục dùng (`index.screen_sources`). Tab Chương còn trống cho tới khi chạy `vskr chapters --video <id> --llm ollama` (chưa video nào có `chapters.json`).
  - #95: trang Thư viện theo bản demo Library (lưới thẻ, ô tìm không dấu, bộ lọc Video/Tài liệu, thẻ nội dung đang xử lý, khung "Ai xem được"). `/api/catalog` thêm `chapter_count` và `file_type`. PWA v37/r20.
- Còn tồn, ngoài phạm vi: các nút tab trong `role="tablist"` ở hộp Thêm nội dung và hộp chọn nguồn chưa có `role="tab"` và chưa đi được bằng phím mũi tên (tab của Thư viện và khung video đã đổi sang nút bật/tắt `aria-pressed`).
- Viền ô nhập giữ màu demo (#d6e8f5), độ tương phản dưới 3:1 (chủ dự án chọn làm giống demo).
- Email tác giả trong commit: `.git/config` của repo đã chuyển sang địa chỉ noreply; còn chờ chủ dự án bật chặn lộ email trên GitHub (xem mục "Đang chờ chủ dự án").
- Lưu ý quy trình: ba lần bản sửa theo review được đẩy lên sau khi PR đã gộp (#86 → #88, #87 → #89, #91 → #92). Từ nay trong mô tả PR ghi rõ "đang chờ review độc lập" cho tới khi bản sửa đã đẩy.

**Việc trước (2026-12-14, phiên sáng): ROADMAP bước 6, nối Gemini (chủ dự án duyệt 2026-12-14 "làm hết": kết nối Gemini → bộ chọn đường local/Gemini → chia chương; chỉ gửi nội dung công khai).**
- PR 1 `feat/gemini-client`: `llm/gemini.py` gọi `generateContent` qua HTTP, khoá `GEMINI_API_KEY` trong `.env` (khoá của dự án ở gói miễn phí, xem trong AI Studio), `gemini.daily_budget` lượt/ngày, cache phản hồi, dòng báo trong `vskr doctor`. Mặc định tắt. Thử một lần gọi thật 2026-12-14 với `gemini-3.8-flash`: trả lời được, nhưng phần suy nghĩ tính vào `maxOutputTokens` nên phải đặt `thinking_level: low`.
- PR 2 `feat/gemini-router` (trên PR 1): `llm/router.py` + `Service.ask(deep=...)`, `answered_by` trong response, ô "Hỏi sâu" ở màn Thử hỏi, ghi chú "do Gemini trả lời" ở trang người học. Chỉ gửi học liệu qua `visibility.shareable_outside` (public không có chủ hoặc admin đã duyệt; học liệu thật 2026-12-14: 1 video public không chủ, 1 video có chủ đang public chưa có dấu duyệt, 1 private). Mặc định chỉ admin kích hoạt (câu hỏi cũng được gửi đi). PR #79 sửa lỗi video người học tải lên bị ghi public ngay. Chưa đo chất lượng; bước kiểm câu trả lời (`feat/answer-verify`) chưa áp cho câu của Gemini.
- PR 3 `feat/chapters` (#81; PR 1 #78, PR 2 #80 và #79 đã gộp 2026-12-14) đã có code (`pipeline/chapters.py`, `vskr chapters`, `scripts/eval/eval_chapters.py`; chưa nối vào ingest), chờ chủ dự án đánh dấu chương 2–3 video theo định dạng `scripts/eval/chapters-gold.example.jsonl` (lưu ở `data/eval/chapters-gold.jsonl`) để đo. Lệnh đo: `vskr chapters --video <id> --llm ollama --out-stem chapters.ollama`, `vskr chapters --video <id> --method texttiling --out-stem chapters.texttiling` (thêm bản `--llm gemini` khi video công khai và đã bật Gemini), rồi `python scripts/eval/eval_chapters.py --stems chapters.ollama,chapters.texttiling`.
- `min_score` đo lại trên chỉ mục bge-m3 + ctx (2026-12-14): giữ 0.0164 (chủ dự án chọn; 0.0242 không chặn thêm câu nào trên tập chỉnh mà chặn oan thêm 1).
- Đo bước kiểm câu trả lời (nhánh `feat/answer-verify`, đăng ký trước `data/eval/drafts/verify-prereg-2026-12-14.json`) tạm dừng ở 58/120 câu lần a theo yêu cầu chủ dự án; chạy lại `verify-answers-2026-12-14.py` thì tiếp từ câu 59.

**Việc trước (2026-12-13): bật bge-m3 + Contextual Retrieval + `min_score` 0.0164 (nhánh `feat/enable-bge-m3-ctx-minscore`, chủ dự án duyệt "bật").** Kết quả đo ở [EXPERIMENTS-2026-12-13.md](EXPERIMENTS-2026-12-13.md); dữ liệu gốc ở `data/eval/experiments-2026-12-13/` (chỉ có ở máy, kèm `MANIFEST.sha256`).
- Chờ chủ dự án: gộp PR, rồi dựng lại chỉ mục bằng `vskr index` (chỉ mục cũ dựng bằng E5 sẽ bị `Service` từ chối nạp). Cần Ollama chạy để sinh câu ngữ cảnh (khoảng 10 phút cho 218 đoạn nếu chưa có cache).
- Việc sau khi dựng: đo lại `min_score` trên chỉ mục mới (ngưỡng hiện đo với E5 cũ) và đo lại câu trả lời 3 lần mỗi cấu hình kèm một bước giảm ý ngoài nguồn (báo cáo mục 9).
- Lưu ý RAM: bge-m3 khoảng 2,3 GB. Dựng chỉ mục (job admin hoặc `vskr index`) trong lúc `vskr serve` đang chạy thì có hai bản bge-m3 cùng lúc (khoảng 4,6 GB, chưa tính reranker và Ollama); trên máy 11 GB nên tắt server khi chạy `vskr index`.
- `knowledge_graph.link_threshold` (0.72, nối tài liệu với video) chọn theo thang cosine của E5; đo lại khi kho có tài liệu.
- Thử ở vòng sau: multi-query và multilingual-e5-large (thắng trên tập đo nhưng không nổi trên tập chỉnh, báo cáo mục 7).

**Việc trước (2026-12-12):**
**Việc hiện tại (2026-12-12): đã gộp gói tối ưu Đợt 1–3 (#71) và bật fast8 (#72); PR #73 (reranker thử nạp lại sau lỗi, nạp sẵn khi khởi động, trạng thái ở trang admin) chờ gộp. Đã phân tích câu bị từ chối sai, xem gạch đầu dòng cuối của mục này.** Agent Gemini (Antigravity) làm 3 đợt trên các nhánh ở máy; Claude review độc lập (`data/eval/drafts/CLAUDE_REVIEW_OPTIMIZATION_2026-12-11.md`), Gemini sửa theo review rồi hết quota, Claude commit nốt phần sửa (ghi rõ trong commit) và thêm 2 sửa nhỏ, một agent độc lập soát 2 sửa này. PR gộp 5 nhánh: `feat/fast-reranker`, `feat/graph-clean-convex` (gồm `feat/term-retrieval-mmr`), `feat/polish-config-pymupdf` (gồm `feat/part-timeline-overview`, `feat/disk-summary-cache`), `feat/admin-time-ask`, `feat/calibrate-unanswerable`. Mọi cờ mới mặc định tắt, chỉ mục 218 đoạn vẫn nạp được. Câu hỏi tổng quan đã bỏ khỏi gói (DECISIONS 2026-12-07). Nhánh `docs/sync-rounds-1-2-3` của Gemini không dùng: số đo trong đó lấy ở `hybrid_graph` (người học luôn dùng `hybrid`, `api/public.py`) và không chia tập chỉnh/tập đo.
- **Cách đo lại (Claude, 2026-12-11):** chia 84 câu có đáp án thành 42 tập chỉnh / 42 tập đo (câu có khoảng nguồn chồng IoU ≥ 0,5 vào cùng nhóm, cân theo video × loại câu; `data/eval/drafts/split-tune-test-2026-12-11.{json,py}`); thêm 24 câu "gần chủ đề" không có đáp án trong học liệu (`unanswerable-near-2026-12-11.jsonl`; agent độc lập kiểm 2026-12-12, giữ 24/24, `unanswerable-near-check-2026-12-12.jsonl`; lưu ý near-pg-02: video có dạy GROUP BY nên hệ thống có thể trả lời được nửa câu, phần hàm cửa sổ thì không có) bên cạnh 24 câu ngoài ngành cũ; mỗi loại chia đôi. Ngưỡng chọn trên tập chỉnh, báo trên tập đo, chế độ `hybrid`.
- **Tìm đoạn, 42 câu tập đo** (`eval-rerank-gate-2026-12-11.json`): đúng nguồn ở hạng 1: không xếp hạng lại 21, fast8 (8 ứng viên, 256 token, int8) 32 (3,1 giây/câu), fast10 30 (4,7 giây), bản đầy đủ FP32 (20 ứng viên, 512 token) 32 (20,8 giây). MRR 0,59 → 0,81 (fast8) / 0,83 (đầy đủ). Trên tập chỉnh fast8 32, bản đầy đủ 33, nên "ngang bản đầy đủ" chỉ đúng trên tập đo.
- **Cổng chặn câu ngoài học liệu:** cosine để lọt 7/12 câu gần chủ đề; điểm cross-encoder fast8 chặn hết nhưng từ chối 6/42 câu có đáp án. Câu trả lời của model đã tự từ chối đúng 24/24 câu không có đáp án ở cả hai cấu hình (mục dưới), nên giữ `rerank.min_score: null`.
- **Câu trả lời đầu–cuối, tập đo** (qwen3.5:9b, 42 câu có đáp án + 24 câu không có, chấm mù bởi Opus và Sonnet theo DECISIONS 2026-12-08, khớp nhãn 129/132; `e2e-rerank-*-2026-12-11*`): không xếp hạng lại / fast8: đúng 27–25 / 29–28 (Opus–Sonnet), từ chối sai 11 / 9, câu có ý không nguồn 5–2 / 6–4, trích dẫn sai 0 / 1, thời gian trung vị 2,7 / 6,2 giây. Cả hai từ chối đúng 24/24. Fast8 hơn ở 7 câu cả hai người chấm cùng thấy, kém ở 3 (os-f3, pg-m8, pgt-04). Chiều xấu đi: fast8 có nhiều câu chứa ý không nguồn hơn một chút (5→6, 2→4) và 1 câu trích dẫn sai; chênh 1–3 câu trên 42 câu, chưa đủ mẫu để kết luận. Số thời gian đo tuần tự từng câu, chưa đo khi nhiều người hỏi cùng lúc. Điểm yếu lớn nhất còn lại: 9–11/42 câu có đáp án bị từ chối.
- **Bật fast8 cho người học:** PR riêng `feat/rerank-fast8-default` (đổi `retrieval.rerank` trong models.yaml; biến thể gốc của `eval_variants.py` luôn tắt xếp hạng lại để còn mốc so sánh), gộp sau PR gói tối ưu; chủ dự án gộp hay đóng là quyết định. Thắng hơn 1 câu trên tập đo (quy tắc ROADMAP mục 7) nhưng mỗi câu chậm thêm khoảng 3,5 giây và lần hỏi đầu sau khi khởi động phải nạp model.
- **Câu có đáp án bị từ chối (phân tích 2026-12-12, cấu hình fast8, tập đo):** 9 câu, cả hai người chấm cùng chấm "từ chối sai". Prompt được dựng lại đúng như lúc chạy (`refusal-capture-2026-12-12.py`), một agent Sonnet xếp nguyên nhân (`refusal-causes-sonnet-2026-12-12.jsonl`):
  - tìm sai 5: pg-m4, pg-t4, pgt-06, pgt-12, x-m2, đều là câu về lời giảng ở video PostgreSQL. Top 5 bị chiếm bởi đoạn mở đầu và mục lục lặp từ khoá; cách hỏi khác cách nói, ASR sai ("ETF8"); câu so sánh hai vế. Trước bước xếp hạng lại, đoạn đúng nằm ở hạng 10, 10, 11, 21 và 24 (`refusal-ranks-2026-12-12.py`);
  - thu gọn ngữ cảnh làm mất 2: code-07, pg-s4. Chữ màn hình bị cắt đuôi, mất đúng chỗ có đáp án;
  - model từ chối dù prompt có chữ 1 (sq-05); chỉ mục không có chữ đáp án 1 (os-s5: tiêu đề cửa sổ "emu8086" không được OCR ghi lại).
- **Hai cách sửa rẻ đã thử, không giữ cách nào** (chọn trên tập chỉnh, báo trên tập đo, quy tắc "hơn 1 câu" của ROADMAP mục 7):
  - `llm.context_packing: extract_mmr` (cắt mục chữ màn hình dài, chọn mẩu theo MMR; có sẵn từ #71, mặc định tắt). Chạy 84 câu có đáp án + 48 câu không có (`e2e-packing-answers-2026-12-12.jsonl`), chấm mù Opus/Sonnet 50 câu mà hai bản trả lời khác nhau, khớp nhãn 94/100 (`e2e-packing-summary-2026-12-12.json`). Số câu đúng trong các câu khác nhau: tập chỉnh `extract` 13/14, `extract_mmr` 20/20; tập đo 22/21 so với 21/20. Cả hai từ chối đúng 48/48 câu không có đáp án. Tập đo kém 1 câu nên giữ `extract`.
  - Tăng số ứng viên xếp hạng lại (`eval-rerank-candidates-2026-12-12.json`), số câu lọt top 5 / đúng ở hạng 1, giây mỗi lần tìm:

    | Ứng viên | Tập chỉnh | Tập đo | Giây |
    |---|---|---|---|
    | 8 | 37 / 32 | 37 / 32 | 2,9 |
    | 12 | 37 / 29 | 39 / 32 | 4,4 |
    | 16 | 39 / 30 | 38 / 32 | 5,9 |
    | 20 | 39 / 29 | 37 / 31 | 7,6 |

    Tập chỉnh chọn 16, nhưng trên tập đo chỉ hơn 1 câu ở top 5 mà chậm gấp đôi, nên giữ 8.
  - Còn lại: lỗi tìm ở câu lời giảng cần cách khác. Hướng có phương pháp công bố là viết lại hoặc tách câu hỏi trước khi tìm (multi-query, query decomposition), đổi lại mỗi câu thêm một lần gọi LLM. Chưa làm, chờ chủ dự án chọn.
- **Contextual Retrieval và HyDE (thử 2026-12-12, nhánh `feat/contextual-hyde`, mặc định tắt):** chủ dự án gợi ý "cho model đoán" (HyDE). Agent tìm thêm cách đã công bố và chọn thử Contextual Retrieval của Anthropic. Một agent viết code, một agent Sonnet review hai vòng. Phép đo dùng commit `bb7530a`, ở hybrid + fast8, top 5 (`eval-ctx-hyde-retrieval-2026-12-12.{py,json}`):
  - Chỉ mục tạm có ngữ cảnh do qwen3.5:9b sinh cho cả 218 đoạn, dựng mất 607 giây, không đụng `data/index`. Đoạn giả định HyDE mất trung vị 2,3 giây mỗi câu, không câu nào lỗi.

    | Hệ | Tập chỉnh: lọt top 5 / hạng 1 | Tập đo: lọt top 5 / hạng 1 |
    |---|---|---|
    | Gốc (đang dùng) | 37 / 32 | 37 / 32 |
    | Contextual Retrieval | 41 / 29 | 37 / 29 |
    | HyDE | 39 / 31 | 35 / 28 |
    | Cả hai | 40 / 30 | 38 / 32 |

  - Chọn trên tập chỉnh thì được Contextual Retrieval, nhưng trên tập đo nó bằng hệ gốc ở top 5 và kém 3 câu ở hạng 1. HyDE kém trên tập đo. Bật cả hai chỉ hơn 1 câu, mà cấu hình này lại chọn sau khi đã xem tập đo. Kết luận: **không bật cách nào**. Không đo câu trả lời, vì tìm đoạn đã không thắng.
  - Câu tìm sai trên tập đo: hệ gốc pg-m4, pgt-06, pgt-12, pg-t4, x-m2. Contextual Retrieval sửa được x-m2 nhưng làm hỏng pgt-01. pg-m4, pgt-12, pg-t4 hỏng ở cả 4 hệ.
  - Code giữ làm tuỳ chọn thử nghiệm để đo lại khi có thêm video và câu hỏi. Bật Contextual Retrieval thì phải dựng lại chỉ mục; mỗi lần dựng gọi Ollama một lần cho mỗi đoạn chưa có trong cache.

**Trước đó (2026-12-07): đã gộp #44–#55. Model trả lời là `qwen3.5:9b`, tóm tắt khoảng bằng `gemma4:e4b` (`retrieval.time_map_model`), kèm luật "chữ trên màn hình cũng là nguồn" và lối dự phòng khi lần trả lời cuối từ chối (#54); chủ dự án xác nhận giữ 9b sau khi đo lại 3 lần (DECISIONS 2026-12-06 và 2026-12-07, "Việc tiếp theo" số 2). Chọn nguồn khác bằng nhãn nguồn trong cuộc trò chuyện đã có thì mở cuộc trò chuyện mới (#55). Không dùng prompt chống bịa bản 2 và luật cho câu hỏi tổng quan. Đang làm: ưu tiên độ chính xác thuật ngữ (chủ dự án chọn 2026-12-07). Đã gộp #57–#60 (hotwords từ chữ màn hình, trang nghe A/B, chia đoạn theo câu, đo bản chép lời thử); video PostgreSQL đã dùng bản chép lời thử 2 (`transcript.hotwords2.json`) từ 2026-12-07. Chủ dự án đã nghe trang A/B bản thử 2, xem 15 câu hỏi thuật ngữ và thay `transcript.json` của video PostgreSQL bằng bản thử 2, xem "Việc tiếp theo" số 12.** Chỉ mục đã dựng lại (220 đoạn, có chữ code của Qwen). Câu hỏi theo mốc thời gian: xem "Việc tiếp theo" số 11. SenOCR-Vi đã tải nhưng chưa đo: `.venv-vlm` thiếu `einops`, chờ chủ dự án duyệt cài (script nháp ở worktree `.claude/worktrees/agent-a2935d42d64c1d26e`, nhánh `feat/senocr-eval`, chưa commit). Từ 2026-12-08 agent tự làm các việc kiểm và duyệt làm được (chấm chéo bằng agent khác model, kiểm câu hỏi nháp bằng agent độc lập), chỉ chờ chủ dự án ở việc gộp và cài (mục "Đang chờ chủ dự án"). Phần dưới là ghi chép các bước dò slide (A, B, C) để tra lại.

| PR | Nội dung | Ghi chú |
|---|---|---|
| A | Thêm cách dò `knn` (`cv2.createBackgroundSubtractorKNN`, kiểu LearnOpenCV / video2pdfslides) bên cạnh cách hiện tại `diff`; lọc slide lặp lại bằng SSIM + dHash so với **mọi** slide đã giữ ("quay lại slide X"); sửa trang gán nhãn để chọn "slide mới" hoặc "thêm nội dung" | Không cần thư viện mới (KNN, MOG2 có trong OpenCV; GMG nằm ở gói contrib, không dùng). So hai cách trên cùng file nhãn |
| B | Chạy EasyOCR (`.venv-vlm`, GPU) trên khung đại diện; chữ khung sau chứa trọn chữ khung trước thì gộp thành một slide nhiều bước, giữ khung đầy đủ cuối cùng; phân loại slide / code / terminal (chủ dự án chọn hỏi Qwen2.5-VL, tách thành PR riêng) | Nhắm vào chỗ bản 1 bỏ sót khi gõ code |
| C | Chia đoạn chỉ mục theo slide (thay cho chia theo cảnh + cửa sổ 50 giây); đo Recall@5 / MRR kèm độ dài đoạn trung bình | Thay cho "3a" cũ; mặc định vẫn cách cũ cho tới khi đo xong |
| Sau | Ghép lời giảng để chia chương | Chỉ làm khi A–C có số đo |

- **PR A đã làm (2026-12-04):**
  - `slide_change.method: diff | knn` (mặc định `diff`). `knn` lấy số gốc của LearnOpenCV (history 15, dist2Threshold 100) và video2pdfslides (chụp khi tiền cảnh < 0,1%, chờ chuyển động ≥ 3%); vùng webcam/chat vẫn bỏ. Ở 1 mẫu/giây mô hình nền cần ~4 mẫu mới nuốt slide mới, nên trạng thái bắt đầu ở mẫu đầu có chuyển động. Đặc điểm đo trên ảnh giả: `knn` bỏ qua thêm 1 node (0,4% nằm giữa hai ngưỡng) và bỏ qua lần quay lại slide vừa rời trong khoảng 30 giây.
  - Lọc slide lặp lại: dHash (≤ 6 bit) → SSIM (≥ 0,95) → vùng đổi < `min_change_area`; trạng thái quay lại slide cũ giữ trên dòng thời gian với `duplicate_of`. Hai ngưỡng dHash/SSIM là mình tự chọn (LearnOpenCV so dHash khớp hoàn toàn, không dùng SSIM), cần đo.
  - Kết quả ghi `slide_states.<method>.json`; file cũ `slide_states.json` (bản 1) không còn được đọc, để nguyên.
  - Lệnh cho chủ dự án: `python scripts/eval/label_slide_changes.py --video user-4a6f11cb6615` (nạp sẵn 15 nhãn cũ, đánh dấu loại, tải file nhãn đè lên file cũ) → `vskr slides --video user-4a6f11cb6615 --method diff --method knn` → `python scripts/eval/eval_slide_states.py --video user-4a6f11cb6615`.
- **PR B, phần gộp (2026-12-04, nhánh `feat/slides-v2-ocr` nối tiếp PR A):**
  - Đã đối chiếu (agent đọc nguồn): 3 repo `slide-*` trong ghi chú của chủ dự án không gộp bằng OCR (`slide-detect` không tồn tại; johan456789/slide-extractor dùng pHash ≤ 3 so với khung trước; brene/slide-transition-detector so histogram, lọc trùng với mọi slide, OCR chỉ để xuất chữ). Phương pháp đã công bố dùng được: Yang & Meinel, CSEDU 2012 (khung sau cùng slide nếu dòng chữ đầu và cuối của khung trước còn); psc2code (TOSEM 2020) sửa lỗi OCR bằng edit distance.
  - Đã làm: `vskr slide_ocr` (EasyOCR trên ảnh đại diện mỗi trạng thái, `.venv-vlm`) → `slide_text.<method>.json`; gộp theo quy tắc Yang → `slide_groups.<method>.json` (giữ mọi bước, ảnh đại diện là bước cuối); phép đo thêm dòng "sau gộp OCR". Ngưỡng tự chọn: `line_match 0.8`, `chrome_ratio 0.5`. Giới hạn đã biết: dòng chỉ khác vài ký tự ("Ví dụ 1"/"Ví dụ 2") bị coi là một.
  - Phân loại: không có phương pháp công bố nào làm từ chữ OCR (bài đã công bố dùng ảnh + dữ liệu gán nhãn: Yang, SVM trên histogram xám 256 bin, F1 0,91; psc2code, CNN VGG). Chủ dự án chọn hỏi Qwen2.5-VL (DECISIONS 2026-12-04), làm ở PR kế tiếp, xem mục dưới.
  - Lệnh đo (sau PR A): `vskr slide_ocr --video user-4a6f11cb6615 --method diff --method knn` (GPU) → `python scripts/eval/eval_slide_states.py --video user-4a6f11cb6615`. Ghi chú nghiên cứu ở scratchpad phiên 139f17ce (`research/*.md`).
  - Agent review độc lập (2026-12-04): 0 lỗi chắc chắn, 5 rủi ro, 2 góp ý. Đã sửa: `slide_ocr --method`, khớp tiền tố chỉ khi dòng ≥ 8 ký tự ("Bài" không còn dính với "Bài toán…"), `max_width` vào dấu nhận biết, một ảnh lỗi không làm mất cả video, nút "Nạp lại từ file nhãn". **Cần đo trên video thật:** với `knn`, nhiễu liên tục nằm giữa 0,1% và 3% (con trỏ to, đồng hồ không bị che) có thể làm bộ dò chờ "yên" mãi và bỏ sót mọi slide sau đó; dấu hiệu là lý do "chưa đứng yên tới hết video" xuất hiện sớm.
- **PR B, phần phân loại (2026-12-04, nhánh `feat/slides-v2-classify` nối tiếp #30):**
  - `vskr slide_classify --video <id> [--method diff --method knn]` (`.venv-vlm`, GPU khoảng 3 GB, chạy sau `slide_ocr`): hỏi Qwen2.5-VL một lần cho ảnh đại diện của mỗi nhóm trong `slide_groups.<method>.json`, kèm tối đa 300 ký tự chữ OCR; nhãn `slide` / `code` / `terminal` / `other`, trả lời khác ghi `unknown`; nhóm màn hình trống ghi `other` không hỏi. Ghi `slide_kinds.<method>.json` (có câu trả lời gốc). Yêu cầu viết bằng tiếng Anh như bước `vlm`. Model lấy từ mục `vlm`.
  - Đo: `scripts/eval/label_screen_kinds.py` tạo trang gán nhãn theo đoạn (bấm ở chỗ loại màn hình đổi, ảnh sau mang loại của mốc trước; một bộ nhãn dùng cho mọi cách dò) → `data/eval/slides/<id>.screen.json`. `eval_slide_states.py` in accuracy, macro-F1, P/R/F1 từng loại, bảng nhầm lẫn và mốc tối thiểu "đoán mọi nhóm là loại nhiều nhất"; ghi `<id>.<method>.kinds.eval.json`. Ảnh nhỏ cách 5 giây nên nhóm có ảnh nằm sát chỗ đổi loại có thể bị chấm theo đoạn bên cạnh.
  - Agent review độc lập (2026-12-04): 1 lỗi, 3 rủi ro, 4 góp ý. Đã sửa: nạp model lỗi (ví dụ hết VRAM) từng ghi kết quả toàn `unknown` rồi bị dùng lại mãi, giờ dừng cả bước và kết quả có lỗi luôn được hỏi lại; nhận "Slides" số nhiều; khoá trình duyệt của trang nhãn gồm cả `--every`; bỏ số dự phòng `max_pixels`. Để nguyên: dấu nhận biết không gồm nội dung ảnh, không kiểm `label` khi file kết quả bị sửa tay.
  - Chưa chạy model thật, chưa có số đo.
- **Kết quả đo bộ dò bản 2 (chủ dự án chạy 2026-12-04 22:28–22:53, 10 phút đầu "[Hệ điều hành] Bài 01", 14 lần đổi tính được trong 15 nhãn cũ):**
  - `diff`: Precision 1,00 · Recall 0,86 · F1 0,92 (giống bản 1), dò thiếu 09:42 và 09:44 (mở trình soạn code rồi gõ liền).
  - `knn`: Precision 1,00 · Recall 0,79 · F1 0,88, thiếu thêm 09:58. Không lần nào bị đánh dấu "quay lại slide cũ".
  - Chưa đo được: Recall theo loại và dòng "sau gộp OCR" (file nhãn chưa có loại, vì chưa mở lại trang nhãn để bấm loại), phân loại màn hình (chưa có `<id>.screen.json`). Model phân loại: `diff` 41 nhóm → slide 29, code 11, terminal 1; `knn` 27 nhóm → slide 18, code 8, terminal 1; không nhóm nào lỗi.
- **PR C, chia đoạn theo slide (2026-12-04, nhánh `feat/slide-chunks`):**
  - `chunk.mode: scene | slide` (mặc định `scene`), `slide_method`, `slide_unit` (group: nhóm sau gộp OCR; state: trạng thái thô), `slide_window_s`. `chunker.make_slide_chunks`: mỗi slide không trống là một khoảng tới đầu slide kế tiếp; màn hình trống thuộc slide trước; slide quá ít lời gộp vào slide trước; slide dài cắt tiếp bằng cửa sổ 50 giây. Đoạn mang `slide_id`, `screen_kind` (từ `slide_kinds` nếu khớp nhóm) và `scene_*` cho đồ thị.
  - Chỉ mục cũ vẫn nạp được (`index.chunk_signature`); đổi sang `slide` thì phải `vskr index`.
  - Agent review độc lập (2026-12-05): 0 lỗi, 3 rủi ro, 3 góp ý. Đã sửa: kiểm đủ khoá `slide_*` và `slide_window_s > overlap_s` trước khi đọc video nào; các chú thích cũ "chưa dùng khi lập chỉ mục". Giới hạn còn lại: ở `mode: slide`, video mới nạp qua giao diện chưa có dữ liệu slide nên vẫn chia theo cảnh (có ghi trong `chunking`, chưa báo cho người dùng; xử lý khi nối `vskr slides` vào ingest); chạy lại `slide_ocr`/`slide_classify` mà quên `vskr index` thì không bị phát hiện (giống `scenes.json`).
  - Thử trong bộ nhớ trên video Hệ điều hành (22 phút): theo cảnh 39 đoạn, dài trung bình 38 giây; nhóm `diff` 48 đoạn, 29 giây; trạng thái `diff` 60 đoạn, 23 giây; nhóm `knn` 43 đoạn, 33 giây; trạng thái `knn` 44 đoạn, 32 giây. Chưa đo Recall@5/MRR.
  - Lệnh đo (chỉ CPU, dựng chỉ mục tạm, không đụng `data/index`; `--out` để không ghi đè `data/eval/variants.json` cũ): `python scripts/eval/eval_variants.py --variants ocr_vlm,slide_group_diff,slide_group_knn,slide_state_diff,slide_state_knn --out data/eval/variants-slide.json`. Cần `vskr slides` + `vskr slide_ocr` cho cả 3 video trước, nếu không thì chỉ video Hệ điều hành được chia theo slide (báo cáo ghi số video).
- **Kết quả đo 2026-12-05** (Claude chạy theo yêu cầu của chủ dự án; nhãn và điểm chấm do agent độc lập làm, không xem kết quả của hệ thống):
  - **PR C, Recall@5 / MRR ở `hybrid`, 36 câu** (`data/eval/variants-slide.json`):

    | Cách chia | Tất cả | Lời giảng (23) | Màn hình (10) | Hình (3) | Số đoạn · dài TB |
    |---|---|---|---|---|---|
    | Hiện tại (cảnh + 50 giây) | 0,92 / 0,79 | 0,91 / 0,80 | 0,90 / 0,71 | 1,00 / 1,00 | 196 · 44 giây |
    | Nhóm slide `diff` | 0,83 / 0,72 | 0,83 / 0,70 | 0,80 / 0,70 | 1,00 / 1,00 | 339 · 24 giây |
    | Nhóm slide `knn` | 0,89 / 0,81 | 0,87 / 0,77 | 0,90 / 0,83 | 1,00 / 1,00 | 261 · 32 giây |
    | Trạng thái `diff` | 0,86 / 0,70 | 0,83 / 0,67 | 0,90 / 0,73 | 1,00 / 0,83 | 545 · 15 giây |
    | Trạng thái `knn` | 0,93 / 0,79 | 0,89 / 0,76 | 1,00 / 0,79 | 1,00 / 1,00 | 289 · 28 giây |

    Không biến thể nào tốt hơn rõ (trạng thái `knn` hơn 1 câu ở Recall@5, MRR bằng); các biến thể `diff` cắt đoạn ngắn hơn và kém
    hơn. Có vẻ độ dài đoạn quan trọng hơn việc ranh giới trùng slide. **Đề xuất: giữ `chunk.mode: scene`**, chia theo slide để lại làm
    thử nghiệm; chờ chủ dự án quyết.
  - **Bộ dò slide, đo bằng nhãn của agent** (agent gắn loại cho 15 nhãn của chủ dự án: 13 slide mới, 1 thêm nội dung ở 09:58; chia
    loại màn hình: slide từ 0:00, code từ 09:42): `diff` P 1,00 · R 0,86 · F1 0,92 (slide mới 11/13, thêm nội dung 1/1); `knn` P 1,00 ·
    R 0,79 · F1 0,88. Sau gộp bằng OCR, so với nhãn slide mới: `diff` F1 0,83, `knn` F1 0,87, tức gộp chưa giúp trên video này (gộp nhầm
    00:14, hai slide cùng tiêu đề và còn dòng "phần mềm"; tách nhóm ở 09:58 vì màn hình code trống trước đó không có chữ để so). Video
    này gần như toàn đổi cả slide nên cần đo thêm trên video gõ code. Phân loại bằng Qwen đúng 12/12 (`diff`) và 10/10 (`knn`) nhóm,
    nhưng chỉ có 1 nhóm code; đoán mọi nhóm là slide cũng đúng 92%, nên chưa kết luận được.
  - **36 câu trả lời hiện tại (bản `extract`, `answers-compare.jsonl`)**: đúng 25/36 (0,69), dựa vào nguồn 27/36 (0,75), trích dẫn đúng
    30/36 (0,83). Sai: pg-05, pg-09, pg-m3, pg-m4, os-f2, os-f3, os-s4, os-s5, os-s6, pg-s1, pg-s2. Hai lần chấm độc lập khớp 34/36 câu
    ở tiêu chí "đúng" (khác ở os-m2, pg-m3). Lần chấm đầu chỉ thấy 400 ký tự đầu của mỗi nguồn (`compare_context_packing.py` cắt
    `text[:400]`), nên chỉ lấy lần thứ hai, có toàn văn nguồn từ chỉ mục thật.
  - File: `data/eval/drafts/answer-reviews-ai-2026-12-05.{jsonl,md}`, `data/eval/slides/user-4a6f11cb6615.agent.json`,
    `user-4a6f11cb6615.screen.agent.json`, `user-4a6f11cb6615.agent-notes.md`, `*.agent.eval.json`. File nhãn và kết quả đo cũ của chủ
    dự án giữ nguyên.
- **Đo thêm 2026-12-05 (đợt 2), cũng do agent độc lập gán nhãn và chép chữ (bản nháp):**
  - **Video gõ code SQL Server, 10 phút đầu** (agent ghi 31 lần đổi: 7 slide mới, 24 thêm nội dung; khi gõ liên tục chỉ ghi một
    nhãn cho mỗi đợt gõ, nhiều nhãn chỉ chắc trong khoảng ±4 giây): `diff` P 0,51 · R 0,65 · F1 0,57 (39 lần dò, phần lớn dò thừa là
    thay đổi nhỏ lúc gõ trong hộp thoại và gõ chú thích); `knn` P 0,75 · R 0,29 · F1 0,42 (bỏ sót phần lớn lúc gõ). Sau gộp OCR, so với
    nhãn slide mới: `diff` F1 0,20, `knn` 0,50. Phân loại bằng Qwen (`vskr slide_classify` đã chạy cho video này): `diff` 14 nhóm,
    accuracy 0,86 so với mốc "mọi nhóm là code" 0,79; `knn` 10 nhóm, accuracy 0,60, thấp hơn mốc "mọi nhóm là other" 0,70. Lỗi chủ yếu:
    hoạt ảnh mở đầu, desktop và màn hình chờ (other) bị đoán là slide hoặc code. Cách gán nhãn lúc gõ code ảnh hưởng nhiều tới
    Precision/Recall, nên cần nhãn đã kiểm trước khi kết luận.
  - **EasyOCR và Qwen2.5-VL-3B so với chữ chép tay** (25 ảnh độ phân giải đầy đủ chọn ngẫu nhiên từ 3 video,
    `scripts/eval/eval_ocr_cer.py`, `data/eval/ocr/`; Qwen chép nguyên văn bằng `scripts/eval/vlm_ocr.py`, không tải thêm gì):

    | Nhóm ảnh | EasyOCR: CER nội dung · tìm thấy từ | Qwen chép nguyên văn: CER nội dung · tìm thấy từ |
    |---|---|---|
    | Slide tiếng Việt (Hệ điều hành, 9 ảnh) | 5,8% · 94% | 2,9% · 94% |
    | PostgreSQL (sơ đồ tư duy, cây đối tượng, 8 ảnh) | 27,7% · 51% | 8,6% · 86% |
    | SQL Server (code trong SSMS, 8 ảnh) | 54,3% · 13% | 4,5% · 95% |
    | Tất cả | 25,0% · 61% | 5,9% · 91% |

    - EasyOCR không rớt dấu đáng kể (phần sai chỉ do dấu 1,5%, trên slide 0,1%); điểm yếu thật là chữ code nhỏ ("CREATE" thành
      "CREAIE", dòng code bị nối với cây Object Explorer).
    - Qwen tốt hơn rõ, nhất là code, nhưng: chậm (trung bình khoảng 19 giây một ảnh, EasyOCR khoảng 1 giây); lặp vô hạn ở 2/25
      ảnh (img_12: 455 dòng "0", img_24: 325 dòng "| | |") tới hết giới hạn token; vẫn đọc nhầm chữ nhỏ (`pg_wal` thành `pg_val`).
      CER nội dung không phạt chữ thừa, nên dùng thật phải chặn lặp và cắt dòng lặp.
    - Đáp án do agent (cũng là một mô hình nhìn ảnh) chép, có thể thiên về cách đọc của VLM; chênh lệch ở code (4,5% so với 54%)
      quá lớn để chỉ do thiên lệch, nhưng vẫn cần chủ dự án kiểm 3 ảnh.
    - Hệ quả: hướng "phân loại rồi chỉ dùng Qwen chép màn hình code" (tầng 3B trong các đề xuất) có số đo ủng hộ, và rẻ vì Qwen
      đã có sẵn; SenOCR-Vi vẫn đáng so cho slide và sơ đồ (cần duyệt tải khoảng 4 GB).
- **Đo thêm 2026-12-05 (đợt 3): hướng (a), Qwen chép màn hình code** (`vskr code_text`, nhóm có nhãn code/terminal của
  `slide_classify`; `slide_classify` đã chạy thêm cho video PostgreSQL: 241 nhóm → slide 123, code 65, terminal 20, other 33):
  - Đã chép 112 nhóm của 3 video: Hệ điều hành 12 nhóm (397 dòng, 214 giây), SQL Server 15 (496 dòng, 250 giây), PostgreSQL 85
    (3039 dòng, 1467 giây); khoảng 18 giây một nhóm; bỏ 43 dòng lặp.
  - Agent độc lập soi 10 mẫu (Hệ điều hành + SQL Server; `data/eval/ocr/code-text-audit.agent.md`): 230/251 dòng đúng, 18 đọc nhầm
    (chủ yếu tên database chữ nhỏ), 3 dòng bịa nhưng chỉ là nhiễu giao diện (con trỏ, biểu tượng, một dãy "A … Z"), không bịa code;
    thiếu nhiều ở màn hình dày chữ (bảng hex); 3 ảnh dừng sớm, 1 do chặn lặp đúng lúc model lặp hỏng, 2 do model tự dừng.
  - Recall@5 / MRR, 36 câu (`data/eval/variants-code.json`, `variants-code-route.json`):

    | Biến thể | hybrid (mặc định) | màn hình (10 câu, hybrid) | vector | bm25 |
    |---|---|---|---|---|
    | Hiện tại: EasyOCR + VLM | 0,92 / 0,79 | 0,90 / 0,71 | 0,83 / 0,76 | 0,86 / 0,72 |
    | Thêm chữ code (`use_code_text`) | 0,92 / 0,79 | 0,90 / 0,70 | — | — |
    | Bỏ hẳn EasyOCR (VLM + code) | 0,92 / 0,82 | 0,80 / 0,73 | — | — |
    | Chỉ thay EasyOCR trên màn hình code (`code_text_replaces_ocr`) | **0,94 / 0,81** | **1,00 / 0,75** | 0,90 / 0,81 | 0,81 / 0,69 |

  - **Trên 15 câu hỏi nháp về nội dung code** (agent độc lập soạn từ ảnh màn hình code, chưa duyệt; `data/eval/drafts/code-review.md`, `variants-code-questions.json`): `hybrid` EasyOCR + VLM 0,40 / 0,24 → thêm chữ code 0,53 / 0,42 → chỉ thay EasyOCR trên màn hình code **0,73 / 0,41**; `bm25` 0,27 → 0,60 (thêm) / 0,47 (thay). Câu hỏi soạn từ chính ảnh đại diện Qwen đã chép nên có thể hơi thiên về Qwen, nhưng chênh lệch lớn. Hai câu (code-05, code-06) không biến thể nào tìm thấy; cần chủ dự án duyệt bộ câu trước khi dùng làm kết quả chính thức.
  - **Đo lại 2026-12-08 (số trên đã cũ):** agent kiểm thấy đáp án đúng cả 15 câu nhưng mốc nguồn sai hoặc quá hẹp: code-05, code-06 gắn vào nhóm 0–12 giây (ảnh tối, không chữ), code-07 sai khoảng, code-11/12 chỉ 4 giây trong khi màn hình `postgresql.conf` hiện 1325–1362. Bản `-v2` lấy mốc ảnh nguồn cộng mọi khoảng màn hình có đúng chuỗi đáp án. Thêm nữa, `d3bbe74` (12-05) đổi một video từ cửa sổ trượt sang chia theo cảnh, nên số 12-04 không so được. Trên dữ liệu hiện tại, `hybrid`, mốc `-v2` (`variants-code-2026-12-08-v2-bytranscript.json`): EasyOCR + VLM 0,67 / 0,46 → thêm chữ code 0,80 / 0,57, chỉ thay EasyOCR trên màn hình code (cấu hình đang dùng) 0,80 / 0,57. Cùng phép đo với bản chép lời PostgreSQL cũ: 0,60 / 0,41 → 0,87 / 0,69 → 0,87 / 0,69. Tức bản chép lời mới làm câu code tụt 0,87 / 0,69 → 0,80 / 0,57 (code-08 trượt; MRR code-07, 08, 09 của video SQL và code-11, 12 của video PostgreSQL giảm) trong khi 36 câu lên 0,93 / 0,82 → 0,97 / 0,82 và 15 câu thuật ngữ lên 0,73 / 0,61 → 0,80 / 0,63; mỗi bộ chỉ 15–36 câu nên chưa kết luận.
    Chỉ thay trên màn hình code là biến thể đầu tiên hơn mốc ở `hybrid` (hơn 1 câu, chưa đủ để kết luận chắc); `bm25` kém đi. Bộ 36
    câu gần như không có câu hỏi về nội dung code, nên cần thêm câu loại đó để đo đúng tác dụng. Muốn bật: đặt
    `chunk.use_code_text: true` và `chunk.code_text_replaces_ocr: true` rồi `vskr index` (chạy `vskr code_text` cho video mới trước).
- **Mốc so sánh:** bản 1 trên 10 phút đầu "[Hệ điều hành] Bài 01" (15 nhãn): Precision 1,00 · Recall 0,86 · F1 0,92. Nhãn ở `data/eval/slides/user-4a6f11cb6615.json`, ảnh ở `data/eval/slides/user-4a6f11cb6615/`.
- **Phần của chủ dự án:**
  - ~~Kiểm 5 câu mẫu của bản chấm do agent~~: thay bằng chấm mù lại bằng agent thứ hai (2026-12-08, xem "Việc tiếp theo" số 1).
  - ~~Kiểm nhãn do agent gán~~: bỏ (2026-12-08), vì đã quyết giữ chia đoạn theo cảnh. Lệnh mở trang nhãn nếu cần: `python scripts/eval/label_slide_changes.py --video user-4a6f11cb6615 --labels data/eval/slides/user-4a6f11cb6615.agent.json`
  - Quyết định giữ `chunk.mode: scene` làm mặc định (đề xuất ở trên).
  - Kiểm 3 ảnh của bản chép tay (đáp án OCR): `data/eval/ocr/images/img_09.jpg` (slide), `img_16.jpg` (code SSMS có chú thích tiếng Việt), `img_10.jpg` (sơ đồ tư duy), so với `data/eval/ocr/transcripts.agent.json`.
  - Kiểm vài nhãn video SQL Server bằng `python scripts/eval/label_slide_changes.py --video user-83e07cfd67-9fec63d6b377 --labels data/eval/slides/user-83e07cfd67-9fec63d6b377.agent.json`, nhất là cách ghi nhãn lúc gõ code.
- **Lỗi cũ, đã quyết sửa (2026-12-05):** `data/videos/OUlLQK_gN8k/scenes.json` là định dạng cũ và ghi 0 cảnh, nên video PostgreSQL bị chia đoạn 50 giây đều; sửa bằng cách lấy đầu cảnh từ `frames.json` (PR riêng, đang làm).
- File chính: `backend/src/vskr/pipeline/slide_change.py`, `slide_ocr.py`, `slide_merge.py`, `slide_classify.py`, `scripts/eval/label_screen_kinds.py`, `scripts/eval/eval_slide_states.py`, `scripts/eval/label_slide_changes.py`, `backend/src/vskr/retrieval/chunker.py` (`make_scene_chunks`, `make_slide_chunks`), `backend/src/vskr/retrieval/index.py`.

## Đã xong
- PR #5–#18 đã gộp vào `main`:
  - Vá bảo mật 4 vòng (#5), dọn dẹp (#6), OCR + VLM trong ingest (#7), bộ đánh giá + sửa graph + test chạy trên thư mục tạm (#8–#10)
  - 36 câu hỏi đánh giá đã duyệt: 23 lời giảng, 10 chữ trên màn hình, 3 hình vẽ (#11, #13); lọc chữ rác OCR (#13)
  - Chế độ tìm kiếm mặc định `hybrid` (#14)
  - Sắp xếp code theo khâu (`pipeline/`, `retrieval/`, `access/`, `api/handlers/`), gom cấu hình, gộp code trùng, docstring tiếng Việt (#15, #16)
  - Giới hạn hỏi đáp vào `models.yaml`, cookie SameSite, `doctor`, rà lại `docs/SECURITY-REVIEW.md` với code (#17)
  - Quy tắc lọc chữ cố định ở giữa màn hình `persistent_ratio`, đang tắt, kèm biến thể đo (#18)
- Video thứ 3 ("[Khóa học sử dụng SQL server] - Bài 2: Tạo database") đã chạy đủ ASR, khung hình, OCR, VLM; chỉ mục thật giờ có 196 đoạn từ 3 video
- Đã sinh câu trả lời của hệ thống cho 36 câu (trung bình 1,8 giây/câu) và dựng trang chấm `data/eval/drafts/answers-review.md`
- PR #19–#23 đã gộp:
  - Sắp xếp thư mục: tài liệu vào `docs/`, `scripts/bench/` và `scripts/eval/`, `tests/` chia theo khâu, thêm `docs/ARCHITECTURE.md` (#19)
  - Sửa trang Thử hỏi để khung video không che ô câu hỏi (#20), sau đó chủ dự án revert ở #21; lý do chưa ghi lại
  - Bộ test không gọi tới Ollama thật đang chạy (#22); khung chat người học xoá chữ ngay khi gửi (#23)
- Đã ghi lộ trình nâng cấp vào [ROADMAP.md](ROADMAP.md): local và Gemini kết hợp, dò trạng thái slide, đồ thị trạng thái bài giảng, tầng đóng gói (#25)
- Bộ dò trạng thái slide bản 1: lệnh `vskr slides`, trang gán nhãn, phép đo (#26). Đo trên 10 phút đầu "[Hệ điều hành] Bài 01" (15 nhãn của chủ dự án): **Precision 1,00 · Recall 0,86 · F1 0,92**. Không dò thừa lần nào; bỏ sót 2 lần đổi lúc giảng viên mở trình soạn code rồi gõ liền (gõ chữ làm màn hình chưa đứng yên). Nới ngưỡng `stable_area` bắt được thêm 1 lần nhưng Precision tụt còn 0,81, nên giữ ngưỡng cũ
- PR #38–#48 đã gộp (2026-12-04 → 12-05):
  - CI trên GitHub Actions (#38); xoay vòng `audit.jsonl` và sửa lỗi 500 khi admin duyệt mức hiển thị (#39); cookie khách hết hạn phía server, hạn trượt 30 ngày (#40); phiên admin và job không mất khi khởi động lại (#42)
  - Chép màn hình code bằng Qwen2.5-VL (`vskr code_text`, #41) và bật trong chỉ mục (#44): `hybrid` 0,92 / 0,79 → 0,94 / 0,81 trên 36 câu; ingest tự chạy `slides` → `slide_ocr` → `slide_classify` → `code_text` khi `code_text.ingest: true` (#46); `scenes.json` hỏng thì lấy đầu cảnh từ `frames.json` (#45)
  - Xếp hạng lại bằng `bge-reranker-v2-m3` (#47), lúc đó **mặc định tắt** (bản đầy đủ; từ 2026-12-12 bật cấu hình fast8, xem đầu file): `hybrid` Recall@5 giữ 0,92, MRR 0,79 → 0,84, nhưng khoảng 28 giây mỗi câu trên CPU (16 ms khi tắt); trang Đồ thị và trang Đánh giá luôn tắt
  - Nút 👍/👎 cho người học đã đăng nhập (#48): `PUT /api/feedback`, bảng `answer_feedback` (xoá theo hội thoại, không lưu IP), mục "Phản hồi" chỉ đọc trên trang admin (chỉ thấy ngày, không thấy người bấm), `scripts/eval/export_feedback_drafts.py` xuất lượt 👎 thành câu hỏi nháp. Chủ dự án đã thấy nút và dòng thông báo hiện đúng trên trình duyệt (2026-12-05)
- Câu hỏi theo mốc thời gian (#50, đã gộp): đọc `mm:ss`, `h:mm:ss`, "phút 37", khoảng "từ X đến Y"; nút "Hỏi về đoạn đang xem" gửi `time_from`; chỉ khi chọn đúng một video. Một mốc luôn lấy đoạn chứa mốc; khoảng lấy đoạn trong khoảng; khe không có đoạn thì lấy đoạn gần nhất. Hai vòng review độc lập
- Kiểm chi tiết kỹ thuật bịa trong câu trả lời bằng so khớp từ (phía sinh câu trả lời, bước 2; theo Nan et al., EACL 2021, thay NER bằng quy tắc trích lệnh/tên/cờ): **không gộp** (DECISIONS 2026-12-05). Trên 36 câu (nhãn chấm mù của agent, bản nháp): bỏ sót cả 9 câu không dựa vào nguồn, cảnh báo 1 câu (pg-05, chi tiết bị bắt lại đúng); chỉ đối chiếu nguồn được trích thì bắt thêm pg-09. Lỗi thật chủ yếu là thiếu ý hoặc đặt sai ngữ cảnh, chữ vẫn có ở nguồn khác. Kết quả: `data/eval/drafts/detail-check-2026-12-05.json`; code giữ ở nhánh cục bộ `worktree-agent-a58f73e1b9188b379` để tham khảo
- Dọn ổ C (2026-11-28 → 12-04): từ khoảng 27 GB lên 183 GB trống (Docker rỗng, cache, Temp, ISO, bản sao lưu gộp ổ cũ, Google Drive for desktop). Docker giờ trống: dự án khác cần build lại image

## PR #24 (đã gộp 2026-12-04, cần khởi động lại `vskr serve` để có hiệu lực)
- PR #24 (`feat/context-packing`): chia đều chỗ cho 5 nguồn, giữ mẩu liên quan khi vượt `num_ctx`. Đo offline: số câu bị bỏ nguồn 17/36 → 0; tỉ lệ giữ thuật ngữ của đáp án 0,950 → 0,990.
  - So câu trả lời thật (2026-12-04, 24 câu có prompt khác nhau, agent chấm mù, chủ dự án kiểm mẫu đồng ý 5/5): cũ đúng 15 · một phần 3 · sai 6; mới đúng 14 · một phần 6 · sai 4. Dựa vào nguồn 21 → 19, trích dẫn đúng 20 → 19. Ưu tiên: ngang 18, mới hơn 3, cũ hơn 3. Kết luận: không đổi rõ rệt, ít câu sai hơn; đề xuất gộp làm nền cho tầng đóng gói
  - Lỗi còn lại nằm ở model 4B: bịa chi tiết (pg-09, os-s6), từ chối dù nguồn có đáp án (pg-s1), sai kiểu dữ liệu (pg-s2). Kết quả chấm: `data/eval/drafts/answers-compare-ai-graded.json`

## Kết quả đo (36 câu, 3 video, 196 đoạn, Recall@5 / MRR)
Index gồm lời giảng + OCR đã lọc + VLM (giống index thật):

| `hybrid` (mặc định) | `hybrid_graph` | `vector` | `bm25` | `graph` |
|---|---|---|---|---|
| 0.92 / 0.79 | 0.89 / 0.71 | 0.83 / 0.76 | 0.86 / 0.72 | 0.74 / 0.53 |

Theo nhóm câu hỏi (`hybrid`): chỉ transcript 0.91/0.82 (lời giảng) · 0.80/0.73 (màn hình) · 1.00/1.00 (hình vẽ); thêm OCR đã lọc và VLM: 0.91/0.80 · 0.90/0.71 · 1.00/1.00.

Quy tắc mới `persistent_ratio: 0.6`: `hybrid` 0.92/0.80 (chỉ pg-07 đổi hạng), `vector` 0.86/0.75, `bm25` 0.89/0.73, `hybrid_graph` 0.89/0.70; bỏ thêm 42 dòng rác. Để tắt vì chế độ mặc định không đổi đáng kể.

Câu trả lời (đếm tự động, chưa phải điểm chấm): 35/36 câu có trích dẫn; 30/36 câu có ít nhất một nguồn trích trùng nguồn đúng.

Bộ nhỏ: chênh 1 câu ≈ 0.04 (lời giảng), 0.10 (màn hình), 0.33 (hình vẽ).

## Đang chờ chủ dự án
- **Việc mới sau đợt #114–#117** (xem giao diện T5, khoá và đo kế hoạch 09, lệnh kiểm JS mới): xem khối "Việc hiện tại (2026-12-19, tối)" ở đầu file.
- **Bật cờ mới (T2, chủ dự án tự chỉnh `configs/models.yaml` rồi tự khởi động lại `vskr serve`, không tự bật):** Chủ dự án đã bật cả 3 cờ trên máy (sửa cục bộ, chưa commit); mặc định trong repo vẫn tắt.
  - `embedding.cache: true` (lần dựng chỉ mục đầu vẫn tốn đủ thời gian để đổ đầy cache; từ lần sau thêm video chỉ nhúng đoạn mới);
  - `retrieval.overview_route: true` (lúc khởi động server dựng cổng cosine ở luồng nền ~5 s; câu tổng quan đầu tiên trên một video mất 40–100 s);
  - `retrieval.time_summary_disk_cache: true` (nên bật cùng `overview_route` để giữ bản tóm tắt từng phần qua các lần khởi động lại).
  - Kéo code mới bằng `git pull --autostash` để giữ các cờ sửa cục bộ, rồi tự khởi động lại `vskr serve`.
- **Cài đặt, vận hành và dọn dẹp (cần chủ dự án quyết hoặc tự làm từng mục):**
  - Cập nhật `yt-dlp` 2026.12.12 và `yt-dlp-ejs` 0.9.0: đã xong ở #106 (2026-12-18), `.venv` đã cài.
  - Chạy sao lưu lần đầu: `vskr backup --dest <ổ/thư mục>` (sao lưu ra ngoài máy có mã hoá bằng `restic` cần duyệt cài thêm).
  - GitHub: bật tuỳ chọn "Block command line pushes that expose my email".
  - Dọn worktree và nhánh đã gộp: 10 worktree trong `.agents/worktrees/` và 10 nhánh trên GitHub của #108–#117, cùng nhánh của PR tài liệu này. Các worktree `.claude/worktrees/agent-*` cũ đã dọn ngày 2026-12-18. Xoá cần chủ dự án duyệt.
  - Các việc cũ còn treo (chỉ đụng tới khi chủ dự án yêu cầu): đo verify đang dừng ở 58/120, export claude.ai, mốc chương chuẩn (`data/eval/chapters-gold.jsonl`), kiểm video `user-4a6f11cb6615`.
- Đã xử lý trước đó: #73 và loạt #92–#101 đã gộp; quyết định 2026-12-08 (DECISIONS 2026-12-08) đã thay bước kiểm 5 mẫu bằng chấm mù toàn bộ bởi agent thứ hai khác model, dùng bản đã kiểm cho 3 bộ câu hỏi nháp và bỏ kiểm nhãn bộ dò slide.

## Việc tiếp theo (theo thứ tự)
1. Đưa kết quả chấm 36 câu vào báo cáo; tổng hợp bằng `scripts/eval/summarize_answer_eval.py`. Câu trả lời được chấm là bản `extract` trong `data/eval/drafts/answers-compare.jsonl` (không phải `answers-review.md`, bản 11-22). Hai agent khác model chấm mù độc lập: Opus (2026-12-05, `answer-reviews-ai-2026-12-05.jsonl`) và Sonnet (2026-12-08, `answer-reviews-ai-sonnet-2026-12-08.jsonl`). **Đúng: 25 và 26/36, đồng ý 35/36 câu (kappa 0,93)**, lệch duy nhất pg-m3. Dựa vào nguồn: 27 và 27/36 nhưng chỉ đồng ý 28/36 (kappa 0,41); trích dẫn đúng: 30 và 28/36, đồng ý 28/36 (kappa 0,29). Hai tiêu chí sau chỉ là ước lượng vì file chỉ lưu 400 ký tự đầu mỗi nguồn. Trang `sample-check-36-2026-12-08.md` ghép điểm với nhầm bộ câu trả lời (lấy từ `answers-review.md`), không dùng
2. Phía sinh câu trả lời: bước 2 (so khớp từ) không gộp. Bước 3 (thêm luật vào prompt) đã thử 2026-12-06: bản 2 với 11 luật làm 4b kém đi (đúng 28 → 19), không dùng. Đổi model trả lời sang 9b (#54): đo lại mỗi model 3 lần trên 36 câu, câu có ý không nguồn 2–3 so với 6–10 của 4b, đúng 27–28 so với 24–25 (DECISIONS 2026-12-06, 2026-12-07). Còn lại: 9b từ chối sai 2–4/36 câu (`os-s4` và `pg-s4` ở cả 3 lần, `pg-09` 2 lần, `os-f3` 1 lần) và từ chối câu tổng quan chung chung; mỗi lần thử chỉ thêm một luật, so bằng 3 lần chạy mỗi cấu hình, chấm trong cùng một vòng. Kết quả chấm: `data/eval/drafts/prompt-2026-12-06-*` (prompt bản 2), `models-2026-12-06-*` (so 4b, 9b, gemma), `roles-2026-12-06-*` (luật mới, tách model theo vai), `overview-2026-12-07-*` (luật câu tổng quan), `multirun-2026-12-07-*` (đo lại 3 lần)
3. Các bước nâng cấp trong [ROADMAP.md](ROADMAP.md) mục 9, theo bản lọc ngày 2026-12-04: chia đoạn theo slide (PR C) → so bộ đọc chữ slide → reranker → chia chương + bộ chọn đường local/Gemini → đồ thị trạng thái v2 + khái niệm kiểu LinearRAG → tầng đóng gói → đánh giá 4 cách. Kế hoạch tìm kiếm đã duyệt ngày 2026-11-22 (chia tập chỉnh/tập đo, convex combination, Contextual Retrieval, reranker) vẫn giữ
4. Thêm video và câu hỏi: câu không có đáp án (để hiệu chỉnh `min_vector_score`), câu về đoạn code OCR đọc sai
5. Cookie khách hết hạn phía server (`docs/SECURITY-REVIEW.md` #2): đã xong (#40)
6. Tách `web/user/app.js` và `web/admin/admin.js` (cần thử tay trên trình duyệt); trang người học còn ghi cứng 500 ký tự
7. CI chạy test tự động trên GitHub: đã xong (#38, GitHub Actions, khoảng 1 phút mỗi lần)
8. Job và phiên admin không mất khi khởi động lại server: đã xong (#42)
9. Nút 👍/👎 cho câu trả lời của người học: đã xong (#48)
10. Giới hạn dung lượng `data/audit.jsonl`: đã xong (#39)
11. Câu hỏi theo mốc thời gian: đọc mốc và lấy đoạn theo thời gian đã xong (#50); khoảng dài trả lời bằng map-reduce đã xong (#51, DECISIONS 2026-12-05). #52: gộp tầng và lần trả lời cuối tính ngân sách theo `retrieval.time_answer_budget_ctx` 6144 thay cho `llm.num_ctx` 4096 (không được lớn hơn `time_map_num_ctx` 8192, Service kiểm). Đo lại 8 câu (r3, `data/eval/drafts/time-range-answers-2026-12-05-r3.jsonl`): khoảng 28 phút 25 lần gọi, 8 nguồn (trước 29 lần, 4 nguồn; 16 bản tóm tắt vẫn chưa vừa nên còn gộp 1 tầng); khoảng 13 phần 14 lần gọi, 13 nguồn (trước 23 lần, 4 nguồn). Chấm mù bởi hai agent độc lập (mỗi agent một file): map-reduce r3 so với `sample` phủ 72% so với 35%, được chọn 7/8, nhưng ý sai nhiều hơn `sample` (12 so với 7; cùng kiểu lỗi cũ: hiểu nhầm ASR nhiễu, kể chữ màn hình thành hành động); bản nâng cấp so với bản ở `main` phủ 71% so với 67%, ý sai 11 so với 18, được chọn 6, bản cũ 1, ngang 1. Chỉ 3/8 câu (pg-1, pg-3, pg-4) đi khác đường code, các câu còn lại khác nhau do LLM sinh ngẫu nhiên, nên 8 câu chưa đủ để kết luận về số ý sai. Lúc đo r3 GPU đang bận: phía Windows dùng GPU khoảng 50% (2,2 GB) ngay cả khi Ollama nghỉ, mỗi lần gọi map mất khoảng 6,5 giây so với 2,9 giây ở lần đo đầu (r1: 64 giây cho khoảng 28 phút, lúc đó còn gộp một lần). Khoảng 28 phút: đo r3 171 giây so với r2 233 giây; thử đầu-cuối 203 giây so với 380 giây ở vòng trước (số trong `scratchpad` của phiên, không lưu vào `data/`); cả bốn số đo lúc GPU bận nên chỉ so được với nhau. Thử đầu-cuối trên server tạm (cổng 8001, dữ liệu tạm) hai vòng: 12 kịch bản đạt, log không có Traceback. Khách (chưa đăng nhập) chỉ được hỏi khoảng tối đa `limits.guest.time_max_windows` 8 phần tóm tắt (khoảng 14 phút với video dày lời; 8 bản tóm tắt vừa ngân sách trả lời nên tối đa khoảng 9 lần gọi LLM), quá thì nhận câu nhắc chia khoảng hoặc đăng nhập (chủ dự án đồng ý 2026-12-06; thử đầu-cuối thấy khách hỏi khoảng 10 phút giữ GPU 84–108 giây). Lúc đo r3 và thử đầu-cuối chủ dự án đang chơi game. Đo lại khi GPU rảnh (r4, 2026-12-06, `time-range-answers-2026-12-06-r4.jsonl`): mỗi phần tóm tắt khoảng 4,2 giây; khoảng 28 phút 152 giây (map 68 giây, 8 lần gộp và trả lời 84 giây), 13 phần 49 giây, 10 phần 75 giây (riêng lần trả lời cuối 32 giây vì câu trả lời dài khoảng 6.900 ký tự), 5 phần 21–31 giây. Còn lại: khoảng 28 phút hơi quá mục tiêu khoảng 2 phút, phần tốn nhất là 8 lần gộp; admin "Thử hỏi" chưa dùng cơ chế này (cần thêm ô chọn video ở giao diện admin). Thử trên trình duyệt sau #54, #55: lần đầu thấy đổi nguồn bằng nhãn nguồn trong cuộc trò chuyện đã có chỉ đổi chữ trên giao diện, server vẫn tìm theo phạm vi đã lưu ("Cả thư viện"); #55 sửa. Chủ dự án thử lại 2026-12-06 trong cuộc trò chuyện mới gắn video PostgreSQL: cả hai câu theo khoảng đều có câu trả lời. Khoảng 12 phút mất gần 2 phút; 9b từ chối nên hiện đường dự phòng (13 bản tóm tắt nguyên văn). Khoảng 28 phút mất gần 1 phút; câu trả lời ngắn vì luật "ngắn gọn" của prompt trả lời. Chưa làm (để sau việc thuật ngữ): mục "Diễn biến từng phần" liệt kê mọi bản tóm tắt dưới câu trả lời theo khoảng; dòng chú thích "dựa trên các đoạn gần nhất tìm được trong thư viện" (`web/user/app.js` khoảng dòng 950) sai với câu hỏi theo khoảng. Vẫn còn lỗi 9b từ chối câu chung chung "Giải thích khái niệm quan trọng nhất" (4b trả lời); luật thêm cho câu tổng quan đã thử và không dùng (DECISIONS 2026-12-07)

12. Độ chính xác thuật ngữ (chủ dự án chọn ưu tiên độ chính xác, 2026-12-07). Lỗi gốc nằm ở ASR: video PostgreSQL ghi "post web" 20 lần thay PostgreSQL, không lần nào ghi đúng DBeaver ("dv.io", "D.B.Ever"), "Couchy" thay countries, "WeCommit Depth" thay wecommit_dev, "Asian plan" thay explain plan; chữ trên màn hình ghi đúng các từ này (PostgreSQL 410 lần, DBeaver 21, countries 192, wecommit_dev 32). Model tóm tắt và trả lời chỉ chép lại lỗi đó. Kế hoạch: (1) ASR nhận thuật ngữ trên màn hình làm `hotwords` (theo SlideSpeech, ICASSP 2024), PR `feat/asr-screen-hotwords`, mặc định tắt, ghi bản thử ra `transcript.hotwords.json`; (2) chủ dự án chạy `vskr asr --video OUlLQK_gN8k --screen-hotwords --out-stem transcript.hotwords --force` (GPU), agent dựng trang nghe so sánh A/B những chỗ hai bản khác nhau, chủ dự án chấm, có kiểm cả chỗ ASR chèn thuật ngữ không được nói; (3) bộ câu hỏi thuật ngữ (agent soạn từ chữ slide, chủ dự án duyệt), đo trước/sau, mỗi bản 3 lần. Đã làm (2026-12-07): (1) gộp #57; (2) chủ dự án chạy thử và nghe mù 30 chỗ khác nhau (#58): bản hotwords đúng hơn 17, bản cũ 8, ngang 4, cả hai sai 1, không chỗ nào bị chèn thuật ngữ (kiểm dấu p ≈ 0,11, chưa đủ chắc); tác dụng phụ: đoạn dài gấp khoảng 4 lần (trung vị 2,5 → 10 giây), mốc trích dẫn thô hơn. Đang làm: `--word-timestamps` chia lại đoạn ở cuối câu (PR #59, mặc định tắt; review độc lập: không lỗi chắc chắn, đã sửa 6 rủi ro, trong đó cờ này cũng bắt buộc `--out-stem`). Bật mốc từng từ thì faster-whisper giải mã hơi khác, nên kết quả nghe 17/8 ở trên không áp thẳng cho bản mới: so bản mới với `transcript.hotwords.json` bằng `compare_transcripts.py`. Đo mức hệ thống với `transcript.hotwords.json` (PR #60, `eval_variants.py --transcripts`, chỉ mục tạm, 36 câu, hybrid): chỉ transcript 0.89/0.79 → 0.92/0.86 (6 câu đổi, 4 lên 2 xuống); cấu hình đang dùng 0.93/0.82 → 0.94/0.80, tức gần như không đổi vì chữ màn hình đã có trong chỉ mục; bộ 36 câu không nhắm vào thuật ngữ. 15 câu hỏi thuật ngữ nháp chờ chủ dự án duyệt: `data/eval/drafts/terms-2026-12-07-review.md` (+ `.jsonl`). Chủ dự án chạy bản thử 2 (`--screen-hotwords --word-timestamps --out-stem transcript.hotwords2`, 203 giây, 1216 đoạn): đoạn trung vị 3,8 giây, dài nhất 10 giây (bản cũ 2,5 / 25,7; bản hotwords 10 / 51). Thuật ngữ đúng ngang bản hotwords ('post web' 22 → 0, PostgreSQL 1 → 26, DBeaver 0 → 5, tablespace 11 → 40, 'Asian plan' 2 → 0); vẫn sai 'Couchy' (countries), 'MyMap' (mind map). Chữ khác bản hotwords 8% số từ. Bản hotwords có 2 câu Whisper bịa (14:53 "Hãy subscribe cho kênh Ghiền Mì Gõ…" thay cho lời giảng, 60:00 "以上!"); bản cũ và bản thử 2 không có. Đo 36 câu (hybrid, `data/eval/drafts/variants-hotwords2-2026-12-07.json`): cấu hình đang dùng 0.93/0.82 → bản thử 2 0.97/0.82 (7 câu đổi, 4 lên 3 xuống; video PostgreSQL 0.85/0.72 → 0.94/0.73); chỉ transcript 0.89/0.79 → 0.92/0.84. Có xu hướng tốt hơn nhưng 36 câu chưa đủ để kết luận. Kết quả nghe 17/8 ở trên là của bản hotwords, không áp cho bản thử 2, nên đã dựng trang nghe mù mới (bản cũ với bản thử 2, 30 chỗ): `data/eval/drafts/asr-ab-2026-12-07-v3/`. Chủ dự án nghe xong: bản thử 2 đúng hơn 15, bản cũ 11, ngang 2, cả hai sai 2, không chỗ nào chèn từ (kiểm dấu p ≈ 0,56, không kết luận được; yếu hơn bản hotwords 17/8). Bản thử 2 sai ở chỗ bản cũ đúng: "transaction" → "chatsun", "Postgres" nói ra → "PostgreSQL", countries → "cao chi"/"call tree", dấu tiếng Việt ("tầm quan" → "tẩm quan", "cẩn trọng" → "cận trọng"). Bộ 15 câu hỏi thuật ngữ (agent soạn, agent độc lập kiểm `terms-2026-12-07-check.md`, chủ dự án xem: "đa số đúng"; bản dùng để đo `terms-2026-12-07-v2.jsonl`, chi tiết chưa xác nhận đã bỏ khỏi đáp án). Tìm đoạn (cấu hình đang dùng, hybrid): bản cũ 0.73/0.61 → bản thử 2 0.80/0.63. Câu trả lời (qwen3.5:9b, mỗi bản 3 lần, chấm mù Opus + Sonnet cùng một lượt, đồng ý 58/59): đúng 5/15 → 7–8/15 ở cả 3 lần (lên pgt-01 DBeaver, pgt-07 restore, pgt-10 upper/lower; Opus chấm pgt-08 xuống vì ghi "postgres" thay "super user"), từ chối sai 3–4 → 1, câu có ý không nguồn 3 → 4,3, thuật ngữ sai trong câu trả lời 0,3 → 2 ("Sequential SQL scan" do hotwords chèn "SQL"; pgt-11 chép lời nhận dạng hỏng). Ba lần chạy gần như giống nhau nên đây gần như một lần đo trên 15 câu. Ở cả hai bản, 7 câu vẫn sai: pgt-06, pgt-12 không tìm được đoạn; pgt-03, 05, 11, 13, 14 tìm đúng đoạn nhưng câu trả lời vẫn sai hoặc thiếu. File: `data/eval/drafts/terms-2026-12-07-{answers-*,blind-key,grades-*}`, `variants-terms-2026-12-07.json`. Chủ dự án quyết (2026-12-07): không tìm nguyên nhân 7 câu sai ở cả hai bản. Chủ dự án thay `transcript.json` của video PostgreSQL bằng bản thử 2 (2026-12-07): bản cũ sao lưu ở `transcript.before-hotwords.{json,txt,srt}`, chỉ mục dựng lại (218 đoạn, video PostgreSQL 162 đoạn, 'post web' 0 lần, DBeaver 33 lần), server khởi động lại. Thử bằng `vskr ask "Ngoài pgAdmin 4, thầy giới thiệu công cụ đồ hoạ nào?"` (hybrid): trả lời DBeaver, trích 3 đoạn của video PostgreSQL, LLM 13,6 giây. Muốn quay lại: chép `transcript.before-hotwords.*` đè lên `transcript.*` rồi chạy lại `vskr index`. Số đo 36 câu ghi ở các mục khác trước ngày này là của bản chép lời cũ. Giới hạn đã biết: danh sách còn chữ rác OCR ("Lcgic", "Juiliner"); bỏ cả thuật ngữ trùng âm tiết tiếng Việt ("bin", "min", "sum", "mov"); hotwords cố định cho cả phần 15 phút; ingest chạy ASR trước OCR nên video mới chưa dùng được

Mục 7–10 lấy từ nhánh cũ `feat/vskr-hardening` (2026-11-14). Phần còn lại của nhánh đó đã được làm lại trong `main`; code của nhánh viết cho cấu trúc thư mục cũ nên không dùng lại được, phải viết lại. Nhánh đã xoá ngày 2026-12-04 (commit `010519f`).

## Tạm hoãn
- Đọc code tốt hơn (VLM đọc nguyên văn, VietOCR, Surya): câu màn hình đã đạt 0.90. Ứng viên mới là SenOCR-Vi (chạy bằng transformers, không cần Paddle), cần duyệt tải khoảng 4 GB; xem [ROADMAP.md](ROADMAP.md) mục 6
- Lọc chữ trên poster trong vùng camera: chỉ 7 dòng, quy tắc theo tần suất dễ xoá nhầm nội dung
- Video tối đa 5 tiếng; firewall chặn SSRF (cần khi mở cho người dùng thật)
- `fitz` → `pymupdf`; dọn cache uv (~20 GB) và thu gọn ổ ảo WSL

## Ghi chú
- Ollama phải chạy thì hệ thống mới trả lời được câu hỏi (trang web và `vskr ask`). Từ 2026-12-08 chủ dự án chạy `ollama serve` trong một terminal VS Code để xem log và quản lý (chủ dự án chọn); đóng terminal đó hoặc VS Code là tắt Ollama. Agent không tự bật Ollama chạy nền; cần Ollama để đo thì nhờ chủ dự án bật. Kiểm Ollama đang chạy: `curl -s localhost:11434/api/version`. Trước đó (2026-11-20 → 12-07) Ollama chạy nền tách khỏi terminal, log ở `~/.ollama/logs/serve.log`
- Server cần "Tải lại chỉ mục" (trang admin) hoặc khởi động lại sau mỗi lần chạy `vskr index`
- Ngày 2026-11-21 WSL khởi động lại, Ollama và server đều tắt; bật lại theo thứ tự: `ollama serve` rồi `vskr serve`
- Backup: ~/vskr-backup-2026-11-19 · Ổ C: còn 28 GB (đầy 95%) ngày 2026-11-28, kiểm `df -h /mnt/c` trước khi tải model
- Ngày 2026-11-28 bản `~/vskr` còn chậm 2 commit so với GitHub (#22, #23): cần `git pull` khi server đang tắt
