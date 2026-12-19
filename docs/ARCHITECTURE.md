# Kiến trúc VSKR

VSKR biến video bài giảng và tài liệu thành nguồn hỏi đáp tiếng Việt. Mỗi câu trả lời trích dẫn đoạn video (kèm mốc thời gian) hoặc mục tài liệu mà nó dựa vào. Cả hệ thống chạy trên một máy: WSL2, GPU RTX 4060 Laptop 8 GB.

Các hình dưới đây viết bằng Mermaid nên GitHub tự vẽ. Tên module trong hình tính từ `backend/src/vskr/`.

## Các khối chính

```mermaid
flowchart TB
    u_learner["Người học / Khách<br/>web/user (PWA)"]
    u_admin["Quản trị viên<br/>web/admin"]
    u_cli["Dòng lệnh vskr<br/>cli.py"]

    subgraph g_api["Lớp API · api/"]
        a_mw["Middleware<br/>chặn upload quá lớn, header bảo mật"]
        a_public["public.py<br/>trang và API cho người học, khách"]
        a_admin["admin.py<br/>trang quản trị, /api/admin (có /api/admin/feedback), /api/eval"]
        a_limits["limits.py<br/>giới hạn câu hỏi"]
    end

    acc["access/<br/>auth · accounts · visibility · audit"]

    subgraph g_handlers["Nghiệp vụ · api/handlers/"]
        h_jobs["jobs<br/>hàng đợi nạp, dựng chỉ mục"]
        h_library["library<br/>thư viện, xoá, quyền mở file"]
        h_ask["ask<br/>nhận câu hỏi"]
        h_eval["evaluation<br/>bộ câu hỏi, chấm điểm"]
        h_graph["graph<br/>xem đồ thị tri thức"]
        h_runtime["runtime<br/>service dùng chung, khoá GPU"]
    end

    subgraph g_core["Lõi xử lý"]
        c_pipeline["pipeline/<br/>tải video, dò cảnh, ASR, frame, OCR, VLM, tài liệu"]
        c_retrieval["retrieval/<br/>chia đoạn, lọc chữ rác, embedding bge-m3, BM25, đồ thị, tìm 5 chế độ"]
        c_service["service.py + qa.py<br/>tìm kiếm rồi gọi LLM, gắn trích dẫn"]
    end

    s_data[("data/<br/>videos, documents, index, eval,<br/>accounts.sqlite3, admin_sessions.sqlite3,<br/>jobs.sqlite3, audit.jsonl (xoay vòng)")]
    x_ollama["Ollama · qwen3.5:9b + gemma4:e4b<br/>localhost:11434"]

    u_learner -->|HTTP + cookie phiên| a_public
    u_admin -->|HTTP + CSRF| a_admin
    g_api -->|phiên, quyền xem| acc
    g_api -->|gọi handlers.module| g_handlers
    g_handlers -->|gọi lõi| g_core
    u_cli -.->|gọi thẳng lõi, bỏ qua API và phân quyền| g_core
    c_pipeline -->|ghi file từng bước| s_data
    c_retrieval -->|ghi, đọc index/| s_data
    acc -->|tài khoản, nhật ký| s_data
    c_service -->|/api/chat| x_ollama
```

- Trình duyệt chỉ gọi lớp API. API hỏi `access/` về phiên và quyền, rồi gọi `api/handlers/`; handlers mới gọi xuống lõi.
- Import trong `api/handlers/` chỉ đi một chiều: `runtime ← jobs ← library` và `runtime ← ask, evaluation, graph`. Trạng thái dùng chung (service, các khoá, danh sách job) chỉ nằm trong `runtime`.
- Server có 66 đường dẫn: 41 trong `public.py`, 25 trong `admin.py`. Quyền của từng đường dẫn ghi ở [ACCESS_MATRIX.md](ACCESS_MATRIX.md).
- Job nằm trong `data/jobs.sqlite3` và phiên admin trong `data/admin_sessions.sqlite3` (chỉ lưu băm SHA-256 của token), nên còn sau khi khởi động lại; `_jobs` và `auth._sessions` chỉ là bộ đệm RAM. Lúc khởi động, job đang chờ hoặc đang chạy được đổi sang lỗi (không chạy tiếp), người dùng bấm Thử lại. Cũng lúc đó, bản ghi job đã xong cũ hơn `jobs.keep_done_days` ngày bị xoá; job lỗi được giữ. Hàng đợi một luồng và các khoá GPU vẫn ở RAM. Tài khoản, phiên và lịch sử hội thoại của người học nằm trong SQLite.

## Nạp video

