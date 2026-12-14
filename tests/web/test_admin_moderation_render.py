"""Trang kiểm duyệt dựng hàng chờ và khung xem xét bằng innerHTML từ tiêu đề, lý do trả lại và đường dẫn do người
dùng nhập. Test chạy thật các hàm đó trong admin.js bằng Node (bỏ qua nếu máy không có Node; CI có).

Có cả trường hợp ngược: giá trị độc hại không được thành thẻ HTML, đường dẫn ``javascript:`` không thành liên kết,
nội dung công khai, video lấy từ đường dẫn, hay file chưa tải xong thì không báo "ghi vào nhật ký", nội dung không có
chủ thì không bắt nhập lý do, lý do chỉ có khoảng trắng thì không gửi, lỗi trả mảng thì không in "[object Object]".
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
const helpers = pick("const esc = ", "\n") + "\n" + pick("const fmt = ", "\n") + "\n" + pick("function displayTime(value) {", "\n}\n") + "\n}\n";
// Từ khai báo trạng thái tới hết các trình xử lý bấm của hàng chờ và khung xem xét.
const block = pick("let libraryItems = [];", '$("#refresh-library").addEventListener');
const nodes = {};
const focusLog = [];
const makeNode = (id) => ({
  id, value: "", textContent: "", innerHTML: "", hidden: false, dataset: {}, childElementCount: 0, attrs: {}, removed: [],
  listeners: {}, parts: {}, buttons: [],
  setAttribute(key, value) { this.attrs[key] = String(value); }, removeAttribute(key) { this.removed.push(key); delete this.attrs[key]; },
  addEventListener(type, fn) { this.listeners[type] = fn; }, focus() { focusLog.push(this.id); },
  // Đủ cho admin.js: chỉ trả phần tử nếu chuỗi HTML của khung thật sự có nó.
  querySelector(sel) { const mark = sel === "video" ? "<video" : `class="${sel.slice(1)}"`; return this.innerHTML.includes(mark) ? (this.parts[sel] ||= makeNode(`${this.id} ${sel}`)) : null; },
  querySelectorAll() { return this.buttons; }, get isConnected() { return true; },
});
const node = (id) => (nodes[id] ||= makeNode(id));
const fetchLog = [];
let contentItems = [];
let reply = null;
// Nội dung video (B5): mặc định chưa có chương; từng ca tự đặt lại.
let outlineReply = () => ({ ok: true, status: 200, json: async () => ({ chapters: [], transcript: [], screen_text: [] }) });
const context = {
  $: (selector) => node(selector), document: { querySelectorAll: () => [] },
  window: { matchMedia: () => ({ matches: false }), confirm: () => true }, CSS: { escape: (value) => value },
  VskrUrlSafety: require(process.argv[2]), Intl, Date, Math, String, Number, Boolean, Array, JSON,
  refreshVideos: async () => {},
  adminFetch: async (url, init = {}) => {
    fetchLog.push({ url, method: init.method || "GET", body: init.body || null });
    if (url === "/api/admin/content") return { ok: true, status: 200, json: async () => contentItems };
    if (url.startsWith("/api/documents/")) return { ok: true, status: 200, json: async () => ({ text: "mục 1" }) };
    if (url.endsWith("/outline")) return outlineReply(url);
    return reply();
  },
};
const api = vm.runInNewContext(helpers + block + `;({ queueCard, renderLibraryTable, renderReviewPanel,
  set(items, filter, key) { libraryItems = items; moderationFilter = filter; selectedKey = key; } })`, context);
const tick = () => new Promise((resolve) => setImmediate(resolve));
const panel = () => { const p = node("#review-panel"); p.dataset = {}; p.innerHTML = ""; p.parts = {}; p.buttons = []; return p; };
const renderPanel = (item) => { const p = panel(); api.renderReviewPanel(item); return p.innerHTML; };
const evil = '<img src=x onerror="alert(1)">';
const owned = { kind: "video", id: "a", title: "A", visibility: "pending", owner: "user:1", source_type: "upload", has_video_file: true };
const click = (review) => node("#review-panel").listeners.click({ target: { closest: () => ({ dataset: { review }, disabled: false }) } });
(async () => {
  const out = {};
  out.card = api.queueCard({ kind: "video", id: "v1", title: evil, visibility: "private", review_note: evil + "</span><script>x</script>", owner: "user:abcd1234" });
  out.panelUrl = renderPanel({ kind: "video", id: "v2", title: evil, visibility: "pending", owner: "user:abcd", source_type: "url", has_video_file: false, url: "javascript:alert(1)", review_note: evil });
  out.panelOk = renderPanel({ kind: "video", id: "v3", title: "Bài", visibility: "pending", owner: "user:abcd", source_type: "url", has_video_file: false, url: "https://video.example/a" });
  // Video lấy từ đường dẫn mà có tải file về: server không phát (chỉ phát video tải lên), nên không dựng trình phát.
  out.urlWithFile = renderPanel({ kind: "video", id: "v6", title: "Bài", visibility: "private", owner: "user:abcd", source_type: "url", has_video_file: true, url: "https://video.example/b", duration: "hỏng" });
  out.privateFile = renderPanel({ kind: "video", id: "v4", title: "Bài", visibility: "private", owner: "user:abcd", has_video_file: true, source_type: "upload", submitted_at: "2026-12-01T00:00:00+00:00" });
  const video = node("#review-panel").parts["video"];
  out.loggedBeforeLoad = node("#review-panel").querySelector(".review-logged").removed.slice();
  video.listeners.loadedmetadata();
  out.loggedAfterLoad = node("#review-panel").parts[".review-logged"].removed.slice();
  out.publicFile = renderPanel({ kind: "video", id: "v5", title: "Bài", visibility: "public", owner: "user:abcd", has_video_file: true, source_type: "upload" });
  out.legacyPending = renderPanel({ kind: "document", id: "d1", title: "Tài liệu", visibility: "pending", owner: null, file_type: "PDF" });
  await tick();
  out.docText = node("#review-doc-text").textContent;
  out.docLogged = node("#review-panel").parts[".review-logged"].removed.slice();
  // Nội dung của các video đã đóng về muộn (khung đang là tài liệu) thì không được ghi vào khung.
  out.staleOutline = node("#review-outline").innerHTML;
  out.outlineUrls = fetchLog.filter((c) => c.url.endsWith("/outline")).map((c) => c.url);

  // Video từ đường dẫn, chưa công khai: tải xong nội dung thì hiện chương, lượng chữ đọc được và dòng báo ghi nhật ký.
  outlineReply = () => ({ ok: true, status: 200, json: async () => ({
    chapters: [{ start: 0, title: "Mở đầu" }, { start: 75, title: evil }],
    transcript: [{ start: 0, end: 60 }, { start: 60, end: 150 }],
    screen_text: [{ start: 5, kind: "slide", text: "A" }, { start: 9, kind: "code", text: "B" }, { start: 20, kind: "code", text: "C" }] }) });
  out.urlPending = renderPanel({ kind: "video", id: "u/1", title: "Bài", visibility: "pending", owner: "user:abcd", source_type: "url", url: "https://video.example/c" });
  out.urlLoggedBefore = node("#review-panel").querySelector(".review-logged").removed.slice();
  await tick(); await tick();
  out.urlOutline = node("#review-outline").innerHTML;
  out.urlLoggedAfter = node("#review-panel").querySelector(".review-logged").removed.slice();
  out.urlOutlinePath = fetchLog.at(-1).url;
  // Chưa có gì: báo chưa chia chương và chưa đọc được gì.
  outlineReply = () => ({ ok: true, status: 200, json: async () => ({ chapters: [], transcript: [], screen_text: [] }) });
  renderPanel({ kind: "video", id: "u2", title: "Bài", visibility: "public", owner: null, source_type: "url" });
  await tick(); await tick();
  out.emptyOutline = node("#review-outline").innerHTML;
  // Lỗi: báo lý do, không hiện dòng ghi nhật ký vì server chưa trả nội dung.
  outlineReply = () => ({ ok: false, status: 404, statusText: "Not Found", json: async () => ({ detail: "Không tìm thấy <video>." }) });
  renderPanel({ kind: "video", id: "u3", title: "Bài", visibility: "private", owner: "user:abcd", source_type: "url" });
  await tick(); await tick();
  out.errorOutline = node("#review-outline").innerHTML;
  out.errorLogged = node("#review-panel").querySelector(".review-logged").removed.slice();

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

  // Trả lại khi lý do chỉ có khoảng trắng: không gọi server, ô lý do báo lỗi.
  panel(); api.set([owned], "pending", "video:a"); api.renderLibraryTable();
  const buttons = [{ disabled: false, isConnected: true }, { disabled: false, isConnected: true }];
  node("#review-panel").buttons = buttons;
  node("#review-reason").value = "   ";
  await click("private");
  out.emptyReason = { posts: fetchLog.filter((c) => c.method === "POST").length, invalid: node("#review-reason").attrs["aria-invalid"] || null,
                      error: node("#review-reason-error").textContent };
  // Server trả lỗi kiểm tra dữ liệu (detail là mảng): báo mã HTTP, mở lại nút.
  node("#review-reason").value = "  Phần cuối mất tiếng. ";
  reply = () => ({ ok: false, status: 422, statusText: "", json: async () => ({ detail: [{ msg: "x" }] }) });
  await click("private");
  const post = fetchLog.filter((c) => c.method === "POST").at(-1);
  out.arrayError = { status: node("#pipeline-status").textContent, buttons: buttons.map((b) => b.disabled), url: post.url, body: JSON.parse(post.body) };
  // Thành công: báo, tải lại danh sách, focus sang hàng chờ.
  reply = () => ({ ok: true, status: 200, json: async () => ({ id: "a", visibility: "private" }) });
  await click("private");
  await tick();
  out.success = { status: node("#pipeline-status").textContent, last: fetchLog.at(-1).url, focus: focusLog.at(-1) };
  process.stdout.write(JSON.stringify(out));
})().catch((error) => { console.error(error); process.exit(1); });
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

    def test_view_logging_notice_only_after_a_non_public_file_loads(self):
        notice = "Việc xem được ghi vào nhật ký."
        self.assertIn(notice, self.out["privateFile"])
        self.assertIn('class="review-logged" hidden', self.out["privateFile"])  # chưa tải xong thì chưa báo
        self.assertEqual(self.out["loggedBeforeLoad"], [])
        self.assertEqual(self.out["loggedAfterLoad"], ["hidden"])
        self.assertIn('src="/api/videos/v4/file"', self.out["privateFile"])
        self.assertEqual((self.out["docText"], self.out["docLogged"]), ("mục 1", ["hidden"]))
        self.assertNotIn(notice, self.out["publicFile"])
        # Video từ đường dẫn: không có file, nhưng vẫn tải chương/lời giảng/chữ màn hình từ server (B5), nên vẫn báo,
        # và cũng chỉ sau khi tải xong.
        self.assertIn('class="review-logged" hidden', self.out["panelOk"])

    def test_url_video_with_downloaded_file_is_not_played_in_page(self):
        html = self.out["urlWithFile"]
        self.assertNotIn("<video", html)
        self.assertIn('class="review-logged" hidden', html)  # nội dung video (B5) được tải nên vẫn báo sau khi tải xong
        self.assertIn('href="https://video.example/b"', html)
        self.assertNotIn("NaN", html)  # thời lượng hỏng thì bỏ qua

    def test_submit_time_only_shown_while_pending(self):
        self.assertNotIn("Gửi duyệt", self.out["privateFile"])

    def test_reason_box_only_for_items_with_an_owner(self):
        self.assertIn('id="review-reason"', self.out["panelOk"])
        self.assertIn("Trả lại cho người gửi", self.out["panelOk"])
        self.assertNotIn('id="review-reason"', self.out["legacyPending"])
        self.assertIn("Đưa về riêng tư", self.out["legacyPending"])
        self.assertNotIn('id="review-reason"', self.out["privateFile"])
        self.assertNotIn("Duyệt công khai", self.out["privateFile"])

    def test_return_without_reason_is_blocked_in_page(self):
        self.assertEqual(self.out["emptyReason"]["posts"], 0)
        self.assertEqual(self.out["emptyReason"]["invalid"], "true")
        self.assertIn("Cần ghi lý do", self.out["emptyReason"]["error"])

    def test_validation_error_array_is_reported_as_http_code(self):
        error = self.out["arrayError"]
        self.assertEqual(error["status"], "Thao tác thất bại: HTTP 422")
        self.assertEqual(error["buttons"], [False, False])
        self.assertEqual(error["url"], "/api/admin/content/video/a/visibility")
        self.assertEqual(error["body"], {"visibility": "private", "note": "Phần cuối mất tiếng."})

    def test_success_reloads_queue_and_moves_focus(self):
        success = self.out["success"]
        self.assertEqual(success["status"], "Đã trả lại “A”.")
        self.assertEqual(success["last"], "/api/admin/content")
        self.assertEqual(success["focus"], "#library-list [data-select]")

    def test_filters_split_items_by_state(self):
        self.assertEqual(self.out["filters"], {
            "pending": ["video:a", "video:b"],
            "public": ["document:c"],
            "private": ["video:e", "video:f"],  # thiếu visibility thì coi như riêng tư
            "returned": ["video:d"],
        })
        self.assertEqual(self.out["pendingCount"], "2")
        self.assertIn("2 nội dung chờ duyệt", self.out["badge"])

    def test_video_outline_shows_chapters_and_what_was_read(self):
        html = self.out["urlOutline"]
        self.assertIn("Chương tự động", html)
        self.assertIn("<li><span>00:00</span>Mở đầu</li>", html)
        self.assertIn("<li><span>01:15</span>&lt;img src=x onerror=&quot;alert(1)&quot;&gt;</li>", html)
        self.assertNotIn("<img", html)
        self.assertIn("Đọc được 2 màn hình code, 1 khối chữ trên màn hình, 3 phút lời giảng.", html)
        self.assertEqual(self.out["urlOutlinePath"], "/api/videos/u%2F1/outline")
        self.assertEqual((self.out["urlLoggedBefore"], self.out["urlLoggedAfter"]), ([], ["hidden"]))

    def test_video_outline_empty_and_error_states(self):
        self.assertIn("Video chưa được chia chương.", self.out["emptyOutline"])
        self.assertIn("Chưa đọc được lời giảng hay chữ trên màn hình.", self.out["emptyOutline"])
        self.assertIn("Không tải được nội dung video: Không tìm thấy &lt;video&gt;.", self.out["errorOutline"])
        self.assertEqual(self.out["errorLogged"], [])

    def test_late_outline_of_a_closed_video_is_dropped(self):
        self.assertEqual(self.out["staleOutline"], "")
        self.assertEqual(self.out["outlineUrls"], ["/api/videos/v2/outline", "/api/videos/v3/outline", "/api/videos/v6/outline",
                                                   "/api/videos/v4/outline", "/api/videos/v5/outline"])


if __name__ == "__main__":
    unittest.main()
