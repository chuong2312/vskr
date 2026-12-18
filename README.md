# VSKR — hỏi đáp bài giảng và quản trị học liệu

VSKR chuyển video bài giảng và tài liệu thành nguồn hỏi đáp tiếng Việt có trích dẫn. Khách mở app Người học ở `/` và hỏi trên thư viện chung mà không cần tài khoản; đăng nhập để lưu và xem lịch sử, hoặc thêm học liệu riêng. Bảng Quản trị ở `/admin` yêu cầu admin đăng nhập. Giai đoạn hiện tại chạy trực tiếp trong `.venv`; chưa cấu hình Docker. SQLite lưu tài khoản, phiên đăng nhập và lịch sử hội thoại; học liệu, job và index vẫn nằm trên filesystem. Job ingest tự chạy OCR trước ASR (để ASR dùng chữ màn hình làm hotwords) rồi VLM sau ASR, trong venv riêng `.venv-vlm`; muốn tắt thì đặt `ocr.enabled`/`vlm.enabled` trong `configs/models.yaml` thành `false`. Frontend dùng HTML/CSS/JavaScript thuần.

## Thành phần đang dùng

- `backend/src/vskr`: package Python của ứng dụng, chia theo khâu: `pipeline/` (tải video, nhận dạng giọng nói, khung hình, OCR, VLM, tài liệu), `retrieval/` (chia đoạn, nhúng, BM25, đồ thị tri thức, tìm kiếm), `access/` (tài khoản, đăng nhập, quyền xem) và `api/` (web; nghiệp vụ nằm trong `api/handlers/`). Môi trường venv dùng Python 3.12, FFmpeg, yt-dlp, faster-whisper, PySceneDetect, E5-small, BM25/RRF và FastAPI. Embedding chạy CPU; ASR dùng GPU qua CTranslate2.
- QA gọi Ollama API tại `localhost:11434`; cần cài/chạy Ollama riêng. VSKR chạy trực tiếp trong venv.
- Dữ liệu nằm trong `./data`, model/download cache trong `./cache`.
- Admin và CLI mặc định kết hợp **vector + BM25** (`hybrid`), rồi hợp nhất thứ hạng bằng RRF. Từ 2026-12-13 vector dùng `BAAI/bge-m3` (8192 token) và mỗi đoạn có câu ngữ cảnh do Ollama viết (Contextual Retrieval); trên tập đo 96 câu, số câu tìm đúng đoạn trong top 5 tăng 83 → 90 ([docs/EXPERIMENTS-2026-12-13.md](docs/EXPERIMENTS-2026-12-13.md)). Đổi cấu hình này phải chạy lại `vskr index`. Số đo dưới đây là của E5-small cũ: trên bộ 36 câu hỏi đã duyệt, `hybrid` đạt Recall@5 / MRR 0.92 / 0.81, còn `hybrid_graph` (thêm truy xuất đồ thị) đạt 0.90 / 0.68. App Người học lọc dữ liệu theo quyền tài khoản và cũng dùng hybrid vector + BM25; admin có thể so sánh `hybrid_graph`, `vector`, `bm25` và `graph`. Lệnh CLI `vskr ask` cũng nhận cờ `--mode`. Xếp hạng lại bằng cross-encoder `BAAI/bge-reranker-v2-m3` (`retrieval.rerank`, **bật từ 2026-12-12** với cấu hình nhanh: 8 đoạn sau bước hợp nhất, rút gọn mỗi cặp (câu hỏi, đoạn) còn 256 token, model lượng tử hoá int8 trên CPU, chấm theo lô 4, rồi giữ 5). Đo trên tập đo 42 câu (`hybrid`, STATUS 2026-12-12): đúng nguồn ở hạng 1 tăng 21 → 32, câu trả lời đúng 27/25 → 29/28 (chấm mù Opus/Sonnet), thời gian trung vị mỗi câu 2,7 → 6,2 giây; `vskr serve` nạp sẵn model ở luồng nền ngay khi khởi động (`retrieval.rerank.warmup`, đặt `false` để tắt) nên lần hỏi đầu thường không phải chờ. Muốn tắt thì đặt `enabled: false` trong models.yaml. Số đo cũ dưới đây là của bản đầy đủ (20 đoạn, 512 token, FP32): Đo ngày 2026-12-05 trên 36 câu (chỉ mục OCR + VLM, chế độ `hybrid`): Recall@5 giữ 0,92, MRR tăng 0,79 → 0,84 (Recall@5 nhóm lời nói giảm 0,91 → 0,87, nhóm màn hình tăng 0,90 → 1,00); `graph` tăng 0,74 / 0,53 → 0,81 / 0,74 và `hybrid_graph` 0,89 / 0,71 → 0,93 / 0,85 (Recall@5 / MRR). Bộ 36 câu còn nhỏ nên chênh lệch này chưa chắc có ý nghĩa thống kê. Bản đầy đủ đó mất khoảng 28 giây mỗi lần tìm trên CPU so với 16 ms. Trang Đồ thị và trang Đánh giá luôn tìm không xếp hạng lại. Đo lại bằng `python scripts/eval/eval_variants.py --variants ocr_vlm,ocr_vlm_rerank` (biến thể `*_rerank` dùng cấu hình `retrieval.rerank` đang có, tức fast8, không phải bản đầy đủ của số đo cũ; biến thể gốc luôn tắt xếp hạng lại). Khung "Thử hỏi" của admin cũng xếp hạng lại ở mọi chế độ (`vector`, `bm25`, `graph`…), nên muốn so các chế độ thuần thì dùng trang Đánh giá. Model nạp lỗi (ví dụ chạy `vskr serve` không qua `scripts/activate-venv.sh` nên thiếu `HF_HOME`) thì hệ thống giữ thứ tự cũ và ghi log "Không nạp được model xếp hạng lại"; sau `retrieval.rerank.retry_after_s` giây (mặc định 300) lần hỏi kế tiếp sẽ thử nạp lại, nên lỗi tạm thời (ví dụ model vừa được tải vào cache) tự hết mà không cần khởi động lại server; lỗi do môi trường như thiếu `HF_HOME` thì vẫn phải khởi động lại qua `scripts/activate-venv.sh`. Trang Tổng quan của admin có ô "Xếp hạng lại" (Đã tắt / Chưa nạp / Đang nạp / Sẵn sàng / Lỗi kèm lý do và số giây còn lại trước lần thử lại); API `/api/admin/status` trả mục `reranker` tương ứng. Hai tuỳ chọn: Contextual Retrieval **bật từ 2026-12-13** (cùng bge-m3; trên tập 42 câu ngày 2026-12-12 nó chưa thắng, trên bộ 193 câu mở rộng thì thắng, xem docs/EXPERIMENTS-2026-12-13.md), HyDE **vẫn tắt**: (1) Contextual Retrieval (`chunk.contextual: true`, Anthropic 2024): lúc `vskr index`, mỗi đoạn video được Ollama viết 1-2 câu ngữ cảnh (đoạn nằm ở đâu, nói về gì trong bài), ghép vào trước chữ đoạn chỉ khi nhúng vector và lập BM25 (`chunk["context"]`; chữ hiển thị giữ nguyên), cache ở `chunk_context.json` cạnh chỉ mục, cần chạy lại `vskr index` và dựng chậm hơn vì mỗi đoạn một lần gọi LLM; (2) HyDE (`retrieval.hyde: true`, Gao 2022): với câu hỏi thường ở chế độ `hybrid`, Ollama viết một đoạn trả lời giả định để tìm thêm, gộp RRF với kết quả của câu hỏi gốc, rồi xếp hạng lại theo câu hỏi gốc; đoạn giả định không vào câu trả lời, thêm một lần gọi LLM mỗi câu hỏi. Chỉ mục được quét trực tiếp bằng NumPy; FAISS để dành khi dữ liệu lớn hơn. Khi người học chọn một video và hỏi theo mốc (nút "Hỏi về đoạn đang xem", hoặc gõ "Tại 38:50: ...", "từ 36:59 đến 1:04:48 ..."), hệ thống lấy các đoạn của đúng khoảng thời gian đó thay vì tìm trên cả chỉ mục, nên hỏi "đoạn này đang làm gì" trả lời được; cửa sổ quanh mốc đơn là `retrieval.time_window_s`. Khoảng dài (vd. 36:59 đến 1:04:48, hơn 40 đoạn) mặc định (`retrieval.time_range_mode: map_reduce`) được tóm tắt hết các đoạn theo từng phần rồi mới trả lời; đặt `sample` để chỉ lấy vài đoạn rải đều (nhanh hơn). Đo 2026-12-05 trên 8 câu, chấm mù: map_reduce phủ 65% ý chính so với 33%, khoảng 28 phút mất khoảng 1 phút (mỗi phần là một lần gọi LLM; khoảng cần hơn `retrieval.time_max_windows` phần thì hệ thống nhắc thu hẹp khoảng; một câu như vậy giữ khoá GPU vài phút nên câu hỏi khác có thể nhận 503 "mô hình đang bận" và job ingest phải chờ). So hai cách bằng `python scripts/eval/eval_time_ranges.py --questions <file.jsonl> --out <kết quả.jsonl>`.
- Knowledge Graph hỗ trợ node phân cảnh có timestamp, node mục tài liệu, cạnh khái niệm, liên kết video–tài liệu bằng embedding và truy vấn tối đa ba bước. Trong giao diện và lệnh `vskr ingest`, video URL mặc định tải cả hình 720p để phát hiện cảnh; cấu hình mặc định bỏ qua 4 frame giữa các lần phân tích để giảm thời gian quét. Nếu bộ giải mã không đọc được cảnh, hệ thống vẫn tiếp tục lập chỉ mục từ transcript. Dùng `--audio-only` nếu không cần scene graph. Chạy `vskr index` để dựng lại sau khi đổi học liệu/cấu hình. Liên kết video–tài liệu dựa trên cosine và khái niệm chung (hoặc cosine rất cao), chưa có bước người duyệt.
- Quan hệ có kiểu như `DEPENDS_ON`, `PART_OF`, `CAUSES` được trích từ transcript/tài liệu bằng Ollama trên tối đa 24 đoạn mỗi lần dựng index. Quan hệ chỉ được lưu nếu chủ thể, đối tượng và câu bằng chứng xuất hiện trong nguồn. Nếu Ollama không sẵn sàng, index vẫn tạo graph khái niệm và liên kết video–tài liệu.

