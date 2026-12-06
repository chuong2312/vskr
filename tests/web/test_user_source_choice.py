"""Chọn nguồn bằng nhãn nguồn trong trang người học (``chooseConversationSource`` của ``web/user/app.js``).

Server tìm theo phạm vi đã lưu của cuộc trò chuyện, nên người đã đăng nhập đang ở một cuộc trò chuyện mà chọn nguồn khác
thì phải mở cuộc trò chuyện mới. Test tách đúng hàm đó ra khỏi app.js và chạy bằng node với các hàm giả.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

APP = Path(__file__).parents[2] / "web" / "user" / "app.js"
VIDEO = {"source_id": "v1", "source_type": "video", "title": "Video 1"}
LIBRARY = {"source_id": None, "source_type": "library", "title": "Cả thư viện"}


def _function_source(name):
    text = APP.read_text(encoding="utf-8")
    match = re.search(rf"^function {name}\(.*?^}}$", text, flags=re.MULTILINE | re.DOTALL)
    if match is None:
        raise AssertionError(f"không thấy hàm {name} trong app.js")
    return match.group(0)


@unittest.skipUnless(shutil.which("node"), "cần node")
class TestChooseConversationSource(unittest.TestCase):
    def _choose(self, *, signed_in, conversation_id, current, chosen):
        script = (
            "const calls = [];\n"
            f"const state = {{signedIn: {json.dumps(signed_in)}, activeConversationId: {json.dumps(conversation_id)},"
            f" conversationSource: {json.dumps(current)}}};\n"
            "function beginConversationWithSource(s) { calls.push(['begin', s.source_type, s.source_id || null]); }\n"
            "function setConversationSource(s) { calls.push(['set', s.source_type, s.source_id || null]); }\n"
            "function $(selector) { return {close() { calls.push(['close', selector]); }}; }\n"
            + _function_source("chooseConversationSource")
            + f"\nchooseConversationSource({json.dumps(chosen)});\nprocess.stdout.write(JSON.stringify(calls));\n"
        )
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
        return json.loads(result.stdout)

    def test_signed_in_conversation_with_another_source_starts_a_new_conversation(self):
        calls = self._choose(signed_in=True, conversation_id="c1", current=LIBRARY, chosen=VIDEO)
        self.assertEqual(calls, [["begin", "video", "v1"]])

    def test_switching_back_to_the_library_also_starts_a_new_conversation(self):
        calls = self._choose(signed_in=True, conversation_id="c1", current=VIDEO, chosen=LIBRARY)
        self.assertEqual(calls, [["begin", "library", None]])

    def test_same_source_only_closes_the_picker(self):
        calls = self._choose(signed_in=True, conversation_id="c1", current=VIDEO, chosen=dict(VIDEO))
        self.assertEqual(calls, [["set", "video", "v1"], ["close", "#conversation-source-dialog"]])

    def test_document_source_is_compared_by_type_and_id(self):
        document = {"source_id": "v1", "source_type": "document", "title": "Tài liệu"}
        calls = self._choose(signed_in=True, conversation_id="c1", current=VIDEO, chosen=document)
        self.assertEqual(calls, [["begin", "document", "v1"]])

    def test_both_select_mode_handlers_go_through_the_helper(self):
        # Hai chỗ chọn nguồn ở chế độ "select" (dòng nguồn và "Cả thư viện") không được gọi thẳng setConversationSource.
        text = APP.read_text(encoding="utf-8")
        self.assertEqual(text.count('if (state.sourcePickerMode === "select") {\n'), 2)
        for block in text.split('if (state.sourcePickerMode === "select") {\n')[1:]:
            branch = block.split("return;", 1)[0]
            self.assertIn("chooseConversationSource(", branch)
            self.assertNotIn("setConversationSource(", branch)

    def test_guest_and_unsaved_draft_change_the_source_sent_with_the_question(self):
        for signed_in, conversation_id in ((False, None), (True, None)):
            with self.subTest(signed_in=signed_in):
                calls = self._choose(signed_in=signed_in, conversation_id=conversation_id, current=LIBRARY, chosen=VIDEO)
                self.assertEqual(calls, [["set", "video", "v1"], ["close", "#conversation-source-dialog"]])


if __name__ == "__main__":
    unittest.main()
