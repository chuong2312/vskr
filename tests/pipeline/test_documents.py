"""Kiểm thử nạp tài liệu văn bản, PDF (PyMuPDF) và DOCX trong ``vskr.pipeline.documents``.

Gồm cả giới hạn đọc ``ingest.document_limits`` (SECURITY-REVIEW #8): DOCX kiểu bom giải nén, header ZIP khai sai
kích thước, PDF quá nhiều trang hoặc quá nhiều chữ.
"""
import io
import struct
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

from vskr.config import load_config
from vskr.pipeline.documents import (
    DocumentLimitError, LIMIT_KEYS, _check_docx, _extract, document_limits, ingest_document,
)


def _limits(**overrides):
    """Giới hạn của cấu hình thật, ghi đè vài khoá cho test."""
    limits = document_limits(load_config())
    limits.update(overrides)
    return limits


def _make_docx(path, text="Bài giảng PostgreSQL: tablespace và sao lưu"):
    from docx import Document

    doc = Document()
    doc.add_paragraph(text)
    doc.save(path)
    return path


def _make_pdf(path, pages=1, text="PostgreSQL tablespace and backup"):
    import pymupdf

    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"{text} {i + 1}")
    doc.save(path)
    doc.close()
    return path


class TestDocumentsPipeline(unittest.TestCase):
    def test_extract_pdf_uses_pymupdf_and_ingests_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = _make_pdf(root / "lecture.pdf")

            extracted = _extract(pdf_path, _limits())
            self.assertIn("PostgreSQL tablespace and backup", extracted)

            cfg = load_config()
            cfg["paths"]["data_dir"] = str(root / "data")
            meta = ingest_document(pdf_path, cfg, document_id="doc-pdf-test")
            self.assertEqual(meta["document_id"], "doc-pdf-test")
            self.assertEqual(meta["filename"], "lecture.pdf")
            sections = (root / "data" / "documents" / "doc-pdf-test" / "sections.json").read_text(encoding="utf-8")
            self.assertIn("PostgreSQL tablespace and backup", sections)

    def test_normal_docx_passes_the_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _make_docx(Path(tmp) / "bai-giang.docx")
            self.assertIn("tablespace và sao lưu", _extract(path, _limits()))