PySceneDetect được cài dưới tên package `scenedetect-headless` và import trong Python là `scenedetect`. Nó tìm điểm đổi cảnh; FFmpeg trích frame. Đây không phải package `pyscenecut`.

## Yêu cầu cho môi trường phát triển

- Windows + WSL2 Ubuntu, dự án đặt trong filesystem Linux như `~/vskr`.
- Python 3.12 (có thể cài riêng bằng uv), FFmpeg và Node hoặc Deno cho một số nguồn yt-dlp.
- NVIDIA RTX 4060 Laptop 8 GB và driver NVIDIA để chạy ASR GPU; có thể chuyển ASR sang CPU nếu cần.
- Ollama cần cho hỏi đáp và trích quan hệ có kiểu khi dựng index; nếu không sẵn sàng, phần trích quan hệ tự bỏ qua để index cơ bản vẫn chạy.

## Cài đặt venv

Mở terminal Ubuntu/WSL:

```bash
cd ~/vskr
uv python install 3.12
uv venv --python 3.12 .venv
source scripts/activate-venv.sh
uv pip install -r backend/requirements/base.txt -r backend/requirements/video.txt
uv pip install torch --index-url https://download.pytorch.org/whl/cpu
uv pip install -r backend/requirements/asr.txt -r backend/requirements/embedding.txt
uv pip install -r backend/requirements/docs.txt   # đọc PDF/DOCX cho `vskr doc`
uv pip install --editable backend --no-deps
vskr doctor --gpu-test
```

Các thư viện CUDA tải lần đầu khá lớn. Script kích hoạt venv đặt `HF_HOME`, `PYTHONPATH` và đường dẫn cuBLAS/cuDNN cần cho faster-whisper. Chỉ tiếp tục khi `doctor --gpu-test` báo `OK`.

### OCR và VLM (venv riêng `.venv-vlm`)

Hai bước tùy chọn giúp tìm được cả nội dung **trên màn hình** bài giảng chứ không chỉ lời giảng viên nói:

- **OCR** (EasyOCR, `['vi', 'en']`) đọc chữ trên slide và code. PaddleOCR không được dùng vì từ điển model của nó thiếu chữ tiếng Việt hai dấu (ấ, ữ, ệ, ớ…): "Truy vấn dữ liệu" bị đọc thành "Truy vn d liu".
- **VLM** (Qwen2.5-VL-3B, nén 4-bit, khoảng 2,5 GB VRAM) mô tả sơ đồ, biểu đồ và hình minh họa bằng lời.
- **Lọc chữ rác OCR** khi lập chỉ mục (`chunk.screen_text_filter`). Bỏ các dòng mà phần lớn từ lặp lại ở nhiều frame của video và nằm ở mép trên/dưới màn hình, như menu phần mềm, watermark kênh hay thanh trạng thái. Bỏ cả dòng có dãy từ 9 chữ số trở lên, thường là mã số sinh viên trong khung chat họp trực tuyến. File `screen_text.json` gốc giữ nguyên; muốn đổi ngưỡng thì chỉ cần chạy lại `vskr index`. `python scripts/eval/eval_variants.py` so sánh được OCR trước và sau khi lọc (`ocr_raw` với `ocr`).

Cả hai cần torch bản CUDA, còn `.venv` chính giữ torch CPU cho embedding, nên chúng dùng chung một venv riêng:

```bash
uv venv --python 3.12 .venv-vlm
uv pip install --python .venv-vlm/bin/python -r backend/requirements/vlm.txt
```

Vẫn chạy lệnh bằng `.venv` chính; `vskr ocr` và `vskr vlm` tự gọi sang `.venv-vlm` theo `ocr.python`/`vlm.python` trong `configs/models.yaml`. Lần chạy đầu tải model EasyOCR (khoảng 100 MB) vào `cache/easyocr` và model VLM (khoảng 7,5 GB) vào `cache/huggingface`.

Khi `ocr.enabled`/`vlm.enabled` bật, job ingest chạy thêm trích frame → OCR trước ASR rồi VLM sau ASR (OCR tắt thì frame và VLM đều chạy sau ASR như cũ). Bước nào lỗi (ví dụ chưa cài `.venv-vlm`) chỉ thành cảnh báo, video vẫn được lập chỉ mục bằng transcript. Tắt hai cờ này để ingest nhanh hơn; chuỗi dò slide và chép chữ code (mục dưới) theo cờ riêng `code_text.ingest`, nên muốn bỏ cả chuỗi đó thì đặt `code_text.ingest: false`. Trong lúc job chạy các bước dùng GPU (ASR, OCR, VLM, chuỗi slide), câu hỏi gửi tới phải chờ khoá GPU và nhận lỗi 503 nếu sau `limits.ask_gpu_wait_s` (10 giây) khoá vẫn bận (câu hỏi được xếp trước các bước job đang chờ, nhưng không chiếm quyền bước đang chạy); chuỗi slide làm khoảng thời gian này dài thêm, nhất là với video có nhiều màn hình code. Chạy tay cho video đã có: `vskr frames --video <id>`, `vskr ocr --video <id>`, `vskr vlm --video <id>`, rồi `vskr index`.

