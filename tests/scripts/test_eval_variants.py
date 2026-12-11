"""scripts/eval/eval_variants.py: mỗi biến thể chỉ thấy đúng nguồn của nó và không đụng data/ thật."""
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest import mock
from pathlib import Path

from scripts.eval.eval_variants import RETRIEVAL_OVERRIDES, VARIANTS, apply_retrieval_overrides, apply_chunk_overrides, format_report, read_questions, run_variants
from tests.test_integration import FakeEmbedder
from vskr.config import load_config, video_dir
from vskr.util import write_json


def _snapshot(root):
    return sorted((str(p.relative_to(root)), p.stat().st_mtime_ns) for p in root.rglob("*"))


class TestEvalVariants(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cfg = load_config()
        self.cfg["paths"]["data_dir"] = str(self.tmp / "data")
        self.cfg["chunk"]["min_chars"] = 5
        vd = video_dir(self.cfg, "v1")
        write_json(vd / "meta.json", {"video_id": "v1", "title": "Bài 1", "duration": 300, "url": "u"})
        write_json(vd / "transcript.json", {"segments": [
            {"start": 0, "end": 40, "text": "hôm nay giảng về chỉ mục btree trong cơ sở dữ liệu"},
            {"start": 100, "end": 140, "text": "phần này nói về giao dịch và khóa bản ghi"},
            {"start": 200, "end": 240, "text": "cuối cùng là sao lưu và phục hồi dữ liệu"},
        ]})
        write_json(vd / "scenes.json", {"scene_starts": [0, 100, 200]})
        write_json(vd / "screen_text.json", [{"start": 110, "end": 130, "text": "WALSEGMENT", "type": "ocr"}])
        write_json(vd / "captions.json", [{"start": 210, "end": 210, "text": "SODOREPLICA", "type": "caption"}])
        (vd / "video.mp4").write_bytes(b"not copied")
        self.questions = [
            {"id": "sp", "type": "fact", "evidence": "spoken", "question": "btree",
             "relevant": [{"video_id": "v1", "start": 0, "end": 40}]},
            {"id": "sc", "type": "fact", "evidence": "screen", "question": "WALSEGMENT",
             "relevant": [{"video_id": "v1", "start": 100, "end": 140}]},
            {"id": "fg", "type": "fact", "evidence": "figure", "question": "SODOREPLICA",
             "relevant": [{"video_id": "v1", "start": 200, "end": 240}]},
        ]

    def _run(self, variants):
        before = _snapshot(self.tmp / "data")
        with redirect_stdout(StringIO()):
            results = run_variants(self.cfg, self.questions, variants, FakeEmbedder(), self.tmp / "work")
        self.assertEqual(_snapshot(self.tmp / "data"), before, "data/ thật không được thay đổi")
        self.assertFalse((self.tmp / "data" / "index").exists())
        return results

    def _top1(self, result, qid, mode="bm25"):
        detail = next(d for d in result["details"] if d["id"] == qid)
        return detail["methods"][mode]["mrr"]

    def test_each_variant_sees_only_its_sources(self):
        results = self._run(["transcript", "ocr", "ocr_vlm"])
        self.assertEqual(self._top1(results["transcript"], "sp"), 1.0)
        self.assertEqual(self._top1(results["transcript"], "sc"), 0.0)
        self.assertEqual(self._top1(results["ocr"], "sc"), 1.0)
        self.assertEqual(self._top1(results["ocr"], "fg"), 0.0)
        self.assertEqual(self._top1(results["ocr_vlm"], "fg"), 1.0)
        self.assertEqual(results["transcript"]["chunks_with_visual_text"], 0)
        self.assertEqual(results["ocr_vlm"]["chunks_with_visual_text"], 2)
        self.assertEqual(results["ocr"]["files_found"], {"screen_text.json": 1, "ocr_info.json": 0})
        self.assertFalse((self.tmp / "work" / "ocr" / "videos" / "v1" / "video.mp4").exists())
        self.assertEqual(set(results["ocr"]["summary"]), {"vector", "bm25", "hybrid", "graph", "hybrid_graph"})

    def test_variant_overrides_merge_into_the_configured_filter(self):
        chunk = {"window_s": 50, "screen_text_filter": {"enabled": True, "frequent_ratio": 0.3}}
        merged = apply_chunk_overrides(chunk, VARIANTS["ocr_vlm_persistent"][1])
        self.assertEqual(merged["screen_text_filter"], {"enabled": True, "frequent_ratio": 0.3, "persistent_ratio": 0.6})
        raw = apply_chunk_overrides(chunk, VARIANTS["ocr_raw"][1])
        self.assertFalse(raw["screen_text_filter"]["enabled"])
        self.assertEqual(chunk["screen_text_filter"], {"enabled": True, "frequent_ratio": 0.3}, "cấu hình gốc không bị sửa")

    def test_report_has_one_column_per_evidence_group(self):
        # Mốc thời gian nằm ngoài mọi chunk: báo cáo phải liệt kê câu này để người duyệt xem lại.
        self.questions.append({"id": "bad", "type": "fact", "question": "mốc sai",
                               "relevant": [{"video_id": "v1", "start": 900, "end": 910}]})
        report = format_report(self._run(["transcript", "ocr"]))
        self.assertIn("lời nói (1)", report)
        self.assertIn("màn hình (1)", report)
        self.assertIn("chưa gắn (1)", report)
        self.assertIn("tất cả (4)", report)
        never = report.split("Câu không chế độ")[1]
        self.assertIn("bad: mốc sai", never)
        self.assertNotIn("btree", never)

    def _write_slide_groups(self):
        groups = [{"id": i, "start": t, "end": t + 100, "state_ids": [i], "rep_id": i, "frame_t": t + 5, "blank": False}
                  for i, t in enumerate((0, 100, 200))]
        write_json(video_dir(self.cfg, "v1") / "slide_groups.diff.json", {"groups": groups})

    def test_slide_variants_change_only_the_chunking(self):
        self._write_slide_groups()
        out = StringIO()
        with redirect_stdout(out):
            results = run_variants(self.cfg, self.questions, ["ocr_vlm", "slide_group_diff", "slide_group_knn"],
                                   FakeEmbedder(), self.tmp / "work")
        slide = results["slide_group_diff"]
        self.assertEqual(slide["chunking"], {"slide": 1})
        self.assertEqual(results["ocr_vlm"]["chunking"], {"scene": 1})
        self.assertEqual(slide["files_found"]["slide_groups.diff.json"], 1)
        self.assertEqual(slide["chunks_with_visual_text"], results["ocr_vlm"]["chunks_with_visual_text"])
        for qid in ("sp", "sc", "fg"):
            self.assertEqual(self._top1(slide, qid), 1.0)
        self.assertEqual(slide["mean_chunk_s"], 40.0)
        # knn chưa có file nhóm: báo trước và vẫn chia theo cảnh.
        self.assertIn("chưa video nào có slide_groups.knn.json", out.getvalue())
        self.assertEqual(results["slide_group_knn"]["chunking"], {"scene": 1})
        report = format_report(results)
        self.assertIn("nhóm slide diff", report)
        self.assertIn("theo slide 1/1 video", report)
        self.assertIn("== hybrid (mặc định) ==", report)

    def test_code_variants_add_or_replace_screen_text(self):
        write_json(video_dir(self.cfg, "v1") / "code_text.diff.json", {"rows": [
            {"start": 100, "end": 140, "text": "CODEWORDQWEN", "type": "code", "lines": ["CODEWORDQWEN"]}]})
        self.questions.append({"id": "cd", "type": "fact", "evidence": "screen", "question": "CODEWORDQWEN",
                               "relevant": [{"video_id": "v1", "start": 100, "end": 140}]})
        results = self._run(["ocr_vlm", "ocr_vlm_code", "vlm_code"])
        self.assertEqual(self._top1(results["ocr_vlm"], "cd"), 0.0)
        self.assertEqual(self._top1(results["ocr_vlm_code"], "cd"), 1.0)
        self.assertEqual(self._top1(results["vlm_code"], "cd"), 1.0)
        self.assertEqual(self._top1(results["vlm_code"], "sc"), 0.0)  # bỏ EasyOCR: chữ chỉ có trong OCR không còn
        self.assertEqual(results["ocr_vlm_code"]["files_found"]["code_text.diff.json"], 1)

    def test_base_variant_never_reranks_even_when_config_enables_it(self):
        # models.yaml có thể bật xếp hạng lại cho người học; biến thể gốc vẫn phải là mốc không xếp hạng lại.
        self.cfg["retrieval"]["rerank"]["enabled"] = True
        with mock.patch("vskr.retrieval.retriever.shared_reranker", side_effect=AssertionError("không được nạp")) as shared:
            results = self._run(["transcript"])
        shared.assert_not_called()
        self.assertEqual(self._top1(results["transcript"], "sp"), 1.0)

    def test_rerank_variant_only_overrides_retrieval_and_keeps_the_index_sources(self):
        self.assertEqual(VARIANTS["ocr_vlm_rerank"], VARIANTS["ocr_vlm"])
        merged = apply_retrieval_overrides(self.cfg["retrieval"], RETRIEVAL_OVERRIDES["ocr_vlm_rerank"])
        self.assertTrue(merged["rerank"]["enabled"])
        self.assertEqual(merged["rerank"]["revision"], self.cfg["retrieval"]["rerank"]["revision"])
        self.assertNotIn("ocr_vlm", RETRIEVAL_OVERRIDES)

    def test_slide_variants_cover_every_detection_method(self):
        from vskr.pipeline.slide_change import METHODS

        names = [name for name in VARIANTS if name.startswith("slide_")]
        self.assertEqual({name.rsplit("_", 1)[1] for name in names}, set(METHODS))
        self.assertEqual(len(names), 2 * len(METHODS))  # nhóm và trạng thái cho mỗi cách dò

    def test_alternate_transcript_replaces_the_used_one_only_in_the_temporary_index(self):
        vd = video_dir(self.cfg, "v1")
        write_json(vd / "transcript.hotwords.json", {"segments": [
            {"start": 0, "end": 40, "text": "hôm nay giảng về PostgreSQL"},
            {"start": 100, "end": 140, "text": "phần này nói về giao dịch và khóa bản ghi"},
        ]})
        write_json(video_dir(self.cfg, "v2") / "meta.json", {"video_id": "v2", "title": "Bài 2", "duration": 60, "url": "u"})
        write_json(video_dir(self.cfg, "v2") / "transcript.json", {"segments": [
            {"start": 0, "end": 40, "text": "video thứ hai chưa có bản chép lời thử nào"}]})
        self.questions.append({"id": "pg", "type": "fact", "evidence": "spoken", "question": "PostgreSQL",
                               "relevant": [{"video_id": "v1", "start": 0, "end": 40}]})
        before = _snapshot(self.tmp / "data")
        out = StringIO()
        with redirect_stdout(out):
            results = run_variants(self.cfg, self.questions, ["transcript"], FakeEmbedder(), self.tmp / "work",
                                   transcripts=("transcript.json", "transcript.hotwords.json"))
        self.assertEqual(_snapshot(self.tmp / "data"), before, "data/ thật không được thay đổi")
        self.assertEqual(list(results), ["transcript", "transcript@hotwords"])
        base, alt = results["transcript"], results["transcript@hotwords"]
        self.assertEqual(self._top1(base, "pg"), 0.0)
        self.assertEqual(self._top1(alt, "pg"), 1.0)
        self.assertEqual(self._top1(alt, "sp"), 0.0)  # câu "btree" chỉ có trong bản đang dùng
        self.assertEqual(alt["files_found"], {"transcript.hotwords.json": 1})
        self.assertEqual(base["files_found"], {})
        self.assertEqual(alt["label"], "chỉ transcript @hotwords")
        staged = json.loads((self.tmp / "work" / "transcript@hotwords" / "videos" / "v2" / "transcript.json")
                            .read_text(encoding="utf-8"))
        self.assertIn("video thứ hai", staged["segments"][0]["text"])  # video không có bản thử giữ bản đang dùng
        self.assertIn("chỉ transcript @hotwords", format_report(results))

    def test_alternate_transcript_missing_everywhere_is_reported(self):
        out = StringIO()
        with redirect_stdout(out):
            run_variants(self.cfg, self.questions, ["transcript"], FakeEmbedder(), self.tmp / "work",
                         transcripts=("transcript.khong-co.json",))
        self.assertIn("chưa video nào có transcript.khong-co.json", out.getvalue())

    def test_only_the_trial_transcript_gives_only_its_key(self):
        write_json(video_dir(self.cfg, "v1") / "transcript.hotwords.json",
                   {"segments": [{"start": 0, "end": 40, "text": "hôm nay giảng về PostgreSQL"}]})
        results = self._run_with(("transcript.hotwords.json",))
        self.assertEqual(list(results), ["transcript@hotwords"])

    def _run_with(self, transcripts):
        with redirect_stdout(StringIO()):
            return run_variants(self.cfg, self.questions, ["transcript"], FakeEmbedder(), self.tmp / "work",
                                transcripts=transcripts)

    def test_parse_transcripts_dedupes_and_rejects_bad_names(self):
        from scripts.eval.eval_variants import parse_transcripts

        self.assertEqual(parse_transcripts("transcript.json, transcript.a.json,transcript.json"),
                         ["transcript.json", "transcript.a.json"])
        for text in ("", " , ", "../meta.json", "meta.json", "transcript.a.b.json", "transcript.hotwords"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "không hợp lệ"):
                parse_transcripts(text)

    def _main(self, *extra):
        import sys
        from contextlib import redirect_stderr
        from unittest import mock

        from scripts.eval import eval_variants

        (self.tmp / "q.jsonl").write_text(json.dumps(self.questions[0]) + "\n", encoding="utf-8")
        argv = ["eval_variants.py", "--questions", str(self.tmp / "q.jsonl"), *extra]
        with mock.patch.object(sys, "argv", argv), redirect_stderr(StringIO()) as err, \
                mock.patch.dict("os.environ", {"VSKR__PATHS__DATA_DIR": str(self.tmp / "data")}), \
                mock.patch.object(eval_variants, "run_variants") as run, self.assertRaises(SystemExit):
            eval_variants.main()
        run.assert_not_called()
        return err.getvalue()

    def test_cli_rejects_a_transcript_name_outside_the_video_folder(self):
        for name in ("../meta.json", "meta.json", "transcript.a.b.json", "transcript.hotwords"):
            with self.subTest(name=name):
                self.assertIn("Tên bản chép lời không hợp lệ", self._main("--transcripts", name))

    def test_cli_stops_before_building_when_a_trial_transcript_is_broken(self):
        (video_dir(self.cfg, "v1") / "transcript.hotwords.json").write_text("{", encoding="utf-8")
        err = self._main("--transcripts", "transcript.json,transcript.hotwords.json", "--out", str(self.tmp / "o.json"))
        self.assertIn("v1/transcript.hotwords.json hỏng", err)

    def test_cli_needs_out_for_a_trial_transcript(self):
        write_json(video_dir(self.cfg, "v1") / "transcript.hotwords.json", {"segments": []})
        self.assertIn("cần --out", self._main("--transcripts", "transcript.json,transcript.hotwords.json"))

    def test_read_questions_validates_and_rejects_duplicates(self):
        path = self.tmp / "q.jsonl"
        path.write_text("\n".join(json.dumps({**q, "answer": "bỏ qua"}) for q in self.questions) + "\n",
                        encoding="utf-8")
        self.assertEqual([q["id"] for q in read_questions(path)], ["sp", "sc", "fg"])
        self.assertNotIn("answer", read_questions(path)[0])
        path.write_text(json.dumps(self.questions[0]) + "\n" + json.dumps(self.questions[0]) + "\n",
                        encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "trùng id"):
            read_questions(path)


if __name__ == "__main__":
    unittest.main()
