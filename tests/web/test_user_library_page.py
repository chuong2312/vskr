"""Trang Thư viện theo bản demo Library: thẻ có ảnh nhỏ và nhãn (thời lượng, loại file), dòng "Video · N chương · dự án",
ô tìm không phân biệt dấu, bộ lọc Video/Tài liệu, thẻ nội dung đang xử lý, và việc hỏi lại tiến độ khi trang đang mở.
Có cả các ca theo review độc lập: thêm nội dung từ trang Thư viện (hộp Thêm tự đóng) vẫn hiện thẻ và hỏi tiến độ, thông báo
và lỗi hiện trên trang thay vì bị che bên dưới, danh sách tác vụ cũ không được vẽ trước lần hỏi đầu tiên.

Chạy thật các hàm trong app.js bằng Node với một DOM giả tối giản (bỏ qua nếu máy không có Node; CI có). Có cả trường hợp
ngược: tác vụ đã xong/lỗi hoặc của dự án khác không thành thẻ, gõ tìm trong lúc đang tải không vẽ thẻ, bản trả về muộn của lần
tải cũ không đè lần tải mới, tên chứa thẻ HTML vẫn chỉ là chữ.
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
  constructor(tag) { this.tag = tag; this.children = []; this.className = ""; this.attrs = {}; this.listeners = {}; this.innerHTML = ""; this.dataset = {}; }
  set textContent(value) { this.children = [String(value)]; }
  get textContent() { return this.children.map((c) => typeof c === "string" ? c : c.textContent).join(""); }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  setAttribute(key, value) { this.attrs[key] = String(value); }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  get isConnected() { return true; }
}
const nodes = {};
const node = (selector) => (nodes[selector] ||= Object.assign(new El("div"), { value: "" }));
const chips = ["all", "video", "document"].map((kind) => { const chip = new El("button"); chip.dataset.libraryKind = kind; return chip; });
const tabs = ["public", "mine"].map((scope) => { const tab = new El("button"); tab.dataset.libraryTab = scope; return tab; });
const catalogs = { mine: { videos: [], documents: [] }, public: { videos: [], documents: [] } };
// Khi held là một mảng, request giữ câu trả lời (chụp lúc gọi) cho tới khi được resolve: giả lập các lần tải chồng nhau.
let held = null;
const calls = [];
const state = { currentProjectId: "p-1", signedIn: true, projects: [{ project_id: "p-1", name: "Cơ sở dữ liệu" }], jobs: [],
                libraryJobsFresh: true };
const context = {
  document: {
    createElement: (tag) => new El(tag),
    querySelectorAll: (selector) => selector === ".library-tab[data-library-tab]" ? tabs : selector === ".library-kind[data-library-kind]" ? chips : [],
  },
  $: node, state,
  formatTime: (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`,
  libraryDialog: { close() {} }, beginConversationWithSource() {},
  request: (path) => {
    calls.push(path);
    const value = JSON.parse(JSON.stringify(path.includes("scope=public") ? catalogs.public : catalogs.mine));
    if (held) return new Promise((resolve) => held.push({ path, resolve: () => resolve(value) }));
    return Promise.resolve(value);
  },
  JSON, String, Number, Promise, Set,
};
const code = pick("function make(tag, className, text) {", "\n}\n") + "\n}\n" + "let libraryDialogScope = \"mine\";\n"
  + pick("/** Trạng thái duyệt của nội dung của chính người xem", "\nfunction clearRetry() {")
  + ";({ libraryCard, renderLibraryDialog, renderLibraryCards, setLibraryKind })";
const api = vm.runInNewContext(code, context);
const flat = (el) => typeof el === "string" ? [] : [el, ...el.children.flatMap(flat)];
const find = (root, className) => flat(root).find((el) => String(el.className).split(" ").includes(className));
const card = (el) => {
  const badge = find(el, "library-thumb-badge");
  const thumb = find(el, "library-thumb");
  const progress = flat(el).find((child) => child.tag === "progress");
  return {
    className: el.className, thumb: thumb.className, thumbHtmlHasTitle: thumb.innerHTML.includes("onerror"),
    badge: badge ? badge.textContent : null,
    title: find(el, "library-item-title").textContent, titleTag: find(el, "library-item-title").tag,
    titleChildren: find(el, "library-item-title").children.map((c) => typeof c),
    meta: find(el, "library-item-meta").textContent,
    buttons: flat(el).filter((child) => child.tag === "button").map((child) => [child.textContent, child.attrs["aria-label"] || null]),
    progress: progress ? { label: progress.attrs["aria-label"], max: progress.max, hasValue: "value" in progress } : null,
  };
};
const list = () => node("#library-dialog-list");
const titles = () => list().children.filter((el) => typeof el !== "string" && el.tag === "article").map((el) => find(el, "library-item-title").textContent);
const messages = () => list().children.filter((el) => typeof el !== "string" && el.tag === "p").map((el) => el.textContent);
const pressed = (items) => items.filter((item) => item.attrs["aria-pressed"] === "true").map((item) => item.dataset.libraryKind || item.dataset.libraryTab);
const evil = '<img src=x onerror="alert(1)">';
(async () => {
  const out = {};
  out.cards = {
    video: card(api.libraryCard("video", { video_id: "v1", title: "Bài 5 – Chỉ mục", duration: 2892, chapter_count: 6, project_id: "p-1", visibility: "public" }, "mine")),
    videoNoChapters: card(api.libraryCard("video", { video_id: "v2", title: "Bài 6", duration: 0, chapter_count: 0, project_id: "p-1", visibility: "pending" }, "mine")),
    otherProject: card(api.libraryCard("video", { video_id: "v3", title: "Bài của người khác", duration: 61, chapter_count: 2, project_id: "p-9" }, "public")),
    pdf: card(api.libraryCard("document", { document_id: "d1", title: "Ghi chú", sections: 14, file_type: "PDF", project_id: "p-1", visibility: "private" }, "mine")),
    noType: card(api.libraryCard("document", { document_id: "d2", title: "Tệp lạ", sections: 0, file_type: null }, "public")),
    returned: card(api.libraryCard("video", { video_id: "v4", title: evil, duration: 60, visibility: "private", review_note: "âm nhỏ" }, "mine")),
  };

  catalogs.mine = {
    videos: [
      { video_id: "v1", title: "Bài 5 – Chỉ mục trong SQL Server", duration: 2892, chapter_count: 6, project_id: "p-1", visibility: "public" },
      { video_id: "v2", title: "Bài 6 – Giao tác và khoá", duration: 3160, chapter_count: 5, project_id: "p-1", visibility: "pending" },
    ],
    documents: [
      { document_id: "d1", title: "Đề cương môn học", sections: 6, file_type: "DOCX", project_id: "p-1", visibility: "private" },
      { document_id: "d2", title: "Ghi chú ôn thi", sections: 14, file_type: "PDF", project_id: "p-1", visibility: "private" },
    ],
  };
  catalogs.public = { videos: [{ video_id: "pub1", title: "Bài công khai", duration: 60, visibility: "public" }], documents: [] };
  state.jobs = [
    { job_id: "j1", status: "running", phase: "asr", message: "Đang nhận dạng lời nói…", title: "Bài 4 – Khoá ngoại", project_id: "p-1" },
    { job_id: "j2", status: "queued", phase: "queued", message: "", title: "Đề cương mới", kind: "document", project_id: "p-1" },
    { job_id: "j3", status: "done", phase: "done", title: "Đã xong", project_id: "p-1" },
    { job_id: "j4", status: "error", phase: "error", title: "Bị lỗi", project_id: "p-1" },
    { job_id: "j5", status: "running", phase: "asr", title: "Dự án khác", project_id: "p-2" },
    { job_id: "j6", status: "running", phase: "reload", title: "Bài 6 đang nạp lại", video_id: "v2", project_id: "p-1" },
  ];
  state.libraryJobsFresh = false;  // vừa mở trang, chưa hỏi lại /api/my/jobs: danh sách tác vụ có thể đã cũ
  await api.renderLibraryDialog("mine");
  out.staleJobs = titles();
  state.libraryJobsFresh = true;
  api.renderLibraryCards();
  out.mine = { titles: titles(), count: node("#library-mine-count").textContent, tabs: pressed(tabs) };
  const firstJob = list().children[0];
  out.jobCard = card(firstJob);
  out.queuedJob = card(list().children[1]);

  api.setLibraryKind("video");
  out.videoOnly = { titles: titles(), chips: pressed(chips) };
  api.setLibraryKind("document");
  out.documentOnly = { titles: titles(), chips: pressed(chips) };
  api.setLibraryKind("all");
  node("#library-filter").value = "chi muc";
  api.renderLibraryCards();
  out.searchNoAccents = titles();
  node("#library-filter").value = "  DE CUONG ";
  api.renderLibraryCards();
  out.searchUpperD = titles();
  node("#library-filter").value = "khoa";
  api.renderLibraryCards();
  out.searchKhoa = titles();
  node("#library-filter").value = "không có bài này";
  api.renderLibraryCards();
  out.noMatch = { titles: titles(), messages: messages() };

  // Bộ lọc còn giữ khi đổi tab; tab chung không có thẻ đang xử lý.
  node("#library-filter").value = "";
  await api.renderLibraryDialog("public");
  out.publicTab = { titles: titles(), tabs: pressed(tabs) };

  // Chỉ có tác vụ đang chạy, chưa có nội dung: hiện thẻ đang xử lý, không hiện "Bạn chưa thêm".
  catalogs.mine = { videos: [], documents: [] };
  state.jobs = [{ job_id: "j7", status: "running", message: "Đang tải video…", title: "", project_id: "p-1" }];
  await api.renderLibraryDialog("mine");
  out.onlyJob = { titles: titles(), messages: messages(), count: node("#library-mine-count").textContent };
  state.jobs = [];
  api.renderLibraryCards();
  out.empty = { titles: titles(), messages: messages() };

  // Gõ tìm trong lúc đang tải: chưa có gì để lọc, giữ dòng "Đang tải".
  held = [];
  const loading = api.renderLibraryDialog("public");
  node("#library-filter").value = "bài";
  api.renderLibraryCards();
  out.typingWhileLoading = messages();
  held[0].resolve();
  await loading;
  out.afterLoad = titles();

  // Hai lần tải "Của tôi" chồng nhau (ví dụ gửi duyệt xong khi vừa bấm lại tab): bản trả về muộn của lần cũ bị bỏ.
  node("#library-filter").value = "";
  catalogs.mine = { videos: [{ video_id: "old", title: "Danh sách cũ", duration: 1 }], documents: [] };
  const older = api.renderLibraryDialog("mine");
  catalogs.mine = { videos: [{ video_id: "new", title: "Danh sách mới", duration: 1 }], documents: [] };
  const newer = api.renderLibraryDialog("mine");
  held[2].resolve();
  await newer;
  held[1].resolve();
  await older;
  held = null;
  out.sameScopeRace = titles();
  process.stdout.write(JSON.stringify(out));
})().catch((error) => { console.error(error); process.exit(1); });
"""