- `frames` dùng lại `scenes.json` nếu đã dò cảnh với cùng tham số, trích frame song song theo `frames.workers` và bỏ frame trùng bằng dHash.
- `vskr slides --video <id>` (thử nghiệm; video mới nạp qua giao diện tự chạy chuỗi `slides` → `slide_ocr` → `slide_classify` → `code_text` khi `code_text.ingest: true`, mặc định bật, đặt `false` để chỉ chạy tay; lập chỉ mục chỉ dùng kết quả slide khi `chunk.mode: slide`, và chữ code khi `chunk.use_code_text: true`) dò **trạng thái nội dung**: mỗi lần slide đổi hoặc giảng viên thêm node, dòng chữ, dòng code lên cùng slide. Lệnh lấy 1 ảnh xám mỗi giây, bỏ vùng đổi liên tục như webcam hay khung chat, so với trạng thái đã giữ để cộng dồn thay đổi nhỏ, bỏ đốm cỡ con trỏ chuột, và chỉ chốt khi màn hình đứng yên 3 giây. Đó là cách `diff` (mặc định). Cách `knn` khử nền bằng `cv2.createBackgroundSubtractorKNN` theo LearnOpenCV / video2pdfslides; chọn bằng `slide_change.method` hoặc `--method knn` (lặp `--method diff --method knn` để chạy cả hai). Cả hai cách đều so mỗi trạng thái với mọi trạng thái đã giữ để đánh dấu lúc quay lại slide cũ (`duplicate_of`). Kết quả nằm trong `slide_states.<cách dò>.json`, kèm các lần đổi bị loại và lý do; tham số ở mục `slide_change` trong `configs/models.yaml`. Để đo, chạy `python scripts/eval/label_slide_changes.py --video <id>` để tạo trang gán nhãn (mở trên máy, bấm vào ảnh có nội dung mới: bấm 1 lần là slide mới, 2 lần là thêm nội dung; tải file nhãn về `data/eval/slides/<id>.json`), rồi `python scripts/eval/eval_slide_states.py --video <id>` để in Precision, Recall, F1, Recall theo loại nhãn và các chỗ dò thừa, dò thiếu của từng cách dò, kèm bảng so sánh. Sau đó `vskr slide_ocr --video <id> [--method diff --method knn]` (chạy trong `.venv-vlm`, dùng EasyOCR của mục `ocr`) đọc chữ trên ảnh đại diện của từng trạng thái và gộp các bước dựng dần của cùng một slide theo quy tắc dòng đầu/dòng cuối của Yang & Meinel (CSEDU 2012), ghi `slide_text.<cách dò>.json` và `slide_groups.<cách dò>.json`; phép đo khi đó có thêm dòng "sau gộp OCR" (đầu nhóm so với nhãn slide mới). Cuối cùng `vskr slide_classify --video <id> [--method diff --method knn]` (cũng chạy trong `.venv-vlm`, dùng model của mục `vlm`) hỏi Qwen2.5-VL ảnh đại diện của mỗi nhóm là slide, code, terminal hay khác, ghi `slide_kinds.<cách dò>.json`. Để đo bước này, chạy `python scripts/eval/label_screen_kinds.py --video <id>` (bấm ở ảnh nơi loại màn hình đổi; tải file nhãn về `data/eval/slides/<id>.screen.json`); `eval_slide_states.py` khi đó in thêm accuracy, macro-F1, bảng nhầm lẫn và so với mốc "đoán mọi nhóm là loại nhiều nhất". Với màn hình code, `vskr code_text --video <id> [--method diff]` (chạy trong `.venv-vlm`, sau `slide_classify`) cho Qwen2.5-VL chép nguyên văn ảnh đại diện của các nhóm có nhãn code hoặc terminal (`code_text.labels`), có chặn lặp, ghi `code_text.<cách dò>.json`; đặt `chunk.use_code_text: true` rồi `vskr index` để thêm chữ đó vào đoạn, và `chunk.code_text_replaces_ocr: true` để chỉ dùng chữ Qwen thay EasyOCR trên màn hình code (cả hai mặc định tắt; đo 2026-12-05: 0,94 / 0,81 so với 0,92 / 0,79). Muốn chỉ mục chia đoạn theo slide thay cho theo cảnh + cửa sổ 50 giây, đặt `chunk.mode: slide` trong `configs/models.yaml` (`slide_method` diff | knn; `slide_unit` group, tức nhóm sau `vskr slide_ocr`, hoặc state, tức trạng thái thô sau `vskr slides`), rồi chạy `vskr index`. Video chưa có dữ liệu slide vẫn chia theo cảnh, và `index_info.json` ghi cách chia của từng video. Mặc định vẫn là `scene` cho tới khi đo xong: `python scripts/eval/eval_variants.py --variants ocr_vlm,slide_group_diff,slide_group_knn,slide_state_diff,slide_state_knn` so Recall@5 / MRR và độ dài đoạn trung bình.

- `vskr chapters --video <id> [--llm auto|ollama|gemini] [--method llm|texttiling] [--out-stem chapters.<tên>]` (thử nghiệm, chưa nối vào ingest) chia video thành chương kiểu Chapter-Llama (CVPR 2025): đưa LLM lời giảng và chữ slide (`slide_groups`/`slide_text`, không có thì `screen_text.json`) kèm mốc thời gian, LLM trả các mốc bắt đầu chương và tiêu đề, ghi `chapters.json`. Ollama chia cửa sổ chồng lấn rồi gộp mốc gần nhau (`chapters.merge_tol_s`); Gemini (khi `gemini.enabled`, có khoá và video được gửi ra ngoài theo `visibility.shareable_outside`: public không có chủ hoặc admin đã duyệt) nhận cả chuỗi trong một request, lỗi hoặc hết lượt thì quay về Ollama và `chapters.json` ghi lý do ở `fallback`, cảnh báo (cửa sổ không có mốc, Gemini bị cắt) ở `warnings`; Ollama không trả mốc nào đọc được thì lệnh báo lỗi, không ghi file. Lệnh chạy Ollama trong tiến trình của nó (không qua khoá GPU của `vskr serve`) và gửi `num_ctx` 8192: đừng chạy khi đang nạp video. `--method texttiling` là mốc so sánh không dùng LLM (Hearst 1997; ngưỡng như `nltk` TextTilingTokenizer, mặc định HC; làm mượt cùng cỡ cửa sổ nhưng cắt ở hai đầu thay vì phản chiếu, và không bỏ điểm ở hai đầu). Đo bằng mốc chương do chủ dự án đánh dấu: chép `scripts/eval/chapters-gold.example.jsonl` thành `data/eval/chapters-gold.jsonl` rồi điền, chạy `python scripts/eval/eval_chapters.py --stems chapters,chapters.texttiling` (Precision/Recall/F1 mốc ranh giới ở dung sai ±30 và ±60 giây, Pk, WindowDiff).
- OCR ghép các từ cùng hàng thành dòng, gộp dòng lặp lại qua các frame liên tiếp thành một khoảng thời gian, và ghi tỷ lệ diện tích chữ của từng frame vào `ocr_info.json`.
- VLM chỉ mô tả frame **ít chữ**: frame mà chữ chiếm từ `vlm.max_text_area` (mặc định 15%) trở lên là slide/code đã được OCR đọc nên bị bỏ qua; frame gần giống frame đã chọn (`vlm.min_hash_dist`) cũng bị bỏ; số còn lại rải đều tối đa `vlm.max_frames`. Chữ OCR của frame được đưa vào prompt làm ngữ cảnh, và frame chỉ có người nói bị loại khỏi chỉ mục.

## Chạy pipeline trong venv

Nếu thư mục dữ liệu local đã có video mẫu `NbJ45r9sbiE` cùng transcript và index, có thể hỏi ngay:

```bash
source scripts/activate-venv.sh
vskr ask "Ý chính của video mẫu là gì?"
```

Repo không chứa video, transcript hay index mẫu. Với bản clone mới, hãy ingest video trước theo các bước bên dưới.

Để ingest video mới, lấy ID trong kết quả ingest rồi dùng ID đó cho ASR:

```bash
vskr ingest "<URL_VIDEO>"
vskr asr --video <video_id>
vskr index
# Muốn ASR dùng chữ màn hình làm hotwords (như khi nạp qua web), chạy frames và ocr (venv .venv-vlm) TRƯỚC asr.
vskr ask "câu hỏi về video"                 # mặc định vector + BM25 + đồ thị
vskr ask "câu hỏi về video" --mode graph    # chỉ truy xuất đồ thị
vskr serve --host 127.0.0.1
```

