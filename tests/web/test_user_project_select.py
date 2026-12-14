"""Ô chọn dự án ở thanh bên của người học, bật lại theo bản demo (bị ẩn từ fe21c07).

Chạy thật ``loadProjects`` trong app.js bằng Node (bỏ qua nếu máy không có Node; CI có) và kiểm phần HTML/CSS: ô
chọn có nhãn, chỉ hiện khi đã đăng nhập, không còn quy tắc CSS ẩn hẳn.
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
class Option { constructor(text, value) { this.text = text; this.value = value; this.selected = false; } }
const select = { options: [], disabled: false, replaceChildren() { this.options = []; }, append(option) { this.options.push(option); } };
let projects = [];
const context = {
  $: (selector) => selector === "#project-select" ? select : null,
  state: { currentProjectId: null, signedIn: true, projects: [] },
  request: async () => projects,
  Option, Array,
  updateProjectLabel() {}, loadConversations: async () => {}, setStatus() {},
};
const api = vm.runInNewContext(pick("async function loadProjects() {", "\nasync function loadConversations() {") + ";({ loadProjects })", context);
const snapshot = () => ({ options: select.options.map((o) => [o.text, o.value, o.selected]), disabled: select.disabled, current: context.state.currentProjectId });
(async () => {
  const out = {};
  await api.loadProjects();
  out.none = snapshot();
  projects = [{ project_id: "p1", name: "Cơ sở dữ liệu" }, { project_id: "p2", name: "Lập trình web" }];
  await api.loadProjects();
  out.two = snapshot();
  context.state.currentProjectId = "p2";
  await api.loadProjects();
  out.keep = snapshot();
  process.stdout.write(JSON.stringify(out));
})().catch((error) => { console.error(error); process.exit(1); });
"""


class TestProjectSelectMarkup(unittest.TestCase):
    def test_select_has_a_visible_label_and_create_button(self):
        html = (ROOT / "web" / "user" / "index.html").read_text(encoding="utf-8")
        section = re.search(r'<section id="project-section".*?</section>', html, re.S).group(0)
        self.assertIn('<label class="project-label" for="project-select">Dự án</label>', section)
        self.assertIn('id="new-project"', section)
        self.assertIn('aria-label="Tạo dự án mới"', section)

    def test_section_follows_sign_in_and_is_no_longer_forced_hidden(self):
        app = (ROOT / "web" / "user" / "app.js").read_text(encoding="utf-8")
        css = (ROOT / "web" / "user" / "styles.css").read_text(encoding="utf-8")
        self.assertIn("projectSection.hidden = !signedIn;", app)
        self.assertNotIn("projectSection.hidden = true", app)
        self.assertNotIn(".project-section { display:none !important; }", css)
        self.assertIn(".project-section[hidden] { display:none; }", css)


@unittest.skipUnless(shutil.which("node"), "cần Node để chạy app.js")
class TestLoadProjects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run(["node", "-e", RUNNER, str(ROOT / "web" / "user" / "app.js")],
                                capture_output=True, text=True, timeout=60, check=False)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        cls.out = json.loads(result.stdout)

    def test_account_without_projects_gets_a_locked_placeholder(self):
        self.assertEqual(self.out["none"], {"options": [["Chưa có dự án", "", False]], "disabled": True, "current": None})

    def test_projects_are_listed_and_first_is_chosen(self):
        self.assertEqual(self.out["two"], {"options": [["Cơ sở dữ liệu", "p1", True], ["Lập trình web", "p2", False]],
                                           "disabled": False, "current": "p1"})

    def test_current_project_is_kept(self):
        self.assertEqual(self.out["keep"]["current"], "p2")
        self.assertEqual([o[2] for o in self.out["keep"]["options"]], [False, True])


if __name__ == "__main__":
    unittest.main()
