# Tóm tắt rà soát bảo mật VSKR

## Kết luận

**Chưa nên mở ingest URL cho người dùng không tin cậy nếu chưa có egress firewall/container chặn đích
không-public trên cả IPv4 và IPv6.** Trong code, kết nối tải của yt-dlp đã được ghim IP, mọi lần chuyển
hướng được kiểm tra lại, và bộ tải FFmpeg/HLS gốc với URL mạng bị từ chối. Firewall vẫn là lớp phòng thủ
thứ hai bắt buộc trước khi mở cho người ngoài.

Các patch vòng 1–4 của đợt review đã được áp vào repo (PR #5, ngày 2026-11-19). Bảng dưới được đối chiếu
lại với code ngày 2026-11-20. Cột "Vị trí" ghi tên hàm thay cho số dòng, để không bị lệch khi code thay đổi.

## Các phát hiện

| # | Mức | Vị trí | Trạng thái (đối chiếu 2026-11-20) | Độ tin cậy |
|---|-----|--------|-----------------------------------|------------|
| 1 | 🟠 HIGH | `pipeline/safe_ytdlp.py` (`SafeYoutubeDL.dl`, `PinnedHTTPHandler`, `PinnedRedirectHandler`), `pipeline/url_safety.py` | **Đã giảm nhẹ trong code, còn mở cho tới khi có firewall.** Kết nối tải ghim vào IP đã kiểm tra (chống DNS rebinding), chuyển hướng được kiểm tra lại, và FFmpeg/HLS gốc với URL mạng bị từ chối. Có test: `test_live_hls_selected_for_ffmpeg_is_rejected_before_network_download`, `test_native_hls_and_external_protocol_downloaders_fail_closed`. Khách chỉ được nạp URL khi đã bật `ingest.guest_url_ingest_enabled` và đặt `VSKR_EGRESS_FIREWALL_CONFIRMED=true`; từ 2026-12-18 người học cũng cần xác nhận này (#7), trừ khi chủ dự án bật `ingest.learner_url_ingest_without_firewall`. Đã có `scripts/ops/egress-firewall.sh` (nftables bảng `inet vskr_egress`, dự phòng iptables; lệnh `plan`/`apply`/`status`/`remove`) và `vskr doctor --egress` để xác minh, cách dùng ở README mục "Tường lửa egress". Phạm vi: chặn LAN/metadata/dải đặc biệt; localhost (`127.0.0.1`, Ollama, API admin, IP `eth0` của máy) KHÔNG được tường lửa bảo vệ vì `lo accept` đứng trước, SSRF tới localhost chỉ do `url_safety` + ghim IP chặn (muốn chặn bằng tường lửa cần chạy yt-dlp bằng UID riêng `meta skuid` hoặc netns riêng, làm sau). Trước `apply` nên kiểm cú pháp bằng `nft -c -f`. **Vẫn mở cho tới khi chủ dự án chạy `apply` và `vskr doctor --egress` báo mọi đích bị chặn**; luật mất khi khởi động lại WSL. Chưa thử mạng thật. | 8/10 |
| 2 | 🟢 ĐÃ SỬA (2026-12-05) | `access/accounts.py` (`guest_identity_status`, `register_guest_identity`, `set_guest_cookie`, `optional_learner_or_admin`) | Server kiểm hạn **trượt** của danh tính khách, khớp `Max-Age` 30 ngày của cookie: bảng `guest_identities(owner_id HMAC, first_seen, last_seen)`; `last_seen` chỉ được gia hạn khi route đặt lại cookie (`set_guest_cookie`: `GET`/`POST /api/projects`, `POST /api/ingest`, `POST /api/documents`), nên hạn ở server và trình duyệt bằng nhau; quá hạn thì coi như khách mới (không thấy dữ liệu riêng cũ). Route chỉ đọc và token lạ không ghi DB; mỗi lần ghi dọn luôn bản ghi quá hạn. Token phát trước khi có bảng chỉ được ân hạn khi lúc tạo bảng DB đã có dữ liệu khách cũ (`schema_migrations: guest-identities-grace-v1`), tới mốc đó cộng 30 ngày, và token ân hạn bị tính như danh tính mới (giới hạn theo IP), nên token tự chọn không ghi được bản ghi không giới hạn. Còn lại: hạn trượt nên token bị lộ mà vẫn được dùng đều trên route đặt cookie thì không hết hạn (giống trình duyệt); dữ liệu của khách quá hạn vẫn trên đĩa, chỉ không truy cập được. Test: `tests/access/test_guest_expiry.py` (13 test). | 9/10 |
| 3 | 🟡 MEDIUM | `retrieval/index.py` (`build`), `api/handlers/jobs.py` (`_rebuild_index`) | **Còn mở (thiết kế).** Mỗi lần dựng lại chỉ mục, toàn bộ đoạn được nhúng lại. Đo thật ngày 2026-11-20: 196 đoạn nhúng trong 15 giây trên CPU (E5-small). Ổn ở quy mô hiện tại; kho lớn hơn sẽ cần nhúng tăng dần. | 8/10 |
| 4 | 🟡 MEDIUM | `api/handlers/ask.py` (`limits.ask_gpu_wait_s`, `ask`, `gpu_lock.py`), `service.py` (`Service.ask`) | **Thiết kế có chủ đích.** Câu hỏi chờ khe GPU dùng chung tối đa `limits.ask_gpu_wait_s` (10 giây) rồi trả 503 kèm `Retry-After`; khoá có ưu tiên (câu hỏi xếp trước bước job đang chờ) nhưng không chiếm quyền bước đang chạy. Có test mô phỏng khoá bị giữ; chưa đo khi ASR/OCR thật đang chạy. | 8/10 |
| 5 | ⚪ LOW | `configs/models.yaml` (`retrieval.min_vector_score: null`), `scripts/eval/calibrate_retrieval_threshold.py` | **Còn mở.** Ngưỡng từ chối câu hỏi chưa bật. Đã có 36 câu hỏi đã duyệt trong `data/eval/questions.jsonl`, nên chạy được script hiệu chỉnh cho phía có đáp án; vẫn thiếu câu hỏi không có đáp án để đo tỉ lệ nhận nhầm. | 9/10 |
| 6 | 🟢 ĐÃ XỬ LÝ | repo, `.github/workflows/tests.yml` | `vskr-ui-redesign.zip` và `:Zone.Identifier` đã gỡ khỏi repo (PR #6). CI GitHub Actions chạy toàn bộ test Python và test Node mỗi lần push hoặc mở PR; từ 2026-12-18 kiểm cú pháp đủ 7 file JS (trước đó chỉ `web/admin/admin.js`). | 10/10 |
| 7 | 🟢 ĐÃ QUYẾT | `api/public.py` (`public_ingest`), `configs/models.yaml` (`ingest.learner_url_ingest_without_firewall`) | **Đã quyết và sửa (2026-12-18, kế hoạch `docs/plans/05-security-7-8-9-2026-12-18.md`).** Chủ dự án giao làm theo khuyến nghị được đồng thuận: [OWASP SSRF Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html) yêu cầu phòng thủ cả lớp ứng dụng lẫn lớp mạng ("both layers will be hardened") và không coi người dùng đã đăng nhập là an toàn hơn, mà đăng ký tài khoản đang mở (5 tài khoản/giờ/IP). Nay người học nạp URL cũng cần `VSKR_EGRESS_FIREWALL_CONFIRMED=true` như khách; chưa xác nhận thì nhận 403 tiếng Việt (tải tệp lên thay thế; quản trị viên bật tường lửa bằng `scripts/ops/egress-firewall.sh`, kiểm bằng `vskr doctor --egress`). Chủ dự án có thể chủ động chấp nhận rủi ro bằng `ingest.learner_url_ingest_without_firewall: true` (mặc định `false`; allowlist tên miền và ghim IP của phát hiện #1 vẫn chạy). Upload file, ingest của admin và cổng của khách giữ nguyên. Test: `tests/api/test_api_ingest.py` (`test_learner_url_ingest_needs_firewall_or_explicit_risk_acceptance` và 2 test kèm). | 9/10 |
| 8 | 🟢 ĐÃ XỬ LÝ | `pipeline/documents.py` (`_extract`, `_check_docx`), `configs/models.yaml` (`ingest.document_limits`) | **Đã sửa (2026-12-18, kế hoạch 05).** Theo hướng dẫn chống bom giải nén ([CPython issue 36462](https://bugs.python.org/issue36462), [issue 39341](https://bugs.python.org/issue39341), [Sonar RSPEC-5042](https://rules.sonarsource.com/python/RSPEC-5042)): DOCX được kiểm số thành phần, kích thước khai báo, rồi đọc thật từng thành phần theo khối và dừng ngay khi vượt, trước khi python-docx mở; header ZIP khai sai kích thước (zipfile báo sai CRC) cũng bị từ chối. PDF bị từ chối khi vượt số trang; tổng ký tự trích ra (mọi định dạng) có giới hạn và dừng đọc sớm. Giới hạn nằm trong `ingest.document_limits` (2000 trang, 10 triệu ký tự, 5000 thành phần, 64 MiB mỗi thành phần, 256 MiB cả tệp), đặt rộng, **chưa đo trên file thật**. Người học thấy lý do tiếng Việt (`DocumentLimitError`) thay cho câu lỗi chung. Còn lại: `zipfile` vẫn đọc toàn bộ danh mục của tệp ZIP trước khi đếm thành phần (bộ nhớ bị chặn bởi hạn mức tải lên); một trang PDF đơn lẻ cực lớn vẫn được trích hết trước khi bị đếm. Test: `tests/pipeline/test_documents.py`. | 7/10 |
| 9 | 🟢 ĐÃ XỬ LÝ | `backup.py` (`create_backup`, `_keeps_private_mode`, `--include-env`) | **Đã sửa (2026-12-18, kế hoạch 05).** Theo [Microsoft Learn "File permissions for WSL"](https://learn.microsoft.com/windows/wsl/file-permissions), quyền Linux trên ổ Windows (`/mnt/*`, DrvFs) chỉ được lưu khi gắn ổ với `metadata`. Nay khi có `--include-env`, trước khi ghi gì vào đích, công cụ tạo một file thử, `chmod 0600`, đọc lại quyền rồi xoá; quyền không giữ được thì từ chối và chỉ cách bật `metadata` trong `/etc/wsl.conf` hoặc chọn đích trong Linux. Sau khi chép `env/.env` còn kiểm lại quyền 0600 (sai thì xoá cả bản `.partial`). Sao lưu không kèm `.env` vẫn chạy như cũ (dữ liệu cá nhân trong `data/` trên `/mnt/*` vẫn không giữ được 0600: xem README). Test: `tests/test_backup.py`. | 8/10 |

### Đã xử lý thêm sau đợt review

- Bộ test từng ghi vào `data/` thật (tạo khoá khách, DB tài khoản, chạy migration). Nay cả bộ test chạy
  trên thư mục tạm, có test canh `tests/test_data_isolation.py` (PR #10).
- OCR đọc cả khung chat của buổi học, trong đó có mã số sinh viên. Các dòng có dãy từ 9 chữ số bị bỏ trước
  khi lập chỉ mục (PR #13); file OCR gốc vẫn nằm trên máy, trong `data/` (không đưa lên git).
- `util.source_link` từng coi `evilyoutube.com` là YouTube. Nay chỉ nhận đúng tên miền YouTube và tên miền
  con của nó (`util.is_youtube_host`, PR #15).
- Kiểm tra URL báo lỗi `UnsafeUrlError` và không còn phụ thuộc FastAPI; API vẫn trả 400 với thông báo cũ (PR #15).
- Giới hạn upload, import câu hỏi, hỏi đáp và địa chỉ Ollama chỉ còn nằm trong `configs/models.yaml`
  (PR #15 và PR sửa lỗi nhỏ ngày 2026-11-20).
- Phiên admin và job được lưu ra đĩa (`data/admin_sessions.sqlite3`, `data/jobs.sqlite3`, quyền 0600). DB phiên chỉ giữ băm SHA-256 của token (token thô nằm trong cookie HttpOnly), cùng CSRF, mốc thời gian và dấu của cấu hình admin (tên đăng nhập + hash mật khẩu): đổi mật khẩu thì mọi phiên cũ mất hiệu lực, kể cả phiên đang trong bộ đệm. Hạn 8 giờ/60 phút giữ nguyên; `last_seen` ghi xuống DB tối đa mỗi phút một lần; DB lỗi thì từ chối phiên; đăng xuất xoá trong DB trước. Ai đọc được `data/` thấy CSRF của phiên còn hạn (vô dụng nếu không có token phiên) và URL/đường dẫn nguồn trong bản ghi job. Muốn thu hồi mọi phiên thì đổi mật khẩu hoặc xoá `data/admin_sessions.sqlite3`. Job đang xoá dở lúc server tắt thành lỗi chỉ xoá lại được, không thử lại.
- Cookie người học được xoá với cùng thuộc tính `SameSite=Strict` như lúc đặt.
- Đợt rà soát 2026-12-18 (kế hoạch `docs/plans/03-review-bugfixes-2026-12-18.md`, nhánh `fix/review-bugs-2026-12-18`):
  - Mọi route không phải upload có giới hạn body `limits.max_json_body_bytes` (1 MiB) ở `UploadBodyLimitMiddleware`, áp trước khi FastAPI đọc và parse body; trước đó `/api/ask` và các route JSON không có giới hạn. Body không có `Content-Length` vượt giới hạn cũng trả 413 (trước đó thành 400). Middleware chỉ tra phiên người học cho ba route upload, không còn ghi SQLite với mọi request.
  - Video và tài liệu của người học hoặc khách được ghi `meta.json` riêng tư kèm `owner_id` ngay lần ghi đầu (`ingest`, `ingest_file`, `ingest_document` nhận `owner_id`); trước đó có một khe nhỏ nội dung được ghi `public` không chủ rồi job mới đổi sang `private`.
  - Đăng nhập admin thiếu tên đăng nhập trả 422 và ghi audit `invalid_request`; trước đó lỗi 500 không được ghi audit.
  - `accounts._connect` chạy khối tạo bảng/migration một lần theo `PRAGMA user_version`; `get_session` chỉ ghi `last_seen` mỗi 60 giây như phiên admin, nên hạn idle của phiên người học có thể đến sớm tối đa 60 giây.

### Đã xác minh trong đợt review

- **A3 access matrix:** guest được hỏi public và private thuộc guest cookie hiện tại; không được hỏi private của guest khác. Learner chỉ được hỏi public và private của mình; admin bypass visibility. Anonymous không có owner ID chỉ thấy public. Test ma trận và test guest rate-limit chạy xanh. Cookie bị thiếu hoặc giả mạo không truy cập private. Expiry phía server đã xử lý ở finding #2.
- **B7:** ingest từ chối livestream và `duration=None` trước download; video thường có duration hợp lệ vẫn đi tiếp. Đã kiểm tra bằng yt-dlp giả, không tải video thật.
- **C3/C4:** test prompt injection và câu hỏi/source được escape, test câu trả lời không citation có `sources=[]`, và test ngân sách prompt với chuỗi dài/Unicode đều xanh.
- **C5:** BM25 tính IDF từ tập `allowed_docs`; permission mask được cache theo `frozenset` các source được phép, giới hạn LRU 512. Test scope khác nhau trả mask khác nhau. Trên Python 3.12.16, benchmark tổng hợp 10k chunks, 200 truy vấn/repeat: median khoảng **0.720 ms/query** với một scope lặp và **0.747 ms/query** với 200 scope khác nhau. Đây là benchmark synthetic, không phải số đo production.
- **D2:** forwarded HTTPS chỉ được tin từ peer khớp `VSKR_TRUSTED_PROXIES`; test IPv4/IPv6 trusted peer và untrusted peer xanh. Chưa thử qua reverse proxy thật.
- **C2:** đã thêm JSON schemas và script tổng hợp nhãn người đánh giá cho correctness/grounding/citation; không có ground truth hoặc nhãn mẫu tự tạo, và chưa có kết quả chất lượng.
- **D5 repo hygiene:** đã dọn phần file rác (PR #6); phần còn lại xem phát hiện #6.

## Thay đổi test trong đợt review vòng 1–3 (lịch sử)

Các test được thay đổi hoặc thêm so với HEAD lúc đó:

| Test file | Lý do | Đánh giá độ chặt |
|---|---|---|
| `tests/access/test_access_control.py` | Đưa `/api/projects` vào danh sách route được phân loại; cô lập state auth giữa test. | Không bỏ assertion quyền. |
| `tests/access/test_accounts.py` | Quota project/guest, HMAC migration, retrieval theo owner; vòng 3 thêm token opacity và cookie Max-Age. | Migration chạy lặp được kiểm tra byte-for-byte; không nới quyền. |
| `tests/web/test_admin_url_safety.cjs` | Test URL không cho phép `javascript:` và chỉ chấp nhận path cùng origin. | File test mới. |
| `tests/api/test_api_ingest.py` | Cập nhật test theo guest/learner ingest cần `project_id`; thêm cleanup, quota, concurrent active-job và document quota. | Test “unauthenticated upload denied” được thay bằng test guest upload vì guest ingest là route public theo hợp đồng; admin bị từ chối URL ingest được kiểm tra riêng. |
| `tests/api/test_ask_limits.py` | Fixture Service có `index.chunks` cho lọc visibility mới. | Chỉ bổ sung fixture. |
| `tests/access/test_auth.py` | Trusted proxy, IPv6 và tách learner/admin failure counters. | Thêm coverage, không xóa kiểm tra cũ. |
| `tests/test_integration.py` | Metadata fixture khai báo `public`; cập nhật kỳ vọng câu trả lời không citation thành `sources=[]`. | Đây là thay đổi hợp đồng có chủ đích; đã ghi vào ACCESS_MATRIX. |
| `tests/retrieval/test_bm25_fusion.py` | Kiểm tra BM25 IDF chỉ dùng tài liệu được phép. | Thêm kiểm tra riêng. |
| `tests/api/test_public_api.py` | Project/API contract, guest owner HMAC, visibility, hybrid mode và rate limit. | `shared_only=True` đổi thành `False` cho ask guest để hỗ trợ private của chính guest; test guest khác vẫn bị từ chối. |
| `tests/retrieval/test_retriever.py` | LRU cache giới hạn và phân biệt tập quyền. | Vòng 3 siết assertion từ `<513` thành `==512`; không làm yếu kiểm tra. |
| `tests/test_risk_probes.py` | Mock probes cho C3/C4, B1/B4/B7, C1 và D2/D4. | Mọi kết luận từ mocks được ghi rõ; không coi là đo GPU/Ollama/proxy/network thật. |
| `tests/scripts/test_answer_evaluation.py` | Kiểm tra percentile candidate và validation/tổng hợp nhãn người đánh giá. | File mới, không chứa dữ liệu ground truth. |
| `tests/pipeline/test_safe_ytdlp.py` | DNS rebinding, IP pinning, redirect/private IP, IPv6/CGNAT và không có HTTP fallback không pin. | Mock DNS/socket, không có truy cập mạng ngoài. |
| `tests/access/test_visibility.py` | Ma trận anonymous/guest/learner/admin × public/private. | File mới. |

## Kiểm chứng

- Baseline vòng 1+2: **185 passed, 22 subtests** (đã xác nhận trước khi tiếp tục).
- Full Python suite sau vòng 3, Python 3.12.16, `VSKR_COOKIE_SECURE=false`,
  data/TMPDIR cô lập: **206 passed, 41 subtests**.
- Node suite: **2 passed**.
- `git apply --check` vòng 3 thành công khi áp sau patch vòng 1 và vòng 2.
- `git diff --check` không có lỗi whitespace.
- Repo gốc không bị thay đổi bởi quá trình review; file này là commit summary được yêu cầu riêng.
- Ngày 2026-11-20 (sau khi sắp xếp lại code và sửa lỗi nhỏ): **274 test Python** và **2 test Node** đều đạt.

## Chưa đo trên môi trường thật

- SSRF: không gọi mạng thật; firewall egress đã có script nhưng chưa được áp dụng/xác minh trên máy chủ.
- B1: đã có số đo dựng lại thật ở phát hiện #3; muốn đo theo nhiều cỡ kho thì chạy `PYTHONPATH=backend/src python scripts/bench/benchmark_rebuild.py --limits 1,5,20,all` trên máy có dữ liệu, embedding model và Ollama thật.
- B4/GPU: `PYTHONPATH=backend/src python scripts/bench/benchmark_ask_lock.py --question "..." --hold-seconds 12 --ask-timeout 10` chỉ mô phỏng lock. Đo ASR thật cần chạy ingest video hợp lệ trong khi gửi ask đồng thời và thu latency/error rate trên GPU đích.
- D2: cấu hình `VSKR_TRUSTED_PROXIES` bằng IP/CIDR của reverse proxy thật; kiểm thử HTTPS GET không có Origin qua proxy và một request từ peer không tin cậy.
- 200 người dùng: chưa có load-test scenario với 200 identity/IP profile; không dùng một IP để giả lập 200 guest vì rate limit sẽ làm sai kết quả.
- C1/C2: đã có 36 câu hỏi có đáp án (đã duyệt); vẫn cần câu hỏi không có đáp án và nhãn đánh giá câu trả lời/trích dẫn do người hiểu học liệu chấm.