Thêm tài liệu TXT, MD, RST, PDF hoặc DOCX bằng `vskr doc <đường_dẫn_tệp>` hoặc thư viện Người học. Khách và người học có thể thêm video/tài liệu qua giao diện; nội dung mới mặc định là `private`, chủ sở hữu có thể đề xuất `pending`, rồi admin duyệt thành `public`. Admin không thêm nội dung qua API ingest; màn **Kiểm duyệt học liệu** chỉ dùng để duyệt, từ chối hoặc xóa. Tài liệu được chia mục, lập chỉ mục và có thể truy xuất cùng video.

Màn **Đánh giá** nhận bộ câu hỏi qua giao diện hoặc `data/eval/questions.jsonl`; mỗi dòng có dạng `{"id":"...","question":"...","type":"fact","relevant":[{"video_id":"...","start":12,"end":28}]}` hoặc dùng `document_id` và `section`. `multihop` có thể có nhiều mục đúng. Recall@5 tính một câu fact là tìm thấy nếu có ít nhất một mục đúng; với multihop là tỷ lệ mục đúng được phủ. MRR là trung bình nghịch đảo thứ hạng của kết quả đúng đầu tiên. Đánh giá chỉ chạy retrieval, không gọi LLM; nó không đo tính đúng của câu trả lời, mức độ trung thực hay độ chính xác của trích dẫn. Bộ câu hỏi và kết quả lưu trong `data/`, vốn bị Git bỏ qua; checkout mới không có ground truth cho tới khi người quản trị nhập câu hỏi và kiểm chứng nguồn đúng. Không dùng kết quả trên bộ nhỏ hoặc chưa được rà soát để kết luận graph hay phương thức nào tốt hơn. Tối thiểu nên có 20 câu đã được người hiểu học liệu kiểm tra, gồm câu fact và multihop, trước khi so sánh retrieval; cần đánh giá riêng câu trả lời và citation trước khi kết luận về chất lượng RAG. Nếu bộ câu hỏi thay đổi, giao diện sẽ đánh dấu kết quả cũ; admin cần chạy lại để có số liệu khớp. Kết quả mới được lưu tại `data/eval/results.json`.

Mỗi câu có thể ghi thêm `"evidence"` để cho biết đáp án nằm ở đâu: `spoken` (giảng viên nói ra), `screen` (chữ trên màn hình nhưng không được đọc ra) hoặc `figure` (chỉ có trong sơ đồ/hình). Kết quả đánh giá có thêm `by_evidence`, chia điểm theo ba nhóm này. Muốn đo OCR/VLM giúp được bao nhiêu thì chạy `python scripts/eval/eval_variants.py`. Script dựng index tạm cho ba biến thể (chỉ transcript, + OCR, + OCR + VLM) từ bản sao các file JSON trong `data/videos`, nên không đụng `data/index`. Sau đó nó in Recall@5 / MRR theo từng chế độ tìm kiếm và từng nhóm `evidence`, đồng thời ghi bản đầy đủ vào `data/eval/variants.json`. Mặc định script không gọi Ollama để trích quan hệ cho đồ thị, vì đầu ra của LLM thay đổi giữa các lần dựng; thêm `--relations` nếu muốn bật. Biến thể nào chưa có `screen_text.json`/`captions.json` thì script sẽ cảnh báo, vì khi đó kết quả giống hệt biến thể chỉ transcript.

`min_vector_score` vẫn mặc định `null`, tức là chưa bật bộ lọc ngưỡng. Sau khi có ground truth retrieval do con người xác minh, có thể chạy `python scripts/eval/calibrate_retrieval_threshold.py --questions data/eval/questions.jsonl` để xem phân phối điểm và ngưỡng ứng viên theo phân vị 5% của điểm tốt nhất trên nguồn liên quan. Đây chỉ là ứng viên thiên về recall; nếu chưa có câu hỏi không thể trả lời đã được gán nhãn thì chưa đo được tỷ lệ nhận nhầm, vì vậy không bật ngưỡng chỉ dựa trên báo cáo này.

CI trên GitHub Actions (`.github/workflows/tests.yml`) tự chạy khi push và khi mở pull request: dựng venv chính theo `core.lock.txt` với torch bản CPU (không cài bộ `.venv-vlm`), đặt `VSKR_COOKIE_SECURE=false`, chạy `python -m unittest discover -s tests -t .`, rồi `node tests/web/test_admin_url_safety.cjs` và `node --check web/admin/admin.js`. CI không có GPU, Ollama hay model tải từ mạng; các bước đó được giả lập trong test.

Đo độ chính xác của OCR: `python scripts/eval/eval_ocr_cer.py --truth data/eval/ocr/transcripts.agent.json --mapping data/eval/ocr/mapping.json` so chữ chép tay của các ảnh trong `data/eval/ocr/images/` với kết quả EasyOCR đã có trong `slide_text.<cách dò>.json` (hoặc với `--pred <file>` của một OCR khác, dạng `{ảnh: [dòng]}`). Script in CER nội dung (mỗi dòng chép tay so với đoạn giống nhất trong chữ OCR, nên không bị phạt khi OCR nối hay tách dòng), CER theo dòng và tỉ lệ tìm thấy từ, mỗi số kèm bản bỏ dấu để thấy phần sai chỉ do dấu tiếng Việt, rồi ghi `data/eval/ocr/<label>.cer.json`.

ASR ưu tiên thuật ngữ trên màn hình (`asr.screen_hotwords`, mặc định bật từ 2026-12-08): ASR hay chép sai thuật ngữ tiếng Anh trong lời giảng tiếng Việt ("post web" thay PostgreSQL, "dv.io" thay DBeaver), trong khi chữ trên màn hình ghi đúng. Bước này lấy thuật ngữ trong `screen_text.json` (đã lọc chữ rác như lúc lập chỉ mục) và `code_text.<cách dò>.json` của chính video nếu có (khi nạp qua web chỉ có `screen_text.json`, vì chuỗi slide/code_text chạy sau ASR; `code_text` chỉ được dùng khi chạy tay `vskr code_text` rồi `vskr asr`), chọn theo từng phần 15 phút, rồi đưa vào `hotwords` của faster-whisper. Khi nạp video qua web, ingest chạy theo thứ tự quét cảnh, trích frame, OCR, ASR, VLM, các bước slide, nên video mới có sẵn chữ màn hình lúc chép lời; video chỉ có audio, OCR tắt hoặc OCR lỗi thì ASR chạy như cũ (không hotwords, job chỉ thêm cảnh báo). Chạy tay `vskr asr` thì cần chạy `frames` và `ocr` trước, nếu không video chưa có chữ màn hình và ASR in thông báo rồi chạy không hotwords. `vskr asr --video <id> --show-hotwords` chỉ in danh sách thuật ngữ của từng phần, không nạp model và không ghi file. Hotwords làm Whisper trả đoạn dài hơn (trung vị 2,5 → 10 giây) nên mốc trích dẫn thô hơn; vì vậy `asr.word_timestamps` (mặc định bật) lấy mốc từng từ rồi chia lại đoạn ở cuối câu (dấu chấm, hỏi, than mà từ sau viết hoa), câu dài hơn `asr.split_max_s` giây thì cắt ở dấu phẩy gần giữa hoặc chỗ ngắt hơi dài nhất. Hai cờ `--screen-hotwords/--no-screen-hotwords` và `--word-timestamps/--no-word-timestamps` chỉ để ép bật/tắt so với cấu hình. `vskr asr` ghi `transcript.json` theo cấu hình (có `--force` mới chép lại video đã có). Lưu ý: `vskr asr --video <id> --force` giờ ghi đè `transcript.json` bằng bản theo cấu hình (hotwords + chia theo câu); muốn giữ bản cũ thì sao lưu trước. Thử lại (retry) job cho video đã có `transcript.json` thì ASR bỏ qua (không force), nên video cũ không tự có hotwords; muốn thử mà không ghi đè thì thêm `--out-stem transcript.<tên>` (ghi `transcript.<tên>.json`/`.txt`/`.srt`, lập chỉ mục không đọc). Mốc từng từ làm faster-whisper giải mã hơi khác nên chữ có thể khác bản không bật. So hai bản bằng tai: `python scripts/eval/compare_transcripts.py page --video <id> --other transcript.hotwords.json --out data/eval/drafts/<thư-mục-mới>` dựng trang nghe mù A/B (những chỗ hai bản khác nhau, mỗi chỗ một đoạn âm thanh ngắn); nghe xong tải file nhãn rồi chạy `python scripts/eval/compare_transcripts.py score --key <thư-mục>/key.json --labels <file nhãn>`.