class TestDocumentLimits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_shipped_config_has_every_limit(self):
        limits = document_limits(load_config())
        self.assertEqual(set(limits), set(LIMIT_KEYS))
        self.assertTrue(all(value > 0 for value in limits.values()))

    def test_missing_key_is_named_and_nothing_is_written(self):
        cfg = load_config()
        cfg["paths"]["data_dir"] = str(self.root / "data")
        del cfg["ingest"]["document_limits"]["docx_max_entries"]
        src = self.root / "a.md"
        src.write_text("Đoạn một.", encoding="utf-8")
        with self.assertRaises(KeyError) as raised:
            ingest_document(src, cfg, document_id="doc1")
        self.assertIn("ingest.document_limits.docx_max_entries", str(raised.exception))
        del cfg["ingest"]["document_limits"]
        with self.assertRaises(KeyError) as raised:
            ingest_document(src, cfg, document_id="doc1")
        self.assertIn("ingest.document_limits", str(raised.exception))
        self.assertFalse((self.root / "data" / "documents").exists())

    def test_docx_with_too_many_entries_is_rejected(self):
        path = _make_docx(self.root / "nhieu-muc.docx")
        with zipfile.ZipFile(path, "a") as archive:
            for i in range(10):
                archive.writestr(f"customXml/vskr-them-{i}.xml", "<a/>")
        with zipfile.ZipFile(path) as archive:
            count = len(archive.infolist())
        with self.assertRaises(DocumentLimitError) as raised:
            _extract(path, _limits(docx_max_entries=count - 1))
        self.assertIn(f"{count} thành phần", str(raised.exception))
        self.assertIn("tách nhỏ", str(raised.exception))
        self.assertIn("tablespace", _extract(path, _limits(docx_max_entries=count)))  # đúng bằng giới hạn vẫn qua

    def test_docx_with_large_declared_size_is_rejected_before_reading(self):
        path = _make_docx(self.root / "anh-lon.docx")
        with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/media/image1.bin", b"\0" * (2 << 20))
        opened = []
        real_open = zipfile.ZipFile.open

        def spy_open(archive, name, *args, **kwargs):
            opened.append(name)
            return real_open(archive, name, *args, **kwargs)

        with mock.patch.object(zipfile.ZipFile, "open", spy_open):
            with self.assertRaises(DocumentLimitError) as raised:
                _check_docx(path, _limits(docx_max_member_bytes=1 << 20))
            self.assertIn("quá lớn sau giải nén", str(raised.exception))
            with self.assertRaises(DocumentLimitError):
                _check_docx(path, _limits(docx_max_total_bytes=1 << 20))
        self.assertEqual(opened, [])  # bị chặn từ kích thước khai báo, chưa giải nén byte nào

    def test_docx_whose_header_lies_about_size_is_rejected(self):
        """Header khai 1000 byte nhưng dữ liệu nén giải ra 20 MiB: không được lọt qua, không giải hết ra RAM."""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr("word/document.xml", b"A" * (20 << 20))
        raw = bytearray(buffer.getvalue())
        name = b"word/document.xml"
        # vá kích thước chưa nén của document.xml ở local header (+22) và ở central directory (+24)
        local = raw.rfind(b"PK\x03\x04", 0, raw.find(name))
        struct.pack_into("<I", raw, local + 22, 1000)
        central = raw.rfind(b"PK\x01\x02", 0, raw.find(name, raw.find(b"PK\x01\x02")))
        struct.pack_into("<I", raw, central + 24, 1000)
        path = self.root / "khai-sai.docx"
        path.write_bytes(bytes(raw))
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.getinfo("word/document.xml").file_size, 1000)
        with self.assertRaises(DocumentLimitError) as raised:
            _extract(path, _limits())
        self.assertIn("khai sai kích thước", str(raised.exception))

    def test_docx_member_that_cannot_be_read_is_reported_as_broken(self):
        """Thành phần mã hoá, nén kiểu lạ hay dữ liệu nén hỏng: người dùng thấy lời nhắc tệp hỏng, không phải câu
        lỗi chung."""
        path = _make_docx(self.root / "khong-doc-duoc.docx")
        for error in (RuntimeError("password required"), NotImplementedError("compression"), zlib.error("bad")):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(zipfile.ZipFile, "open", side_effect=error):
                    with self.assertRaises(DocumentLimitError) as raised:
                        _check_docx(path, _limits())
                self.assertIn("mật khẩu", str(raised.exception))

    def test_password_protected_word_file_gets_a_hint(self):
        """Word lưu tệp có mật khẩu dạng OLE chứ không phải ZIP: zipfile báo BadZipFile, người dùng được nhắc bỏ
        mật khẩu."""
        path = self.root / "co-mat-khau.docx"
        path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512)
        with self.assertRaises(DocumentLimitError) as raised:
            _extract(path, _limits())
        self.assertIn("mật khẩu", str(raised.exception))

    def test_streamed_read_stops_at_the_cap_even_if_the_stream_ignores_the_header(self):
        """Lớp chặn thứ hai: kể cả khi thư viện ZIP trả nhiều byte hơn khai báo, vòng đọc dừng ngay khi vượt."""
        path = _make_docx(self.root / "luong-vo-han.docx")
        reads = []

        class EndlessStream:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, size):
                reads.append(size)
                return b"\0" * size

        with mock.patch.object(zipfile.ZipFile, "open", lambda *_args, **_kwargs: EndlessStream()):
            with self.assertRaises(DocumentLimitError):
                _check_docx(path, _limits(docx_max_member_bytes=3 << 20))
        self.assertLessEqual(len(reads), 4)  # 4 khối 1 MiB là vượt 3 MiB, không đọc thêm

    def test_pdf_over_page_cap_is_rejected(self):
        path = _make_pdf(self.root / "giao-trinh.pdf", pages=3)
        with self.assertRaises(DocumentLimitError) as raised:
            _extract(path, _limits(max_pages=2))
        self.assertIn("3 trang", str(raised.exception))
        self.assertIn("giới hạn 2 trang", str(raised.exception))
        self.assertIn("PostgreSQL", _extract(path, _limits(max_pages=3)))  # đúng bằng giới hạn vẫn qua

    def test_text_cap_applies_to_pdf_and_plain_text(self):
        pdf = _make_pdf(self.root / "nhieu-chu.pdf", pages=2)
        with self.assertRaises(DocumentLimitError) as raised:
            _extract(pdf, _limits(max_text_chars=20))
        self.assertIn("ký tự chữ", str(raised.exception))
        note = self.root / "ghi-chu.txt"
        note.write_text("x" * 50, encoding="utf-8")
        with self.assertRaises(DocumentLimitError):
            _extract(note, _limits(max_text_chars=49))
        self.assertEqual(_extract(note, _limits(max_text_chars=50)), "x" * 50)

    def test_rejected_document_leaves_no_data_behind(self):
        cfg = load_config()
        cfg["paths"]["data_dir"] = str(self.root / "data")
        cfg["ingest"]["document_limits"]["max_pages"] = 1
        path = _make_pdf(self.root / "hai-trang.pdf", pages=2)
        with self.assertRaises(DocumentLimitError):
            ingest_document(path, cfg, document_id="doc-qua-lon")
        self.assertFalse((self.root / "data" / "documents" / "doc-qua-lon").exists())

    def test_error_message_has_no_path(self):
        path = _make_pdf(self.root / "bi-mat-ten-thu-muc.pdf", pages=2)
        with self.assertRaises(DocumentLimitError) as raised:
            _extract(path, _limits(max_pages=1))
        self.assertNotIn(str(self.root), str(raised.exception))
        self.assertNotIn("bi-mat-ten-thu-muc", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
