"""Kiểm thử nạp tài liệu văn bản và PDF bằng PyMuPDF trong ``vskr.pipeline.documents``."""
import tempfile
import unittest
from pathlib import Path

from vskr.config import load_config
from vskr.pipeline.documents import _extract, ingest_document


class TestDocumentsPipeline(unittest.TestCase):
    def test_extract_pdf_uses_pymupdf_and_ingests_sections(self):
        import pymupdf

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / "lecture.pdf"
            doc = pymupdf.open()
            page = doc.new_page()
            page.insert_text((72, 72), "PostgreSQL tablespace and backup")
            doc.save(pdf_path)
            doc.close()

            extracted = _extract(pdf_path)
            self.assertIn("PostgreSQL tablespace and backup", extracted)

            cfg = load_config()
            cfg["paths"]["data_dir"] = str(root / "data")
            meta = ingest_document(pdf_path, cfg, document_id="doc-pdf-test")
            self.assertEqual(meta["document_id"], "doc-pdf-test")
            self.assertEqual(meta["filename"], "lecture.pdf")
            sections = (root / "data" / "documents" / "doc-pdf-test" / "sections.json").read_text(encoding="utf-8")
            self.assertIn("PostgreSQL tablespace and backup", sections)


if __name__ == "__main__":
    unittest.main()
