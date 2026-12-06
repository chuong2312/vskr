"""Lấy thuật ngữ trên màn hình làm hotwords cho ASR (``vskr.pipeline.screen_terms``)."""
import json
import tempfile
import unittest
from pathlib import Path

from vskr.pipeline import screen_terms


def _words(text):
    return len(text.split())


class TestIsTerm(unittest.TestCase):
    def test_keeps_english_technical_terms(self):
        for word in ("PostgreSQL", "DBeaver", "wecommit_dev", "psql.exe", "pg_wal", "pgAdmin", "select", "from", "test",
                     "explain", "salary"):
            with self.subTest(word=word):
                self.assertTrue(screen_terms.is_term(word))

    def test_drops_vietnamese_syllables_written_without_marks(self):
        for word in ("nguoi", "khuyen", "lieu", "Huy", "Quoc", "chua", "bin", "anh"):
            with self.subTest(word=word):
                self.assertFalse(screen_terms.is_term(word))

    def test_drops_vietnamese_misread_by_ocr(self):
        # "trong", "nhóm", "dùng", "thông", "chứa" bị OCR đọc lệch một ký tự hay nhầm (c↔o, r↔n, v↔u).
        for word in ("trcng", "nhcm", "durg", "Thorg", "chva"):
            with self.subTest(word=word):
                self.assertFalse(screen_terms.is_term(word))

    def test_drops_marked_words_stopwords_short_and_paths(self):
        for word in ("dụng", "the", "with", "pg", "ab1", "https://x.y", "a" * 31):
            with self.subTest(word=word):
                self.assertFalse(screen_terms.is_term(word))


class TestTermsIn(unittest.TestCase):
    def test_splits_paths_and_options(self):
        self.assertEqual(screen_terms.terms_in(r"E:\postgres\bin>psql.exe -h localhost -d wecommit"),
                         ["postgres", "psql.exe", "localhost", "wecommit"])

    def test_each_word_once_and_vietnamese_skipped(self):
        self.assertEqual(screen_terms.terms_in("Sử dụng đồ hoạ DBeaver, DBeaver."), ["DBeaver"])


class TestRankTerms(unittest.TestCase):
    def test_counts_appearances_and_keeps_the_most_common_spelling(self):
        ranked = screen_terms.rank_terms(["DBeaver DBeaver", "dbeaver", "DBeaver", "pgAdmin"])
        self.assertEqual(ranked, [("DBeaver", 3), ("pgAdmin", 1)])

    def test_merges_ocr_confusions_and_near_duplicates_into_the_higher_ranked_term(self):
        texts = ["select * from countries"] * 3 + ["select x frcm countries", "PostgreSQL", "PostgreSQL", "PostgreSOL",
                                                    "SQL", "SQL", "SOL"]
        ranked = dict(screen_terms.rank_terms(texts))
        self.assertEqual(ranked["from"], 4)
        self.assertNotIn("frcm", ranked)
        self.assertEqual(ranked["PostgreSQL"], 3)
        self.assertNotIn("PostgreSOL", ranked)
        # "SOL" đổi l→i thành "soi" (âm tiết tiếng Việt) nên bị bỏ hẳn, không cộng vào "SQL".
        self.assertEqual(ranked["SQL"], 2)
        self.assertNotIn("SOL", ranked)

    def test_merged_score_can_move_a_term_up(self):
        ranked = screen_terms.rank_terms(["alpha_x", "alpha_x", "explain", "explain", "expiain"])
        self.assertEqual(ranked, [("explain", 3), ("alpha_x", 2)])


class TestFitTerms(unittest.TestCase):
    def test_stops_at_max_terms(self):
        ranked = [("one_a", 5), ("two_b", 4), ("three_c", 3)]
        self.assertEqual(screen_terms.fit_terms(ranked, 2, 100, _words), ["one_a", "two_b"])

    def test_skips_a_term_over_the_token_budget_but_keeps_shorter_later_ones(self):
        ranked = [("short", 5), ("very long phrase here", 4), ("tiny", 3)]
        self.assertEqual(screen_terms.fit_terms(ranked, 10, 3, _words), ["short", "tiny"])


class TestSources(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = {"paths": {"data_dir": self.tmp.name},
                    "chunk": {"code_text_method": "diff", "screen_text_filter": {}}}
        self.vdir = Path(self.tmp.name) / "videos" / "v1"
        self.vdir.mkdir(parents=True)

    def _row(self, start, end, text):
        return {"start": start, "end": end, "text": text, "type": "ocr", "score": 0.9,
                "box": [[0, 100], [50, 100], [50, 120], [0, 120]]}

    def test_reads_filtered_screen_text_and_code_lines(self):
        rows = [self._row(10, 20, "DBeaver"), self._row(30, 30, "MSSV 2312345678 pgAdmin")]
        (self.vdir / "screen_text.json").write_text(json.dumps(rows), encoding="utf-8")
        code = {"rows": [{"start": 40.0, "end": 60.0, "lines": ["SELECT * FROM employees;", "EXPLAIN SELECT 1;"]}]}
        (self.vdir / "code_text.diff.json").write_text(json.dumps(code), encoding="utf-8")
        sources = screen_terms.load_sources(self.cfg, "v1")
        # Dòng có dãy số dài (mã số sinh viên) bị lọc như lúc lập chỉ mục.
        self.assertEqual(sources, [(10.0, 20.0, "DBeaver"), (40.0, 60.0, "SELECT * FROM employees;"),
                                   (40.0, 60.0, "EXPLAIN SELECT 1;")])

    def test_missing_files_give_no_sources(self):
        self.assertEqual(screen_terms.load_sources(self.cfg, "v1"), [])

    def test_part_terms_only_use_text_on_screen_during_the_part(self):
        sources = [(10.0, 20.0, "DBeaver"), (950.0, 960.0, "pgAdmin"), (890.0, 910.0, "wecommit_dev")]
        self.assertEqual(screen_terms.part_terms(sources, 0, 900, 50, 100, _words), ["DBeaver", "wecommit_dev"])
        self.assertEqual(screen_terms.part_terms(sources, 900, 1800, 50, 100, _words), ["pgAdmin", "wecommit_dev"])


if __name__ == "__main__":
    unittest.main()