```mermaid
flowchart LR
    subgraph g_visual["Bước có ảnh: lỗi chỉ thêm cảnh báo"]
        s3["3 · Trích frame<br/>frames.py"]
        s4["4 · OCR · GPU<br/>ocr.py"]
        s6["6 · VLM · GPU<br/>vlm.py"]
        s7["7 · Dò slide<br/>slide_change.py"]
        s8["8 · OCR slide · GPU<br/>slide_ocr.py"]
        s9["9 · Phân loại màn hình · GPU<br/>slide_classify.py"]
        s10["10 · Chép chữ code · GPU<br/>code_text.py"]
    end
    s1["1 · Tải video<br/>ingest.py"]
    s2["2 · Dò phân cảnh<br/>frames.py"]
    s5["5 · ASR · GPU<br/>asr.py"]
    s11["11 · Lập chỉ mục<br/>retrieval/index.py"]
    s12["12 · Nạp lại service<br/>api/handlers/runtime.py"]
    d1["Tài liệu TXT, MD, RST, PDF, DOCX<br/>pipeline/documents.py"]
    s1 --> s2 --> s3 --> s4 --> s5 --> s6 --> s7 --> s8 --> s9 --> s10 --> s11 --> s12
    d1 --> s11
```

`POST /api/ingest` đưa video vào hàng đợi; mỗi lúc chỉ chạy một job. Mỗi bước ghi kết quả ra file, bước sau đọc file của bước trước, nên chạy lại riêng một bước được (`vskr ingest` → `frames` → `ocr` → `asr` → `vlm` → `slides` → `slide_ocr` → `slide_classify` → `code_text` → `index`). OCR đứng trước ASR để ASR lấy chữ màn hình (`screen_text.json`) làm hotwords (`asr.screen_hotwords`); VLM, dò slide và các bước sau không đọc transcript. OCR tắt, OCR lỗi hoặc video chỉ có audio thì ASR vẫn chạy, không có hotwords (OCR tắt mà VLM bật thì frame được trích sau ASR, ngay trước VLM).

| Bước | Công cụ | Ghi ra |
|---|---|---|
| 1 · Tải video | yt-dlp qua `safe_ytdlp`, kiểm tra URL bằng `url_safety` | `data/videos/ID/source.*`, `audio.wav`, `meta.json` |
| 2 · Dò phân cảnh | PySceneDetect | `scenes.json` |
| 3 · Trích frame | ffmpeg, chạy song song | `frames/`, `frames.json` |
| 4 · OCR | EasyOCR `vi` + `en`, gộp dòng lặp lại giữa các frame | `screen_text.json`, `ocr_info.json` |
| 5 · ASR | faster-whisper `large-v3-turbo`, mỗi phần 15 phút, hotwords từ `screen_text.json` và chia lại đoạn theo câu | `transcript.json`, `.srt`, `.txt` |
| 6 · VLM | Qwen2.5-VL-3B 4-bit, chỉ mô tả frame ít chữ | `captions.json`, `vlm_info.json` |
| 7 · Dò slide | OpenCV (`diff` hoặc `knn`, theo `slide_change.method`), chỉ CPU | `slide_states.<cách dò>.json` |
| 8 · OCR slide | EasyOCR trên ảnh đại diện từng trạng thái, gộp bước dựng dần | `slide_text.<cách dò>.json`, `slide_groups.<cách dò>.json` |
| 9 · Phân loại màn hình | Qwen2.5-VL: slide, code, terminal hay khác | `slide_kinds.<cách dò>.json` |
| 10 · Chép chữ code | Qwen2.5-VL chép nguyên văn nhóm code/terminal | `code_text.<cách dò>.json` |
| 11 · Lập chỉ mục | chia đoạn (theo cảnh + cửa sổ 50 giây; thử nghiệm: theo slide khi `chunk.mode: slide`), lọc chữ rác OCR, câu ngữ cảnh (Ollama, `chunk.contextual`), embedding bge-m3, BM25, đồ thị (Ollama trích quan hệ) | `data/index/chunks.json`, `vectors.npy`, `knowledge_graph.json`, `index_info.json` (+ `vector_cache.npz` khi `embedding.cache: true`: nhúng lại chỉ đoạn mới, khoá sha256 của chữ đoạn) |
| 12 · Nạp lại | service mới thay service cũ | (trong RAM) |

