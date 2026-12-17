---
trigger: glob
globs: "backend/**/*.py,tests/**/*.py,scripts/**/*.py"
---

# Quy ước kỹ thuật Python Backend & Tests (VSKR)

## Đường dẫn, Cấu hình & Chỉ mục
- Luôn lấy thư mục dữ liệu qua `data_dir(cfg)`; cấm tự ghép `ROOT / "data"`.
- Khi chạy trong worktree, đường dẫn tương đối (`paths.data_dir`, `<step>.python`) trỏ vào root worktree nên phải truyền `VSKR__PATHS__DATA_DIR` và `VSKR__<STEP>__PYTHON` (ví dụ `VSKR__CODE_TEXT__PYTHON=~/vskr/.venv-vlm/bin/python`).
- Hạn mức upload/tài liệu/eval-import và URL Ollama đọc trực tiếp từ `configs/models.yaml`, không đặt hằng số dự phòng trong code; test dựng cấu hình cục bộ phải khai báo đủ các khóa được đọc.
- Giữ nguyên tính tương thích chỉ mục 218 đoạn: `chunk_signature()` trong `backend/src/vskr/retrieval/index.py` phải bỏ qua các khóa tính năng mới đang tắt/mặc định để nạp lại được `data/index/index_info.json`.

## Quy ước viết Test (`unittest`)
- `tests/__init__.py` tự cô lập `VSKR__PATHS__DATA_DIR` tạm và trỏ `llm.base_url` về `127.0.0.1:9`; không đọc/ghi trực tiếp vào `data/` thật.
- Luôn dùng `tests/asgi_client.ASGITestClient` để kiểm thử FastAPI (không dùng `Starlette TestClient`).
- Test nằm trong thư mục con của `tests/` phải tìm repo root bằng `Path(__file__).parents[2]`.
- Khi mock, patch đúng module nơi tra tên (ví dụ `mock.patch.object(handlers.jobs, "load_config")`).
- Test các bước trực quan phải mock `vskr.pipeline.frames.run` và `vskr.pipeline.steps.run_step` (không phụ thuộc GPU/`.venv-vlm`).
- Khi test xác thực/phiên, luôn reset trạng thái module (`auth._sessions`, `auth._failures`) dưới lock tương ứng để tránh rò rỉ giữa các test.
