"""Kiểm thử tính năng giảm lặp thuật ngữ: extract_mmr, bm25_subtokens, collapse_repeats và tương thích chỉ mục."""
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from scripts.eval.eval_variants import run_variants
from tests.test_integration import FakeEmbedder
from vskr import qa
from vskr.config import load_config, video_dir
from vskr.retrieval import index as index_mod
from vskr.retrieval.bm25 import BM25, tokenize
from vskr.retrieval.chunker import make_chunks, make_scene_chunks, make_slide_chunks
from vskr.retrieval.retriever import Retriever
from vskr.retrieval.screen_filter import DEFAULTS as FILTER_DEFAULTS, collapse_repeated_ngrams, filter_screen_text
from vskr.util import write_json


class TestExtractMMR(unittest.TestCase):
    """Đóng gói ngữ cảnh extract_mmr: cắt mục OCR dài và giảm lặp dòng console bằng MMR."""

    def test_modes_and_config_defaults(self):
        self.assertEqual(qa.CONTEXT_PACKING_MODES, ("extract", "extract_mmr", "prefix"))
        cfg = load_config()
        self.assertEqual(cfg["llm"]["context_packing"], "extract")
        self.assertFalse(cfg["retrieval"]["bm25_subtokens"])
        self.assertFalse(cfg["chunk"]["screen_text_filter"]["collapse_repeats"])
        self.assertFalse(FILTER_DEFAULTS["collapse_repeats"])

    def test_pgt05_like_repeated_console_keeps_speech_explanation(self):
        # Kịch bản giống pgt-05 đoạn #130: các bản console lặp gần hệt nhau chứa đủ từ hiếm (psql, h, d, u)
        # còn lời giảng giải thích chữ h và tham số ở đầu đoạn.
        speech = (
            "trong thư mục bin chứa file thực thi của database dùng lệnh psql để kết nối "
            "chữ h là tham số địa chỉ IP server localhost hoặc máy chủ từ xa cần kết nối tới"
        )
        console_a = "Microsoft Windows Version 10.0.19042.662 All rights reserved C Users wecommit cd E postgres bin E postgres bin psql.exe -h localhost -d wecommit -U postgres waiting for user command now ok"
        console_b = "Microsoft Windows Version 10.0.19042.662 All rights reserved C Users wecommit cd E postgres bin E postgres bin psql.exe -h localhost -d wecommit -U postgres waiting for user command now _"
        console_c = "Microsoft Windows Version 10.0.19042.662 All rights reserved C Users wecommit cd E postgres bin E postgres bin psql.exe -h localhost -d wecommit -U postgres waiting for user command now 2"
        vlm = "Trong hình ảnh này có một cửa sổ Command Prompt đang mở trên máy tính Windows hiển thị màn hình kết nối cơ sở dữ liệu PostgreSQL ở chế độ"
        text = speech + "\n[Trên màn hình] " + vlm + " | " + " | ".join([console_a, console_b, console_c])
        q_terms = set(tokenize("Trong lệnh psql, các tham số -h, -d và -U có nghĩa là gì?"))
        weights = {"psql": 5.0, "h": 4.5, "d": 4.5, "u": 4.5, "tham": 3.0, "số": 2.5, "lệnh": 4.0}

        old_body, _ = qa._extract_relevant(text, q_terms, weights, 460, mmr=False)
        mmr_body, shortened = qa._extract_relevant(text, q_terms, weights, 460, mmr=True)

        self.assertTrue(shortened)
        self.assertNotIn("địa chỉ IP server", old_body)
        self.assertIn("địa chỉ IP server", mmr_body)
        self.assertIn("psql.exe", mmr_body)

    def test_pgt11_like_long_single_ocr_item_is_split_and_kept(self):
        # Kịch bản giống pgt-11 đoạn #56: một mục đơn lẻ trong [Trên màn hình] dài >100 từ chứa câu lệnh SQL.
        speech = "Đoạn này giảng viên tạo bảng mới rồi kiểm tra lại trong hệ thống " * 4
        long_ocr = " ".join(
            ["Menu File Object Tools Help Dashboard Properties SQL Statistics Dependencies"] * 6
            + ["create table wecommit_test id int tablespace wecommit_data select from pg_tables"]
            + ["Schema Public Trigger Functions Views Tablespaces pg_default pg_global"] * 6
        )
        self.assertGreater(len(long_ocr.split()), 100)
        text = f"{speech}\n[Trên màn hình] {long_ocr} | TRANQUOCHUY.WECOMMIT"
        q_terms = set(tokenize("Câu lệnh CREATE TABLE thêm tablespace nào?"))
        weights = {"create": 4.0, "table": 3.5, "tablespace": 5.0}

        old_body, _ = qa._extract_relevant(text, q_terms, weights, 420, mmr=False)
        mmr_body, shortened = qa._extract_relevant(text, q_terms, weights, 420, mmr=True)

        self.assertTrue(shortened)
        self.assertNotIn("wecommit_data", old_body)
        self.assertIn("TRANQUOCHUY.WECOMMIT", old_body)
        self.assertIn("wecommit_data", mmr_body)
        self.assertIn("create table wecommit_test", mmr_body)

    def test_mmr_with_zero_relevance_still_prefers_diverse_pieces(self):
        p1 = " ".join(["mẫu nội dung một nói về bảng dữ liệu hệ thống"] * 3)
        p2 = " ".join(["mẫu nội dung một nói về bảng dữ liệu hệ thống lặp"] * 3)
        p3 = " ".join(["phần giải thích hoàn toàn khác về cấu trúc thư mục và chỉ mục"] * 3)
        text = "[Trên màn hình] " + " | ".join([p1, p1, p2, p3])
        body, shortened = qa._extract_relevant(text, set(), {}, 340, mmr=True)
        self.assertTrue(shortened)
        self.assertIn("mẫu nội dung một", body)
        self.assertIn("cấu trúc thư mục", body)

    def test_answer_question_supports_extract_mmr_from_config(self):
        long_ocr = " ".join(["Menu File"] * 30 + ["create table demo tablespace fast_ssd"] + ["Footer"] * 30)
        hits = [{"chunk": {"text": "giảng bài " * 120 + "\n[Trên màn hình] " + long_ocr + " | WATERMARK"}}
                for _ in range(5)]
        captured = {}

        def fake_call(_lcfg, messages):
            captured["user"] = messages[1]["content"]
            return "Thêm TABLESPACE fast_ssd [1]."

        with mock.patch.object(qa, "call_ollama", side_effect=fake_call):
            out = qa.answer_question("Câu lệnh thêm tablespace nào?", hits,
                                     {"num_ctx": 2048, "context_packing": "extract_mmr"})
        self.assertTrue(out["found"])
        self.assertIn("fast_ssd", captured["user"])


