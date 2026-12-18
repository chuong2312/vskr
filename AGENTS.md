# AGENTS.md — Quy ước chuẩn cho AI Coding Agent (VSKR)

VSKR (Video Semantic Knowledge Retrieval) là đồ án hỏi đáp bài giảng tiếng Việt trên video và tài liệu có trích dẫn mốc thời gian. Đây là nguồn luật duy nhất (Single Source of Truth) cho toàn repository; các quy ước kỹ thuật theo từng stack nằm tại `.agents/rules/`.

## 1. Tech Stack & Directory Map

- **Môi trường:** Python `>=3.12` (đang chạy `3.12.16`) trên Linux WSL2 (không Docker), RTX 4060 Laptop 8 GB VRAM, FastAPI `0.162.0` + Uvicorn `0.54.0` + Pydantic `2.14.3`, SQLite cục bộ, Ollama `http://localhost:11434`, Vanilla HTML/CSS/JS (không build step, không `package.json`, Node `v24.19.0` cục bộ / Node `20` trên CI).
- **Venv tách biệt:** `.venv` dùng PyTorch CPU (`2.15.0+cpu`) cho API/embedder/reranker; `.venv-vlm` dùng PyTorch CUDA (`2.15.0`) cho EasyOCR (`1.7.2`), Qwen2.5-VL và slide/code_text. Kích hoạt ở repo chính: `source scripts/activate-venv.sh`.
- **Cấu trúc thư mục chính:**
  - `backend/src/vskr/` — mã nguồn Python (`access/`, `api/`, `llm/`, `pipeline/`, `retrieval/`, `cli.py`, `config.py`, `service.py`, `qa.py`, `backup.py`, `doctor.py`, `evaluation.py`, `time_range.py`, `util.py`), khai báo tại `backend/pyproject.toml` (`vskr 0.1.0`) và `backend/requirements/*.txt`.
  - `web/` — giao diện người học (`web/user/`), quản trị (`web/admin/`), dùng chung (`web/shared/`).
  - `configs/models.yaml` — nguồn cấu hình duy nhất; ghi đè khóa `section.key` bằng `VSKR__SECTION__KEY=<yaml>`, đổi file bằng `VSKR_CONFIG`.
  - `tests/` — bộ kiểm thử Python (`unittest`) và kiểm tra URL safety frontend (`tests/web/test_admin_url_safety.cjs`).
  - `scripts/` — tiện ích vận hành/đánh giá (`bench/`, `eval/`, `ops/`, `activate-venv.sh`, `verify_edit.py`).
  - `docs/` — tài liệu kiến trúc/hợp đồng và kế hoạch triển khai (`docs/plans/`).

## 2. Verification Commands

### Fast check (chạy sau mỗi lần sửa file, < 15 giây; hook `.agents/hooks.json` chỉ tự chạy trong Antigravity, agent khác chạy tay)
- **Tự động theo file vừa sửa (Python & JS):**
  ```bash
  python3 scripts/verify_edit.py <đường-dẫn-file>
  ```
- **Thủ công theo stack:**
  - Python: `~/vskr/.venv/bin/python -m py_compile <file.py>` *(chưa có linter Python cài trong `.venv`)*
  - Frontend JS: `node --check <file.js>` và `node tests/web/test_admin_url_safety.cjs` *(chưa có linter JS cấu hình trong repo)*

### Full verify (chạy trước khi commit)
- **Toàn bộ kiểm thử Python (chạy tại thư mục gốc repo):**
  ```bash
  VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
  ```
- **Toàn bộ kiểm tra Frontend JS (chạy tại thư mục gốc repo):**
  ```bash
  node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
  ```
- **Kiểm tra môi trường / đo offline (khi cần):** `vskr doctor` (`--gpu-test`, `--egress`), `curl -s localhost:11434/api/version`, `df -h /mnt/c` trước tải lớn. Đo offline từ worktree (chỉ đọc `data/` thật):
  ```bash
  VSKR__PATHS__DATA_DIR=~/vskr/data HF_HOME=~/vskr/cache/huggingface HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 PYTHONPATH=backend/src ~/vskr/.venv/bin/python ...
  ```

## 3. Hard Constraints (Invariants)

