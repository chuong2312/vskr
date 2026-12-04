"""scripts/eval/label_screen_kinds.py và phần chấm phân loại trong eval_slide_states.py."""
import json
import re
import shutil
import subprocess
import unittest

from scripts.eval.eval_slide_states import evaluate_kinds, format_kinds_report, screen_kind_at
from scripts.eval.label_screen_kinds import build_screen_page, initial_segments

SCREEN = {"video_id": "v1", "start": 0.0, "end": 600.0, "every": 5.0,
          "segments": [[0.0, "slide"], [100.0, "code"], [200.0, "terminal"], [300.0, "slide"]]}


def group(gid, t, label, blank=False):
    return {"group_id": gid, "rep_id": gid, "frame_t": t, "label": label, "answer": label, "blank": blank}


class TestScreenKindAt(unittest.TestCase):
    def test_kind_of_the_latest_mark_at_or_before(self):
        segments = SCREEN["segments"]
        self.assertEqual(screen_kind_at(segments, 0.0), "slide")
        self.assertEqual(screen_kind_at(segments, 99.9), "slide")
        self.assertEqual(screen_kind_at(segments, 100.0), "code")
        self.assertEqual(screen_kind_at(segments, 599.0), "slide")

    def test_before_the_first_mark_is_unlabeled(self):
        self.assertIsNone(screen_kind_at([[50.0, "code"]], 10.0))
        self.assertIsNone(screen_kind_at([], 10.0))


class TestEvaluateKinds(unittest.TestCase):
    def setUp(self):
        self.kinds = {"method": "diff", "groups": [
            group(0, 0.0, "other", blank=True),
            group(1, 10.0, "slide"), group(2, 50.0, "slide"), group(3, 120.0, "code"),
            group(4, 150.0, "slide"),            # sai: nhãn code
            group(5, 250.0, "terminal"), group(6, 350.0, "unknown"),  # sai: nhãn slide
            group(7, 700.0, "slide"),            # ngoài đoạn nhãn
        ]}

    def test_accuracy_baseline_and_skips(self):
        r = evaluate_kinds(self.kinds, SCREEN)
        self.assertEqual(r["count"], 6)
        self.assertEqual(r["skipped"], {"blank": 1, "outside": 1, "unlabeled": 0})
        self.assertEqual(r["accuracy"], round(4 / 6, 3))
        self.assertEqual(r["unknown"], 1)
        # Nhãn: slide 3, code 2, terminal 1 → mốc tối thiểu đoán slide, đúng 3/6.
        self.assertEqual(r["baseline"]["label"], "slide")
        self.assertEqual(r["baseline"]["accuracy"], 0.5)
        self.assertEqual(r["confusion"]["code"]["slide"], 1)
        self.assertEqual(r["confusion"]["slide"]["unknown"], 1)
        self.assertEqual([w["group_id"] for w in r["wrong"]], [4, 6])

    def test_per_label_scores_and_macro_f1(self):
        r = evaluate_kinds(self.kinds, SCREEN)
        slide = r["by_label"]["slide"]
        self.assertEqual((slide["support"], slide["predicted"]), (3, 3))
        self.assertEqual(slide["precision"], round(2 / 3, 3))
        self.assertEqual(r["by_label"]["code"]["recall"], 0.5)
        self.assertEqual(r["by_label"]["terminal"]["f1"], 1.0)
        self.assertEqual(r["by_label"]["other"]["support"], 0)  # loại không có trong nhãn không vào macro-F1
        expected = round((round(2 / 3, 3) + round(2 / 3, 3) + 1.0) / 3, 3)
        self.assertEqual(r["macro_f1"], expected)
        # Mốc tối thiểu chỉ có F1 cho slide: 2·0,5·1/(1,5) = 0,667, chia 3 loại.
        self.assertEqual(r["baseline"]["macro_f1"], round(round(2 / 3, 3) / 3, 3))

    def test_groups_before_the_first_mark_are_not_scored(self):
        screen = {**SCREEN, "segments": [[100.0, "code"]]}
        r = evaluate_kinds(self.kinds, screen)
        self.assertEqual(r["skipped"]["unlabeled"], 2)

    def test_empty_result_does_not_divide_by_zero(self):
        r = evaluate_kinds({"method": "knn", "groups": []}, SCREEN)
        self.assertEqual((r["count"], r["accuracy"], r["baseline"]["label"]), (0, 0.0, None))

    def test_report_shows_both_rows_and_the_mistakes(self):
        text = format_kinds_report("v1", evaluate_kinds(self.kinds, SCREEN))
        self.assertIn("Qwen: accuracy 0.667", text)
        self.assertIn("Mốc tối thiểu (mọi nhóm là slide): accuracy 0.500", text)
        self.assertIn("nhãn code, model slide", text)
        self.assertNotIn("\nother |", text)  # không in hàng của loại không có nhãn nào và không ai đoán