- OCR và VLM chạy trong tiến trình con bằng Python của `.venv-vlm`. Bước 4–10 nếu lỗi thì job chỉ ghi cảnh báo và vẫn lập chỉ mục từ lời giảng.
- Bước 7–10 chạy khi `code_text.ingest: true` (mặc định) và video có file video, không phụ thuộc `ocr.enabled`/`vlm.enabled`; bước nào lỗi thì các bước sau nó bị bỏ qua (mỗi bước đọc kết quả của bước trước). Bước 7 chạy trong tiến trình chính, ba bước còn lại trong tiến trình con `.venv-vlm`. Bước 11 chỉ dùng chữ code khi `chunk.use_code_text: true`.
- Bước 11 bỏ chữ rác OCR (menu, watermark, dãy số dài như mã sinh viên) trước khi chia đoạn; file `screen_text.json` gốc không bị sửa.
- Chỉ mục mới được dựng trong thư mục tạm, xong mới thay thư mục cũ. Câu hỏi đang chạy dùng nốt service cũ; service cũ chỉ đóng khi câu cuối cùng trả lời xong.
- Tài liệu (`POST /api/documents`) được chia mục vào `data/documents/ID/` (`meta.json`, `sections.json`) rồi vào cùng chỉ mục.

## Hỏi đáp

```mermaid
flowchart LR
    q["Câu hỏi<br/>POST /api/ask"] --> c1{"không trống,<br/>≤ 500 ký tự?"}
    c1 -->|không| r422["422"]
    c1 --> c2{"còn chỗ?<br/>tối đa 3 câu cùng lúc"}
    c2 -->|không| r503a["503"]
    c2 --> c3{"≤ 10 câu/phút,<br/>≤ 100 câu/giờ mỗi IP?"}
    c3 -->|không| r429["429"]
    c3 --> vis["Lọc nguồn<br/>chỉ đoạn người hỏi được xem"]
    vis -->|hỏi riêng 1 nguồn không được xem| r404["404"]
    vis --> find["Tìm hybrid<br/>bge-m3 + BM25, gộp RRF, lấy 5 đoạn"]
    find --> c4{"có khoá GPU<br/>trong limits.ask_gpu_wait_s (10 giây)?<br/>câu hỏi xếp trước bước job"}
    c4 -->|không| r503b["503 + Retry-After"]
    c4 --> llm["Ollama trả lời<br/>có trích dẫn [n]"]
    llm --> out["Service đổi [n] thành mốc thời gian,<br/>link YouTube hoặc mục tài liệu"]
```

