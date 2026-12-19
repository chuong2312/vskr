# Pipeline xử lý & truy xuất VSKR

Tài liệu tóm tắt luồng nạp học liệu và truy xuất hiện hành theo `configs/models.yaml` và `backend/src/vskr/`. Xem sơ đồ đầy đủ tại [ARCHITECTURE.md](ARCHITECTURE.md) và lý do kỹ thuật tại [DECISIONS.md](DECISIONS.md).

## 1. Luồng Ingestion (Nạp video & tài liệu)
Điểm vào: CLI `backend/src/vskr/cli.py` hoặc hàng đợi 1 worker tuần tự (`backend/src/vskr/api/handlers/runtime.py` giữ executor 1 luồng, `api/handlers/jobs.py` xếp hàng và chạy job) (trạng thái lưu bền trong `data/jobs.sqlite3` qua `job_store.py`).

1. **Tải / nhận nguồn video:** `pipeline/ingest.py` dùng `safe_ytdlp.py` (IP-pinned, chặn redirect/HLS mạng, `js_runtimes: [deno, node]`) + `url_safety.py` (kiểm tra tên miền `allowed_domains`).
2. **Phát hiện phân cảnh & trích frame:** `pipeline/frames.py` (`detect_scenes_only` bằng PySceneDetect `scene_threshold: 27.0`, lấy mẫu định kỳ `interval_s: 8`, lọc trùng dHash `hash_dist: 4`, trích song song `workers: 6`).
3. **OCR chạy TRƯỚC ASR:** `pipeline/ocr.py` chạy qua `pipeline/steps.py` trong `.venv-vlm` (EasyOCR `['vi', 'en']`, GPU, `score_threshold: 0.4`, `unload_ollama_first: true`) → xuất `screen_text.json` và `ocr_info.json`. Mục đích: cung cấp thuật ngữ màn hình làm hotwords cho ASR.
4. **ASR (Nhận dạng giọng nói):** `pipeline/asr.py` dùng `faster-whisper` (`large-v3-turbo`, CUDA `float16`, `language: vi`, `vad_filter: true`, cắt đoạn 15 phút). Mặc định bật `screen_hotwords: true` (`pipeline/screen_terms.py`, tối đa 50 từ / 120 token) và `word_timestamps: true` (`split_max_s: 10`) → `transcript.json`.
5. **VLM mô tả hình/sơ đồ:** `pipeline/vlm.py` (`.venv-vlm`, `Qwen/Qwen2.5-VL-3B-Instruct` 4-bit, `max_frames: 120`, chỉ chọn frame ít chữ `max_text_area: 0.15`, lọc dHash `min_hash_dist: 10`) → `captions.json`.
6. **Chuỗi slide & màn hình code (`code_text.ingest: true`):**
   - `pipeline/slide_change.py` (`vskr slides`, mặc định `method: diff`, hỗ trợ `knn`, dHash + SSIM chống trùng) → `slide_states.<method>.json`.
   - `pipeline/slide_ocr.py` + `slide_merge.py` (`.venv-vlm`, gộp dựng dần Yang & Meinel) → `slide_text.<method>.json`, `slide_groups.<method>.json`.
   - `pipeline/slide_classify.py` (`.venv-vlm`, Qwen2.5-VL gắn nhãn `slide/code/terminal/other`) → `slide_kinds.<method>.json`.
   - `pipeline/code_text.py` (`.venv-vlm`, Qwen2.5-VL chép nguyên văn nhóm `code`/`terminal`, `max_repeat: 2`) → `code_text.<method>.json`.
7. **Tài liệu tĩnh & Chia chương:**
   - `pipeline/documents.py` (`vskr doc`): phân mục TXT, MD, RST, PDF, DOCX và lập chỉ mục lại.
   - `pipeline/chapters.py` (`vskr chapters`, thử nghiệm chạy tay): chia chương bằng LLM (Ollama/Gemini) hoặc mốc so sánh `texttiling`.
8. **Quản lý GPU 8 GB VRAM:** Mỗi bước nặng chạy tiến trình con riêng để nhả VRAM khi thoát; API điều phối bằng khoá ưu tiên câu hỏi ở `api/handlers/gpu_lock.py` (`ask_gpu_wait_s: 10`, `gpu_interactive_burst: 5`).