class TestScreenPage(unittest.TestCase):
    ITEMS = [(0.0, "thumbs/t_00001.jpg"), (5.0, "thumbs/t_00002.jpg"), (10.0, "thumbs/t_00003.jpg")]

    def test_page_escapes_title_and_embeds_the_preset(self):
        page = build_screen_page("v1", "Bài <script>alert(1)</script>", self.ITEMS, 0.0, 600.0, 5.0,
                                 [[0.0, "slide"], [5.0, "code"]])
        self.assertNotIn("<script>alert(1)", page)
        self.assertEqual(page.count("<figure "), 3)
        self.assertIn('const PRESET = [[0.0, "slide"], [5.0, "code"]];', page)
        self.assertIn('const ORDER = ["slide", "code", "terminal", "other"];', page)
        self.assertIn("v1.screen.json", page)
        self.assertIn("SETTINGS.end, SETTINGS.every]", page)  # đổi bước ảnh thì không dùng lại mốc cũ trong trình duyệt
        self.assertNotRegex(page, r"#[0-9a-f]{5}\b")  # mã màu hỏng khi ghép độ trong suốt vào mã 3 chữ số

    def test_initial_segments_from_an_old_file(self):
        old = {"start": 0.0, "end": 600.0, "segments": [[100, "code"], [0, "slide"], [50, "lạ"]]}
        self.assertEqual(initial_segments(old, 0.0, 600.0), [[0.0, "slide"], [100.0, "code"]])
        self.assertEqual(initial_segments(old, 0.0, 300.0), [])  # khác đoạn thì không nạp
        self.assertEqual(initial_segments(None, 0.0, 600.0), [])

    @unittest.skipUnless(shutil.which("node"), "cần node để chạy JS của trang")
    def test_clicks_cycle_kinds_and_save_sorted_segments(self):
        page = build_screen_page("v1", "Bài", self.ITEMS, 0.0, 600.0, 5.0)
        script = re.search(r"<script>\n(.*)</script>", page, re.S).group(1)
        harness = """
const store = {}; const saved = [];
global.localStorage = {getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; }};
global.confirm = () => true;
class El { constructor(t) { this.dataset = {t}; this.className = ""; this.textContent = "";
  this.span = {textContent: ""}; this.handlers = {}; this.disabled = false; }
  querySelector() { return this.span; } closest() { return this; }
  addEventListener(name, fn) { this.handlers[name] = fn; } }
const figs = [new El("0.0"), new El("5.0"), new El("10.0")];
const els = {};
const grid = new El(); const link = {click() { saved.push(this.href); }};
global.document = {
  querySelectorAll: () => figs, querySelector: () => grid,
  getElementById: (id) => (els[id] ??= new El()),
  createElement: () => link,
};
global.Blob = class { constructor(parts) { this.text = parts.join(""); } };
global.URL = {createObjectURL: (b) => b.text, revokeObjectURL() {}};
""" + script + """
const click = (fig) => grid.handlers.click({target: fig});
click(figs[2]); click(figs[2]);      // slide → code
click(figs[0]);                      // slide
const warnAfter = els.warn.textContent;
els.save.handlers.click();
const out = JSON.parse(saved[0]);
console.log(JSON.stringify({segments: out.segments, classes: figs.map((f) => f.className),
  spans: figs.map((f) => f.span.textContent), code: els["count-code"].textContent, warn: warnAfter}));
"""
        result = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(result.stdout)
        self.assertEqual(state["segments"], [[0, "slide"], [10, "code"]])
        self.assertEqual(state["classes"], ["mark-slide", "in-slide", "mark-code"])
        self.assertEqual(state["spans"], ["slide", "slide", "code"])
        self.assertEqual(state["code"], 1)
        self.assertEqual(state["warn"], "")


if __name__ == "__main__":
    unittest.main()