- Ba kiểm tra đầu nằm ở `api/public.py` và `api/limits.py`, các con số lấy từ mục `limits` trong `configs/models.yaml`; lọc nguồn, tìm kiếm và gọi LLM nằm ở `service.py`, `retrieval/retriever.py`, `qa.py`.
- Người học và khách luôn dùng chế độ `hybrid`. Admin hỏi qua `/api/admin/ask` chọn được cả 5 chế độ và có thể lọc riêng một `video_id` kèm khoảng `time_from`/`time_to`.
- Xếp hạng lại (`retrieval.rerank`, **bật từ 2026-12-12** với cấu hình fast8): khi bật, `Retriever.search` lấy `candidates` đoạn sau bước hợp nhất (đã lọc theo quyền xem), chấm lại từng cặp (câu hỏi, đoạn) bằng cross-encoder `BAAI/bge-reranker-v2-m3` (`retrieval/reranker.py`, chạy CPU, nạp lười lần đầu từ revision đã ghim, `local_files_only`) rồi trả về `top_k`. `vskr serve` nạp sẵn model ở luồng nền (`warmup`). Model lỗi thì giữ thứ tự cũ, ghi log và thử nạp lại sau `retry_after_s` giây; `/api/admin/status` có mục `reranker` (off/idle/loading/ready/failed) và không nạp model. Đo 2026-12-05 với bản đầy đủ: MRR `hybrid` 0,79 → 0,84 nhưng khoảng 28 giây mỗi câu trên CPU (README). Từ 2026-12-11 có thêm `quantize_int8` (lượng tử hoá động int8), `batch_size` (chấm theo lô), `snippet_tokens` (rút gọn đoạn theo ngân sách token thật của tokenizer, giữ nhãn màn hình/mã) và `min_score` (cổng chặn theo điểm cross-encoder, `null` = tắt); các cấu hình dùng chung một model đã nạp. Đo trên tập đo 42 câu: 8 ứng viên, 256 token, int8 đạt hạng 1 đúng 32/42 như bản đầy đủ, 3,1 giây so với 20,8 giây (STATUS 2026-12-12).
- **Contextual Retrieval** bật từ 2026-12-13 cùng embedding bge-m3 (`embedding.model`, ghim `embedding.revision`, 8192 token, không tiền tố) và `retrieval.rerank.min_score: 0.0164` ([EXPERIMENTS-2026-12-13.md](./EXPERIMENTS-2026-12-13.md), DECISIONS 2026-12-13); HyDE vẫn tắt. Cách làm (`chunk.contextual`, `retrieval/contextual.py`): `index.build` nhờ Ollama viết 1-2 câu ngữ cảnh cho mỗi đoạn video (tiêu đề, đoạn trước/sau, đoạn đó), lưu ở `chunk["context"]` và ghép vào trước chữ đoạn chỉ cho nhúng vector và BM25 (`retrieval_text`, dùng cả lúc `index.load`); cache `chunk_context.json` trong thư mục chỉ mục (nên `build(..., output_dir=<tạm>)` không đụng chỉ mục thật); đoạn tài liệu bị bỏ qua; `chunk_signature` chỉ tính cờ này khi bật. **HyDE** (`retrieval.hyde`, `retrieval/hyde.py`): `Service.ask` (câu hỏi thường, chế độ `hybrid`) lấy khoá GPU, nhờ Ollama viết đoạn trả lời giả định rồi nhả khoá; `Retriever.search(hyde_passage=...)` tìm thêm bằng đoạn đó (nhúng passage), gộp RRF với kết quả của câu hỏi gốc, lọc quyền xem, rồi bộ xếp hạng lại chấm theo câu hỏi gốc. Đoạn giả định không vào câu trả lời hay phản hồi; `ask(hyde=True/False)` bật/tắt theo lời gọi. Khi `retrieval.hyde: true`, HyDE áp cho mọi vai trò (admin, người học, khách) và thêm một lần chờ khoá GPU; câu hỏi gốc không qua `min_vector_score` thì HyDE không cứu. Dựng chỉ mục contextual từ admin không giữ khoá GPU (như trích quan hệ); cache ghi định kỳ và được dùng lại từ chỉ mục đang chạy.
- LLM chỉ nhận 5 đoạn đã lọc. Prompt bình thường không chứa mốc thời gian; ngoại lệ là hỏi theo mốc (mục dưới).
- **Hỏi theo mốc thời gian** (chỉ khi người hỏi đang chọn đúng một video; không chọn video thì giữ nguyên cách trên): nút "Hỏi về đoạn đang xem" gửi thêm `time_from` (số giây) trong `/api/ask` khi nguồn đang hỏi đúng là video đã bấm nút, và `Service.ask` đọc thêm mốc gõ trong câu (`retrieval/time_query.py`: `mm:ss`, `h:mm:ss`, `phút 37`, khoảng "từ X đến Y", "phút 5 đến 10"). Khoảng gõ trong câu thắng `time_from`, rồi tới `time_from`, rồi mốc đơn gõ trong câu. Có mốc thì `Retriever.search_time` thay tìm toàn chỉ mục (vẫn lọc `allowed_sources`): một mốc t chỉ xét đoạn của video đó trong `t ± retrieval.time_window_s`, luôn lấy đoạn chứa t (hoặc gần t nhất), các chỗ còn lại theo điểm hybrid của câu đã bỏ mốc; khoảng [a, b] lấy hết đoạn giao khoảng nếu không quá `top_k`, nhiều hơn thì `top_k` đoạn rải đều theo thời gian, đưa cho LLM theo thứ tự thời gian. Mốc hoặc khoảng rơi vào khe không có đoạn nào thì lấy `top_k` đoạn gần nhất, và ghi chú gửi LLM nói rõ các nguồn nằm ngoài lúc được hỏi. Mốc bắt đầu vượt độ dài video thì bỏ qua, mốc kết thúc vượt thì kẹp về cuối video. Với khoảng, `qa.build_time_note` thêm vào prompt một **ghi chú hệ thống** (đặt giữa khối nguồn và câu hỏi, trừ vào ngân sách `num_ctx` của các nguồn) nói đây là các mẩu theo thứ tự thời gian cần tóm tắt, kèm danh sách khoảng màn hình code (`code_text.<chunk.code_text_method>.json`, không có thì `slide_kinds` + `slide_groups`; tối đa `retrieval.time_max_code_ranges`). Ghi chú không phải nguồn đánh số nên không làm lệch trích dẫn [n]. Vẫn một lần gọi LLM. **Khoảng dài, chế độ `retrieval.time_range_mode: map_reduce`** (mặc định từ 2026-12-05; `sample` = cách trên. Đo 8 câu, chấm mù: phủ 65% ý chính so với 33% của `sample`, được chọn 8/8; khoảng 28 phút mất khoảng 1 phút): `Retriever.range_chunks` lấy TẤT CẢ đoạn của video trong khoảng (cùng mặt nạ `allowed_sources`), `time_range.plan_windows` gom các đoạn liền nhau thành các phần vừa ngân sách ký tự suy ra từ `llm.num_ctx` (cùng công thức `qa.context_char_budget` với `build_messages`; `num_ctx` 4096 cho 6320 ký tự nội dung mỗi phần), mỗi phần một lần gọi LLM tóm tắt (map; LLoVi, BooookScore), rồi các bản tóm tắt thành nguồn đánh số cho một lần `answer_question` (reduce) kèm ghi chú nói nguồn là bản tóm tắt phủ cả khoảng; tổng bản tóm tắt vượt ngân sách thì gộp tầng, mỗi tầng gộp từng **cặp** bản liền nhau (bản lẻ giữ nguyên) để giữ nhiều nguồn và link mốc chi tiết. Gộp tầng và lần trả lời cuối chỉ đọc bản tóm tắt nên tính ngân sách theo `retrieval.time_answer_budget_ctx` (6144, lớn hơn `llm.num_ctx`) để ít phải gộp tầng: đo 2026-12-05, khoảng 13 phần vừa luôn, khoảng 28 phút (16 phần) còn gộp một tầng thay vì hai (25 lần gọi, 8 nguồn thay vì 29 lần, 4 nguồn). Giá trị này không được lớn hơn `retrieval.time_map_num_ctx` (`Service` báo `ValueError` nếu lớn hơn, vì Ollama sẽ cắt đầu yêu cầu mà không báo). Văn xuôi tóm tắt đo được 3,3–3,8 ký tự/token; ở mức xấu nhất 1,74 ký tự/token vẫn dưới cửa sổ 8192. Các lần gọi đọc cả khoảng (map, gộp tầng, reduce, đưa nguyên văn một phần) gửi Ollama `num_ctx` = `retrieval.time_map_num_ctx` (8192) trong khi ngân sách ký tự vẫn tính theo `llm.num_ctx`: ước lượng 2 ký tự/token không an toàn, đo `prompt_eval_count` thật có phần chỉ 1,74 ký tự/token (4024 token), 8192 chỉ thêm khoảng 0,2 GiB VRAM. `start` của nguồn là đầu phần nên link `[n]` nhảy tới đó, và `text` của nguồn có tiền tố "Tóm tắt tự động: ". Cần quá `retrieval.time_max_windows` phần thì không gọi LLM mà trả câu nhắc thu hẹp khoảng (`notice: true`, giao diện không thêm ghi chú thiếu nguồn). Khách (chưa đăng nhập) bị giới hạn thêm `limits.guest.time_max_windows` (8 phần, khoảng 14 phút với video dày lời; mức nhỏ hơn thắng) vì một câu map-reduce giữ khoá GPU suốt các lần gọi LLM; câu nhắc của khách gợi ý đăng nhập để hỏi khoảng dài hơn (chủ dự án đồng ý 2026-12-06). `Service.ask` giữ khoá GPU một lần quanh cả map và reduce; bản tóm tắt được nhớ trong LRU của `Service` (`retrieval.time_summary_cache_size`, khoá theo model, phiên bản prompt, `num_ctx`, `chunk_id` của phần) nên "Tạo lại" không tóm tắt lại; `timing` có thêm `windows`, `calls`, `cached`, `merge_levels`, `map_s`, `reduce_s`. Khoảng chỉ vừa một phần và nguyên văn các đoạn vừa ngân sách trả lời thì đưa thẳng các đoạn gốc cho `answer_question`, không tóm tắt (ghi chú nói đây là toàn bộ các đoạn của khoảng). Phần tóm tắt rỗng được nêu trong ghi chú (không nói "phủ toàn bộ"); mọi phần rỗng thì quay về cách `sample` và ghi WARNING (`timing.fallback`). **Hệ quả khoá GPU:** một câu map-reduce giữ khoá GPU và một slot hỏi (`limits.ask_concurrent`) suốt vài phút (mỗi phần là một lần gọi LLM). Trong lúc đó câu hỏi khác xếp hàng ở lớp tương tác và chờ tối đa `limits.ask_gpu_wait_s` rồi nhận 503, job ingest/ASR chờ khoá tới khi xong (khoá có ưu tiên nhưng không chiếm quyền, xem mục GPU), và đóng tab không dừng được vòng map (chưa có huỷ). Đây là chủ ý. Đo bằng `scripts/eval/eval_time_ranges.py` (ghi từng kết quả ngay khi xong) và xuất file chấm mù bằng `scripts/eval/blind_time_ranges.py`. Màn "Thử hỏi" (`/api/admin/ask`) cũng dùng cơ chế này khi admin chọn một `video_id` (kèm tuỳ chọn `time_from`/`time_to`) và hiển thị thêm số phần, số lần gọi LLM, thời gian `map_s`/`reduce_s` từ `timing`.
- **Câu hỏi tổng quan** (thử nghiệm, `retrieval.overview_route`, mặc định tắt): câu như "tóm tắt video này", "ý chính của bài giảng là gì" (`retrieval/question_intent.py`) không có mốc thời gian thì `Service.ask` định tuyến sang đường theo khoảng với `[0, độ dài video]` khi người học đang chọn một video (`timing.route: overview`), còn không chọn video thì không gọi LLM mà nhắc chọn một video (`notice: true`). Lý do: top-5 đoạn của tìm kiếm thường khiến `qwen3.5:9b` từ chối khoảng một nửa số lần (đo 2026-12-14). Nhận diện theo thứ tự (`Service._check_overview`, `timing.route_check`): (1) trường `intent: "overview"` của `/api/ask` và `/api/admin/ask` (nút "Tóm tắt video", `intent`; giá trị khác bị 422), (2) luật không dấu loại câu nêu chủ đề cụ thể (`rule`), (3) cổng cosine với câu mẫu tổng quan (`OverviewGate`, dưới `retrieval.overview_route_gate` thì `router_gate_skip`), (4) LLM phân loại một từ `TONGQUAN`/`CUTHE` (kiểu LlamaIndex RouterQueryEngine, `llm_yes`/`llm_no`; lấy khoá GPU như lời gọi trả lời, nhả trước khi tìm; lỗi thì `llm_error` và coi là câu thường; nhớ trong LRU). Chỉ cosine không đủ: đo độc lập 2026-12-14 nó bắt 53% câu tổng quan, và câu cụ thể về đoạn mở đầu/kết thúc clip đạt 0,79, cao hơn nhiều câu tổng quan thật.
- Khi 5 đoạn vượt `llm.num_ctx`, `qa.build_messages` chia đều chỗ cho từng đoạn và giữ các mẩu chứa từ hiếm của câu hỏi (theo IDF của BM25), chỗ bị lược ghi "…" (`llm.context_packing: extract`). Cách cũ `prefix` cắt đuôi và có thể bỏ hẳn các đoạn cuối.

