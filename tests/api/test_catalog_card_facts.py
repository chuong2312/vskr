"""Thông tin cho thẻ ở trang Thư viện của người học: số chương của video và loại file của tài liệu.

Có cả trường hợp ngược: video chưa có chương hoặc ``chapters.json`` hỏng thì là 0 chương (thư viện và khung video
không lỗi theo, cảnh báo chỉ ghi một lần dù catalog đọc lại mỗi lần mở Thư viện), tài liệu không có tên file hoặc có
đuôi lạ (dài, có dấu cách) thì không có loại file.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from vskr.api import app, handlers

from tests.asgi_client import ASGITestClient


class TestCatalogCardFacts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.env = mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": self.temp.name})
        self.env.start()
        meta, chunks = {}, []
        for video_id, chapters in (("co-chuong", [{"start": 0, "title": "Mở đầu"}, {"start": 60, "title": "Khoá ngoại"},
                                                  {"start": "hỏng", "title": "x"}]),
                                   ("chua-chuong", None), ("file-hong", "{không phải json")):
            vdir = root / "videos" / video_id
            vdir.mkdir(parents=True)
            video = {"video_id": video_id, "title": video_id, "source_type": "url", "visibility": "public"}
            (vdir / "meta.json").write_text(json.dumps(video), encoding="utf-8")
            if isinstance(chapters, list):
                (vdir / "chapters.json").write_text(json.dumps({"chapters": chapters}), encoding="utf-8")
            elif isinstance(chapters, str):
                (vdir / "chapters.json").write_text(chapters, encoding="utf-8")
            meta[video_id] = video
            chunks.append({"video_id": video_id, "owner_id": None})
        for document_id, filename in (("d-pdf", "de-cuong.pdf"), ("d-docx", "Ghi.Chu.docx"), ("d-khong", None),
                                      ("d-md", "readme.md"), ("d-dai", "ghi-chu.một-đuôi-rất-dài"), ("d-cach", "bao cao.p df")):
            ddir = root / "documents" / document_id
            ddir.mkdir(parents=True)
            document = {"document_id": document_id, "title": document_id, "visibility": "public"}
            if filename:
                document["filename"] = filename
            (ddir / "meta.json").write_text(json.dumps(document), encoding="utf-8")
            (ddir / "sections.json").write_text(json.dumps({"chunks": [{"section": 1, "text": "a"}, {"section": 2, "text": "b"}]}),
                                                encoding="utf-8")
            chunks.append({"document_id": document_id, "owner_id": None})
        service = SimpleNamespace(meta=meta, document_meta={}, index=SimpleNamespace(chunks=chunks))
        self.state = mock.patch.dict(handlers.runtime.state, {"service": service})
        self.state.start()

    def tearDown(self):
        self.state.stop()
        self.env.stop()
        self.temp.cleanup()

    def catalog(self):
        with ASGITestClient(app, authenticated_learner=False) as client:
            response = client.get("/api/catalog?scope=public")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_videos_carry_their_chapter_count(self):
        counts = {video["video_id"]: video["chapter_count"] for video in self.catalog()["videos"]}
        self.assertEqual(counts, {"co-chuong": 2, "chua-chuong": 0, "file-hong": 0})

    def test_documents_carry_file_type_and_sections(self):
        facts = {doc["document_id"]: (doc["file_type"], doc["sections"]) for doc in self.catalog()["documents"]}
        self.assertEqual(facts, {"d-pdf": ("PDF", 2), "d-docx": ("DOCX", 2), "d-khong": (None, 2), "d-md": ("MD", 2),
                                 "d-dai": (None, 2), "d-cach": (None, 2)})

    def test_broken_chapters_file_is_reported_once(self):
        with self.assertLogs(level="WARNING") as logs:
            self.catalog()
            self.catalog()
        broken = [line for line in logs.output if "file-hong" in line]
        self.assertEqual(len(broken), 1, logs.output)

    def test_broken_chapters_file_does_not_break_the_video_outline(self):
        with ASGITestClient(app, authenticated_learner=False) as client, self.assertLogs(level="WARNING"):
            response = client.get("/api/videos/file-hong/outline")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["chapters"], [])


if __name__ == "__main__":
    unittest.main()