class TestBM25Subtokens(unittest.TestCase):
    """Tách thêm subtoken cho định danh kỹ thuật khi retrieval.bm25_subtokens=true."""

    def test_tokenize_subtokens_preserves_original_and_avoids_redundant_duplicates(self):
        self.assertEqual(tokenize("pgAdmin4 wecommit_dev"), ["pgadmin4", "wecommit_dev"])
        self.assertEqual(tokenize("pgAdmin4", subtokens=True), ["pgadmin4", "pgadmin", "4"])
        self.assertEqual(tokenize("wecommit_dev", subtokens=True), ["wecommit_dev", "wecommit", "dev"])
        self.assertEqual(tokenize("UTF8 v1_2a", subtokens=True), ["utf8", "utf", "8", "v1_2a", "v", "1", "2", "a"])
        # Từ thường không có "_" hay ranh giới chữ-số không bị nhân đôi.
        self.assertEqual(tokenize("biến số 123", subtokens=True), ["biến", "số", "123"])

    def test_index_and_retriever_respect_bm25_subtokens_in_search_and_search_time(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        cfg = load_config()
        cfg["paths"]["data_dir"] = str(tmp)
        cfg["chunk"]["min_chars"] = 5
        cfg["knowledge_graph"]["extract_relations"] = False
        vd = video_dir(cfg, "v1")
        write_json(vd / "meta.json", {"video_id": "v1", "title": "PG", "duration": 100, "url": "u"})
        write_json(vd / "transcript.json", {"segments": [
            {"start": 0, "end": 30, "text": "giới thiệu công cụ pgAdmin4 và bảng wecommit_dev"},
            {"start": 40, "end": 70, "text": "nói về sao lưu và phục hồi cơ sở dữ liệu"},
        ]})
        write_json(vd / "scenes.json", {"scene_starts": [0, 40]})
        with redirect_stdout(io.StringIO()):
            index_mod.build(cfg, FakeEmbedder())

        cfg_off = json.loads(json.dumps(cfg))
        cfg_off["retrieval"]["bm25_subtokens"] = False
        idx_off = index_mod.load(cfg_off)
        ret_off = Retriever(idx_off, FakeEmbedder(), cfg_off["retrieval"])
        self.assertEqual(ret_off.search("pgAdmin", mode="bm25", top_k=5, rerank=False), [])

        cfg_on = json.loads(json.dumps(cfg))
        cfg_on["retrieval"]["bm25_subtokens"] = True
        idx_on = index_mod.load(cfg_on)
        ret_on = Retriever(idx_on, FakeEmbedder(), cfg_on["retrieval"])
        bm25_hits = ret_on.search("pgAdmin", mode="bm25", top_k=5, rerank=False)
        self.assertEqual(len(bm25_hits), 1)
        self.assertIn("pgAdmin4", bm25_hits[0]["chunk"]["text"])
        hyb_hits = ret_on.search("wecommit", mode="hybrid", top_k=5, rerank=False)
        self.assertIn("wecommit_dev", hyb_hits[0]["chunk"]["text"])
        time_hits = ret_on.search_time("pgAdmin", "v1", 50.0, top_k=2)
        self.assertEqual(len(time_hits), 2)
        self.assertTrue(any("pgAdmin4" in h["chunk"]["text"] for h in time_hits))


class TestCollapseRepeats(unittest.TestCase):
    """Lọc lặp n-gram vòng cho chữ VLM/code_text và giữ nguyên chữ hợp lệ cũng như tương thích chunk_signature."""

    def test_collapse_repeated_ngrams_handles_loops_and_preserves_valid_short_repeats(self):
        aa = "pgAdmin4 Object Explorer " + " ".join(["Aa"] * 5) + " Save As"
        self.assertEqual(collapse_repeated_ngrams(aa), "pgAdmin4 Object Explorer Aa Save As")

        vlm = "Sơ đồ gồm quản lý dữ liệu, " + " ".join(["quản lý các đối tượng trong database,"] * 5)
        collapsed = collapse_repeated_ngrams(vlm)
        self.assertEqual(collapsed.count("quản lý các đối tượng trong database,"), 1)
        self.assertIn("Sơ đồ gồm quản lý dữ liệu,", collapsed)

        # Phép thử P3: các chuỗi CSS, từ láy tiếng Việt và dãy số hợp lệ phải giữ nguyên 100%.
        for valid in (
            "margin: 0 0 0 0;",
            "Dữ liệu được nạp dần dần vào bộ đệm",
            "Kết quả: 1 1 2 3 5 8",
            "Dòng 1 giữ nguyên.\nDòng 2   cũng   giữ nguyên.",
        ):
            self.assertEqual(collapse_repeated_ngrams(valid), valid)

        # Lặp vòng số hoặc ký hiệu hàng chục lần của VLM vẫn được gộp.
        self.assertEqual(collapse_repeated_ngrams("0 " * 20), "0")
        self.assertEqual(collapse_repeated_ngrams("| " * 20), "|")

    def test_filter_screen_text_and_chunkers_apply_collapse_repeats_only_to_code_and_caption(self):
        ocr_row = {"text": "Slide " + " ".join(["Aa"] * 10), "start": 10.0, "end": 20.0, "type": "ocr"}
        code_row = {"text": "Header " + " ".join(["Aa"] * 10), "start": 10.0, "end": 20.0, "type": "code"}
        kept_off, _ = filter_screen_text([ocr_row, code_row], [10.0], 720, {"collapse_repeats": False})
        kept_on, _ = filter_screen_text([ocr_row, code_row], [10.0], 720, {"collapse_repeats": True})
        self.assertEqual(kept_off[1]["text"], code_row["text"])
        # Dòng OCR của slide không bị gộp; dòng code/VLM được gộp.
        self.assertEqual(kept_on[0]["text"], ocr_row["text"])
        self.assertEqual(kept_on[1]["text"], "Header Aa")
        self.assertIn("Aa Aa", code_row["text"])  # không sửa dict đầu vào

        segs = [{"start": 0, "end": 25, "text": "nội dung bài giảng cơ sở dữ liệu"}]
        extras = [
            {"start": 4, "end": 9, "text": "Slide " + " ".join(["Bb"] * 6), "type": "ocr"},
            {"start": 5, "end": 10, "text": "VLM " + " ".join(["lặp cụm từ"] * 4), "type": "caption"},
            {"start": 6, "end": 12, "text": "Code " + " ".join(["Aa"] * 15), "type": "code"},
        ]
        ch_off = make_chunks("v", segs, min_chars=5, extras=extras, collapse_repeats=False)
        ch_on = make_chunks("v", segs, min_chars=5, extras=extras, collapse_repeats=True)
        self.assertEqual(ch_off[0]["text"].count("Aa"), 15)
        self.assertEqual(ch_on[0]["text"].count("Bb"), 6)  # chữ slide OCR giữ nguyên
        self.assertEqual(ch_on[0]["text"].count("Aa"), 1)
        self.assertEqual(ch_on[0]["text"].count("lặp cụm từ"), 1)

        scene_ch = make_scene_chunks("v", segs, [0.0], min_chars=5, extras=extras, collapse_repeats=True)
        slide_ch = make_slide_chunks("v", segs, [{"id": 0, "start": 0.0, "blank": False}],
                                     min_chars=5, extras=extras, collapse_repeats=True)
        self.assertEqual(scene_ch[0]["text"].count("Aa"), 1)
        self.assertEqual(slide_ch[0]["text"].count("Aa"), 1)

    def test_chunk_signature_keeps_compatibility_with_legacy_218_index_info(self):
        legacy_chunk = {
            "window_s": 50,
            "overlap_s": 10,
            "min_chars": 20,
            "mode": "scene",
            "slide_method": "diff",
            "slide_unit": "group",
            "slide_window_s": 50,
            "use_code_text": True,
            "code_text_method": "diff",
            "code_text_replaces_ocr": True,
            "use_screen_text": True,
            "screen_text_filter": {
                "enabled": True,
                "frequent_ratio": 0.3,
                "frequent_share": 0.6,
                "top_band": 0.25,
                "bottom_band": 0.1,
                "min_frames": 20,
                "drop_long_numbers": True,
            },
        }
        cfg = load_config()
        cfg["chunk"]["contextual"] = False  # bật contextual (2026-12-13) thì phải dựng lại chỉ mục, nên kiểm ở trạng thái tắt
        self.assertEqual(index_mod.chunk_signature(legacy_chunk), index_mod.chunk_signature(cfg["chunk"]))
        cfg_on = json.loads(json.dumps(cfg["chunk"]))
        cfg_on["screen_text_filter"]["collapse_repeats"] = True
        self.assertNotEqual(index_mod.chunk_signature(legacy_chunk), index_mod.chunk_signature(cfg_on))
        self.assertFalse(legacy_chunk["screen_text_filter"].get("collapse_repeats", False))

    def test_eval_variants_supports_subtokens_and_collapse_variants(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        cfg = load_config()
        cfg["paths"]["data_dir"] = str(tmp / "data")
        cfg["chunk"]["min_chars"] = 5
        vd = video_dir(cfg, "v1")
        write_json(vd / "meta.json", {"video_id": "v1", "title": "PG", "duration": 60, "url": "u"})
        write_json(vd / "transcript.json", {"segments": [
            {"start": 0, "end": 30, "text": "hướng dẫn sao lưu bằng pgAdmin4 trong bài"},
            {"start": 35, "end": 55, "text": "nội dung khác về bảng"},
        ]})
        write_json(vd / "scenes.json", {"scene_starts": [0, 35]})
        write_json(vd / "captions.json", [{"start": 5, "end": 5, "text": "Sơ đồ " + " ".join(["Aa"] * 20), "type": "caption"}])
        questions = [{"id": "q1", "type": "fact", "evidence": "spoken", "question": "pgAdmin",
                      "relevant": [{"video_id": "v1", "start": 0, "end": 30}]}]
        with redirect_stdout(io.StringIO()):
            res = run_variants(cfg, questions, ["ocr_code_route", "ocr_code_route_subtokens_collapse"],
                               FakeEmbedder(), tmp / "work")
        self.assertEqual(res["ocr_code_route"]["summary"]["bm25"]["all"]["recall_at_5"], 0.0)
        self.assertEqual(res["ocr_code_route_subtokens_collapse"]["summary"]["bm25"]["all"]["recall_at_5"], 1.0)


if __name__ == "__main__":
    unittest.main()