Vì sao mặc định là `hybrid`: đo ngày 20/11/2026 với embedding E5-small cũ trên 36 câu hỏi đã duyệt, 3 video, 196 đoạn (chỉ mục có cả chữ OCR và mô tả VLM).

| Chế độ | Cách tìm | Recall@5 | MRR |
|---|---|---:|---:|
| `hybrid` (mặc định) | vector E5 + BM25, gộp thứ hạng bằng RRF | 0.92 | 0.79 |
| `hybrid_graph` | như hybrid, thêm kết quả từ đồ thị tri thức | 0.89 | 0.71 |
| `bm25` | khớp từ khoá | 0.86 | 0.72 |
| `vector` | so nghĩa bằng model nhúng E5 | 0.83 | 0.76 |
| `graph` | chỉ đi theo đồ thị khái niệm | 0.74 | 0.53 |

Recall@5: câu một ý được 1 điểm nếu có đoạn đúng trong 5 kết quả đầu; câu nhiều ý (6/36 câu) được tính theo tỉ lệ ý tìm thấy. MRR càng gần 1 thì đoạn đúng càng đứng đầu.

## GPU và các tiến trình

```mermaid
flowchart LR
    job["Job nạp video<br/>1 job mỗi lúc"] -->|"ASR, OCR, VLM, slide, code (lớp nền)"| lock["Khoá GPU có ưu tiên<br/>_gpu_model_lock"]
    ask["Câu hỏi<br/>chờ tối đa limits.ask_gpu_wait_s (10 giây)"] -->|"LLM (lớp tương tác, xếp trước)"| lock
    lock --> asr["ASR · faster-whisper<br/>trong tiến trình vskr serve"]
    lock --> ocrvlm["OCR, VLM, slide_ocr, slide_classify, code_text<br/>tiến trình con .venv-vlm"]
    lock --> llm["Ollama · qwen3.5:9b (trả lời), gemma4:e4b (tóm tắt khoảng)<br/>tiến trình riêng"]
    asr --> gpu[("GPU 8 GB VRAM")]
    ocrvlm --> gpu
    llm --> gpu
```

