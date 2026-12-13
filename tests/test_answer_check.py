"""Bước kiểm câu trả lời với nguồn (answer_check): tách câu, đọc kết luận, bỏ câu không có nguồn, lỗi thì giữ nguyên."""
import unittest
from unittest import mock

from vskr import qa
from vskr.answer_check import parse_verdicts, split_units, verify_answer

LCFG = {"model": "m", "num_ctx": 4096, "base_url": "http://127.0.0.1:9"}
HITS = [{"chunk": {"text": "PostgreSQL dùng lệnh CREATE TABLE để tạo bảng."}},
        {"chunk": {"text": "Khoá chính đặt bằng PRIMARY KEY."}}]


def _checkable(answer):
    return [u["text"] for line in split_units(answer) for u in line if u["check"]]


class TestSplitUnits(unittest.TestCase):
    def test_sentences_keep_their_citations(self):
        units = _checkable("Tạo bảng bằng lệnh CREATE TABLE trong PostgreSQL [1]. Khoá chính đặt bằng PRIMARY KEY [2].")
        self.assertEqual(units, ["Tạo bảng bằng lệnh CREATE TABLE trong PostgreSQL [1].",
                                 "Khoá chính đặt bằng PRIMARY KEY [2]."])

    def test_citation_after_period_stays_with_sentence(self):
        units = _checkable("Tạo bảng bằng lệnh CREATE TABLE. [1] Khoá chính đặt bằng PRIMARY KEY. [2]")
        self.assertEqual(units, ["Tạo bảng bằng lệnh CREATE TABLE. [1]", "Khoá chính đặt bằng PRIMARY KEY. [2]"])

    def test_code_lead_in_and_short_lines_are_not_checked(self):
        answer = "Các bước như sau:\n```sql\nCREATE TABLE a (id int);\n```\n- Xong.\n- Chạy lệnh trên trong pgAdmin [1]."
        self.assertEqual(_checkable(answer), ["- Chạy lệnh trên trong pgAdmin [1]."])


class TestParseVerdicts(unittest.TestCase):
    def test_formats_and_out_of_range(self):
        text = "1: CÓ\n**2**: KHÔNG\n3. yes\n4) no\n9: CÓ\n1: KHÔNG"
        self.assertEqual(parse_verdicts(text, 4), {1: True, 2: False, 3: True, 4: False})


class TestVerifyAnswer(unittest.TestCase):
    ANSWER = ("Tạo bảng bằng lệnh CREATE TABLE trong PostgreSQL [1].\n"
              "- Khoá chính đặt bằng PRIMARY KEY [2].\n"
              "- Nên đánh chỉ mục cho mọi cột để chạy nhanh hơn.")

    def test_unsupported_sentence_is_removed(self):
        call = mock.Mock(return_value="1: CÓ\n2: CÓ\n3: KHÔNG")
        text, info = verify_answer(self.ANSWER, "nguồn", LCFG, call=call)
        self.assertEqual(text, "Tạo bảng bằng lệnh CREATE TABLE trong PostgreSQL [1].\n"
                               "- Khoá chính đặt bằng PRIMARY KEY [2].")
        self.assertEqual(info["status"], "checked")
        self.assertEqual(info["removed"], ["- Nên đánh chỉ mục cho mọi cột để chạy nhanh hơn."])
        sent_cfg, messages = call.call_args.args
        self.assertEqual(sent_cfg["temperature"], 0)
        self.assertEqual(sent_cfg["model"], "m")
        self.assertIn("nguồn", messages[1]["content"])
        self.assertIn("3. - Nên đánh chỉ mục", messages[1]["content"])

    def test_first_sentence_removed_keeps_bullet(self):
        call = mock.Mock(return_value="1: KHÔNG\n2: CÓ")
        text, _ = verify_answer("- Cột id tự tăng theo mặc định. Khoá chính đặt bằng PRIMARY KEY [2].", "n", LCFG, call=call)
        self.assertEqual(text, "- Khoá chính đặt bằng PRIMARY KEY [2].")

    def test_all_removed_returns_none(self):
        call = mock.Mock(return_value="1: KHÔNG\n2: KHÔNG\n3: KHÔNG")
        text, info = verify_answer(self.ANSWER, "n", LCFG, call=call)
        self.assertIsNone(text)
        self.assertTrue(info["all_removed"])

    def test_missing_verdict_keeps_sentence(self):
        call = mock.Mock(return_value="1: CÓ\n3: KHÔNG")
        text, _ = verify_answer(self.ANSWER, "n", LCFG, call=call)
        self.assertIn("PRIMARY KEY", text)
        self.assertNotIn("mọi cột", text)

    def test_failures_keep_the_answer(self):
        for reply, status in ((RuntimeError("Ollama tắt"), "error"), ("Tôi không chắc.", "unparsed")):
            call = mock.Mock(side_effect=reply) if isinstance(reply, Exception) else mock.Mock(return_value=reply)
            text, info = verify_answer(self.ANSWER, "n", LCFG, call=call)
            self.assertEqual(text, self.ANSWER)
            self.assertEqual(info["status"], status)

    def test_too_long_is_not_sent(self):
        call = mock.Mock()
        text, info = verify_answer(self.ANSWER, "x" * 9000, LCFG, call=call)
        self.assertEqual((text, info["status"]), (self.ANSWER, "too_long"))
        call.assert_not_called()


class TestAnswerQuestionHook(unittest.TestCase):
    def _ask(self, replies, note=None, **cfg):
        with mock.patch("vskr.qa.call_ollama", side_effect=replies) as call:
            res = qa.answer_question("Tạo bảng thế nào?", HITS, {**LCFG, **cfg}, note=note)
        return res, call

    def test_off_by_default_calls_once(self):
        res, call = self._ask(["Dùng CREATE TABLE trong PostgreSQL để tạo bảng [1]."])
        self.assertEqual(call.call_count, 1)
        self.assertNotIn("verify", res)

    def test_on_removes_sentence_and_recomputes_citations(self):
        res, call = self._ask(["Dùng CREATE TABLE trong PostgreSQL để tạo bảng [1]. Bảng luôn lưu trên ổ SSD riêng [2].",
                               "1: CÓ\n2: KHÔNG"], verify_answer=True)
        self.assertEqual(call.call_count, 2)
        self.assertEqual(res["answer"], "Dùng CREATE TABLE trong PostgreSQL để tạo bảng [1].")
        self.assertEqual(res["source_ns"], [1])
        self.assertEqual(res["verify"]["status"], "checked")

    def test_on_all_removed_becomes_not_found(self):
        res, _ = self._ask(["Bảng luôn lưu trên ổ SSD riêng của máy chủ [2].", "1: KHÔNG"], verify_answer=True)
        self.assertFalse(res["found"])
        self.assertEqual(res["answer"], qa.NOT_FOUND)

    def test_time_questions_with_note_are_not_checked(self):
        res, call = self._ask(["Đoạn này tạo bảng bằng CREATE TABLE trong PostgreSQL [1]."], note="Ghi chú thời gian",
                              verify_answer=True)
        self.assertEqual(call.call_count, 1)
        self.assertNotIn("verify", res)

    def test_refusal_is_not_checked(self):
        res, call = self._ask([qa.NOT_FOUND], verify_answer=True)
        self.assertEqual(call.call_count, 1)
        self.assertFalse(res["found"])


if __name__ == "__main__":
    unittest.main()
