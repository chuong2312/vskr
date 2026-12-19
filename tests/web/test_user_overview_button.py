"""Nút "Tóm tắt video" và gợi ý chào mừng gửi ``intent: "overview"`` ở giao diện người học (``web/user/``).

Chạy thật các hàm trong ``web/user/app.js`` bằng Node với DOM giả tối giản để kiểm tra:
- Cờ ``features.overview_route`` tắt (mặc định) thì ẩn ``#summarize-video``; bật thì hiện; mất phiên không xoá cờ đã biết.
- Gợi ý chào mừng chỉ gửi ``intent: "overview"`` khi đang chọn đúng một video (không gửi khi chọn cả thư viện hoặc tài liệu).
- Bấm "Tóm tắt video" ở khung video gắn phạm vi vào đúng video đó (dùng hàm thật ``beginConversationWithSource`` khi người học
  đã đăng nhập đang ở hội thoại nguồn khác: không dựng lại trình phát video đang xem, không tự bật bàn phím ảo, dọn tiền tố
  ``Tại mm:ss: `` trước khi lưu nháp hội thoại cũ, giữ nguyên nháp câu hỏi khác đang gõ dở, chặn bấm đúp và chặn câu hỏi chèn ngang).
- "Tạo lại" và nút "Thử lại" sau 503 giữ nguyên ``intent: "overview"`` và nháp ô nhập; còn bấm "Sửa → Gửi lại" hoặc gõ câu thường
  thì không gắn ``intent``.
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
const pick = (from, to) => {
  const a = source.indexOf(from);
  const b = source.indexOf(to, a);
  if (a < 0 || b < 0) throw new Error("không thấy " + from);
  return source.slice(a, b);
};

let focusCount = 0;
let selectVideoCount = 0;

class El {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.className = "";
    this.attrs = {};
    this.listeners = {};
    this.dataset = {};
    this.hidden = false;
    this.disabled = false;
    this.value = "";
    this.style = {};
    this.isConnected = true;
    this.parent = null;
    this._classes = new Set();
    this.classList = {
      add: (...names) => names.forEach((n) => this._classes.add(n)),
      remove: (...names) => names.forEach((n) => this._classes.delete(n)),
      contains: (name) => this._classes.has(name),
      toggle: (name, force) => {
        const next = force === undefined ? !this._classes.has(name) : Boolean(force);
        if (next) this._classes.add(name);
        else this._classes.delete(name);
        return next;
      },
    };
  }
  set textContent(value) { this.children = [String(value)]; }
  get textContent() { return this.children.map((c) => typeof c === "string" ? c : c.textContent).join(""); }
  append(...nodes) {
    for (const n of nodes) {
      if (typeof n !== "string" && n) n.parent = this;
      this.children.push(n);
    }
  }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this);
    this.parent = null;
  }
  setAttribute(key, value) { this.attrs[key] = String(value); }
  removeAttribute(key) { delete this.attrs[key]; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  click() { if (this.listeners.click) this.listeners.click({ preventDefault() {} }); }
  close() {}
  focus() { if (this === questionInput) focusCount += 1; }
  get previousElementSibling() {
    if (!this.parent) return null;
    const idx = this.parent.children.indexOf(this);
    return idx > 0 ? this.parent.children[idx - 1] : null;
  }
  closest(selector) {
    if (selector === ".assistant-turn") {
      for (let cur = this; cur; cur = cur.parent) {
        if (String(cur.className).split(/\s+/).includes("assistant-turn")) return cur;
      }
    }
    return null;
  }
  querySelector(selector) {
    if (selector === ".turn-content") {
      return this.children.find((c) => typeof c !== "string" && String(c.className).includes("turn-content")) || null;
    }
    return null;
  }
}

class ApiError extends Error {
  constructor(message, status, retryAfter = null) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

const nodes = {};
const $ = (selector) => {
  if (!nodes[selector]) {
    const el = new El("div");
    if (selector === "#source-deleted-banner" || selector === "#summarize-video") el.hidden = true;
    nodes[selector] = el;
  }
  return nodes[selector];
};

const askPayloads = [];
const conversationPayloads = [];
let nextAskError = null;
let beginShouldFail = false;
let onCreateConversation = null;
let compactMobile = false;

const state = {
  videos: [
    { video_id: "v-1", title: "Bài giảng 1" },
    { video_id: "v-2", title: "Bài giảng 2" },
    { video_id: "v-3", title: "Bài giảng 3" },
  ],
  documents: [], conversations: [], activeConversationId: null,
  currentVideo: null, sources: [], player: null, projects: [], currentProjectId: "p1",
  signedIn: false, overviewRouteEnabled: false,
  uploadLimits: null, maxQuestionChars: 500,
  sourcesByTurn: new Map(), answersByTurn: new Map(), activeTurnId: null, activeSourceKey: null, turnCounter: 0,
  conversationLoadToken: 0, preferredConversationVideoId: null,
  retryUntil: 0, retryInterval: null, retryTimer: null, retryPanel: null, retryButton: null, retryTurn: null, retryNotice: "",
  asking: false, summarizing: false,
  conversationSource: { source_id: null, source_type: "library", title: "Cả thư viện" },
  drafts: new Map(), draftId: "draft-1", segmentContext: null, segmentVideoId: null,
};

const questionInput = $("#question-input");
const compactPlayerQuery = { get matches() { return compactMobile; } };

const timers = [];
const context = {
  document: { createElement: (tag) => new El(tag) },
  navigator: { onLine: true },
  sessionStorage: { removeItem() {}, setItem() {} },
  $, state, questionInput, compactPlayerQuery, ApiError,
  setInterval: () => 1, clearInterval: () => {},
  setTimeout: (fn, ms) => { timers.push({ fn, ms, cancelled: false }); return timers.length; },
  clearTimeout: (id) => { if (timers[id - 1]) timers[id - 1].cancelled = true; },
  gpuAutoRetryDelayMs: (value) => (Number.isInteger(value) && value >= 1 && value <= 30 ? value * 1000 : null),
  Date, Math, Number, String, Boolean, Array, Object, JSON, Map, Set,
  updateQuestionInput: () => {
    const count = questionInput.value.length;
    $("#ask-button").disabled = !count || Boolean(state.asking || state.summarizing) || !$("#source-deleted-banner").hidden;
    state.drafts.set(state.draftId || state.activeConversationId || "draft-new", questionInput.value);
  },
  scrollThreadToEnd: () => {},
  isThreadNearEnd: () => true,
  updateConversationUrl: () => {},
  loadConversations: async () => {},
  setAccountView: () => {},
  renderTimeline: () => {},
  renderConversations: () => {},
  selectVideo: (video) => { selectVideoCount += 1; state.currentVideo = video; },
  closeLecture: () => {},
  openSource: () => {},
  copyText: () => {},
  feedbackButtons: () => [],
  appendMarkdownAnswer: (container, text) => { container.append(text); return 0; },
  sourceKey: (s) => String(s.n),
  request: async (path, opts) => {
    if (path === "/api/conversations" && opts?.method === "POST") {
      const body = JSON.parse(opts.body);
      conversationPayloads.push(body);
      if (onCreateConversation) await onCreateConversation();
      await new Promise((r) => setTimeout(r, 5));
      if (beginShouldFail) throw new ApiError("Không tạo được cuộc trò chuyện.", 500);
      return { conversation_id: `c-for-${body.source_id}` };
    }
    if (path === "/api/ask") {
      const body = JSON.parse(opts.body);
      askPayloads.push(body);
      if (nextAskError) {
        const err = nextAskError;
        nextAskError = null;
        throw err;
      }
      return { answer: "Tóm tắt mẫu", found: true, cited: false, sources: [], turn_id: "t1", conversation_id: state.activeConversationId };
    }
    throw new Error("unexpected path " + path);
  },
};

const code =
  pick("function formatTime(value) {", "\nfunction currentPlaybackTime()")
  + pick("function setConversationSource(", "\nfunction isYouTube(")
  + pick("function setStatus(", "\nfunction setContentDialogStatus(")
  + pick("function clearRetry() {", "\nfunction renderDocuments()")
  + pick("function coverageNoteText(", "\nfunction sourcePreview(")
  + pick("/** Thêm một lượt", "\nfunction setNetworkStatus()")
  + pick("/** Bắt đầu cuộc trò chuyện mới gắn với một nguồn", "\nfunction openConversationSourcePicker(")
  + pick("function welcomeSuggestionOptions() {", "\ndocument.querySelectorAll(\".welcome-suggestions button\")")
  + pick("/** Tóm tắt cả video đang mở", "\n$(\"#summarize-video\").addEventListener")
  + pick("function applyOverviewFeature(enabled) {", "\nfunction applyQuestionLimit(")
  + ";({ applyOverviewFeature, welcomeSuggestionOptions, summarizeCurrentVideo, submitQuestion, setSourceDeleted, setConversationSource, isConversationBusy })";

const api = vm.runInNewContext(code, context);

const findAll = (node) => (node.children || []).flatMap((c) => typeof c === "string" ? [] : [c, ...findAll(c)]);

(async () => {
  const out = {};

  // 1. Ẩn/hiện nút theo cờ overview_route; undefined (mất phiên giữa chừng) không tắt nhầm cờ đã biết.
  out.initialHidden = $("#summarize-video").hidden;
  api.applyOverviewFeature(false);
  out.offHidden = $("#summarize-video").hidden;
  api.applyOverviewFeature(true);
  out.onHidden = $("#summarize-video").hidden;
  api.applyOverviewFeature(undefined);
  out.undefinedKeepsOn = $("#summarize-video").hidden;

  // 2. Gợi ý chào mừng: chỉ gửi intent khi đang chọn đúng 1 video.
  state.conversationSource = { source_id: null, source_type: "library", title: "Cả thư viện" };
  out.welcomeLibrary = api.welcomeSuggestionOptions();
  state.conversationSource = { source_id: "doc-1", source_type: "document", title: "Đề cương" };
  out.welcomeDocument = api.welcomeSuggestionOptions();
  state.conversationSource = { source_id: "v-1", source_type: "video", title: "Bài 1" };
  out.welcomeVideo = api.welcomeSuggestionOptions();

  // 3. Khách / nháp chưa lưu: mở video từ thanh bên (phạm vi vẫn là "Cả thư viện"), bấm "Tóm tắt video"
  //    tự chuyển sang video đó, bỏ segmentContext cũ, giữ nguyên nháp câu hỏi khác đang gõ dở.
  state.conversationSource = { source_id: null, source_type: "library", title: "Cả thư viện" };
  state.currentVideo = { video_id: "v-1", title: "Bài giảng 1" };
  state.segmentContext = 95;
  state.segmentVideoId = "v-1";
  questionInput.value = "Câu nháp đang gõ dở";
  compactMobile = true;
  $("#lecture-card").classList.add("video-expanded");
  $("#expand-video").addEventListener("click", () => $("#lecture-card").classList.remove("video-expanded"));
  await api.summarizeCurrentVideo();
  out.firstSummarize = {
    payload: askPayloads.at(-1),
    chipText: $("#conversation-source-chip").textContent,
    composerAfter: questionInput.value,
    segmentAfter: state.segmentContext,
    mobileCollapsed: !$("#lecture-card").classList.contains("video-expanded"),
  };

  // 4. Người học đã đăng nhập, đang ở cuộc trò chuyện cũ của nguồn khác:
  //    - tiền tố "Tại 1:35: " được dọn trước khi tạo cuộc trò chuyện (kể cả khi tạo cuộc trò chuyện lỗi);
  //    - không dựng lại trình phát video đang xem (selectVideoCount == 0), không tự focus ô nhập;
  //    - bấm đúp 2 lần + câu hỏi chèn ngang lúc đang chờ tạo hội thoại đều bị chặn, chỉ tạo 1 hội thoại và gửi 1 câu hỏi.
  state.signedIn = true;
  state.activeConversationId = "c-old";
  state.draftId = "c-old";
  state.drafts.set("c-old", "Nháp cũ");
  state.conversationSource = { source_id: null, source_type: "library", title: "Cả thư viện" };
  state.currentVideo = { video_id: "v-2", title: "Bài giảng 2" };
  state.segmentContext = 95;
  state.segmentVideoId = "v-2";
  questionInput.value = "Tại 1:35: ";
  beginShouldFail = true;
  const asksBeforeFail = askPayloads.length;
  await api.summarizeCurrentVideo();
  out.failedBegin = {
    sentAsk: askPayloads.length - asksBeforeFail,
    segmentCleared: state.segmentContext === null && questionInput.value === "",
  };

  beginShouldFail = false;
  conversationPayloads.length = 0;
  selectVideoCount = 0;
  focusCount = 0;
  questionInput.value = "Nháp giữ qua hội thoại mới";
  let midBusy = false;
  const asksBeforeDouble = askPayloads.length;
  onCreateConversation = async () => {
    midBusy = api.isConversationBusy() && $("#new-thread").disabled && $("#ask-button").disabled;
    // Thử gửi chèn một câu hỏi thường trong lúc đang chờ tạo hội thoại: phải bị chặn.
    await api.submitQuestion("Câu hỏi chèn ngang");
  };
  await Promise.all([api.summarizeCurrentVideo(), api.summarizeCurrentVideo()]);
  onCreateConversation = null;
  out.signedInSwitch = {
    conversationsCreated: conversationPayloads.map((c) => [c.source_type, c.source_id]),
    asksSent: askPayloads.length - asksBeforeDouble,
    midBusy,
    selectVideoCount,
    focusCount,
    composerAfter: questionInput.value,
    payload: askPayloads.at(-1),
  };

  // 4b. Đang ở cuộc trò chuyện cũ có nguồn bị xoá, mở video khác còn sống rồi bấm Tóm tắt video: vẫn hoạt động.
  state.activeConversationId = "c-deleted";
  state.conversationSource = { source_id: "v-deleted", source_type: "video", title: "Đã xoá" };
  state.currentVideo = { video_id: "v-deleted", title: "Đã xoá" };
  api.setSourceDeleted(true);
  out.disabledOnDeletedSameVideo = $("#summarize-video").disabled;
  state.currentVideo = { video_id: "v-3", title: "Bài giảng 3" };
  api.setConversationSource(state.conversationSource);
  out.enabledOnOtherLiveVideo = !$("#summarize-video").disabled;
  await api.summarizeCurrentVideo();
  out.recoveredFromDeletedOldSource = {
    bannerHidden: $("#source-deleted-banner").hidden,
    payload: askPayloads.at(-1),
  };

  // 5. "Tạo lại" trên lượt tổng quan giữ nguyên intent="overview".
  const lastAssistantTurn = $("#conversation").children.at(-1);
  const regenBtn = findAll(lastAssistantTurn).find((el) => el.tag === "button" && el.textContent === "Tạo lại");
  regenBtn.click();
  await new Promise((r) => setTimeout(r, 10));
  out.regenerateOverviewPayload = askPayloads.at(-1);

  // 6. Gặp 503 khi tóm tắt rồi bấm "Thử lại": giữ nguyên cả intent="overview" lẫn nháp câu hỏi đang gõ dở.
  questionInput.value = "Nháp không bị ghi đè khi 503";
  nextAskError = new ApiError("Mô hình đang bận", 503, 0);
  await api.summarizeCurrentVideo();
  state.retryButton.click();
  await new Promise((r) => setTimeout(r, 10));
  out.retry503Overview = {
    payload: askPayloads.at(-1),
    composerAfter: questionInput.value,
  };

  // 7. Bấm "Sửa → Gửi lại" trên chính lượt tổng quan thành câu hỏi cụ thể: KHÔNG gắn intent="overview".
  const lastUserTurn = $("#conversation").children.at(-2);
  const editBtn = findAll(lastUserTurn).find((el) => el.tag === "button" && el.textContent === "Sửa");
  const editTextarea = findAll(lastUserTurn).find((el) => el.tag === "textarea");
  const resendBtn = findAll(lastUserTurn).find((el) => el.tag === "button" && el.textContent === "Gửi lại");
  editBtn.click();
  editTextarea.value = "Khoá ngoại dùng để làm gì?";
  resendBtn.click();
  await new Promise((r) => setTimeout(r, 10));
  out.editedTurnPayload = askPayloads.at(-1);

  // 8. Câu hỏi gõ thường trên cùng video không gắn intent; cờ tắt thì summarizeCurrentVideo không gửi gì.
  questionInput.value = "Khoá chính là gì?";
  await api.submitQuestion("Khoá chính là gì?");
  out.normalQuestionPayload = askPayloads.at(-1);

  api.applyOverviewFeature(false);
  const beforeOff = askPayloads.length;
  await api.summarizeCurrentVideo();
  out.sentWhenFlagOff = askPayloads.length - beforeOff;

  // 9. 503 kèm Retry-After 5 giây: hiện trạng thái chờ máy, hẹn giờ 5 giây rồi tự gửi lại đúng 1 lần.
  const statusText = (turn) => findAll(turn).filter((el) => String(el.className).includes("request-status")).map((el) => el.textContent);
  const sentBeforeAuto = askPayloads.length;
  nextAskError = new ApiError("Mô hình đang bận", 503, 5);
  await api.submitQuestion("Câu hỏi chờ GPU");
  const waitingTurn = $("#conversation").children.at(-1);
  const autoTimer = timers.at(-1);
  out.autoRetry = { waitText: statusText(waitingTurn), delayMs: autoTimer.ms, sentWhileWaiting: askPayloads.length - sentBeforeAuto };
  autoTimer.fn();
  await new Promise((r) => setTimeout(r, 10));
  out.autoRetry.sentAfterTimer = askPayloads.length - sentBeforeAuto;
  out.autoRetry.sameQuestion = askPayloads.at(-1).question === "Câu hỏi chờ GPU";

  // 10. Lần thử lại tự động mà vẫn 503: không hẹn giờ nữa, hiện nút "Thử lại" thủ công.
  nextAskError = new ApiError("Mô hình đang bận", 503, 5);
  await api.submitQuestion("Câu hỏi chờ GPU lần hai");
  const secondTimer = timers.at(-1);
  nextAskError = new ApiError("Mô hình đang bận", 503, 5);
  const timersBeforeSecondRetry = timers.length;
  secondTimer.fn();
  await new Promise((r) => setTimeout(r, 10));
  out.autoRetryOnce = { newTimers: timers.length - timersBeforeSecondRetry, hasManualRetry: Boolean(state.retryButton) };

  // 11. Gửi câu khác trong lúc chờ thì huỷ hẹn giờ và lượt cũ hiện lại thông báo bận (không treo "Đang chờ…");
  //     503 không có Retry-After thì không hẹn giờ.
  nextAskError = new ApiError("Mô hình đang bận", 503, 5);
  await api.submitQuestion("Câu sẽ bị thay");
  const pendingTimer = timers.at(-1);
  const replacedTurn = $("#conversation").children.at(-1);
  await api.submitQuestion("Câu khác");
  out.cancelOnNewQuestion = pendingTimer.cancelled;
  out.cancelledTurnText = statusText(replacedTurn);
  const timersBeforeNoHeader = timers.length;
  nextAskError = new ApiError("Mô hình đang bận", 503, 0);
  await api.submitQuestion("Câu không có Retry-After");
  out.noHeaderNoTimer = timers.length === timersBeforeNoHeader;

  process.stdout.write(JSON.stringify(out));
})().catch((err) => { console.error(err); process.exit(1); });
"""