- GPU 8 GB không chứa nổi cùng lúc model ASR, OCR, VLM và LLM, nên ASR, OCR, VLM và bước LLM của câu hỏi đều phải xin một khoá chung.
- Mỗi bước giữ khoá suốt thời gian tiến trình con chạy (tối đa `timeout_s` của bước, 7200 giây với `code_text`), và giữa hai bước khoá chỉ nhả trong chốc lát.
- Khoá là `PriorityGpuLock` (`api/handlers/gpu_lock.py`) với hai lớp người chờ: câu hỏi (`_gpu_model_lock.interactive`, truyền cho `Service.ask` làm `llm_lock`, nên `service.py` không đổi) và bước job (`with _gpu_model_lock`, lớp nền mặc định). Khi nhả khoá, câu hỏi đang chờ được phục vụ trước (FIFO trong lớp); bước job chỉ được khi không còn câu hỏi chờ. Chống đói: sau `limits.gpu_interactive_burst` (5) lần cấp liên tiếp cho câu hỏi mà có bước job đang chờ thì lần kế thuộc về bước job. Câu hỏi chờ tối đa `limits.ask_gpu_wait_s` (10 giây, giữ như trước khi có ưu tiên) rồi nhận 503 kèm Retry-After.
- **Giới hạn, nói thẳng:** không có chiếm quyền (preemption). Khoá vẫn loại trừ lẫn nhau, nên câu hỏi đến giữa lúc một bước đang chạy phải đợi bước đó xong; ASR giữ khoá cả video nên câu hỏi gửi lúc ASR vẫn có thể nhận 503 sau thời gian chờ. Lợi ích chỉ ở ranh giới giữa hai bước (câu hỏi chen trước bước kế tiếp) và khi nhiều bên cùng chờ. HyDE và lần trả lời là hai lần xin khoá riêng (HyDE tắt mặc định), nên một bước job có thể chen vào giữa hai lần đó. Chuỗi slide (bước 8–10) làm khoảng bận này dài thêm.
- `/api/admin/status` có thêm `gpu_waiting` (`{"interactive": n, "batch": m}`: số câu hỏi và số bước job đang xếp hàng); `/api/status` công khai vẫn chỉ trả `ready`.
- OCR và VLM dùng venv riêng vì cần torch bản CUDA; `.venv` giữ torch bản CPU cho model nhúng (bge-m3 từ 2026-12-13). Model nhúng chạy CPU nên không cần khoá.
- Trước khi ASR, OCR, VLM, slide_ocr, slide_classify và code_text nạp model (hai bước cuối qua `vlm._load`), bước đó bảo Ollama nhả mọi model cấu hình dùng (`llm.model` và `retrieval.time_map_model`) khỏi VRAM (`keep_alive: 0`).
- Câu hỏi theo khoảng thời gian dùng hai model: các lần tóm tắt từng phần chạy `retrieval.time_map_model`, lần trả lời cuối chạy `llm.model`. Hai model không vừa 8 GB cùng lúc (đo 2026-12-06 ở ctx 8192: `gemma4:e4b` khoảng 4,9 GB theo nvidia-smi, `qwen3.5:9b` 6,4 GB theo `ollama ps` và đã tràn 12% sang CPU) nên Ollama nạp lại model ở bước trả lời cuối; thời gian nạp đã tính trong số đo.
- Ollama chạy riêng bằng `ollama serve`. WSL không có systemd, nên tắt terminal đang chạy Ollama là hỏi đáp sẽ lỗi.

