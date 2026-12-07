"""Ghi chú dưới câu trả lời ở trang người học (``coverageNoteText`` của ``web/user/app.js``).

Ghi chú phải nói đúng câu trả lời dựa trên gì: bản tóm tắt từng phần khi hỏi theo khoảng thời gian dài, các đoạn của video
hay tài liệu đã chọn, hoặc các đoạn tìm trong cả thư viện. Test tách đúng hàm đó ra khỏi app.js và chạy bằng node.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from vskr.time_range import SUMMARY_PREFIX

APP = Path(__file__).parents[2] / "web" / "user" / "app.js"
VIDEO = {"source_id": "v1", "source_type": "video", "title": "Video 1"}
DOCUMENT = {"source_id": "d1", "source_type": "document", "title": "Tài liệu 1"}
LIBRARY = {"source_id": None, "source_type": "library", "title": "Cả thư viện"}
CHUNK = {"n": 1, "source_type": "video", "text": "Lời giảng về bảng trong PostgreSQL"}


def _function_source(name):
    text = APP.read_text(encoding="utf-8")
    match = re.search(rf"^function {name}\(.*?^}}$", text, flags=re.MULTILINE | re.DOTALL)
    if match is None:
        raise AssertionError(f"không thấy hàm {name} trong app.js")
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "cần node")
class TestCoverageNoteText(unittest.TestCase):
    def _note(self, sources, scope):
        script = (
            _function_source("coverageNoteText")
            + f"\nprocess.stdout.write(JSON.stringify(coverageNoteText({json.dumps(sources)}, {json.dumps(scope)})));\n"
        )
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
        return json.loads(result.stdout)

    def test_summary_sources_from_a_time_range_question(self):
        # Nguồn là bản tóm tắt do server dựng (time_range.summaries_to_hits), kể cả khi chỉ một nguồn là bản tóm tắt.
        summary = {"n": 2, "source_type": "video", "text": SUMMARY_PREFIX + "Giảng viên giới thiệu DBeaver."}
        note = self._note([CHUNK, summary], VIDEO)
        self.assertIn("bản tóm tắt tự động từng phần của khoảng thời gian bạn hỏi", note)
        self.assertNotIn("thư viện", note)

    def test_chunks_of_the_chosen_video_or_document(self):
        self.assertIn("trong video đã chọn", self._note([CHUNK], VIDEO))
        self.assertIn("trong tài liệu đã chọn", self._note([CHUNK], DOCUMENT))

    def test_library_scope_and_missing_scope(self):
        for scope in (LIBRARY, None):
            with self.subTest(scope=scope):
                self.assertIn("tìm được trong thư viện", self._note([CHUNK], scope))

    def test_every_note_asks_to_check_the_sources(self):
        for scope in (VIDEO, DOCUMENT, LIBRARY):
            with self.subTest(scope=scope):
                self.assertTrue(self._note([CHUNK], scope).endswith("Hãy mở nguồn để đối chiếu."))

    def test_render_uses_the_scope_of_the_asked_conversation(self):
        text = APP.read_text(encoding="utf-8")
        self.assertNotIn("đoạn gần nhất tìm được trong thư viện", text)
        self.assertIn("coverageNoteText(state.sources, scope)", _function_source("renderResult"))
        # Câu trả lời trực tiếp dùng nguồn lúc gửi, không dùng nguồn đang mở khi câu trả lời về tới.
        self.assertIn("renderResult(result, resultNode, turn.dataset.turnId, { scope: askedScope });", text)


if __name__ == "__main__":
    unittest.main()
