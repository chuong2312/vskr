# Kế hoạch: 04 — Đưa các nhánh còn lại lên PR, nâng thư viện và dọn repo (2026-12-18)

## 1. Mục tiêu & Điều kiện hoàn thành (Definition of Done)
- **Mục tiêu:**
  - đưa các việc đã xong lên PR;
  - nâng các thư viện đã chờ duyệt từ 2026-12-14;
  - đưa `~/vskr` về `main`;
  - dọn worktree và nhánh thừa.
- **Chủ dự án duyệt (2026-12-18):** "Oke bạn tự chia công việc và tự làm đến hết công việc này đi nhá, đừng hỏi mình". Câu này trả lời cho đề xuất 4 bước:
  1. gộp nhánh tài liệu và chuyển `~/vskr` về `main`;
  2. giải xung đột STATUS cho nhánh Gemini rồi gộp;
  3. cài thư viện mới;
  4. dọn thư mục và nhánh thừa.
- **Ai gộp PR:** agent bị bộ phân loại an toàn chặn khi gộp PR, và `AGENTS.md` §3.6 cũng không cho agent tự gộp vào `main`. Vì vậy agent chuẩn bị PR tới mức chỉ cần bấm gộp, còn chủ dự án là người gộp.
- **Điều kiện hoàn thành (DoD):**
  - [ ] PR nhánh tài liệu (#105), PR nhánh Gemini và PR thư viện đều có review độc lập và CI xanh. Các PR xếp chồng (#105 ← Gemini, #105 ← thư viện), mỗi PR nhắm vào `main`. Gộp theo thứ tự #105 trước thì không có xung đột.
  - [ ] `.venv` cài `yt-dlp==2026.12.12`, `yt-dlp-ejs==0.9.0`, `av==18.1.1`.
  - [ ] `backend/requirements/core.lock.txt` khớp `.venv`, kể cả `pydantic 2.14.3`, `pydantic-core 2.50.4`, `pycryptodomex 3.24.2`, `threadpoolctl 3.8.0`.
  - [ ] Lấy được metadata (không tải) của một video công khai qua đúng đường code của `pipeline/ingest.py`.
  - [ ] `~/vskr` ở `main` mới nhất và vẫn giữ 3 cờ T2 chưa commit của chủ dự án.
  - [ ] Chỉ xoá worktree và nhánh có nội dung đã nằm trong `main` và không có file làm dở. Căn cứ: kiểm kê độc lập + `git cherry`. Danh sách ref trước khi xoá được lưu ra ngoài repo.
  - [ ] Lệnh kiểm chứng ở Mục 6 trả về exit code `0` trước khi push mỗi nhánh có đổi code.

## 2. Phạm vi file được phép sửa (Allowlist)
- `backend/requirements/core.lock.txt`: 7 dòng phiên bản nêu ở Mục 1.
- `AGENTS.md`: dòng phiên bản Pydantic.
- `docs/plans/04-merge-upgrade-cleanup-2026-12-18.md`: file này.
- Nhánh tài liệu: chỉ sửa theo review độc lập, trong 12 file của chính nhánh.
- Nhánh Gemini:
  - giải xung đột `docs/STATUS.md` với `main`, và ghi đợt này vào STATUS;
  - sửa theo review độc lập, trong phạm vi file của kế hoạch 01;
  - thêm bản nháp kế hoạch 02 (chưa thực hiện).

## 3. Phạm vi cấm đụng (Denylist)
- Không đổi `python-multipart`: bản 0.0.37 vừa ra hôm nay, đợi vài ngày.
- Không nâng torch, transformers, PyAV 19, ctranslate2, FastAPI, uvicorn. Lý do: báo cáo rà soát 2026-12-18, mục "chưa nên dùng".
- Không gộp `chore/codebase-cleanup`: 98 file chưa ai review, và trái DECISIONS 2026-11-20 (hoãn tách `app.js`/`admin.js` vì chưa có test chạy trên trình duyệt).
- Không thực hiện kế hoạch 02, vì cần gọi Gemini thật.
- Không xoá nhánh hay worktree còn commit riêng chưa vào `main` hoặc còn file làm dở. Không đụng worktree của Gemini/Antigravity.
- Không bật/tắt `vskr serve` hay `ollama serve`.
- Không chạy job nặng trên `data/` thật.
- Không commit 3 cờ T2.

## 4. Interface / Type / Schema liên quan
- `backend/src/vskr/pipeline/ingest.py:149-155`: lấy metadata YouTube qua `safe_ytdlp.make_safe_youtube_dl` với `js_runtimes` từ `ingest.js_runtimes`.
- `backend/src/vskr/pipeline/safe_ytdlp.py`: luôn đặt `remote_components = []`, tức không tải mã giải thử thách từ GitHub/npm.
- `.github/workflows/tests.yml`: CI cài từ `core.lock.txt`, bỏ các dòng `torch==`, `nvidia-`, `-e`.
- faster-whisper 1.2.1 giải mã âm thanh qua `av`, nên giữ `av` dưới 19.

## 5. Các bước thực thi

### Bước 1: Nhánh tài liệu (PR #105)
- Review độc lập bằng agent.
- Sửa theo review: 3 commit, mỗi commit 2 file.
- CI xanh.

### Bước 2: Thư viện
- **Lệnh cài:** `uv pip install --python ~/vskr/.venv/bin/python yt-dlp==2026.12.12 yt-dlp-ejs==0.9.0 av==18.1.1`
- **File cần sửa:** `backend/requirements/core.lock.txt`, `AGENTS.md`.
- **Lệnh verify của bước:**
  - lấy metadata `OUlLQK_gN8k` (không tải) qua đường code của `ingest.py`;
  - `faster_whisper.audio.decode_audio` trên một file WAV ngắn tự tạo;
  - Mục 6.

### Bước 3: Nhánh Gemini
- Review độc lập bằng agent, sửa theo review.
- Đưa các commit riêng lên đầu nhánh tài liệu đã sửa.
- Gộp `origin/main` vào nhánh, giải xung đột `docs/STATUS.md` và ghi đợt này vào STATUS.
- Chạy Mục 6.
- Push, mở PR.

### Bước 4: Đưa `~/vskr` về `main`
- Kiểm server không chạy.
- Chuyển bản untracked thừa của kế hoạch 01 ra ngoài repo (`~/vskr-handoff/`). Bản đã commit đầy đủ hơn: nhiều hơn 1 dòng, không thiếu dòng nào.
- `git switch main`, rồi `git merge --ff-only --autostash origin/main` để giữ 3 cờ T2.
- Kiểm `git diff`: chỉ còn 3 dòng cờ.

### Bước 5: Dọn worktree và nhánh
- Làm theo kiểm kê độc lập.
- Mỗi mục được kiểm lại trước khi xoá:
  - worktree không có file sửa hoặc untracked;
  - nhánh là tổ tiên của `origin/main`, hoặc `git cherry` toàn dấu `-`.
- Lệnh dùng:
  - `git worktree remove` không kèm `--force`;
  - `git branch -d` cho nhánh đã gộp;
  - `git branch -D` chỉ cho nhánh mà `git cherry` toàn dấu `-`;
  - `git push origin --delete` cho nhánh GitHub tương ứng.

## 6. Lệnh kiểm chứng tổng thể trước khi commit
```bash
VSKR_COOKIE_SECURE=false PYTHONPATH=backend/src ~/vskr/.venv/bin/python -m unittest discover -s tests -t .
node tests/web/test_admin_url_safety.cjs && node --check web/admin/admin.js && node --check web/admin/url-safety.js && node --check web/user/app.js && node --check web/user/login.js && node --check web/user/sw.js && node --check web/shared/api.js
```

## 7. Rủi ro & Cách rollback
- **Rủi ro chính:** bản yt-dlp hoặc yt-dlp-ejs mới làm hỏng đường nạp YouTube.
  - Cài lại bản cũ: `uv pip install --python ~/vskr/.venv/bin/python yt-dlp==2026.10.26 yt-dlp-ejs==0.8.0 av==18.1.0`
  - Revert commit file khoá.
- **Chưa chạy ASR thật trên GPU với `av` 18.1.1.** Đây là bản vá nhỏ: sửa một lỗi crash đọc vùng nhớ đã giải phóng.
- **Gộp nhầm:** `git revert -m 1 <merge-commit>`.
- **Xoá nhầm nhánh:**
  - Nhánh GitHub: nút "Restore branch" trên trang PR.
  - Nhánh cục bộ: tạo lại từ SHA trong file danh sách ref đã lưu.
- **Mốc commit trước khi làm:** `main` `6ea25c5`.