## Quyền xem

```mermaid
stateDiagram-v2
    [*] --> private: tải lên
    private --> pending: chủ sở hữu đề xuất
    pending --> private: chủ sở hữu rút lại
    pending --> public: admin duyệt
    public --> private: chủ sở hữu hoặc admin gỡ
```

`access/visibility.py` (hàm `is_visible`) là quy tắc duy nhất cho thư viện, mở file và tìm kiếm: admin thấy tất cả, `public` ai cũng thấy, còn lại chỉ chủ sở hữu thấy. Chủ sở hữu chỉ đặt được `private` hoặc `pending`; admin đặt được trạng thái bất kỳ.

| Người dùng | Đăng nhập | Lưu ở đâu | Quyền, hạn mức |
|---|---|---|---|
| Admin | tài khoản trong `.env`, mật khẩu băm Argon2id; có CSRF, chặn khi đăng nhập sai nhiều lần | phiên trong `data/admin_sessions.sqlite3` (băm token) | xem và đổi trạng thái mọi học liệu |
| Người học | tự đăng ký (giới hạn số lần theo IP), giữ phiên bằng cookie | `data/accounts.sqlite3`: tài khoản, phiên, hội thoại, đánh giá 👍/👎 (bảng `answer_feedback`, xoá theo hội thoại, không lưu IP); tối đa 120 lần đánh giá mỗi giờ | video 1 GiB, dài 2 giờ; tài liệu 100 MB; 2 job cùng lúc, 20 job mỗi ngày; nạp bằng URL cần xác nhận firewall egress (hoặc chủ dự án bật `ingest.learner_url_ingest_without_firewall`) |
| Khách | không cần tài khoản, nhận diện bằng cookie khách | cookie trên trình duyệt; không lưu lịch sử hội thoại | chỉ tải file lên, chưa được nạp bằng URL; video 100 MB, dài 15 phút; tài liệu 20 MB; 1 job cùng lúc, 3 job mỗi ngày |

Hạn mức lấy từ mục `limits` trong `configs/models.yaml`. Khách chỉ nạp được URL khi bật `ingest.guest_url_ingest_enabled` và đã xác nhận có firewall chặn kết nối ra mạng nội bộ. Người học nạp URL cũng cần xác nhận firewall đó, trừ khi chủ dự án bật `ingest.learner_url_ingest_without_firewall` (chấp nhận rủi ro); upload file không bị ảnh hưởng. Tài liệu tải lên bị giới hạn khi đọc theo `ingest.document_limits`.

