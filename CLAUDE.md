# CLAUDE.md
@AGENTS.md

Đọc và tuân thủ toàn bộ quy ước chung trong `AGENTS.md`. Bản `CLAUDE.md` cũ (trước 2026-12-18, tiếng Anh: kiến trúc, dữ liệu, test, ghi chú bảo mật) xem bằng `git show 6eab410:CLAUDE.md`.

- **Ngôn ngữ:** Luôn trả lời, giải thích và viết tài liệu/comment/commit bằng tiếng Việt (giữ nguyên tên lệnh, hàm, đường dẫn tiếng Anh).
- **Công cụ cục bộ:** Dùng MCP `code-review-graph` (cấu hình cục bộ trong `.mcp.json` ở repo chính, không đưa lên GitHub) và Engram (`--tools=core`, project `vskr`) để tránh đọc tràn file dài.
- **Worktree:** Trong `.claude/worktrees/`, trỏ `PYTHONPATH` vào `backend/src` của worktree và truyền `--data-dir ~/vskr/.code-review-graph` cho CLI `code-review-graph`.
- **Phê duyệt:** Chờ chủ dự án duyệt trước khi sửa kiến trúc, cài thư viện, xoá file hoặc mở/merge PR; không tự bật/tắt `ollama serve` hay `vskr serve`.