## 2. Lập chỉ mục (Indexing)
`retrieval/index.py` + `retrieval/chunker.py`:
- **Chia đoạn:** Mặc định `chunk.mode: scene` (`window_s: 50`, `overlap_s: 10`, `min_chars: 20`); chế độ thử nghiệm `slide` dùng `slide_groups`.
- **Ghép chữ màn hình & lọc rác:** `use_screen_text: true`, `use_code_text: true`, `code_text_replaces_ocr: true`; lọc chữ menu/chat lặp qua `retrieval/screen_filter.py` (`enabled: true`, `drop_long_numbers: true`, `collapse_repeats: false`).
- **Contextual Retrieval:** `chunk.contextual: true` (`retrieval/contextual.py`, model `qwen3.5:9b`, cache tại `chunk_context.json`), ghép 1–2 câu ngữ cảnh chỉ khi tạo vector & BM25.
- **Embedding & BM25:** `retrieval/embedder.py` chạy `BAAI/bge-m3` trên CPU (`max_seq_length: 8192`, `batch_size: 4`, revision ghim; `embedding.cache: false` qua `embedding_cache.py`); chỉ mục vector quét NumPy (không bật FAISS) kết hợp `retrieval/bm25.py` (`bm25_subtokens: false`).
- **Tương thích chỉ mục đã dựng:** `chunk_signature()` bỏ các khoá mặc định/tắt để `Service` nạp lại được `data/index/index_info.json` hiện có.

## 3. Đồ thị tri thức (KG), Truy xuất lai & Trả lời
- **Đồ thị tri thức (`retrieval/knowledge_graph.py`):** Nối tài liệu–video theo `link_threshold: 0.72` và trích quan hệ bằng Ollama (`extract_relations: true`, `max_relation_chunks: 24`, `clean_concepts: false`, `preserve_relations: false`).
- **Truy xuất (`retrieval/retriever.py`, `fusion.py`):** 5 chế độ (`vector`, `bm25`, `hybrid`, `graph`, `hybrid_graph`), mặc định `hybrid` hợp nhất RRF (`rrf_k: 60`, `candidate_k: 20`, `top_k: 5`; hỗ trợ `fusion: convex` và `retrieval.hyde: false`). Luôn lọc quyền xem `allowed_sources` trước bước rerank.
- **Reranker (`retrieval/reranker.py`):** Bật mặc định cấu hình `fast8` (`BAAI/bge-reranker-v2-m3`, CPU, `candidates: 8`, `max_length: 256`, `quantize_int8: true`, `batch_size: 4`, `min_score: 0.0164`, nạp ấm nền khi `vskr serve`).
- **Hỏi theo mốc/khoảng & câu tổng quan (`service.py`, `time_range.py`, `retrieval/time_query.py`, `retrieval/question_intent.py`):**
  - Mốc đơn: lọc đoạn trong `±120s`. Khoảng dài: `time_range_mode: map_reduce` (tóm tắt bằng `gemma4:e4b`, trả lời cuối bằng `qwen3.5:9b`, tối đa 40 phần cho user / 8 phần cho guest; cache RAM `256`, `time_summary_disk_cache: false`).
  - Câu tổng quan: nút "Tóm tắt video" gửi `intent: "overview"`; định tuyến tự động (`overview_route: false` mặc định) dùng luật không dấu → cổng cosine (`0.52`) → phân loại LLM.
  - `overview_no_infer: true` (bật mặc định từ 2026-12-19, kế hoạch 08 §10): thêm một luật hẹp vào ghi chú câu trả lời tổng quan của đường local, "không tự thêm lý do, video chưa giải thích thì nói chưa giải thích" (`qa.OVERVIEW_NO_INFER_RULE`). Đo theo [kế hoạch 08](plans/08-t7-overview-no-infer-2026-12-19.md): câu tổng quan có ý bịa 7,0 → 1,5/15, không tăng từ chối; mỗi câu chậm thêm khoảng 1,6–5,6 giây.
- **Sinh câu trả lời (`qa.py`, `llm/router.py`, `llm/gemini.py`):** Ollama `qwen3.5:9b` (`num_ctx: 4096`, `context_packing: extract`, `keep_alive: 30s`). Gemini (`gemini.enabled: false`) chỉ kích hoạt khi bật và nội dung công khai hợp lệ (`shareable_outside`).

## 4. Liên kết liên quan
- Kiến trúc & danh mục thư mục: [ARCHITECTURE.md](ARCHITECTURE.md)
- Quyết định & lịch sử đo đạc: [DECISIONS.md](DECISIONS.md), [EXPERIMENTS-2026-12-13.md](EXPERIMENTS-2026-12-13.md)
- Cấu hình gốc: [configs/models.yaml](../configs/models.yaml)
