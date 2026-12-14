"""Thẻ tác vụ trong hộp Thêm nội dung: tác vụ lỗi chỉ hiện thông báo của máy chủ (ví dụ lời giải thích khi YouTube chặn
tải), không kèm mã bước "error:"; tác vụ đang chạy vẫn ghi bước. Chạy thật ``renderContentJobs`` trong app.js bằng Node
với DOM giả (bỏ qua nếu máy không có Node; CI có).
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[2]

RUNNER = r"""
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[1], "utf8");
const pick = (from, to) => { const a = source.indexOf(from); const b = source.indexOf(to, a); if (a < 0 || b < 0) throw new Error("không thấy " + from); return source.slice(a, b); };
class El {
  constructor(tag) { this.tag = tag; this.children = []; this.className = ""; this.attrs = {}; }
  set textContent(value) { this.children = [String(value)]; }
  get textContent() { return this.children.map((c) => typeof c === "string" ? c : c.textContent).join(""); }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  setAttribute(key, value) { this.attrs[key] = String(value); }
}
const list = new El("div");
const state = { jobs: [
  { job_id: "j1", status: "error", phase: "error", title: "Bài ML", message: "YouTube đang chặn tải tự động. Hãy thử lại sau." },
  { job_id: "j2", status: "running", phase: "asr", title: "Bài 2", message: "Đang nhận dạng lời nói…" },
  { job_id: "j3", status: "error", phase: "error", title: "Bài 3" },
] };
const context = { document: { createElement: (tag) => new El(tag) }, $: () => list, state };
const code = pick("function make(tag, className, text) {", "\n}\n") + "\n}\n"
  + pick("function renderContentJobs() {", "\nfunction stopJobPolling(") + ";({ renderContentJobs })";
vm.runInNewContext(code, context).renderContentJobs();
const flat = (el) => typeof el === "string" ? [] : [el, ...el.children.flatMap(flat)];
const messages = list.children.map((card) => flat(card).find((el) => String(el.className).startsWith("content-job-message")))
  .map((el) => ({ text: el.textContent, error: el.className.includes("is-error") }));
process.stdout.write(JSON.stringify(messages));
"""


@unittest.skipUnless(shutil.which("node"), "cần Node để chạy app.js")
class TestUserJobError(unittest.TestCase):
    def test_error_card_shows_only_the_server_message(self):
        result = subprocess.run(["node", "-e", RUNNER, str(ROOT / "web" / "user" / "app.js")],
                                capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [
            {"text": "YouTube đang chặn tải tự động. Hãy thử lại sau.", "error": True},
            {"text": "asr: Đang nhận dạng lời nói…", "error": False},
            {"text": "Tác vụ thất bại.", "error": True},
        ])


if __name__ == "__main__":
    unittest.main()
