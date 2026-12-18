"""Nạp tài liệu bài giảng (TXT, Markdown, RST, PDF, DOCX) thành các mục tìm kiếm được.

Mỗi tài liệu nằm trong ``<data_dir>/documents/<id>/`` kèm ``meta.json``; khi lập chỉ mục, các mục
được nối vào đồ thị tri thức cùng với video.
"""
import re
import uuid
import zipfile
import zlib
from pathlib import Path

from ..config import data_dir
from ..util import read_json, write_json

LIMIT_KEYS = ("max_pages", "max_text_chars", "docx_max_entries", "docx_max_member_bytes", "docx_max_total_bytes")
_READ_BLOCK = 1 << 20  # đọc thử từng khối 1 MiB khi đếm byte thật sau giải nén


class DocumentLimitError(ValueError):
    """Tài liệu vượt giới hạn đọc trong ``ingest.document_limits`` hoặc là tệp ZIP hỏng/khai sai kích thước.

    Thông báo tiếng Việt, không chứa đường dẫn, nên được hiện thẳng cho người dùng (họ tự sửa được: tách nhỏ tệp).
    """


def document_limits(cfg):
    """Giới hạn đọc tài liệu trong ``ingest.document_limits``; thiếu mục hoặc khoá nào thì báo đúng tên khoá đó."""
    section = (cfg.get("ingest") or {}).get("document_limits")
    if not isinstance(section, dict):
        raise KeyError("configs/models.yaml thiếu mục ingest.document_limits")
    for key in LIMIT_KEYS:
        if key not in section:
            raise KeyError(f"configs/models.yaml thiếu khoá ingest.document_limits.{key}")
    return {key: int(section[key]) for key in LIMIT_KEYS}


def _check_docx(path, limits):
    """Chặn DOCX kiểu "bom giải nén" trước khi python-docx mở (DOCX là tệp ZIP).

    Kiểm số thành phần, kích thước khai báo, rồi đọc thật từng thành phần theo khối và dừng ngay khi vượt, vì
    header ZIP có thể khai sai kích thước. zipfile của CPython vốn dừng ở kích thước khai báo và báo sai CRC; lỗi
    đó cũng bị coi là tệp hỏng. Vòng đọc có giới hạn là lớp chặn thứ hai, không phụ thuộc hành vi đó.
    """
    max_entries, max_member = limits["docx_max_entries"], limits["docx_max_member_bytes"]
    max_total = limits["docx_max_total_bytes"]
    too_big = (f"Tệp DOCX quá lớn sau giải nén (giới hạn {max_member // (1 << 20)} MiB mỗi thành phần, "
               f"{max_total // (1 << 20)} MiB cả tệp); hãy tách nhỏ tài liệu hoặc nén lại ảnh.")
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > max_entries:
                raise DocumentLimitError(
                    f"Tệp DOCX có {len(infos)} thành phần, vượt giới hạn {max_entries}; hãy lưu lại bằng Word "
                    "hoặc tách nhỏ tài liệu."
                )
            if any(info.file_size > max_member for info in infos) or sum(info.file_size for info in infos) > max_total:
                raise DocumentLimitError(too_big)
            total = 0
            for info in infos:
                member = 0
                with archive.open(info) as stream:
                    while True:
                        block = stream.read(_READ_BLOCK)
                        if not block:
                            break
                        member += len(block)
                        total += len(block)
                        if member > max_member or total > max_total:
                            raise DocumentLimitError(too_big)
    # Ngoài tệp không phải ZIP (Word lưu tệp có mật khẩu dạng OLE) còn có: thành phần mã hoá (RuntimeError), nén
    # kiểu lạ (NotImplementedError), dữ liệu nén hỏng (zlib.error); người dùng đều tự sửa được bằng cách lưu lại.
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, RuntimeError, NotImplementedError, zlib.error) as exc:
        raise DocumentLimitError(
            "Tệp DOCX bị hỏng, có đặt mật khẩu hoặc khai sai kích thước bên trong; hãy mở bằng Word "
            "(bỏ mật khẩu nếu có) rồi lưu lại."
        ) from exc


def _text_limit_error(limits):
    count = f"{limits['max_text_chars']:,}".replace(",", ".")
    return DocumentLimitError(f"Tài liệu có hơn {count} ký tự chữ, vượt giới hạn đọc; hãy tách nhỏ tài liệu.")


