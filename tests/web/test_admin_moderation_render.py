"""Trang kiểm duyệt dựng hàng chờ và khung xem xét bằng innerHTML từ tiêu đề, lý do trả lại và đường dẫn do người
dùng nhập. Test chạy thật các hàm đó trong admin.js bằng Node (bỏ qua nếu máy không có Node; CI có).

Có cả trường hợp ngược: giá trị độc hại không được thành thẻ HTML, đường dẫn ``javascript:`` không thành liên kết,
nội dung công khai hoặc không có file thì không báo "ghi vào nhật ký", nội dung không có chủ thì không bắt nhập lý do.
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
globalThis.location = { origin: "https://vskr.example" };  // url-safety.js lấy origin của trang như trong trình duyệt
const source = fs.readFileSync(process.argv[1], "utf8");  // node -e: argv[1], argv[2] là hai đường dẫn truyền vào
const pick = (from, to) => { const a = source.indexOf(from); const b = source.indexOf(to, a); if (a < 0 || b < 0) throw new Error("không thấy " + from); return source.slice(a, b); };
const helpers = pick("const esc = ", "\n", 0) + "\n" + pick("const fmt = ", "\n") + "\n" + pick("function displayTime(value) {", "\n}\n") + "\n}\n";
const block = pick("let libraryItems = [];", "/** Trang kiểm duyệt: mọi video/tài liệu");
const nodes = {};
const node = (id) => (nodes[id] ||= { id, value: "", textContent: "", innerHTML: "", hidden: false, dataset: {}, childElementCount: 0, setAttribute() {} });
const context = {
  $: (selector) => node(selector), document: { querySelectorAll: () => [] },
  VskrUrlSafety: require(process.argv[2]), Intl, Date, Math, String, Number, Boolean, Array,
  adminFetch: async () => ({ ok: true, json: async () => ({ text: "mục 1" }) }),
};
const api = vm.runInNewContext(helpers + block + `;({ queueCard, renderLibraryTable, renderReviewPanel,
  set(items, filter, key) { libraryItems = items; moderationFilter = filter; selectedKey = key; } })`, context);
const panel = () => { const p = node("#review-panel"); p.dataset = {}; p.innerHTML = ""; return p; };
const evil = '<img src=x onerror="alert(1)">';
const out = {};
out.card = api.queueCard({ kind: "video", id: "v1", title: evil, visibility: "private", review_note: evil + "</span><script>x</script>", owner: "user:abcd1234" });
const renderPanel = (item) => { const p = panel(); api.renderReviewPanel(item); return p.innerHTML; };
out.panelUrl = renderPanel({ kind: "video", id: "v2", title: evil, visibility: "pending", owner: "user:abcd", source_type: "url", has_video_file: false, url: "javascript:alert(1)", review_note: evil });
out.panelOk = renderPanel({ kind: "video", id: "v3", title: "Bài", visibility: "pending", owner: "user:abcd", source_type: "url", has_video_file: false, url: "https://video.example/a" });
out.privateFile = renderPanel({ kind: "video", id: "v4", title: "Bài", visibility: "private", owner: "user:abcd", has_video_file: true, source_type: "upload" });
out.publicFile = renderPanel({ kind: "video", id: "v5", title: "Bài", visibility: "public", owner: "user:abcd", has_video_file: true, source_type: "upload" });
out.legacyPending = renderPanel({ kind: "document", id: "d1", title: "Tài liệu", visibility: "pending", owner: null, file_type: "PDF" });
const items = [
  { kind: "video", id: "a", title: "A", visibility: "pending", owner: "user:1" },
  { kind: "video", id: "b", title: "B", visibility: "pending", owner: "user:1" },
  { kind: "document", id: "c", title: "C", visibility: "public", owner: null },
  { kind: "video", id: "d", title: "D", visibility: "private", owner: "user:1", review_note: "Mất tiếng." },
  { kind: "video", id: "e", title: "E", visibility: "private", owner: "user:1" },
  { kind: "video", id: "f", title: "F", owner: "user:1" },
];
out.filters = {};
for (const filter of ["pending", "public", "private", "returned"]) {
  panel(); api.set(items, filter, ""); api.renderLibraryTable();
  out.filters[filter] = (node("#library-list").innerHTML.match(/data-select="([^"]+)"/g) || []).map((m) => m.slice(13, -1));
}
out.pendingCount = node("#count-pending").textContent;
out.badge = node("#nav-pending-count").innerHTML;
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which("node"), "cần Node để chạy admin.js")
class TestAdminModerationRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run(
            ["node", "-e", RUNNER, str(ROOT / "web" / "admin" / "admin.js"), str(ROOT / "web" / "admin" / "url-safety.js")],
            capture_output=True, text=True, timeout=60, check=False)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        cls.out = json.loads(result.stdout)

    def test_user_text_never_becomes_markup(self):
        for key in ("card", "panelUrl"):
            with self.subTest(key=key):
                html = self.out[key]
                self.assertNotIn("<img", html)
                self.assertNotIn("<script", html)
                self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;", html)

    def test_only_http_source_links_are_rendered(self):
        self.assertNotIn("javascript:", self.out["panelUrl"])
        self.assertNotIn("Mở video gốc", self.out["panelUrl"])
        self.assertIn('href="https://video.example/a"', self.out["panelOk"])
        self.assertIn('rel="noopener noreferrer"', self.out["panelOk"])

    def test_view_logging_notice_only_when_a_non_public_file_is_loaded(self):
        notice = "Lần xem này được ghi vào nhật ký."
        self.assertIn(notice, self.out["privateFile"])
        self.assertIn('src="/api/videos/v4/file"', self.out["privateFile"])
        self.assertNotIn(notice, self.out["publicFile"])
        self.assertNotIn(notice, self.out["panelOk"])  # video từ đường dẫn, không tải file nào từ server
        self.assertIn(notice, self.out["legacyPending"])  # tài liệu: tải mục 1

    def test_reason_box_only_for_items_with_an_owner(self):
        self.assertIn('id="review-reason"', self.out["panelOk"])
        self.assertIn("Trả lại cho người gửi", self.out["panelOk"])
        self.assertNotIn('id="review-reason"', self.out["legacyPending"])
        self.assertIn("Đưa về riêng tư", self.out["legacyPending"])
        self.assertNotIn('id="review-reason"', self.out["privateFile"])
        self.assertNotIn("Duyệt công khai", self.out["privateFile"])

    def test_filters_split_items_by_state(self):
        self.assertEqual(self.out["filters"], {
            "pending": ["video:a", "video:b"],
            "public": ["document:c"],
            "private": ["video:e", "video:f"],  # thiếu visibility thì coi như riêng tư
            "returned": ["video:d"],
        })
        self.assertEqual(self.out["pendingCount"], "2")
        self.assertIn("2 nội dung chờ duyệt", self.out["badge"])


if __name__ == "__main__":
    unittest.main()