FLOW_RUNNER = r"""
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[1], "utf8");
const pick = (from, to) => { const a = source.indexOf(from); const b = source.indexOf(to, a); if (a < 0 || b < 0) throw new Error("không thấy " + from); return source.slice(a, b); };
const log = [];
class El {
  constructor(name) { this.name = name; this.children = []; this.parentElement = null; this.hidden = true; this.textContent = ""; this.classList = { toggle: (c, on) => { this.error = on; } }; }
  append(child) { child.parentElement?.children.splice(child.parentElement.children.indexOf(child), 1); child.parentElement = this; this.children.push(child); }
}
const nodes = { "#app-toast": new El("toast"), "#app-status": new El("app-status"), "#library-dialog-status": new El("library-status"),
                "#content-dialog-status": new El("content-status") };
const body = new El("body");
body.append(nodes["#app-toast"]);
const contentDialog = Object.assign(new El("content-dialog"), { open: false, close() { this.open = false; log.push("content.close"); } });
const libraryDialog = Object.assign(new El("library-dialog"), { open: false });
const state = { currentProjectId: "p-1", jobs: [], jobPollInFlight: false, jobPollTimer: null, toastTimer: null, libraryJobsFresh: true };
let jobsReply = async () => [];
const context = {
  $: (selector) => nodes[selector], document: { body }, state, contentDialog, libraryDialog, libraryDialogScope: "mine",
  validateUploadFile: () => "", URL,
  FormData: class { append() {} },
  request: async (path) => { log.push(`request ${path}`); return path === "/api/my/jobs" ? jobsReply() : { job_id: "j-new", status: "queued", project_id: "p-1" }; },
  renderLibraryBadge() {}, renderContentJobs: () => log.push("renderContentJobs"),
  // Ghi cả loại và dự án của tác vụ đầu danh sách lúc vẽ thẻ: đó là thẻ tạm vừa gửi, trước khi máy chủ trả danh sách thật.
  renderLibraryCards: () => log.push(`renderLibraryCards ${state.jobs[0]?.kind} ${state.jobs[0]?.project_id}`),
  loadLibrary: async () => {}, renderLibraryDialog: async () => {}, updateProjectLabel() {},
  setTimeout: () => 0, clearTimeout() {}, setInterval: () => 1, clearInterval() {},
  Array, Map, Error, Promise,
};
const code = pick("function setStatus(", "\nfunction setContentDialogStatus(")
  + pick("function setContentDialogStatus(", "\n}\n") + "\n}\n"
  + pick("/** Thông báo ngắn.", "\nfunction renderContentJobs(")
  + pick("function stopJobPolling() {", "\nconst contentDialog = ")
  + pick("/** Gửi video (URL hoặc tệp)", "\n$(\"#add-video-toggle\")")
  + pick("function openContentDialog() {", "\n}\n") + "\n}\n"
  + ";({ enqueueContent, showToast, refreshMyJobs, openContentDialog })";
const api = vm.runInNewContext(code, context);
const toastIn = () => ({ host: nodes["#app-toast"].parentElement.name, text: nodes["#app-toast"].textContent, hidden: nodes["#app-toast"].hidden });
(async () => {
  const out = {};
  // Thêm từ trang Thư viện: hộp Thêm mở chồng lên Thư viện, gửi xong thì tự đóng.
  libraryDialog.open = true;
  contentDialog.open = true;
  jobsReply = async () => [{ job_id: "j-new", status: "queued", title: "Bài 4", project_id: "p-1" }];
  await api.enqueueContent({ type: "video", url: "https://example.com/v", statusNode: new El("form-status"), closeOnQueue: true });
  out.fromLibrary = { log: log.splice(0), toast: toastIn() };
  // Thêm tài liệu: thẻ tạm ghi đúng loại trước khi máy chủ trả document_id.
  jobsReply = async () => { throw new Error("boom"); };
  contentDialog.open = true;
  await api.enqueueContent({ type: "document", file: { name: "de-cuong.pdf" }, statusNode: new El("form-status"), closeOnQueue: true });
  log.splice(0);
  out.documentKind = state.jobs[0].kind;
  // Lỗi hỏi trạng thái khi chỉ còn trang Thư viện mở: báo ngay trên trang.
  out.refreshError = { text: nodes["#library-dialog-status"].textContent, error: nodes["#library-dialog-status"].error };
  // Lần hỏi sau được: dòng lỗi cũ biến mất. Nhưng một thông báo khác (ví dụ "Đã gửi duyệt") thì giữ nguyên.
  jobsReply = async () => [];
  await api.refreshMyJobs();
  out.errorCleared = { text: nodes["#library-dialog-status"].textContent, error: nodes["#library-dialog-status"].error };
  jobsReply = async () => { throw new Error("boom"); };
  await api.refreshMyJobs();
  nodes["#library-dialog-status"].textContent = "Đã gửi “Ghi chú” cho admin duyệt.";
  jobsReply = async () => [];
  await api.refreshMyJobs();
  out.otherMessageKept = nodes["#library-dialog-status"].textContent;
  // Không còn hộp nào mở: thông báo về lại trang chính.
  libraryDialog.open = false;
  api.showToast("Xong.");
  out.toastBody = toastIn().host;
  // Bấm Thêm trong trang Thư viện khi chưa có dự án: báo trên trang Thư viện.
  libraryDialog.open = true;
  state.currentProjectId = null;
  nodes["#library-dialog-status"].textContent = "";
  api.openContentDialog();
  out.noProject = { library: nodes["#library-dialog-status"].textContent, app: nodes["#app-status"].textContent, contentOpen: contentDialog.open };
  libraryDialog.open = false;
  api.openContentDialog();
  out.noProjectMain = nodes["#app-status"].textContent;
  process.stdout.write(JSON.stringify(out));
})().catch((error) => { console.error(error); process.exit(1); });
"""