class TestOverviewButtonMarkup(unittest.TestCase):
    def test_summarize_button_is_hidden_by_default_in_html(self):
        """Mặc định ``retrieval.overview_route: false`` nên nút 'Tóm tắt video' phải có ``hidden`` ngay trong HTML."""
        html = (ROOT / "web" / "user" / "index.html").read_text(encoding="utf-8")
        match = re.search(r'<button[^>]*id="summarize-video"[^>]*>Tóm tắt video</button>', html)
        self.assertIsNotNone(match)
        self.assertIn("hidden", match.group(0))


@unittest.skipUnless(shutil.which("node"), "cần Node để chạy app.js")
class TestOverviewButtonBehavior(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run(
            ["node", "-e", RUNNER, str(ROOT / "web" / "user" / "app.js")],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        cls.out = json.loads(result.stdout)

    def test_feature_flag_controls_button_visibility(self):
        self.assertTrue(self.out["initialHidden"])
        self.assertTrue(self.out["offHidden"])
        self.assertFalse(self.out["onHidden"])
        self.assertFalse(self.out["undefinedKeepsOn"])

    def test_welcome_suggestions_send_overview_intent_only_for_single_video(self):
        self.assertEqual(self.out["welcomeLibrary"], {})
        self.assertEqual(self.out["welcomeDocument"], {})
        self.assertEqual(self.out["welcomeVideo"], {"intent": "overview"})

    def test_summarize_button_binds_video_clears_segment_and_preserves_draft(self):
        first = self.out["firstSummarize"]
        self.assertIn("Bài giảng 1", first["chipText"])
        self.assertEqual(first["payload"]["question"], "Tóm tắt video này")
        self.assertEqual(first["payload"]["source_type"], "video")
        self.assertEqual(first["payload"]["source_id"], "v-1")
        self.assertEqual(first["payload"]["intent"], "overview")
        self.assertNotIn("time_from", first["payload"])
        self.assertEqual(first["composerAfter"], "Câu nháp đang gõ dở")
        self.assertIsNone(first["segmentAfter"])
        self.assertTrue(first["mobileCollapsed"])

    def test_signed_in_user_on_another_conversation_opens_new_video_conversation_without_player_reset(self):
        self.assertEqual(self.out["failedBegin"], {"sentAsk": 0, "segmentCleared": True})
        switched = self.out["signedInSwitch"]
        self.assertEqual(switched["conversationsCreated"], [["video", "v-2"]])
        self.assertEqual(switched["asksSent"], 1)
        self.assertTrue(switched["midBusy"])
        self.assertEqual(switched["selectVideoCount"], 0)
        self.assertEqual(switched["focusCount"], 0)
        self.assertEqual(switched["composerAfter"], "Nháp giữ qua hội thoại mới")
        self.assertEqual(switched["payload"]["conversation_id"], "c-for-v-2")
        self.assertEqual(switched["payload"]["source_id"], "v-2")
        self.assertEqual(switched["payload"]["intent"], "overview")
        self.assertTrue(self.out["disabledOnDeletedSameVideo"])
        self.assertTrue(self.out["enabledOnOtherLiveVideo"])
        recovered = self.out["recoveredFromDeletedOldSource"]
        self.assertTrue(recovered["bannerHidden"])
        self.assertEqual(recovered["payload"]["source_id"], "v-3")
        self.assertEqual(recovered["payload"]["intent"], "overview")

    def test_503_voi_retry_after_tu_thu_lai_dung_mot_lan(self):
        auto = self.out["autoRetry"]
        self.assertEqual(auto["waitText"], ["Đang chờ máy xử lý video…"])
        self.assertEqual(auto["delayMs"], 5000)
        self.assertEqual(auto["sentWhileWaiting"], 1)
        self.assertEqual(auto["sentAfterTimer"], 2)
        self.assertTrue(auto["sameQuestion"])
        self.assertEqual(self.out["autoRetryOnce"], {"newTimers": 0, "hasManualRetry": True})

    def test_503_khong_tu_thu_lai_khi_gui_cau_khac_hoac_thieu_retry_after(self):
        self.assertTrue(self.out["cancelOnNewQuestion"])
        self.assertEqual(self.out["cancelledTurnText"], ["Mô hình đang bận"])
        self.assertTrue(self.out["noHeaderNoTimer"])

    def test_regenerate_and_503_retry_keep_intent_and_draft_while_edit_and_normal_omit_intent(self):
        self.assertEqual(self.out["regenerateOverviewPayload"]["intent"], "overview")
        self.assertEqual(self.out["retry503Overview"]["payload"]["intent"], "overview")
        self.assertEqual(self.out["retry503Overview"]["composerAfter"], "Nháp không bị ghi đè khi 503")
        self.assertEqual(self.out["editedTurnPayload"]["question"], "Khoá ngoại dùng để làm gì?")
        self.assertNotIn("intent", self.out["editedTurnPayload"])
        self.assertNotIn("intent", self.out["normalQuestionPayload"])
        self.assertEqual(self.out["sentWhenFlagOff"], 0)


if __name__ == "__main__":
    unittest.main()