def _check_text_size(text, limits):
    if len(text) > limits["max_text_chars"]:
        raise _text_limit_error(limits)
    return text


def _extract(path, limits):
    """Trích chữ từ tài liệu; vượt ``limits`` (xem ``document_limits``) thì ném ``DocumentLimitError``."""
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md", ".rst"}:
        return _check_text_size(path.read_text(encoding="utf-8-sig"), limits)
    if suffix == ".pdf":
        try:
            import pymupdf as pdf_lib
        except ImportError:
            try:
                import fitz as pdf_lib
            except ImportError as exc:
                raise RuntimeError("Đọc PDF cần cài PyMuPDF (backend/requirements/docs.txt).") from exc
        with pdf_lib.open(path) as pdf:
            if pdf.page_count > limits["max_pages"]:
                raise DocumentLimitError(
                    f"Tệp PDF có {pdf.page_count} trang, vượt giới hạn {limits['max_pages']} trang; "
                    "hãy tách nhỏ tài liệu."
                )
            pages, total = [], 0
            for page in pdf:
                text = page.get_text()
                total += len(text)
                if total > limits["max_text_chars"]:
                    raise _text_limit_error(limits)  # dừng sớm, không gom hết chữ của PDF quá lớn vào RAM
                pages.append(text)
            return _check_text_size("\n\n".join(pages), limits)
    if suffix == ".docx":
        try:
            from docx import Document
        except ImportError as exc:
            raise RuntimeError("Đọc DOCX cần cài python-docx (backend/requirements/docs.txt).") from exc
        _check_docx(path, limits)
        doc = Document(path)
        return _check_text_size("\n\n".join(p.text for p in doc.paragraphs), limits)
    raise ValueError("Định dạng tài liệu chưa hỗ trợ. Dùng TXT, Markdown, PDF hoặc DOCX.")


def ingest_document(path, cfg, document_id=None, *, owner_id=None, project_id=None):
    """Lưu tài liệu (tải lên hoặc file trên máy), tách thành các mục và trả về metadata của nó.

    Có ``owner_id`` thì meta ghi ngay ``private`` kèm chủ (và ``project_id`` nếu có); không có thì ``public``.
    Tài liệu vượt ``ingest.document_limits`` bị từ chối bằng ``DocumentLimitError`` trước khi ghi gì vào ``data``.
    """
    limits = document_limits(cfg)
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Không tìm thấy tài liệu: {source}")
    text = _extract(source, limits)
    paragraphs = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
    paragraphs = [p for p in paragraphs if p]
    if not paragraphs:
        raise ValueError("Không trích xuất được văn bản từ tài liệu.")
    doc_id = document_id or f"doc-{uuid.uuid4().hex[:12]}"
    root = data_dir(cfg) / "documents" / doc_id
    root.mkdir(parents=True, exist_ok=True)
    sections, current = [], ""
    for paragraph in paragraphs:
        while len(paragraph) > 1600:
            if current:
                sections.append(current)
                current = ""
            sections.append(paragraph[:1600])
            paragraph = paragraph[1600:]
        if current and len(current) + len(paragraph) + 1 > 1600:
            sections.append(current)
            current = ""
        current = f"{current}\n{paragraph}".strip()
    if current:
        sections.append(current)
    title = source.stem
    chunks = [
        {"chunk_id": f"{doc_id}:{i:04d}", "document_id": doc_id,
         "title": title, "section": i + 1, "start": None, "end": None,
         "text": section, "source_types": ["doc"]}
        for i, section in enumerate(sections)
    ]
    meta = {"document_id": doc_id, "title": title, "filename": source.name, "visibility": "public"}
    if owner_id:
        meta["owner_id"] = owner_id
        meta["visibility"] = "private"
    if project_id:
        meta["project_id"] = project_id
    write_json(root / "meta.json", meta)
    write_json(root / "sections.json", {"chunks": chunks})
    return read_json(root / "meta.json")


def list_documents(cfg):
    """Metadata (``meta.json``) của mọi tài liệu trong ``<data_dir>/documents``, theo thứ tự tên thư mục."""
    root = data_dir(cfg) / "documents"
    if not root.exists():
        return []
    return [read_json(p / "meta.json") for p in sorted(root.iterdir()) if (p / "meta.json").is_file()]