POLL_RUNNER = r"""
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[1], "utf8");
const pick = (from, to) => { const a = source.indexOf(from); const b = source.indexOf(to, a); if (a < 0 || b < 0) throw new Error("không thấy " + from); return source.slice(a, b); };
const log = [];
const make = (jobs) => ({
  state: { jobs: [], jobPollInFlight: false, jobPollTimer: null },
  contentDialog: { open: false }, libraryDialog: { open: false },
  libraryDialogScope: "mine",
  request: async (path) => { log.push(`GET ${path}`); return jobs; },
  renderContentJobs: () => log.push("renderContentJobs"), renderLibraryBadge() {}, renderLibraryCards: () => log.push("renderLibraryCards"),
  showToast: (text) => log.push(`toast ${text}`), loadLibrary: async () => log.push("loadLibrary"),
  renderLibraryDialog: async (scope) => log.push(`renderLibraryDialog ${scope}`),
  $: () => ({ textContent: "", classList: { toggle() {} } }), setStatus: (text) => log.push(`setStatus ${text}`),
  setContentDialogStatus() {}, setInterval: () => { log.push("setInterval"); return 1; }, clearInterval: () => log.push("clearInterval"),
  Array, Map, Error,
});
const code = pick("function stopJobPolling() {", "\nconst contentDialog = ")
  + ";({ refreshMyJobs, stopJobPollingWhenIdle, state })";
(async () => {
  const out = {};
  // Cả hai cửa sổ đóng: không gọi máy chủ.
  let ctx = make([]);
  let api = vm.runInNewContext(code, ctx);
  await api.refreshMyJobs();
  out.closed = log.splice(0);
  // Chỉ trang Thư viện mở, còn tác vụ đang chạy: hỏi máy chủ, vẽ lại thẻ và hẹn hỏi lại.
  ctx = make([{ job_id: "j1", status: "running", title: "Bài 4" }]);
  ctx.libraryDialog.open = true;
  api = vm.runInNewContext(code, ctx);
  await api.refreshMyJobs();
  out.libraryOpen = log.splice(0);
  out.freshAfterReply = api.state.libraryJobsFresh;
  // Tác vụ vừa xong khi trang Thư viện mở ở "Của tôi": tải lại danh sách để thẻ đang xử lý thành thẻ nội dung.
  ctx.request = async (path) => { log.push(`GET ${path}`); return [{ job_id: "j1", status: "done", title: "Bài 4" }]; };
  await api.refreshMyJobs();
  out.finished = log.splice(0);
  // Đóng Thư viện khi hộp thêm nội dung vẫn mở: không dừng hỏi lại; đóng nốt thì dừng.
  api.state.jobPollTimer = 7;
  ctx.contentDialog.open = true;
  ctx.libraryDialog.open = false;
  api.stopJobPollingWhenIdle();
  out.stillPolling = api.state.jobPollTimer;
  ctx.contentDialog.open = false;
  api.stopJobPollingWhenIdle();
  out.stopped = { timer: api.state.jobPollTimer, log: log.splice(0) };
  process.stdout.write(JSON.stringify(out));
})().catch((error) => { console.error(error); process.exit(1); });
"""


