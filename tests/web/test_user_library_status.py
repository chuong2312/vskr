"""Trang Thư viện của người học: nội dung của tôi có nhãn trạng thái duyệt, lý do admin trả lại và nút gửi duyệt;
"Thư viện chung" lấy mọi nội dung công khai, không lọc theo dự án. Chạy thật các hàm trong app.js bằng Node với một
DOM giả tối giản (bỏ qua nếu máy không có Node; CI có).

Có cả trường hợp ngược: lý do chứa thẻ HTML vẫn chỉ là chữ, nội dung đang chờ duyệt hoặc đã công khai không có nút
gửi, tab "Thư viện chung" không hiện nhãn trạng thái. Có cả các ca theo review độc lập của PR #91: hai lần tải chồng
nhau (bản trả về muộn không được đè tab đang mở), gửi duyệt xong khi người dùng đã sang tab khác, khách chưa đăng nhập.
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
const publicCatalog = { videos: [{ video_id: "pub1", title: "Bài công khai", duration: 60, visibility: "public" }], documents: [] };
const tabs = ["public", "mine"].map((scope) => { const tab = new El("button"); tab.dataset.libraryTab = scope; return tab; });
const selectedTab = () => tabs.filter((tab) => tab.attrs["aria-pressed"] === "true").map((tab) => tab.dataset.libraryTab);
// Khi held là một mảng, request không trả ngay mà chờ được gọi resolve: dùng để giả lập hai lần tải chồng nhau.
let held = null;
const answer = (path) => path.startsWith("/api/catalog") ? (path.includes("scope=public") ? publicCatalog : catalog) : {};
const state = { currentProjectId: "p-1", signedIn: true, jobs: [], projects: [] };
const context = {
  document: { createElement: (tag) => new El(tag), querySelectorAll: (selector) => selector === ".library-tab[data-library-tab]" ? tabs : [] },
  $: (selector) => (nodes[selector] ||= Object.assign(new El("div"), { value: "" })),
  state,
  formatTime: (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`,
  libraryDialog: { close() {} }, beginConversationWithSource() {},
  request: (path, options = {}) => {
    calls.push({ path, method: options.method || "GET", body: options.body || null });
    if (held) return new Promise((resolve) => held.push({ path, resolve: () => resolve(answer(path)) }));
    return Promise.resolve(answer(path));
  },
  JSON, String, Promise,
};
const code = pick("function make(tag, className, text) {", "\n}\n") + "\n}\n" + "let libraryDialogScope = \"mine\";\n"
  + pick("/** Trạng thái duyệt của nội dung của chính người xem", "\nfunction clearRetry() {")
  + ";({ libraryCard, renderLibraryDialog, scope: () => libraryDialogScope })";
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
const titles = () => nodes["#library-dialog-list"].children.flatMap(flat).filter((el) => el.className === "library-item-title").map((el) => el.textContent);
const messages = () => nodes["#library-dialog-list"].children.filter((el) => typeof el !== "string" && el.tag === "p").map((el) => el.textContent);
const submitButton = (item) => flat(api.libraryCard("document", item, "mine")).find((el) => String(el.className).includes("library-submit"));
const evil = '<img src=x onerror="alert(1)">';
(async () => {
  const out = {};
  out.returned = describe(api.libraryCard("video", { video_id: "v1", title: "Bài 7", duration: 2345, visibility: "private", review_note: evil }, "mine"));
  out.private = describe(api.libraryCard("document", { document_id: "d1", title: "Ghi chú", visibility: "private" }, "mine"));
  out.pending = describe(api.libraryCard("video", { video_id: "v2", title: "Bài 6", duration: 60, visibility: "pending" }, "mine"));
  out.public = describe(api.libraryCard("video", { video_id: "v3", title: "Bài 5", duration: 60, visibility: "public" }, "mine"));
  out.missing = describe(api.libraryCard("video", { video_id: "v4", title: "Bài 4", duration: 60 }, "mine"));
  out.sharedTab = describe(api.libraryCard("video", { video_id: "v5", title: "Bài 1", duration: 60, visibility: "public" }, "public"));

  catalog = { videos: [{ video_id: "v1", title: "A", duration: 1, visibility: "private" }], documents: [{ document_id: "d1", title: "B", visibility: "pending" }] };
  await api.renderLibraryDialog("mine");
  out.mineCount = nodes["#library-mine-count"].textContent;
  out.mineRows = nodes["#library-dialog-list"].children.length;
  out.mineTab = selectedTab();
  await api.renderLibraryDialog("public");
  out.firstPaths = calls.map((call) => call.path);

  // Hai lần tải chồng nhau: mở "Của tôi" rồi bấm ngay "Thư viện chung"; bản "Của tôi" về sau cùng không được đè lên.
  held = [];
  const slowMine = api.renderLibraryDialog("mine");
  out.countWhileLoading = nodes["#library-mine-count"].textContent;  // số cũ " · 2" bị xoá trong lúc tải
  const fastPublic = api.renderLibraryDialog("public");
  held.find((h) => h.path.includes("scope=public")).resolve();
  await fastPublic;
  held.find((h) => h.path.includes("scope=mine")).resolve();
  await slowMine;
  held = null;
  out.race = { titles: titles(), tab: selectedTab(), scope: api.scope() };

  // Gửi duyệt xong khi người dùng đang ở "Thư viện chung": không tự quay về "Của tôi".
  let before = calls.length;
  await submitButton({ document_id: "d0", title: "Bản nháp", visibility: "private" }).listeners.click();
  out.submitOnShared = { paths: calls.slice(before).map((call) => `${call.method} ${call.path}`), tab: selectedTab(), titles: titles(),
                         status: nodes["#library-dialog-status"].textContent };

  // Bấm "Gửi duyệt công khai" khi đang ở "Của tôi": gọi đúng route rồi tải lại "Của tôi".
  await api.renderLibraryDialog("mine");
  before = calls.length;
  await submitButton({ document_id: "d/1", title: "Ghi chú", visibility: "private" }).listeners.click();
  out.submitOnMine = calls.slice(before);
  out.status = nodes["#library-dialog-status"].textContent;

  // Khách chưa đăng nhập: không gọi API, mời đăng nhập, không hiện số đếm.
  state.signedIn = false;
  before = calls.length;
  await api.renderLibraryDialog("mine");
  out.guest = { calls: calls.length - before, messages: messages(), count: nodes["#library-mine-count"].textContent, tab: selectedTab() };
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
        self.assertEqual(self.out["firstPaths"], ["/api/catalog?scope=mine&project_id=p-1", "/api/catalog?scope=public"])
        self.assertEqual((self.out["mineCount"], self.out["mineRows"]), (" · 2", 2))
        self.assertEqual(self.out["mineTab"], ["mine"])

    def test_late_answer_for_an_old_tab_does_not_overwrite_the_open_tab(self):
        self.assertEqual(self.out["race"], {"titles": ["Bài công khai"], "tab": ["public"], "scope": "public"})
        self.assertEqual(self.out["countWhileLoading"], "")

    def test_submit_calls_owner_route_with_pending_then_reloads_mine(self):
        calls = self.out["submitOnMine"]
        self.assertEqual([(call["method"], call["path"]) for call in calls], [
            ("POST", "/api/my/content/document/d%2F1/visibility"),
            ("GET", "/api/catalog?scope=mine&project_id=p-1"),
        ])
        self.assertEqual(json.loads(calls[0]["body"]), {"visibility": "pending"})
        self.assertEqual(self.out["status"], "Đã gửi “Ghi chú” cho admin duyệt.")

    def test_submit_finishing_on_shared_tab_keeps_that_tab(self):
        self.assertEqual(self.out["submitOnShared"], {
            "paths": ["POST /api/my/content/document/d0/visibility"],
            "tab": ["public"],
            "titles": ["Bài công khai"],
            "status": "Đã gửi “Bản nháp” cho admin duyệt.",
        })

    def test_guest_mine_tab_invites_sign_in_without_calling_api(self):
        self.assertEqual(self.out["guest"], {
            "calls": 0,
            "messages": ["Đăng nhập để thêm video, tài liệu riêng và gửi admin duyệt công khai."],
            "count": "",
            "tab": ["mine"],
        })


if __name__ == "__main__":
    unittest.main()
