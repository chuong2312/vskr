"""Lập chỉ mục với chunk.mode: slide: đọc nhóm/trạng thái slide, quay về cách cũ khi thiếu dữ liệu."""
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_integration import FakeEmbedder
from vskr.config import load_config, video_dir
from vskr.retrieval import index as index_mod
from vskr.retrieval.index import chunk_signature, slide_files, slide_units
from vskr.util import write_json

GROUPS = {"groups": [
    {"id": 0, "start": 0, "end": 15, "state_ids": [0], "rep_id": 0, "frame_t": 5, "blank": False},
    {"id": 1, "start": 15, "end": 35, "state_ids": [1, 2], "rep_id": 2, "frame_t": 25, "blank": False},
    {"id": 2, "start": 35, "end": 60, "state_ids": [3], "rep_id": 3, "frame_t": 45, "blank": False},
]}
KINDS = {"source": {"groups": [[0, 0, 5], [1, 2, 25], [2, 3, 45]]}, "groups": [
    {"group_id": 0, "label": "slide"}, {"group_id": 1, "label": "terminal"}, {"group_id": 2, "label": "unknown"},
]}
STATES = {"states": [
    {"id": 0, "start": 0, "end": 15, "blank": False}, {"id": 1, "start": 15, "end": 22, "blank": False},
    {"id": 2, "start": 22, "end": 35, "blank": False}, {"id": 3, "start": 35, "end": 60, "blank": False},
]}