def _run(runner):
    result = subprocess.run(["node", "-e", runner, str(ROOT / "web" / "user" / "app.js")],
                            capture_output=True, text=True, timeout=60, check=False)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


@unittest.skipUnless(shutil.which("node"), "cần Node để chạy app.js")
class TestLibraryPageCards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run(RUNNER)

    def test_video_card_shows_duration_chapters_and_project(self):
        video = self.out["cards"]["video"]
        self.assertEqual((video["thumb"], video["badge"], video["meta"]),
                         ("library-thumb video", "48:12", "Video · 6 chương · Cơ sở dữ liệu"))
        self.assertEqual(video["titleTag"], "h3")
        self.assertEqual(video["buttons"], [["Xem", "Xem Bài 5 – Chỉ mục"]])

    def test_missing_facts_are_left_out_not_invented(self):
        cards = self.out["cards"]
        self.assertEqual((cards["videoNoChapters"]["badge"], cards["videoNoChapters"]["meta"]), (None, "Video · Cơ sở dữ liệu"))
        # Dự án của người khác: người xem không biết tên, nên không ghi.
        self.assertEqual(cards["otherProject"]["meta"], "Video · 2 chương")
        self.assertEqual((cards["noType"]["badge"], cards["noType"]["meta"]), (None, "Tài liệu"))

    def test_document_card_shows_file_type_and_section_count(self):
        pdf = self.out["cards"]["pdf"]
        self.assertEqual((pdf["thumb"], pdf["badge"], pdf["meta"]),
                         ("library-thumb document", "PDF · 14 mục", "Tài liệu · Cơ sở dữ liệu"))
        self.assertEqual(pdf["buttons"], [["Gửi duyệt công khai", None]])

    def test_returned_card_is_marked_and_title_stays_text(self):
        returned = self.out["cards"]["returned"]
        self.assertEqual(returned["className"], "library-card is-returned")
        self.assertEqual(returned["titleChildren"], ["string"])
        self.assertFalse(returned["thumbHtmlHasTitle"])

    def test_mine_lists_active_jobs_of_this_project_first(self):
        mine = self.out["mine"]
        self.assertEqual(mine["titles"], [
            "Bài 4 – Khoá ngoại", "Đề cương mới",
            "Bài 5 – Chỉ mục trong SQL Server", "Bài 6 – Giao tác và khoá", "Đề cương môn học", "Ghi chú ôn thi",
        ])
        self.assertEqual(mine["count"], " · 4")  # chỉ đếm nội dung đã sẵn sàng
        self.assertEqual(mine["tabs"], ["mine"])

    def test_old_job_list_is_not_drawn_before_the_first_check(self):
        self.assertEqual(self.out["staleJobs"], [
            "Bài 5 – Chỉ mục trong SQL Server", "Bài 6 – Giao tác và khoá", "Đề cương môn học", "Ghi chú ôn thi",
        ])

    def test_job_card_has_message_and_progress_without_made_up_percent(self):
        job = self.out["jobCard"]
        self.assertEqual((job["className"], job["meta"], job["badge"]),
                         ("library-card is-processing", "Đang nhận dạng lời nói…", None))
        self.assertEqual(job["progress"], {"label": "Tiến độ xử lý Bài 4 – Khoá ngoại", "max": 1, "hasValue": False})
        queued = self.out["queuedJob"]
        self.assertEqual((queued["thumb"], queued["meta"]), ("library-thumb document", "Đang chờ xử lý…"))

    def test_kind_chips_filter_cards_and_jobs(self):
        self.assertEqual(self.out["videoOnly"], {
            "titles": ["Bài 4 – Khoá ngoại", "Bài 5 – Chỉ mục trong SQL Server", "Bài 6 – Giao tác và khoá"],
            "chips": ["video"],
        })
        self.assertEqual(self.out["documentOnly"], {
            "titles": ["Đề cương mới", "Đề cương môn học", "Ghi chú ôn thi"], "chips": ["document"],
        })

    def test_search_ignores_accents_case_and_spaces(self):
        self.assertEqual(self.out["searchNoAccents"], ["Bài 5 – Chỉ mục trong SQL Server"])
        self.assertEqual(self.out["searchUpperD"], ["Đề cương mới", "Đề cương môn học"])
        self.assertEqual(self.out["searchKhoa"], ["Bài 4 – Khoá ngoại", "Bài 6 – Giao tác và khoá"])
        self.assertEqual(self.out["noMatch"], {"titles": [], "messages": ["Không có nội dung khớp bộ lọc."]})

    def test_shared_tab_has_no_job_cards(self):
        self.assertEqual(self.out["publicTab"], {"titles": ["Bài công khai"], "tabs": ["public"]})

    def test_running_job_alone_is_not_reported_as_empty(self):
        self.assertEqual(self.out["onlyJob"], {"titles": ["Nội dung mới"], "messages": [], "count": " · 0"})
        self.assertEqual(self.out["empty"], {"titles": [], "messages": ["Bạn chưa thêm nội dung nào."]})

    def test_typing_while_loading_waits_for_the_list(self):
        self.assertEqual(self.out["typingWhileLoading"], ["Đang tải thư viện…"])
        self.assertEqual(self.out["afterLoad"], ["Bài công khai"])

    def test_late_answer_of_an_older_load_of_the_same_tab_is_dropped(self):
        self.assertEqual(self.out["sameScopeRace"], ["Danh sách mới"])


