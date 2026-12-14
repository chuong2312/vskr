"""Tab Chương / Lời giảng / Chữ trên màn hình ở khung video của người học. Chạy thật các hàm trong app.js bằng Node với
một DOM giả tối giản (bỏ qua nếu máy không có Node; CI có).

Có cả trường hợp ngược: video chưa có chương thì mở tab "Lời giảng" và tab "Chương" báo chưa chia chương; chữ chứa thẻ
HTML vẫn chỉ là chữ; bản trả về muộn của video cũ không đè lên video đang mở; lỗi mạng thì báo, không treo "Đang tải".
"""
import json
import re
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
  constructor(tag) { this.tag = tag; this.children = []; this.className = ""; this.attrs = {}; this.listeners = {}; this.dataset = {};
                     this.scrollTop = 0; this.clientHeight = 100; this.offsetTop = 0; this.offsetHeight = 30; this.parent = null; }
  set textContent(value) { this.children = [String(value)]; }
  get textContent() { return this.children.map((c) => typeof c === "string" ? c : c.textContent).join(""); }
  append(...nodes) { for (const n of nodes) { if (typeof n !== "string") n.parent = this; this.children.push(n); } this.layout(); }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  layout() { if (this.tag === "ol") this.children.forEach((li, i) => { li.children.forEach((b) => { b.offsetTop = i * 30; }); }); }
  setAttribute(key, value) { this.attrs[key] = String(value); }
  removeAttribute(key) { delete this.attrs[key]; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  all() { return this.children.flatMap((c) => typeof c === "string" ? [] : [c, ...c.all()]); }
  querySelectorAll(selector) { return selector === ".outline-item" ? this.all().filter((el) => el.className === "outline-item") : []; }
  matches() { return false; }
  contains(el) { return this.all().includes(el); }
}
const nodes = {};
const calls = [];
const jumps = [];
let held = null;
let fail = false;
let now = 0;
const outlines = {
  "v-chuong": { video_id: "v-chuong", chapters: [{ start: 0, end: 60, title: "Mở đầu" }, { start: 60, end: 200, title: "Khoá ngoại" }],
                transcript: [{ start: 0, end: 3, text: "Chào" }], screen_text: [] },
  "v-loi": { video_id: "v-loi", chapters: [], transcript: [{ start: 0, end: 5, text: "Câu một" }, { start: 6, end: 9, text: "Câu hai" }, { start: 12, end: 15, text: "Câu ba" }],
             screen_text: [{ start: 10, end: 20, kind: "slide", text: "<img src=x onerror=alert(1)>" }, { start: 30, end: 40, kind: "code", text: "SELECT *\nFROM t;" }] },
};
const tabs = ["chapters", "transcript", "screen"].map((name) => { const tab = new El("button"); tab.dataset.outlineTab = name; return tab; });
const context = {
  document: { createElement: (tag) => new El(tag), querySelectorAll: (selector) => selector === ".outline-tab[data-outline-tab]" ? tabs : [], activeElement: null },
  $: (selector) => (nodes[selector] ||= new El(selector === "#outline-list" ? "ol" : "div")),
  formatTime: (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`,
  jumpCurrentVideo: (start) => jumps.push(start),
  currentPlaybackTime: () => now,
  request: (path) => {
    calls.push(path);
    const id = decodeURIComponent(path.split("/")[3]);
    // Video chậm trả nội dung của "v-chuong" (lời giảng "Chào"), video khác trả của "v-loi": nhìn danh sách là biết của ai.
    const body = outlines[id] || (id === "v/cham" ? outlines["v-chuong"] : outlines["v-loi"]);
    if (fail) return Promise.reject(new Error("mạng lỗi"));
    if (held) return new Promise((resolve) => held.push({ id, resolve: () => resolve(body) }));
    return Promise.resolve(body);
  },
  Map, Number, String, Math,
};
const code = pick("function make(tag, className, text) {", "\n}\n") + "\n}\n"
  + pick("/** Tab nội dung video", "\nfunction closeLecture() {")
  + ";({ loadOutline, renderOutline, highlightOutline, choose: (tab) => { outlineTabChosen = tab; renderOutline(); } })";
const api = vm.runInNewContext(code, context);
const list = () => nodes["#outline-list"];
const items = () => list().querySelectorAll(".outline-item").map((b) => ({
  time: b.children[0].textContent, text: b.children[1].textContent, tag: b.children[1].tag, cls: b.children[1].className,
  textIsString: typeof b.children[1].children[0] === "string", current: b.attrs["aria-current"] || null }));
const pressed = () => tabs.filter((t) => t.attrs["aria-pressed"] === "true").map((t) => t.dataset.outlineTab);
const status = () => nodes["#outline-status"].textContent;
(async () => {
  const out = {};
  await api.loadOutline({ video_id: "v-chuong" });
  out.withChapters = { tab: pressed(), items: items(), label: list().attrs["aria-label"], status: status() };

  await api.loadOutline({ video_id: "v-loi" });
  out.noChapters = { tab: pressed(), items: items().map((i) => i.text), status: status() };
  api.choose("chapters");
  out.chaptersEmpty = { tab: pressed(), items: items(), status: status() };
  api.choose("screen");
  out.screen = { items: items(), label: list().attrs["aria-label"] };
  // Mở lại đúng video đang xem thì giữ tab đã bấm; đổi video thì về mặc định (có chương thì "Chương").
  await api.loadOutline({ video_id: "v-loi" });
  out.sameVideoTab = pressed();
  await api.loadOutline({ video_id: "v-chuong" });
  out.switchedTab = pressed();
  // Đã bấm "Chương" rồi mở video chưa có chương: mở "Lời giảng", không phải câu "chưa được chia chương".
  api.choose("chapters");
  await api.loadOutline({ video_id: "v-loi" });
  out.afterChaptersChosen = pressed();

  // Bấm một câu thì tua video tới mốc đó (không có dòng nào thì để assert báo, không làm hỏng cả bộ test).
  list().querySelectorAll(".outline-item")[1]?.listeners.click();
  out.jumps = jumps.slice();
  // Danh sách nằm cách đầu khung 200 px, cao 50 px, mỗi dòng 30 px: cuộn theo vị trí của dòng trong danh sách.
  list().offsetTop = 200; list().clientHeight = 50;
  now = 7; api.highlightOutline();
  out.highlightAt7 = items().map((i) => i.current);
  out.scrollAt7 = Math.round(list().scrollTop);
  now = 13; api.highlightOutline();
  out.highlightAt13 = items().map((i) => i.current);
  out.scrollAt13 = Math.round(list().scrollTop);

  // Hai video mở liên tiếp: bản trả về muộn của video đầu không được đè video sau.
  const before = calls.length;
  held = [];
  const slow = api.loadOutline({ video_id: "v/cham" });
  out.loading = status();
  const fast = api.loadOutline({ video_id: "v-nhanh" });
  held.find((h) => h.id === "v-nhanh").resolve(); await fast;
  held.find((h) => h.id === "v/cham").resolve(); await slow;
  held = null;
  out.racePaths = calls.slice(before);
  out.raceItems = items().map((i) => i.text);

  // Đã tải rồi thì không gọi lại API.
  const beforeCache = calls.length;
  await api.loadOutline({ video_id: "v-loi" });
  out.cachedCalls = calls.length - beforeCache;

  fail = true;
  await api.loadOutline({ video_id: "v-hong" });
  out.error = { status: status(), items: items().length };
  process.stdout.write(JSON.stringify(out));
})().catch((error) => { console.error(error); process.exit(1); });
"""


class TestOutlineCacheFollowsViewer(unittest.TestCase):
    def test_cache_is_dropped_when_sign_in_state_changes(self):
        """Đổi người xem (đăng nhập/đăng xuất) thì bỏ nội dung video đã tải, vì quyền xem khác nhau. Phải so với
        trạng thái cũ trước khi gán ``state.signedIn`` mới, không thì điều kiện luôn sai."""
        app = (ROOT / "web" / "user" / "app.js").read_text(encoding="utf-8")
        body = re.search(r"function setAccountView\(.*?\n}\n", app, re.S).group(0)
        clear = body.find("if (signedIn !== state.signedIn) outlineCache.clear();")
        self.assertGreater(clear, -1)
        self.assertLess(clear, body.find("state.signedIn = signedIn;"))


@unittest.skipUnless(shutil.which("node"), "cần Node để chạy app.js")
class TestUserVideoOutline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run(["node", "-e", RUNNER, str(ROOT / "web" / "user" / "app.js")],
                                capture_output=True, text=True, timeout=60, check=False)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        cls.out = json.loads(result.stdout)

    def test_video_with_chapters_opens_on_chapters(self):
        first = self.out["withChapters"]
        self.assertEqual(first["tab"], ["chapters"])
        self.assertEqual([(i["time"], i["text"]) for i in first["items"]], [("0:00", "Mở đầu"), ("1:00", "Khoá ngoại")])
        self.assertEqual((first["label"], first["status"]), ("Chương", ""))

    def test_video_without_chapters_opens_on_transcript_and_chapters_tab_says_so(self):
        self.assertEqual(self.out["noChapters"], {"tab": ["transcript"], "items": ["Câu một", "Câu hai", "Câu ba"], "status": ""})
        self.assertEqual(self.out["chaptersEmpty"], {"tab": ["chapters"], "items": [], "status": "Video này chưa được chia chương."})

    def test_screen_text_is_plain_text_and_code_is_monospace(self):
        screen = self.out["screen"]
        self.assertEqual(screen["label"], "Chữ trên màn hình")
        slide, code = screen["items"]
        self.assertEqual((slide["tag"], slide["text"], slide["textIsString"]), ("span", "<img src=x onerror=alert(1)>", True))
        self.assertEqual((code["tag"], code["cls"], code["text"]), ("code", "outline-text outline-code", "SELECT *\nFROM t;"))

    def test_chosen_tab_is_kept_for_the_same_video_and_reset_for_another(self):
        self.assertEqual(self.out["sameVideoTab"], ["screen"])
        self.assertEqual(self.out["switchedTab"], ["chapters"])
        self.assertEqual(self.out["afterChaptersChosen"], ["transcript"])

    def test_click_seeks_and_current_line_is_highlighted(self):
        self.assertEqual(self.out["jumps"], [6])
        self.assertEqual(self.out["highlightAt7"], [None, "true", None])
        self.assertEqual(self.out["highlightAt13"], [None, None, "true"])

    def test_list_scrolls_to_the_current_line(self):
        # Dòng 2 (offsetTop 30) và dòng 3 (offsetTop 60) nằm dưới mép khung cao 50 px: cuộn tới cách mép trên 1/3 khung.
        self.assertEqual((self.out["scrollAt7"], self.out["scrollAt13"]), (13, 43))

    def test_late_answer_for_previous_video_does_not_overwrite(self):
        self.assertEqual(self.out["loading"], "Đang tải nội dung video…")
        self.assertEqual(self.out["racePaths"], ["/api/videos/v%2Fcham/outline", "/api/videos/v-nhanh/outline"])
        self.assertEqual(self.out["raceItems"], ["Câu một", "Câu hai", "Câu ba"])  # của v-nhanh, tab "Lời giảng"

    def test_loaded_outline_is_reused(self):
        self.assertEqual(self.out["cachedCalls"], 0)

    def test_network_error_is_reported(self):
        self.assertEqual(self.out["error"], {"status": "Không tải được nội dung video.", "items": 0})


if __name__ == "__main__":
    unittest.main()
