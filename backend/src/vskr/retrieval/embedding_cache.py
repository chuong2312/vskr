"""Cache vector nhúng của các đoạn, để dựng lại chỉ mục chỉ nhúng những đoạn mới.

Khoá của một đoạn là sha256 của đúng chữ đưa cho ``encode_passages`` (``retrieval_text``), nên sửa chữ đoạn,
câu ngữ cảnh hay OCR đều làm đoạn đó bị nhúng lại. Cả file gắn một "không gian tên" gồm mọi thứ làm đổi vector
(model, revision, tiền tố passage, độ dài tối đa, chuẩn hoá, số chiều); lệch là bỏ cả cache. Cache nằm cạnh
chỉ mục (``vector_cache.npz``), chỉ giữ khoá của các đoạn hiện có nên đoạn của video đã xoá tự bị loại.
"""
import hashlib
import json
import os
import tempfile
from importlib import metadata
from pathlib import Path

import numpy as np

CACHE_FILE = "vector_cache.npz"
CACHE_VERSION = 1


def text_key(text):
    """Khoá cache của một chữ đoạn: sha256 (hex) của chữ UTF-8."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _library_version():
    """Bản sentence-transformers đã cài ("" nếu không có): nâng thư viện thì nhúng lại một lần."""
    try:
        return metadata.version("sentence-transformers")
    except metadata.PackageNotFoundError:
        return ""


def namespace(ecfg):
    """Mọi thứ làm đổi vector passage: cấu hình nhúng (không gồm ``batch_size``, ``device``) và bản thư viện."""
    return {
        "sentence_transformers": _library_version(),
        "version": CACHE_VERSION,
        "model": ecfg.get("model"),
        "revision": ecfg.get("revision") or "",
        "passage_prefix": ecfg.get("passage_prefix", ""),
        "max_seq_length": int(ecfg["max_seq_length"]) if ecfg.get("max_seq_length") else None,
        "normalize": True,  # Embedder luôn chuẩn hoá về độ dài 1
    }


def load(path, ns):
    """Đọc cache thành ``{khoá: vector}``; thiếu file, hỏng hoặc lệch không gian tên thì trả ``{}``."""
    path = Path(path)
    if not path.is_file():
        return {}
    try:
        with np.load(path, allow_pickle=False) as data:
            meta = json.loads(str(data["meta"]))
            keys = [str(k) for k in data["keys"]]
            vectors = np.asarray(data["vectors"], dtype=np.float32)
        if vectors.ndim != 2 or vectors.shape[0] != len(keys):
            raise ValueError("số khoá và số vector không khớp")
    except Exception as exc:
        print(f"[embed-cache] CẢNH BÁO: không đọc được {path.name} ({type(exc).__name__}: {exc}); nhúng lại toàn bộ")
        return {}
    if meta.get("namespace") != ns or meta.get("dim") != vectors.shape[1]:
        print(f"[embed-cache] cấu hình nhúng đã đổi so với {path.name}; bỏ cache, nhúng lại toàn bộ")
        return {}
    return {k: vectors[i] for i, k in enumerate(keys)}


def save(path, ns, keys, vectors):
    """Ghi cache cho đúng các khoá đã cho (bỏ trùng): file tạm tên riêng cùng thư mục, fsync rồi đổi tên.

    Tên riêng vì lệnh ``vskr index`` và job của máy chủ là hai tiến trình, khoá dựng chỉ mục không bắc qua được.
    """
    path = Path(path)
    seen = {}
    for k, v in zip(keys, vectors):
        seen.setdefault(k, v)
    ordered = list(seen)
    matrix = np.asarray([seen[k] for k in ordered], dtype=np.float32).reshape(len(ordered), -1)
    meta = json.dumps({"namespace": ns, "dim": int(matrix.shape[1])}, ensure_ascii=False)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            np.savez(f, keys=np.array(ordered, dtype=np.str_), vectors=matrix, meta=np.array(meta))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def encode_with_cache(embedder, texts, ecfg, cache_path, seed_path=None):
    """Nhúng ``texts`` theo thứ tự, chỉ gọi ``encode_passages`` cho chữ chưa có trong cache.

    Đọc cache ở ``cache_path`` và (nếu có) bổ sung từ ``seed_path`` (chỉ mục đang chạy), rồi ghi lại cache chỉ
    gồm các đoạn hiện tại, nhưng chỉ khi gọi ``commit()`` (để cache không đi trước chỉ mục nếu dựng giữa chừng
    lỗi). Trả ``(vectors, {"hits": n, "computed": m}, commit)``; ``hits`` đếm theo đoạn, chữ trùng
    trong cùng lần dựng chỉ nhúng một lần.
    """
    ns = namespace(ecfg)
    cache = load(cache_path, ns)
    if seed_path is not None:
        for k, v in load(seed_path, ns).items():
            cache.setdefault(k, v)
    keys = [text_key(t) for t in texts]
    to_compute = {}
    for k, t in zip(keys, texts):
        if k not in cache and k not in to_compute:
            to_compute[k] = t
    if to_compute:
        new_vectors = np.asarray(embedder.encode_passages(list(to_compute.values())), dtype=np.float32)
        for k, v in zip(to_compute, new_vectors):
            cache[k] = v
    vectors = np.stack([cache[k] for k in keys]).astype(np.float32, copy=False)
    computed = len(to_compute)
    return vectors, {"hits": len(keys) - computed, "computed": computed}, lambda: save(cache_path, ns, keys, vectors)