@unittest.skipUnless(shutil.which("node"), "cần Node để chạy app.js")
class TestLibraryPageJobPolling(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run(POLL_RUNNER)

    def test_no_request_when_nothing_is_open(self):
        self.assertEqual(self.out["closed"], [])

    def test_open_library_page_polls_and_redraws_cards(self):
        log = self.out["libraryOpen"]
        self.assertEqual(log[0], "GET /api/my/jobs")
        self.assertIn("renderLibraryCards", log)
        self.assertEqual(log[-1], "setInterval")

    def test_reply_marks_job_list_fresh(self):
        self.assertTrue(self.out["freshAfterReply"])

    def test_finished_job_reloads_mine(self):
        log = self.out["finished"]
        self.assertIn("toast Bài 4 đã xử lý xong.", log)
        self.assertLess(log.index("loadLibrary"), log.index("renderLibraryDialog mine"))

    def test_polling_stops_only_when_both_views_are_closed(self):
        self.assertEqual(self.out["stillPolling"], 7)
        self.assertEqual(self.out["stopped"], {"timer": None, "log": ["clearInterval"]})


@unittest.skipUnless(shutil.which("node"), "cần Node để chạy app.js")
class TestLibraryPageAddFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run(FLOW_RUNNER)

    def test_adding_from_library_draws_job_card_and_starts_polling(self):
        log = self.out["fromLibrary"]["log"]
        self.assertEqual(log[:2], ["request /api/ingest", "content.close"])
        self.assertIn("renderLibraryCards video p-1", log)
        self.assertLess(log.index("renderLibraryCards video p-1"), log.index("request /api/my/jobs"))
        self.assertEqual(self.out["documentKind"], "document")

    def test_toast_shows_inside_the_open_library_page(self):
        self.assertEqual(self.out["fromLibrary"]["toast"],
                         {"host": "library-dialog", "text": "Đã thêm vào hàng đợi xử lý.", "hidden": False})
        self.assertEqual(self.out["toastBody"], "body")

    def test_errors_show_on_the_library_page(self):
        self.assertEqual(self.out["refreshError"], {"text": "boom", "error": True})
        self.assertEqual(self.out["errorCleared"], {"text": "", "error": False})
        self.assertEqual(self.out["otherMessageKept"], "Đã gửi “Ghi chú” cho admin duyệt.")
        self.assertEqual(self.out["noProject"], {"library": "Chưa tải được thư viện. Hãy thử lại sau.", "app": "", "contentOpen": False})
        self.assertEqual(self.out["noProjectMain"], "Chưa tải được thư viện. Hãy thử lại sau.")


class TestLibraryPageMarkup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = (ROOT / "web" / "user" / "index.html").read_text(encoding="utf-8")
        start = html.index('<dialog id="library-dialog"')
        cls.dialog = html[start:html.index("</dialog>", start)]
        cls.js = (ROOT / "web" / "user" / "app.js").read_text(encoding="utf-8")

    def test_toolbar_has_scope_tabs_search_and_kind_chips(self):
        self.assertRegex(self.dialog, r'role="group" aria-label="Phạm vi thư viện"')
        for scope in ("public", "mine"):
            self.assertRegex(self.dialog, rf'class="library-tab" type="button" aria-pressed="(true|false)" data-library-tab="{scope}"')
        self.assertIn('<span class="sr-only">Tìm trong thư viện</span>', self.dialog)
        self.assertIn('<input id="library-filter" type="search"', self.dialog)
        self.assertEqual(re.findall(r'data-library-kind="(\w+)"', self.dialog), ["all", "video", "document"])
        self.assertNotIn('role="tab"', self.dialog)  # không có tabpanel đi kèm nên dùng nút bật/tắt như tab ở khung video

    def test_visibility_help_is_an_open_aside_not_a_collapsed_details(self):
        self.assertIn('<aside class="library-visibility" aria-labelledby="library-visibility-title">', self.dialog)
        self.assertIn("Ai xem được nội dung của bạn?", self.dialog)
        self.assertNotIn("<details", self.dialog)
        self.assertIn("Khi admin mở video hoặc tài liệu chưa công khai của bạn, việc đó được ghi vào nhật ký.", self.dialog)

    def test_add_button_opens_content_dialog_and_is_hidden_for_guests(self):
        self.assertIn('<button id="library-add-content"', self.dialog)
        self.assertIn('$("#library-add-content").addEventListener("click", () => openContentDialog());', self.js)
        self.assertIn('$("#library-add-content").hidden = !signedIn;', self.js)

    def test_full_page_library_is_not_closed_by_a_click_on_itself(self):
        # Trang phủ cả màn hình: bấm vào chính <dialog> (khoảng trống) không được đóng trang; Esc và nút × vẫn đóng.
        self.assertNotIn("[contentDialog, libraryDialog]", self.js)
        self.assertNotRegex(self.js, r"libraryDialog\.addEventListener\(\"click\"")
        self.assertIn('libraryDialog.addEventListener("close", stopJobPollingWhenIdle);', self.js)


if __name__ == "__main__":
    unittest.main()