Đánh giá chất lượng câu trả lời dùng ground truth riêng do người hiểu học liệu tạo, không sinh dữ liệu mẫu tự động. Mỗi dòng `data/eval/answer-ground-truth.jsonl` tuân theo `data/eval/answer-ground-truth.schema.json` và ghi `id`, câu hỏi, đáp án kỳ vọng cùng nguồn đúng; sau khi đọc câu trả lời và nguồn thực tế, người đánh giá ghi các nhãn boolean `answer_correct`, `grounded`, `citation_correct` vào `data/eval/answer-reviews.jsonl` theo `data/eval/answer-review.schema.json`. Tổng hợp nhãn bằng `python scripts/eval/summarize_answer_eval.py --ground-truth data/eval/answer-ground-truth.jsonl --reviews data/eval/answer-reviews.jsonl`. Script chỉ kiểm tra tính đầy đủ/định dạng và tổng hợp phán đoán của người đánh giá; không tự chấm ngữ nghĩa và không tạo ground truth.

Trong giao diện, các thử nghiệm IDF, mở rộng khái niệm từ những đoạn gần nghĩa theo embedding (E5 lúc đo) và Personalized PageRank (PPR) chạy trên cùng bộ câu hỏi với baseline. Mỗi lựa chọn được đo riêng; nếu bật nhiều lựa chọn, giao diện cũng đo tổ hợp của chúng. Các điều khiển ở trang graph áp dụng ngay cho truy vấn đang xem và đồng bộ với cấu hình đánh giá. PPR dùng `damping` để điều khiển mức lan truyền và `seed_weight` để phân bổ điểm ban đầu cho các nguồn khớp trực tiếp.

Mở `http://localhost:8000/` để dùng ngay, không cần đăng nhập: khách xem thư viện chung, hỏi bài và thêm nội dung trong hạn mức khách; khách không có lịch sử lưu lâu dài. Khách có thể hỏi phần công khai và nội dung private do cookie guest hiện tại sở hữu, nhưng không thể hỏi private của guest khác. Cookie có thời hạn 30 ngày ở trình duyệt; backend hiện chưa tự từ chối token guest cũ nếu client vẫn gửi lại cookie đã sao chép. Người học tự tạo tài khoản từ nút **Đăng ký** trên web, không cần admin duyệt hoặc mã mời; giới hạn số lần đăng ký theo địa chỉ IP. Đăng nhập để lưu và xem lại lịch sử, đồng thời nhận hạn mức cao hơn. Nội dung mới chỉ chủ sở hữu thấy cho đến khi admin duyệt công khai; trong lần khởi động đầu tiên, migration đánh dấu học liệu legacy không có owner là `public`, còn học liệu có owner nhưng thiếu visibility là `private`. Sau migration, trường visibility bị thiếu được xem là `private`. Câu hỏi của learner tìm trong phần công khai và phần riêng của tài khoản hiện tại, không giới hạn ở video đang mở. Truy xuất phía người học dùng hybrid vector + BM25 trên dữ liệu đã lọc theo quyền; graph vẫn sẵn trong khu admin để thử nghiệm. `min_vector_score` hiện chưa được hiệu chỉnh và mặc định là `null`; không coi kết quả top-k là bằng chứng câu hỏi có liên quan khi ngưỡng này chưa được đo trên bộ dữ liệu thật. Giao diện đặt hội thoại cạnh video; trên màn nhỏ, video nằm phía trên. Nút thư viện mở danh sách bài giảng/tài liệu, ô tìm nhanh lọc theo tên. **Cuộc hỏi mới** bắt đầu hội thoại khác nhưng không xóa lịch sử cũ. Mỗi câu được truy xuất độc lập, không dựa vào câu trước; câu như “ý trên là gì?” cần nêu rõ khái niệm. Thẻ nguồn dài được thu gọn và có nút **Xem thêm**. Bấm nguồn video khác sẽ chuyển sang video đó; bấm nguồn tài liệu sẽ mở đúng mục.
Ô hỏi giới hạn 500 ký tự; khi chạm giới hạn, dòng gợi ý báo phần dài hơn sẽ bị bỏ. Câu rỗng và câu quá dài nhận thông báo tiếng Việt. Khi hết chỗ xử lý cùng lúc, app báo đang xử lý nhiều câu hỏi và cho thử lại; khi đang cập nhật học liệu, thông báo riêng vẫn được giữ.
Admin mở `/admin` (chưa đăng nhập sẽ chuyển tới `/admin/login`) bằng tài khoản cấu hình trong `.env`. Màn **Tài khoản** cho admin xem, tắt và mở lại tài khoản người học. Admin chuẩn bị nội dung dùng chung, quản lý backend và thử nghiệm retrieval/graph; người học tự thêm nội dung cá nhân sau khi đăng nhập. PWA lưu trang đăng nhập và tài nguyên tĩnh; không cache API, video hoặc tài liệu. Cần mạng để tải thư viện và gửi câu hỏi. `Ctrl+C` dừng server.

Khách có thể upload video tối đa 100 MB/15 phút (dán link YouTube chỉ khi bật cổng ở đoạn dưới), tối đa 1 job đang chạy và 3 job/ngày; người học có hạn mức 1 GB/2 giờ, 2 job đang chạy và 20 job/ngày. Tài liệu khách tối đa 20 MB. Request bị giới hạn tổng body ở tầng ứng dụng; tệp JSONL đánh giá tối đa 5 MB. URL video được tải ở mức tối đa 720p để phát hiện phân cảnh; audio tự chia thành các phần 15 phút để nhận dạng và giữ timestamp gốc. Khi có scene boundary, index tạo scene graph và liên kết video–tài liệu bằng embedding. Caption VLM chỉ được thêm vào tìm kiếm nếu admin đã chạy bước VLM riêng; OCR cũng là bước tùy chọn. Quan hệ có kiểu kèm bằng chứng được Ollama trích trên tối đa 24 đoạn/mục mỗi lần dựng index. Job ingest → phát hiện cảnh → ASR → index chạy lần lượt; nếu phát hiện cảnh lỗi, index tiếp tục bằng transcript. YouTube có player nhúng; video upload phát bằng HTML5 player; nền tảng khác mở URL gốc để đối chiếu.

