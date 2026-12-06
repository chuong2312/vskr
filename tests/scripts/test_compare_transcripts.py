"""Trang nghe so sánh mù hai bản chép lời (``scripts/eval/compare_transcripts.py``)."""
import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from scripts.eval import compare_transcripts as ct


def _doc(*segments):
    return {"segments": [{"start": s, "end": e, "text": text} for s, e, text in segments]}


BASE = _doc((0.0, 4.0, "xin chào các anh em hôm nay"), (4.0, 8.0, "chúng ta cài post web nhé"),
            (8.0, 12.0, "rồi mở cái đau bay ra xem"), (12.0, 16.0, "anh em thấy không ạ"))
OTHER = _doc((0.0, 8.0, "Xin chào các anh em, hôm nay chúng ta cài PostgreSQL nhé."),
             (8.0, 16.0, "Rồi mở cái database ra xem, anh em thấy không?"))


class TestAlign(unittest.TestCase):
    def test_words_are_lowercased_without_punctuation_and_spread_over_the_segment(self):
        self.assertEqual(ct.words(_doc((10.0, 14.0, "Xin, CHÀO!"))), [("xin", 11.0), ("chào", 13.0)])

    def test_diff_blocks_find_each_changed_place(self):
        base, other = ct.words(BASE), ct.words(OTHER)
        changed = [([w for w, _ in base[a:b]], [w for w, _ in other[c:d]]) for a, b, c, d in ct.diff_blocks(base, other)]
        self.assertEqual(changed, [(["post", "web"], ["postgresql"]), (["đau", "bay"], ["database"]), (["ạ"], [])])

    def test_close_changes_are_merged(self):
        base = ct.words(_doc((0.0, 8.0, "một hai ba bốn năm sáu bảy tám")))
        other = ct.words(_doc((0.0, 8.0, "một HAI ba BỐN năm sáu bảy tám")))
        other = [("x" if w in ("hai", "bốn") else w, t) for w, t in other]
        self.assertEqual(ct.diff_blocks(base, other), [(1, 4, 1, 4)])

    def test_has_term_uses_the_hotword_rule(self):
        self.assertTrue(ct.has_term(["cài", "postgresql"]))
        self.assertFalse(ct.has_term(["đau", "bay", "anh"]))


class TestSpots(unittest.TestCase):
    def test_key_says_which_transcript_each_letter_shows(self):
        spots, key = ct.build_spots(BASE, OTHER, n_terms=5, n_other=5, seed=3)
        self.assertEqual([key[s["id"]]["category"] for s in spots], ["term", "term", "other"])
        for spot in spots:
            item = key[spot["id"]]
            self.assertEqual({item["A"], item["B"]}, {"base", "other"})
            shown = {"base": re.sub(r"<[^>]+>", "", spot[item["A"] == "base" and "A" or "B"]),
                     "other": re.sub(r"<[^>]+>", "", spot[item["A"] == "other" and "A" or "B"])}
            if spot["id"] == spots[0]["id"]:
                self.assertIn("post web", shown["base"])
                self.assertIn("postgresql", shown["other"])

    def test_main_change_is_bold_and_nearby_small_changes_are_marked_too(self):
        tokens = ["a", "b", "c", "d", "e", "f", "g"]
        self.assertEqual(ct.render(tokens, 10, [(11, 12, True), (15, 15, False), (2, 3, False)]),
                         "a <mark>b</mark> c d e <mark class='minor gap'>∅</mark> f g")
        self.assertEqual(ct.render(["x", "<y>"], 0, [(0, 0, True)]), "<mark class='gap'>∅</mark> x &lt;y&gt;")

    def test_context_shows_other_differences_as_minor(self):
        base = _doc((0.0, 20.0, "một hai ba bốn năm sáu bảy tám chín mười mười_một mười_hai"))
        other = _doc((0.0, 20.0, "một hay ba bốn năm sáu bảy tám chính mười mười_một mười_hai"))
        spots, key = ct.build_spots(base, other, 5, 5, 0)
        first = spots[0]["A"]
        self.assertEqual(first.count("<mark>"), 1)
        self.assertEqual(first.count("<mark class='minor'>"), 1)

    def test_same_seed_same_page(self):
        self.assertEqual(ct.build_spots(BASE, OTHER, 5, 5, 7), ct.build_spots(BASE, OTHER, 5, 5, 7))

    def test_pick_evenly_spreads_over_the_list(self):
        import random

        picked = ct.pick_evenly(list(range(100)), 4, random.Random(0))
        self.assertEqual([p // 25 for p in picked], [0, 1, 2, 3])


class TestPageAndScore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = {"paths": {"data_dir": self.tmp.name}}
        vdir = Path(self.tmp.name) / "videos" / "v1"
        vdir.mkdir(parents=True)
        (vdir / "transcript.json").write_text(json.dumps(BASE), encoding="utf-8")
        (vdir / "transcript.hotwords.json").write_text(json.dumps(OTHER), encoding="utf-8")
        self.cuts = []
        self.out = Path(self.tmp.name) / "drafts" / "ab"

    def _make(self):
        return ct.make_page(self.cfg, "v1", "transcript.json", "transcript.hotwords.json", self.out, 5, 5, 0,
                            cut=lambda audio, start, end, out: self.cuts.append((audio.name, start, end, out.name)))

    def test_writes_page_clips_and_key_without_naming_the_transcripts(self):
        self.assertEqual(self._make(), {"term": 2, "other": 1})
        page = (self.out / "index.html").read_text(encoding="utf-8")
        for leak in ("transcript", "hotword", "PostgreSQL"):  # tên file, và chữ hoa đã bị bỏ
            self.assertNotIn(leak, page)
        self.assertIn('src="clips/s01.m4a"', page)
        self.assertEqual([c[3] for c in self.cuts], ["s01.m4a", "s02.m4a", "s03.m4a"])
        self.assertTrue(all(c[0] == "audio.wav" and c[1] < c[2] for c in self.cuts))
        key = json.loads((self.out / "key.json").read_text(encoding="utf-8"))
        self.assertEqual((key["base"], key["other"], key["page_id"]), ("transcript.json", "transcript.hotwords.json", "v1-ab"))

    def test_never_writes_into_an_existing_folder(self):
        self.out.mkdir(parents=True)
        with self.assertRaises(FileExistsError):
            self._make()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            ct.main(["page", "--video", "v1", "--other", "transcript.hotwords.json", "--out", str(self.out)])

    def test_score_unblinds_each_choice(self):
        self._make()
        key = json.loads((self.out / "key.json").read_text(encoding="utf-8"))
        spots = key["spots"]
        other_letter = {sid: ("A" if item["A"] == "other" else "B") for sid, item in spots.items()}
        labels = {"page_id": "v1-ab", "labels": {
            "s01": {"choice": other_letter["s01"]},
            "s02": {"choice": "unclear", f"inserted_{other_letter['s02']}": True},
            "s03": {"choice": "A" if other_letter["s03"] == "B" else "B"}}}
        result = ct.score(key, labels)
        self.assertEqual((result["term"]["other"], result["term"]["unclear"], result["term"]["inserted_other"]), (1, 1, 1))
        self.assertEqual(result["other"]["base"], 1)

    def test_score_refuses_labels_of_another_page(self):
        self._make()
        key = json.loads((self.out / "key.json").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            ct.score(key, {"page_id": "khác", "labels": {}})


if __name__ == "__main__":
    unittest.main()
