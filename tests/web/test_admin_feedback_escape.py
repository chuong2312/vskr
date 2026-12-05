"""Trang admin chèn câu hỏi do người học tự gõ vào bảng phản hồi bằng innerHTML, nên mọi giá trị phải qua esc()."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[2]


class TestAdminFeedbackEscape(unittest.TestCase):
    def test_every_value_in_feedback_rows_is_escaped(self):
        source = (ROOT / "web" / "admin" / "admin.js").read_text(encoding="utf-8")
        start = source.index("async function loadFeedback()")
        body = source[start:source.index("\n}\n", start)]
        templates = re.findall(r"innerHTML\s*=\s*`([^`]*)`", body)
        self.assertTrue(templates, "không thấy chỗ dựng hàng của bảng phản hồi")
        values = [value for template in templates for value in re.findall(r"\$\{([^}]*)\}", template)]
        self.assertTrue(values)
        for value in values:
            self.assertTrue(value.strip().startswith("esc("), f"giá trị chưa qua esc(): {value}")


if __name__ == "__main__":
    unittest.main()