URL ingest kiểm tra scheme, DNS, IP và domain allowlist; native HTTP transport kiểm tra và ghim IP công khai khi kết nối, đồng thời kiểm tra lại mỗi redirect. Trước khi tải, VSKR chỉ cho phép các downloader native `HttpFD` và `DashSegmentsFD`; từ chối `FFmpegFD`, `HlsFD` (kể cả HLS mã hóa có thể fallback) và các downloader/giao thức khác có thể tự mở kết nối. FFmpeg vẫn có thể xử lý file cục bộ sau tải. Guest URL ingest mặc định tắt; chỉ bật `ingest.guest_url_ingest_enabled` sau khi egress firewall thực sự được cấu hình và xác nhận bằng `VSKR_EGRESS_FIREWALL_CONFIRMED=true`. Người học nạp URL cũng cần biến xác nhận này (chưa có thì nhận 403 và được nhắc tải tệp lên; upload file không bị ảnh hưởng); chủ dự án muốn chấp nhận rủi ro khi chưa có firewall thì đặt `ingest.learner_url_ingest_without_firewall: true` (SECURITY-REVIEW #7). Biến xác nhận là cam kết cấu hình của operator, không phải phép tự phát hiện firewall. Startup log cảnh báo nếu chưa xác nhận. **Egress firewall/container chặn toàn bộ địa chỉ không global trên IPv4 và IPv6, bao gồm loopback, link-local, private, CGNAT và địa chỉ metadata, vẫn là điều kiện bắt buộc khi nhận URL từ người dùng không tin cậy**; kiểm tra ứng dụng không thay thế ranh giới mạng này.

Nếu Ollama đang chạy bằng service Windows/WSL, để Ollama phục vụ `localhost:11434`. Nếu cài native Ollama, pull model một lần bằng `ollama pull qwen3.5:9b` (trả lời, `llm.model`) và `ollama pull gemma4:e4b` (tóm tắt từng phần của câu hỏi theo khoảng thời gian, `retrieval.time_map_model`); `vskr doctor` báo model nào còn thiếu; không cài/chạy hai Ollama cùng lúc trên một cổng.

## Benchmark ASR tiếng Việt (tùy chọn)

Mặc định vẫn là faster-whisper `large-v3-turbo` vì đã chạy nhanh trên máy này. Để so độ chính xác với ứng viên PhoWhisper-medium, tạo 10–20 clip ngắn từ nhiều đoạn/giọng khác nhau, rồi tự ghi transcript chuẩn đã nghe và sửa tay; **không dùng transcript ASR làm đáp án chuẩn**.

```bash
mkdir -p data/asr_eval
ffmpeg -y -ss 00:00:32 -i data/videos/NbJ45r9sbiE/audio.wav -t 20 \
  -ac 1 -ar 16000 -c:a pcm_s16le data/asr_eval/clip_001.wav
```

Tạo `data/asr_eval/manifest.jsonl`, mỗi dòng một clip:

```json
{"audio":"data/asr_eval/clip_001.wav","reference":"Nội dung đã nghe và sửa chính xác."}
```

Sau khi điền các transcript chuẩn, chạy:

```bash
source scripts/activate-venv.sh
python scripts/bench/benchmark_asr.py data/asr_eval/manifest.jsonl
```

Script so sánh model ASR hiện tại với `vinai/PhoWhisper-medium`, báo WER/CER và thời gian, rồi lưu kết quả vào `data/asr_eval/results.json`. Candidate chạy CPU theo mặc định vì venv core đang dùng PyTorch CPU; do đó chỉ so WER/CER, **không so tốc độ CPU candidate với baseline GPU**. Không đổi model mặc định cho đến khi kết quả trên audio bài giảng của bạn tốt hơn.

## Cấu hình

Sửa `configs/models.yaml`; venv đọc file này trực tiếp mỗi lần chạy lệnh. Nếu đổi `embedding.model`, tiền tố embedding hoặc tham số chunk, hãy chạy lại `vskr index`. Có thể ghi đè cấu hình bằng biến môi trường, ví dụ `VSKR__ASR__DEVICE=cpu`, `VSKR__FRAMES__FRAME_SKIP=4` hoặc `VSKR__RETRIEVAL__MODE=hybrid_graph`. Ứng dụng cũng nạp `.env` ở thư mục gốc; biến đã export trong môi trường tiến trình được ưu tiên hơn nội dung `.env`.

### Đo rebuild và thời gian chờ hỏi

Với dữ liệu thật, `PYTHONPATH=backend/src python scripts/bench/benchmark_rebuild.py --limits 1,5,20,all`
đo wall time và embedding time ở các quy mô nguồn khác nhau. Script chỉ sao chép
JSON transcript/tài liệu sang thư mục tạm, không ghi đè `data/index`; graph vẫn
có thể gọi Ollama theo cấu hình hiện tại.
`python scripts/bench/benchmark_ask_lock.py --question "..." --hold-seconds 12 --ask-timeout 10`
đo retrieval và thời gian chờ của `Service.ask` khi benchmark giữ shared lock.
Lock trong script được giả lập, không đại diện cho thời lượng ASR hoặc GPU thực.
`python scripts/bench/benchmark_bm25_scopes.py --chunks 10000 --scopes 200 --repeats 3`
đo tốc độ chấm BM25 khi lọc theo nhiều tập quyền khác nhau; dùng dữ liệu tổng hợp,
không đọc `data/`.

### Tài khoản quản trị

Tạo `.env` từ mẫu rồi sinh hash bằng lệnh tương tác. Lệnh không nhận mật khẩu qua argv và không ghi mật khẩu thô ra file:

```bash
cp .env.example .env
source scripts/activate-venv.sh
vskr admin hash-password
```

Đặt `VSKR_ADMIN_USER` và dán hash Argon2id được in vào `VSKR_ADMIN_PASSWORD_HASH` trong `.env`. Không đặt mật khẩu mặc định và không commit `.env`. Khi chưa có cả hai giá trị hợp lệ, các route quản trị bị tắt; login báo admin chưa được cấu hình. `VSKR_COOKIE_SECURE` mặc định là `true`. Chỉ đặt `false` cho phát triển qua `http://localhost`; ứng dụng từ chối cookie không Secure trên host bên ngoài. `VSKR_TRUSTED_PROXIES` nhận danh sách IP/CIDR, phân cách bằng dấu phẩy; nếu để trống, app bỏ qua `X-Forwarded-For`.

**Gemini (tuỳ chọn, thử nghiệm, mặc định tắt).** Tạo khoá ở Google AI Studio, dán vào `GEMINI_API_KEY` trong `.env`, rồi đặt `gemini.enabled: true` trong `configs/models.yaml`. `vskr doctor` cho biết Gemini đang bật hay tắt, đã có khoá chưa và hôm nay đã gọi bao nhiêu lượt (không gọi Google, không in khoá). Mỗi ngày gọi tối đa `gemini.daily_budget` lần (đếm theo giờ Thái Bình Dương như quota của Google, lưu ở `data/gemini/usage.json`); phản hồi được cache ở `data/gemini/cache/` nên hỏi lại đúng yêu cầu cũ không tốn lượt. Gói miễn phí cho Google dùng nội dung gửi lên để cải thiện sản phẩm, vì vậy chỉ nội dung công khai được gửi đi (ROADMAP mục 2).

Khi bật, bộ chọn đường (`llm/router.py`) giữ Ollama trả lời trước. Câu hỏi chỉ được chuyển lên Gemini khi Ollama trả "không tìm thấy" dù đã tìm được nguồn (vai trò trong `gemini.escalate_on_refusal_roles`, mặc định chỉ admin vì câu hỏi cũng được gửi đi; câu bị cổng `min_score` chặn thì không) hoặc khi admin tích "Hỏi sâu" ở màn Thử hỏi (`gemini.deep_roles`). Khách không bao giờ kích hoạt Gemini, câu hỏi theo mốc thời gian chưa qua Gemini. Chỉ học liệu `public` không có chủ hoặc đã được admin duyệt công khai được gửi (`visibility.shareable_outside`, kèm câu hỏi); câu trả lời của Gemini phải trích dẫn đúng số nguồn, không thì giữ câu trả lời của máy. Hết lượt, mất mạng hay lỗi cũng giữ câu trả lời của máy. Câu trả lời của Gemini có ghi chú "do Gemini (Google) trả lời"; lịch sử trò chuyện chưa lưu ghi chú này.

Đăng ký người học mở trực tiếp trên `/register` hoặc từ nút **Đăng ký**; không cần quản trị viên tạo tài khoản, duyệt hoặc cấp mã mời. Mỗi IP bị giới hạn số lần tạo tài khoản trong một giờ. Tài khoản, phiên và lịch sử hội thoại được lưu trong `data/accounts.sqlite3`; chỉ tài khoản đã đăng nhập mới lưu, xem hoặc xóa được lịch sử của chính mình. Admin có thể thu hồi quyền vào bằng cách tắt tài khoản tại `/admin` → **Tài khoản**. Học liệu cũ chưa có `owner_id` được xem là thư viện dùng chung, còn nội dung mới của người học được giới hạn theo tài khoản.

Người học đã đăng nhập có nút 👍/👎 dưới mỗi câu trả lời (bấm lại để bỏ chọn; khách và admin không có nút). Đánh giá nằm trong bảng `answer_feedback` của `data/accounts.sqlite3`, bị xoá theo khi xoá hội thoại, không lưu IP, không có ghi chú; mỗi tài khoản tối đa `limits.user.feedback_per_hour` lần mỗi giờ. Admin xem câu hỏi, câu trả lời và nguồn của các lượt được đánh giá ở mục **Phản hồi** (chỉ đọc, không hiện người bấm). Muốn biến các lượt 👎 thành câu hỏi nháp, chạy `python scripts/eval/export_feedback_drafts.py`: script ghi `data/eval/drafts/feedback-YYYY-MM-DD.jsonl` và không bao giờ ghi `questions.jsonl`; nháp phải được duyệt tay.

## Triển khai

Chạy app chỉ trên loopback rồi để reverse proxy kết thúc HTTPS. Ví dụ với Caddy, cấu hình domain trỏ tới server:

```caddyfile
vskr.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Trong terminal khác:

```bash
source scripts/activate-venv.sh
vskr serve --host 127.0.0.1 --port 8000
```

Caddy tự cấp/chăm sóc chứng chỉ TLS cho domain công khai đủ điều kiện. Với Cloudflare Tunnel, trỏ tunnel tới `http://127.0.0.1:8000` và giữ cổng ứng dụng không mở ra Internet. Nếu chạy app trong container hoặc cần bind `0.0.0.0`, chỉ mở cổng đó trong mạng nội bộ giữa proxy và app; firewall không cho client truy cập trực tiếp. Giữ `VSKR_COOKIE_SECURE=true` khi người dùng vào qua HTTPS và bảo đảm reverse proxy chuyển tiếp đúng `Host`.

Chỉ điền `VSKR_TRUSTED_PROXIES` bằng địa chỉ/CIDR thực của proxy trực tiếp gọi app, ví dụ `127.0.0.1/32,::1/128` khi Caddy chạy cùng máy. Proxy phải ghi đè `X-Forwarded-Proto` và `X-Forwarded-Host`; ứng dụng chỉ dùng hai header này khi socket peer thuộc danh sách tin cậy. Uvicorn không tự áp dụng proxy headers để giữ nguyên peer cho phép kiểm tra. Không tin proxy hoặc header do client tùy ý cung cấp. Không cần bật CORS; frontend và API được phục vụ từ cùng origin.

Sao lưu thư mục `data/` định kỳ để giữ video, audio, transcript, chỉ mục, tài liệu, kết quả đánh giá và `audit.jsonl` (cùng các bản xoay vòng `audit.jsonl.1`...). Tạo bản sao nhất quán bằng cách dừng VSKR trước khi sao chép, hoặc dùng snapshot filesystem. Sao lưu `.env` và `configs/models.yaml` riêng ở kho mã hóa có quyền truy cập hạn chế; `.env` chứa hash xác thực. `cache/` chỉ chứa model/download cache và có thể tải lại, nhưng giữ nó giúp tránh tải model lớn lần nữa.

Admin session được lưu trong `data/admin_sessions.sqlite3` (chỉ lưu băm token), hết sau 8 giờ tuyệt đối hoặc 60 phút không hoạt động, và còn dùng được sau khi restart server. Trạng thái job nằm trong `data/jobs.sqlite3`; job đang chờ/chạy lúc restart được đánh dấu lỗi để bấm Thử lại. Lúc khởi động, server xoá bản ghi job đã xong cũ hơn `jobs.keep_done_days` ngày (mặc định 30); job lỗi được giữ. URL ingest có kiểm tra/pin địa chỉ và từ chối downloader giao thức không an toàn; guest URL ingest mặc định tắt cho đến khi operator bật cấu hình và xác nhận egress firewall.

### Tường lửa egress (lớp phòng thủ thứ hai chống SSRF khi nạp video bằng URL)

Mã đã ghim IP và kiểm chuyển hướng (`url_safety` + `safe_ytdlp`), nhưng vẫn cần tường lửa chặn kết nối ra mạng nội bộ trước khi cho khách nạp URL. Script `scripts/ops/egress-firewall.sh` dựng luật trong bảng riêng (nftables `inet vskr_egress`, hoặc chain `VSKR_EGRESS` nếu chỉ có iptables):

- Từ chối ngay (REJECT, để ứng dụng lỗi liền thay vì chờ hết giờ) kết nối ra tới `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16` (gồm metadata `169.254.169.254`), `100.64.0.0/10`, `0.0.0.0/8`, `224.0.0.0/4`, `240.0.0.0/4`, các dải tài liệu/benchmark (`192.0.0.0/24`, `192.0.2.0/24`, `198.18.0.0/15`, `198.51.100.0/24`, `203.0.113.0/24`) và IPv6 `::/128`, `64:ff9b::/96`, `2001::/32`, `2001:db8::/32`, `2002::/16`, `fc00::/7`, `fe80::/10`, `::ffff:0:0/96`, `ff00::/8`.
- Cho phép mọi lưu lượng trên `lo`, gói của kết nối đã thiết lập (trình duyệt Windows vẫn vào được server), DNS (udp/tcp 53) tới đúng nameserver trong `/etc/resolv.conf`, DHCP broadcast (udp 67/68), và ICMPv6 neighbor discovery/MLD. Ngoại lệ thêm bằng `--allow <IP|CIDR>` hoặc `VSKR_EGRESS_ALLOW="ip1 ip2"`; script chỉ nhận IPv4/IPv6/CIDR hợp lệ, tên miền hay ký tự lạ bị từ chối.
- **Localhost KHÔNG được bảo vệ.** Luật `lo accept` đứng trước nên `127.0.0.1` (API admin `:8000`, Ollama `:11434`) và IP `eth0` của chính máy không bị chặn (vì vậy `127.0.0.0/8` không nằm trong danh sách chặn). SSRF tới localhost chỉ do `url_safety` và ghim IP chặn. Muốn tường lửa chặn cả localhost thì phải chạy yt-dlp bằng UID riêng (luật `meta skuid`) hoặc netns riêng; đây là hướng làm sau, chưa có.

Trình tự (cần `nft` hoặc `iptables-restore`; nếu chưa có: `sudo apt install nftables`):

```bash
bash scripts/ops/egress-firewall.sh plan            # chỉ in luật, không cần root
bash scripts/ops/egress-firewall.sh plan | sudo nft -c -f -   # kiểm cú pháp (chưa áp), chỉ với nft
sudo bash scripts/ops/egress-firewall.sh apply      # áp luật (chạy lại không nhân đôi)
sudo bash scripts/ops/egress-firewall.sh status     # xem luật đang có
source scripts/activate-venv.sh && vskr doctor --egress   # xác minh: các đích nội bộ phải "BỊ CHẶN", thoát mã 0
# chỉ khi doctor báo OK, chủ dự án mới tự cân nhắc đặt VSKR_EGRESS_FIREWALL_CONFIRMED=true trong .env
sudo bash scripts/ops/egress-firewall.sh remove     # gỡ hẳn (tự nhận nft hoặc iptables đã áp)
```

Ảnh hưởng: luật chặn mọi chương trình trong WSL (không riêng VSKR) ra mạng LAN/nội bộ, kể cả gateway của WSL ngoài DNS, proxy HTTP chạy trên host Windows (thường ở IP gateway `172.x`) và Tailscale (`100.64.0.0/10`); muốn mở thì dùng `--allow`, ví dụ `--allow 172.28.176.1`. Luật nằm trong nhân và mất sau khi khởi động lại WSL; script không tự sửa file hệ thống. Muốn tự áp khi khởi động, chủ máy tự thêm vào `/etc/wsl.conf` (cần `sudo`):

```ini
[boot]
command = bash /home/<tên>/vskr/scripts/ops/egress-firewall.sh apply
```

(WSL chạy lệnh này bằng root khi distro khởi động; `wsl --shutdown` rồi mở lại để có hiệu lực.)

`vskr doctor --egress` thử UDP (gửi datagram rỗng, không có dữ liệu) rồi TCP tới `169.254.169.254`, `10.0.0.1`, `192.168.0.1` và gateway mặc định, cộng `127.0.0.1` chỉ để báo (dự kiến không bị chặn). Luật chặn ở chuỗi output làm UDP `send()` báo `EPERM` ngay, hoặc báo `EHOSTUNREACH` (admin-prohibited) khi dùng REJECT; hai tín hiệu đó mới được kết luận "bị chặn". Nếu gói gửi đi không lỗi thì là "ra được"; hết giờ hoặc không có đường chỉ là "chưa rõ" (chưa đủ căn cứ). Lệnh thoát mã 1 khi chưa xác nhận được mọi đích đều bị chặn.

Để giảm tải GPU nếu Whisper float16 thiếu VRAM, đặt `asr.compute_type` thành `int8_float16`. Để chạy ASR bằng CPU, đặt `asr.device: cpu` và `asr.compute_type: int8`; tốc độ sẽ chậm hơn.

## Dữ liệu và lưu trữ

- `data/videos/<id>/`: video/audio, metadata, transcript và timestamp.
- `data/index/`: chunks, vectors và metadata chỉ mục.
- `cache/`: model cache của Hugging Face và yt-dlp.

Không xóa `data/` hoặc `cache/` nếu còn cần video, transcript, index hay model đã tải. Ollama lưu model theo cách cài đặt Ollama đang dùng.

## Sao lưu và khôi phục

Sao lưu `data/` (kể cả khi `vskr serve` đang chạy):

    source scripts/activate-venv.sh
    vskr backup --dest /mnt/d/vskr-backups            # thư mục đích phải có sẵn
    vskr backup --dest /mnt/d/vskr-backups --keep 5   # giữ 5 bản mới nhất do công cụ này tạo
    vskr backup --dest /mnt/d/vskr-backups --include-env  # chép thêm .env (chứa bí mật)
    vskr backup --verify /mnt/d/vskr-backups/vskr-backup-YYYYMMDD-HHMMSS

- Nên chọn ổ ngoài hoặc USB: bản sao nằm trên ổ C: vẫn chung một ổ cứng vật lý với dữ liệu gốc, ổ hỏng là mất cả hai.
- Mỗi lần tạo thư mục `vskr-backup-YYYYMMDD-HHMMSS/` (quyền 0700, file 0600 vì có dữ liệu cá nhân): `data/`, `MANIFEST.sha256`, `backup_info.json`, và `env/.env` nếu có `--include-env`. Bản đang chép nằm ở `.partial` và chỉ đổi tên khi xong.
- Các file `*.sqlite3` chép bằng API sao lưu trực tuyến của SQLite và phải qua `PRAGMA integrity_check`; file không đổi so với bản trước được nối cứng (ổ không hỗ trợ thì chép thường). Đích không được nằm trong `data/` hoặc trong mã nguồn.
- `vskr doctor` hiện lần sao lưu cuối và cảnh báo khi chưa có hoặc quá 7 ngày.
- Đừng sao lưu khi đang xử lý video hoặc lập chỉ mục: lệnh từ chối nếu `jobs.sqlite3` còn job đang xếp hàng hoặc đang chạy (thêm `--force` nếu chắc chắn). File thường bị đổi trong lúc chép thì được chép lại một lần, vẫn đổi thì báo lỗi.
- Công cụ không đi theo symlink (cả thư mục lẫn file): chúng bị bỏ qua, in cảnh báo và ghi vào `skipped_symlinks` trong `backup_info.json`. Thiếu quyền đọc một thư mục hoặc file thì lệnh báo lỗi, không bỏ sót im lặng. Các file phụ `*.sqlite3-wal`, `-shm`, `-journal` không được chép (DB đã được gộp sẵn vào bản sao).
- Trên ổ Windows (`/mnt/*`) quyền 0700/0600 gần như không có tác dụng và nối cứng thường không dùng được (tự chuyển sang chép thường, tốn chỗ hơn). Bản sao chứa dữ liệu cá nhân, nên giữ USB/ổ đĩa riêng tư.
- `--include-env` thử trước xem đích có giữ được quyền 0600 không; không giữ được (ổ `/mnt/*` chưa bật `metadata`) thì từ chối, không chép `.env`. Muốn chép vào ổ Windows: thêm `[automount]` / `options = "metadata"` vào `/etc/wsl.conf` rồi chạy `wsl --shutdown` trên Windows (Microsoft Learn, "File permissions for WSL"); hoặc chọn đích trong Linux.
- Thư mục `.partial` còn sót từ lần bị ngắt không bị tự xoá; lần sau lệnh chỉ cảnh báo, hãy kiểm tra rồi xoá tay.

Khôi phục:

1. Dừng máy chủ (`vskr serve`) và mọi job.
2. Chạy `vskr backup --verify <thư mục bản sao lưu>`; chỉ khôi phục khi báo đúng hết.
3. Dời thư mục dữ liệu hiện tại sang chỗ khác thay vì ghi đè: `mv data data.cu-$(date +%Y%m%d)`. Cách này cũng đưa đi các file `*.sqlite3-wal`/`-shm`/`-journal` còn sót (nếu để lại, SQLite có thể ghép nhầm với DB đã khôi phục). Đừng dùng `cp -a ... data/` đè lên `data/` cũ vì sẽ trộn file cũ với file mới.
4. Chép bản sao về: `cp -a <bản sao lưu>/data data`; chép `env/.env` về thư mục gốc nếu cần.
5. Chạy lại `vskr serve`. Khi chắc chắn mọi thứ đúng mới xoá `data.cu-*`.

## Phạm vi hiện tại

Knowledge Graph là baseline nghiên cứu, chưa phải bản SceneRAG/InstructKG đầy đủ: ranh giới cảnh lấy từ PySceneDetect, không dùng LLM để sửa theo mạch bài giảng; trích quan hệ bằng Ollama có giới hạn số đoạn; liên kết video–tài liệu dựa trên embedding và khái niệm, chưa có người duyệt. Truy vấn graph duyệt tối đa 3 cạnh. Điểm của một đoạn là tổng trọng số IDF của các khái niệm trong câu hỏi mà đoạn đó chạm tới (khái niệm chạm gián tiếp bị giảm theo từng bước), và khái niệm chỉ được khớp trọn từ. Cần bộ câu hỏi đủ lớn, có đáp án và nguồn đúng trước khi kết luận graph tốt hơn hybrid. FAISS (requirements riêng tại `backend/requirements/faiss.txt`), SQLite cho job/index và frontend SvelteKit chưa bật mặc định. Docker sẽ được cấu hình ở giai đoạn đóng gói.

## Cấu trúc dự án

Sơ đồ các khối, luồng nạp video, luồng hỏi đáp và bảng thư mục chi tiết nằm ở [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Lộ trình nâng cấp đã đề xuất (chưa triển khai) nằm ở [docs/ROADMAP.md](docs/ROADMAP.md).

```text
vskr/
├── README.md, CLAUDE.md
├── backend/
│   ├── src/vskr/          # mã nguồn: pipeline/, retrieval/, access/, api/ và các module chung
│   ├── requirements/      # dependencies chia theo nhóm; core.lock.txt ghim phiên bản core venv
│   └── pyproject.toml     # metadata và entry point CLI
├── configs/models.yaml    # file cấu hình duy nhất
├── docs/                  # ARCHITECTURE, STATUS, DECISIONS, SECURITY-REVIEW, ACCESS_MATRIX, ROADMAP
├── scripts/               # activate-venv.sh; bench/ đo tốc độ, eval/ chấm chất lượng
├── tests/                 # chia theo khâu giống backend, thêm web/ và scripts/
├── web/                   # user/ (PWA người học), admin/, shared/
├── data/                  # video, transcript, index (local, không commit)
└── cache/                 # model/download cache (local, không commit)
```

`data/`, `cache/`, `.venv/` và `.env` là dữ liệu/môi trường local, không đưa vào Git. Không xóa chúng nếu còn cần video, model đã tải hoặc môi trường venv.