## Thư mục

| Đường dẫn | Việc |
|---|---|
| `backend/src/vskr/cli.py` | lệnh `vskr`: ingest, asr, frames, slides, slide_ocr, slide_classify, code_text, chapters, ocr, vlm, index, doc, ask, serve, doctor, admin, backup |
| `backend/src/vskr/config.py`, `util.py` | đọc cấu hình (`models.yaml`, `.env`, biến `VSKR__*`); hàm dùng chung |
| `backend/src/vskr/service.py`, `qa.py` | giữ chỉ mục và bộ tìm kiếm; dựng prompt, gọi Ollama, tách trích dẫn |
| `backend/src/vskr/evaluation.py`, `doctor.py` | chấm Recall@5, MRR; kiểm tra môi trường |
| `backend/src/vskr/backup.py` | `vskr backup`: sao lưu `data/` khi máy chủ đang chạy (SQLite bằng API sao lưu, `.partial` rồi đổi tên, nối cứng file không đổi, `MANIFEST.sha256`), `--verify`; ghi `data/backup_state.json` cho `vskr doctor` |
| `backend/src/vskr/pipeline/` | ingest, safe_ytdlp, url_safety, frames, slide_change, slide_ocr, slide_merge, slide_classify, code_text (dò, gộp, phân loại trạng thái slide và chép màn hình code: thử nghiệm; ingest tự chạy khi `code_text.ingest: true`, hoặc chạy tay), chapters (chia chương bằng lời giảng + chữ slide qua Ollama hoặc Gemini, và mốc TextTiling: thử nghiệm, chỉ chạy tay bằng `vskr chapters`, chưa nối vào ingest; kết quả hiện ở tab Chương của khung video qua `GET /api/videos/{id}/outline`), asr, screen_terms (thuật ngữ trên màn hình làm hotwords cho ASR, `asr.screen_hotwords`, mặc định bật), ocr, vlm, steps, documents |
| `backend/src/vskr/retrieval/` | chunker, screen_filter, embedder, bm25, fusion, knowledge_graph, index, retriever, reranker (xếp hạng lại, bật với cấu hình fast8) |
| `backend/src/vskr/access/` | auth, accounts, visibility, audit |
| `backend/src/vskr/llm/` | gemini (gọi Gemini API qua HTTP: khoá trong `.env`, đếm lượt mỗi ngày, cache phản hồi), router (bộ chọn đường Ollama → Gemini khi Ollama từ chối dù có nguồn hoặc admin bấm "Hỏi sâu"; chỉ nguồn công khai), fallback (chuỗi bên phụ tương thích OpenAI như Groq, OpenRouter khi Gemini lỗi hoặc hết lượt: mỗi bên một khoá trong `.env`, nghỉ theo `Retry-After`, kế hoạch 09); thử nghiệm, mặc định tắt |
| `backend/src/vskr/api/` | app FastAPI và middleware; route trong `public.py` (có `PUT /api/feedback`), `admin.py`; `limits.py`; logic trong `handlers/` |
| `backend/requirements/` | thư viện chia nhóm; `core.lock.txt` là phiên bản đã chốt cho `.venv` |
| `web/user/`, `web/admin/`, `web/shared/` | trang người học (PWA), trang quản trị, file dùng chung (`api.js`, bảng màu `tokens.css`, font Be Vietnam Pro tự phục vụ trong `fonts/` + `fonts.css`) |
| `configs/models.yaml` | file cấu hình duy nhất |
| `scripts/` | `activate-venv.sh`; `bench/` đo hiệu năng; `eval/` đánh giá truy hồi, câu trả lời và bộ dò trạng thái slide |
| `tests/` | chia thư mục giống backend (`pipeline/`, `retrieval/`, `access/`, `api/`), thêm `web/` và `scripts/`; test chạy xuyên nhiều khâu nằm ở gốc `tests/` |
| `docs/` | tài liệu này; [STATUS.md](./STATUS.md), [DECISIONS.md](./DECISIONS.md), [SECURITY-REVIEW.md](./SECURITY-REVIEW.md), [ACCESS_MATRIX.md](./ACCESS_MATRIX.md), [ROADMAP.md](./ROADMAP.md) (lộ trình nâng cấp, chưa triển khai), [EXPERIMENTS-2026-12-13.md](./EXPERIMENTS-2026-12-13.md) (báo cáo thí nghiệm truy xuất cho NCKH) |
| `data/`, `cache/` | video, transcript, chỉ mục, tài khoản; model đã tải. Chỉ có trên máy, không đưa lên git |