class TestSlideIndex(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cfg = load_config()
        self.cfg["paths"]["data_dir"] = str(self.tmp)
        self.cfg["chunk"]["min_chars"] = 5
        self.cfg["knowledge_graph"]["extract_relations"] = False
        self.v1 = video_dir(self.cfg, "v1")
        write_json(self.v1 / "meta.json", {"video_id": "v1", "title": "Bài 1", "duration": 60, "url": "u"})
        write_json(self.v1 / "transcript.json", {"segments": [
            {"start": 0, "end": 10, "text": "giới thiệu tiến trình trong hệ điều hành"},
            {"start": 20, "end": 30, "text": "lệnh fork tạo tiến trình con"},
            {"start": 40, "end": 50, "text": "lập lịch vòng tròn cho tiến trình"},
        ]})
        write_json(self.v1 / "scenes.json", {"scene_starts": [0]})
        write_json(self.v1 / "slide_groups.diff.json", GROUPS)
        write_json(self.v1 / "slide_kinds.diff.json", KINDS)
        write_json(self.v1 / "slide_states.diff.json", STATES)
        v2 = video_dir(self.cfg, "v2")
        write_json(v2 / "meta.json", {"video_id": "v2", "title": "Bài 2", "duration": 30, "url": "u"})
        write_json(v2 / "transcript.json", {"segments": [
            {"start": 0, "end": 20, "text": "bài hai nói về bộ nhớ ảo và phân trang"}]})

    def _build(self, **chunk):
        self.cfg["chunk"].update(chunk)
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            info = index_mod.build(self.cfg, FakeEmbedder())
        return info, index_mod.load(self.cfg), out.getvalue()

    def test_default_scene_mode_is_unchanged(self):
        self.assertEqual(self.cfg["chunk"]["mode"], "scene")  # models.yaml giữ cách cũ làm mặc định
        info, idx, _log = self._build()
        self.assertEqual(info["chunking"], {"v1": "scene", "v2": "window"})
        self.assertEqual([c["chunk_id"] for c in idx.chunks if c["video_id"] == "v1"], ["v1:scene:0000"])
        self.assertFalse(any("slide_id" in c for c in idx.chunks))

    def test_slide_groups_with_screen_kinds_and_fallback(self):
        info, idx, log = self._build(mode="slide", slide_unit="group", slide_method="diff")
        self.assertEqual(info["chunking"], {"v1": "slide", "v2": "window"})
        v1 = [c for c in idx.chunks if c["video_id"] == "v1"]
        self.assertEqual([c["slide_id"] for c in v1], ["v1:group:0000", "v1:group:0001", "v1:group:0002"])
        self.assertEqual([c.get("screen_kind") for c in v1], ["slide", "terminal", None])  # bỏ nhãn unknown
        self.assertIn("v1: chia theo 3 slide (group, diff) → 3 đoạn", log)
        self.assertIn("v2: chưa có slide_groups.diff.json; chia theo cảnh như cũ", log)
        scenes = {n["scene_id"] for n in idx.graph["nodes"] if n["kind"] == "video_scene"}
        self.assertIn("v1:group:0001", scenes)  # đồ thị vẫn có nút cho từng slide

    def test_raw_states(self):
        _info, idx, _log = self._build(mode="slide", slide_unit="state", slide_method="diff")
        v1 = [c["slide_id"] for c in idx.chunks if c["video_id"] == "v1"]
        self.assertEqual(v1, ["v1:state:0000", "v1:state:0001", "v1:state:0003"])  # trạng thái 2 không có lời

    def test_other_method_without_files_falls_back(self):
        info, _idx, log = self._build(mode="slide", slide_unit="group", slide_method="knn")
        self.assertEqual(info["chunking"], {"v1": "scene", "v2": "window"})
        self.assertIn("v1: chưa có slide_groups.knn.json", log)

    def test_screen_kinds_from_an_older_grouping_are_ignored(self):
        stale = dict(KINDS, source={"groups": [[0, 0, 5], [1, 1, 17], [2, 3, 45]]})
        write_json(self.v1 / "slide_kinds.diff.json", stale)
        _info, idx, log = self._build(mode="slide", slide_unit="group", slide_method="diff")
        self.assertFalse(any("screen_kind" in c for c in idx.chunks))
        self.assertIn("bỏ qua slide_kinds.diff.json", log)

    def test_only_blank_slides_fall_back(self):
        write_json(self.v1 / "slide_groups.diff.json", {"groups": [dict(GROUPS["groups"][0], blank=True)]})
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertIsNone(slide_units(self.v1, "diff", "group"))

    def test_invalid_settings_are_refused(self):
        for bad in ({"mode": "cảnh"}, {"mode": "slide", "slide_unit": "khung"}, {"mode": "slide", "slide_method": "x"},
                    {"mode": "slide", "slide_window_s": 10}):  # overlap_s là 10: cửa sổ trượt không tiến được
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self._build(**dict({"slide_unit": "group", "slide_method": "diff", "slide_window_s": 50}, **bad))

    def test_missing_slide_keys_are_named_before_any_video_is_read(self):
        del self.cfg["chunk"]["slide_window_s"]
        with self.assertRaisesRegex(ValueError, "chunk.slide_window_s"):
            self._build(mode="slide")
        self.assertFalse((self.tmp / "index").exists())

    def test_file_names_match_the_pipeline_steps(self):
        from vskr.pipeline.slide_change import METHODS, states_path
        from vskr.pipeline.slide_classify import kinds_path
        from vskr.pipeline.slide_ocr import groups_path

        for method in METHODS:
            self.assertEqual(slide_files(method), (states_path(self.v1, method).name, groups_path(self.v1, method).name,
                                                   kinds_path(self.v1, method).name))


class TestChunkSignature(unittest.TestCase):
    OLD = {"window_s": 50, "overlap_s": 10, "min_chars": 20}

    def test_index_built_before_the_mode_key_matches_scene_mode(self):
        new = dict(self.OLD, mode="scene", slide_method="diff", slide_unit="group", slide_window_s=50)
        self.assertEqual(chunk_signature(self.OLD), chunk_signature(new))
        self.assertEqual(chunk_signature(new), chunk_signature(dict(new, slide_method="knn")))  # không dùng khi chia theo cảnh

    def test_slide_settings_count_in_slide_mode(self):
        slide = dict(self.OLD, mode="slide", slide_method="diff", slide_unit="group", slide_window_s=50)
        self.assertNotEqual(chunk_signature(slide), chunk_signature(self.OLD))
        self.assertNotEqual(chunk_signature(slide), chunk_signature(dict(slide, slide_method="knn")))
        self.assertNotEqual(chunk_signature(slide), chunk_signature(dict(slide, slide_window_s=90)))


if __name__ == "__main__":
    unittest.main()
