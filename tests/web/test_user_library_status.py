"""Hộp Thư viện của người học: nội dung của tôi có nhãn trạng thái duyệt, lý do admin trả lại và nút gửi duyệt;
"Thư viện chung" lấy mọi nội dung công khai, không lọc theo dự án. Chạy thật các hàm trong app.js bằng Node với một
DOM giả tối giản (bỏ qua nếu máy không có Node; CI có).

Có cả trường hợp ngược: lý do chứa thẻ HTML vẫn chỉ là chữ, nội dung đang chờ duyệt hoặc đã công khai không có nút
gửi, tab "Thư viện chung" không hiện nhãn trạng thái.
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
  constructor(tag) { this.tag = tag; this.children = []; this.className = ""; this.attrs = {}; this.listeners = {}; this.innerHTML = ""; this.disabled = false; this.dataset = {}; }
  set textContent(value) { this.children = [String(value)]; }
  get textContent() { return this.children.map((c) => typeof c === "string" ? c : c.textContent).join(""); }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  setAttribute(key, value) { this.attrs[key] = String(value); }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  get isConnected() { return true; }
}
const nodes = {};
const calls = [];
let catalog = { videos: [], documents: [] };
const context = {
  document: { createElement: (tag) => new El(tag), querySelectorAll: () => [] },
  $: (selector) => (nodes[selector] ||= new El("div")),
  state: { currentProjectId: "p-1" },
  formatTime: (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`,
  libraryDialog: { close() {} }, beginConversationWithSource() {},
  request: async (path, options = {}) => { calls.push({ path, method: options.method || "GET", body: options.body || null }); return path.startsWith("/api/catalog") ? catalog : {}; },
  JSON, String, Promise,
};
const code = pick("function make(tag, className, text) {", "\n}\n") + "\n}\n" + "let libraryDialogScope = \"mine\";\n"
  + pick("/** Trạng thái duyệt của nội dung của chính người xem", "\nfunction clearRetry() {")
  + ";({ libraryRow, renderLibraryDialog })";
const api = vm.runInNewContext(code, context);
const flat = (el) => typeof el === "string" ? [] : [el, ...el.children.flatMap(flat)];
const describe = (row) => {
  const all = flat(row);
  const pill = all.find((el) => String(el.className).startsWith("library-status"));
  const note = all.find((el) => el.className === "library-review-note");
  const submit = all.find((el) => String(el.className).includes("library-submit"));
  return { pill: pill ? pill.className : null, pillText: pill ? pill.textContent : null, pillHtml: pill ? pill.innerHTML : null,
           note: note ? note.textContent : null, noteChildren: note ? note.children.map((c) => typeof c) : null,
           submit: submit ? submit.textContent : null, buttons: all.filter((el) => el.tag === "button").map((el) => el.textContent) };
};
const evil = '<img src=x onerror="alert(1)">';
(async () => {
  const out = {};
  out.returned = describe(api.libraryRow("video", { video_id: "v1", title: "Bài 7", duration: 2345, visibility: "private", review_note: evil }, "mine"));
  out.private = describe(api.libraryRow("document", { document_id: "d1", title: "Ghi chú", visibility: "private" }, "mine"));
  out.pending = describe(api.libraryRow("video", { video_id: "v2", title: "Bài 6", duration: 60, visibility: "pending" }, "mine"));
  out.public = describe(api.libraryRow("video", { video_id: "v3", title: "Bài 5", duration: 60, visibility: "public" }, "mine"));
  out.missing = describe(api.libraryRow("video", { video_id: "v4", title: "Bài 4", duration: 60 }, "mine"));
  out.sharedTab = describe(api.libraryRow("video", { video_id: "v5", title: "Bài 1", duration: 60, visibility: "public" }, "public"));

  catalog = { videos: [{ video_id: "v1", title: "A", duration: 1, visibility: "private" }], documents: [{ document_id: "d1", title: "B", visibility: "pending" }] };
  await api.renderLibraryDialog("mine");
  out.mineCount = nodes["#library-mine-count"].textContent;
  out.mineRows = nodes["#library-dialog-list"].children.length;
  await api.renderLibraryDialog("public");
  // Bấm "Gửi duyệt công khai" của một nội dung riêng tư: gọi đúng route rồi tải lại "Của tôi".
  const row = api.libraryRow("document", { document_id: "d/1", title: "Ghi chú", visibility: "private" }, "mine");
  const submit = flat(row).find((el) => String(el.className).includes("library-submit"));
  await submit.listeners.click();
  out.calls = calls;
  out.status = nodes["#library-dialog-status"].textContent;
  process.stdout.write(JSON.stringify(out));
})().catch((error) => { console.error(error); process.exit(1); });
"""


@unittest.skipUnless(shutil.which("node"), "cần Node để chạy app.js")
class TestUserLibraryStatus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run(["node", "-e", RUNNER, str(ROOT / "web" / "user" / "app.js")],
                                capture_output=True, text=True, timeout=60, check=False)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        cls.out = json.loads(result.stdout)

    def test_each_own_state_gets_its_label_and_action(self):
        expected = {
            "returned": ("library-status returned", "Chưa được duyệt · đã về riêng tư", "Gửi duyệt lại"),
            "private": ("library-status private", "Riêng tư", "Gửi duyệt công khai"),
            "pending": ("library-status pending", "Chờ duyệt · đợi admin xem", None),
            "public": ("library-status public", "Công khai · admin đã duyệt", None),
            "missing": ("library-status private", "Riêng tư", "Gửi duyệt công khai"),  # thiếu visibility: coi như riêng tư
        }
        for key, (pill, text, submit) in expected.items():
            with self.subTest(key=key):
                item = self.out[key]
                self.assertEqual((item["pill"], item["pillText"], item["submit"]), (pill, text, submit))

    def test_admin_reason_is_plain_text(self):
        returned = self.out["returned"]
        self.assertEqual(returned["note"], 'Lý do của admin: <img src=x onerror="alert(1)">')
        self.assertEqual(returned["noteChildren"], ["object", "string"])  # lý do là nút chữ, không qua innerHTML
        self.assertNotIn("img", returned["pillHtml"])
        self.assertIsNone(self.out["private"]["note"])

    def test_shared_tab_has_no_status_and_no_submit(self):
        shared = self.out["sharedTab"]
        self.assertIsNone(shared["pill"])
        self.assertEqual(shared["buttons"], ["Xem"])

    def test_shared_library_is_not_filtered_by_project_and_mine_is(self):
        paths = [call["path"] for call in self.out["calls"] if call["path"].startswith("/api/catalog")]
        self.assertEqual(paths[0], "/api/catalog?scope=mine&project_id=p-1")
        self.assertEqual(paths[1], "/api/catalog?scope=public")
        self.assertEqual((self.out["mineCount"], self.out["mineRows"]), (" · 2", 2))

    def test_submit_calls_owner_route_with_pending_then_reloads_mine(self):
        post = [call for call in self.out["calls"] if call["method"] == "POST"]
        self.assertEqual(len(post), 1)
        self.assertEqual(post[0]["path"], "/api/my/content/document/d%2F1/visibility")
        self.assertEqual(json.loads(post[0]["body"]), {"visibility": "pending"})
        self.assertEqual(self.out["calls"][-1]["path"], "/api/catalog?scope=mine&project_id=p-1")
        self.assertEqual(self.out["status"], "Đã gửi “Ghi chú” cho admin duyệt.")


if __name__ == "__main__":
    unittest.main()
