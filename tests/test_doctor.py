import unittest

from vskr.doctor import ollama_report


def _cfg(model, map_model):
    return {"llm": {"base_url": "http://localhost:11434", "model": model},
            "retrieval": {"time_map_model": map_model}}


class TestOllamaReport(unittest.TestCase):
    def test_reports_the_answer_model_and_the_map_model_separately(self):
        line = ollama_report(_cfg("qwen3.5:9b", "gemma4:e4b"), ["qwen3.5:9b", "qwen3.5:4b"])
        self.assertIn("'qwen3.5:9b' đã có", line)
        self.assertIn("'gemma4:e4b' CHƯA pull", line)
        self.assertIn("2 model", line)

    def test_same_model_for_both_roles_is_listed_once(self):
        line = ollama_report(_cfg("qwen3.5:4b", "qwen3.5:4b"), ["qwen3.5:4b"])
        self.assertEqual(line.count("qwen3.5:4b"), 1)

    def test_model_name_without_tag_matches_any_tag(self):
        self.assertIn("'qwen3.5' đã có", ollama_report(_cfg("qwen3.5", "qwen3.5"), ["qwen3.5:latest"]))


if __name__ == "__main__":
    unittest.main()