1. **Giới hạn phạm vi sửa:** Chỉ sửa file và logic nằm trong danh sách cho phép (Allowlist) của plan đang thực hiện; cấm tự ý refactor, đổi tên biến/hàm, format lại file không liên quan hoặc thêm tính năng ngoài yêu cầu.
2. **Không bịa API / không tự cài dependency:** Chỉ dùng package, module, type và hàm đã tồn tại trong codebase hoặc `backend/requirements/*.txt`; cấm `pip`/`uv` cài thêm thư viện vào `.venv`/`.venv-vlm` hay cài CUDA torch vào `.venv` khi chưa được chủ dự án duyệt.
3. **Thiếu thông tin thì dừng lại hỏi:** Khi không tìm thấy định nghĩa type/schema, hợp đồng API hoặc file liên quan, bắt buộc dừng lại hỏi — cấm đoán mò hoặc bịa tên hàm.
4. **Không cắt bớt nội dung khi ghi file:** Cấm dùng comment giữ chỗ kiểu `// ... existing code ...` hay `# ... rest of file ...` khi ghi lại toàn bộ file.
5. **Bắt buộc xanh kiểm chứng:** Không được tuyên bố hoàn thành khi bất kỳ lệnh nào trong `Verification Commands` còn trả về mã lỗi khác `0`. Chỉ báo cáo metric, test và `file:line` đã chạy/đọc thực tế sau lần sửa cuối; chưa kiểm chứng thì nói "chưa chắc".
6. **Cô lập worktree & dịch vụ nền:** Khi server đang chạy, chỉ sửa mã nguồn trong worktree (`.agents/worktrees/<nhánh>` hoặc `.claude/worktrees/`) để tránh lazy-import nạp module sửa dở trên `main`; không tự merge vào `main`. Không tự bật/tắt `ollama serve` hay `vskr serve`, không chạy job nặng (`ingest`, `asr`, `frames`, `ocr`, `vlm`, `index`) trên `data/` thật khi chưa được yêu cầu.
7. **Bảo toàn cấu hình, chỉ mục & dữ liệu chuẩn:** Mọi tính năng mới trong `configs/models.yaml` mặc định `false`, không thêm số fallback ngầm trong code. Không sửa `data/eval/questions.jsonl` (36 câu chuẩn) khi chưa có chỉ thị rõ ràng; draft đo lưu trong `data/eval/drafts/`.
8. **Bảo mật, ngôn ngữ & riêng tư:** Giữ kiểm tra SSRF/egress/visibility/CSRF ở server (`pipeline/safe_ytdlp.py`, xem [docs/SECURITY-REVIEW.md](docs/SECURITY-REVIEW.md)). Chữ giao diện, `detail` HTTP, docstring, comment, commit message và phản hồi viết bằng tiếng Việt (giữ tên biến/hàm/lệnh tiếng Anh). Cấm ghi tên sinh viên, MSSV, email hay PII; chấm câu trả lời luôn chấm mù độc lập.
9. **Tiết kiệm ngữ cảnh & Engram:** Ưu tiên `code-review-graph` (trong worktree truyền `--data-dir ~/vskr/.code-review-graph`) hoặc `rg` thay vì đọc nguyên file > 300 dòng; chạy `git diff --stat` trước khi xem diff chi tiết; bỏ qua `data/`, `cache/`, `.venv*/`, `.agents/worktrees/`, `.claude/worktrees/`, file nhị phân và file > 50 KB. Dùng Engram (`--tools=core`, project `vskr`) chỉ với 6 tool (`mem_context`, `mem_search`, `mem_get_observation`, `mem_timeline`, `mem_save`, `mem_update`; không có `mem_delete`) và 5 `topic_key` chuẩn (`eval/baseline-metrics`, `eval/failed-experiments`, `arch/ingestion-pipeline`, `arch/retrieval-kg`, `env/local-quirks`); trước khi ghi phải `mem_search` + `mem_get_observation`, kết thúc mốc lớn gọi `mem_save` với `type: "session_summary"`.

## 4. Plan-First & Context Discipline

- **Kế hoạch bắt buộc trước khi sửa:** Mọi tính năng mới hoặc thay đổi chạm từ 3 file trở lên bắt buộc phải lập kế hoạch tại `docs/plans/NN-ten-task.md` (theo mẫu [docs/plans/_TEMPLATE.md](docs/plans/_TEMPLATE.md)) và chờ chủ dự án duyệt trước khi sửa code. Đây là vị trí chuẩn duy nhất cho mọi kế hoạch mới.
- **Thực thi từng bước nhỏ:** Chia kế hoạch thành các bước tối đa 1–2 file mỗi bước; hoàn thành bước nào chạy xanh `Verification Commands` và commit bước đó trước khi sang bước mới. Hỏi duyệt trước khi xóa file, tái cấu trúc lớn hoặc đổi hướng; tác vụ chỉ đọc kết thúc ở báo cáo.
- **Cập nhật lịch sử nâng cấp:** Sau mỗi đợt nâng cấp hoặc thay đổi kiến trúc đáng kể, bắt buộc cập nhật [docs/STATUS.md](docs/STATUS.md) (ngày, PR/commit, module thay đổi, lý do và chỉ số trước–sau nếu có đo thực nghiệm, không bịa số).
- **Phân vai 3 nơi lưu trạng thái:** [docs/STATUS.md](docs/STATUS.md) giữ mốc nâng cấp & số liệu phục vụ NCKH; `.ai/HANDOFF.md` (file cục bộ, không có trong repo) chỉ giữ trạng thái phiên làm dở hiện tại (ngắn gọn, ghi đè sạch khi chuyển phiên); `Engram` lưu quyết định kỹ thuật / lỗi đặc thù để chủ động `mem_search` khi cần.
- **Bản đồ tài liệu (Progressive Disclosure — chỉ mở file đúng lĩnh vực đang làm):**
  - [docs/PIPELINE.md](docs/PIPELINE.md): luồng ingestion đa phương thức, slide/code_text, chỉ mục, truy xuất lai, KG, reranker.
  - [docs/API_CONTRACT.md](docs/API_CONTRACT.md): hợp đồng endpoint FastAPI (`public.py`, `admin.py`), 3 vai trò và luồng gọi API Vanilla JS.
  - [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): sơ đồ kiến trúc và danh mục thư mục (cập nhật khi đổi tầng/route).
  - [docs/DECISIONS.md](docs/DECISIONS.md): quyết định kỹ thuật đã chốt (không tự suy diễn ngược lại).
  - [docs/ACCESS_MATRIX.md](docs/ACCESS_MATRIX.md): ma trận quyền theo từng route (mọi route `/api/*` mới phải phân loại tại đây).
  - [docs/SECURITY-REVIEW.md](docs/SECURITY-REVIEW.md): các phát hiện bảo mật đang mở.
  - [docs/STATUS.md](docs/STATUS.md) (> 50 KB — chỉ dùng `rg` hoặc đọc mục "Đang làm dở"); [docs/ROADMAP.md](docs/ROADMAP.md); `.ai/HANDOFF.md` (cục bộ).
