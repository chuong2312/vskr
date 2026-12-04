"""Xếp hạng lại kết quả tìm kiếm bằng cross-encoder (mặc định BAAI/bge-reranker-v2-m3).

Model chỉ được nạp ở lần dùng đầu tiên, từ đúng revision đã ghim và chỉ từ đĩa
(``local_files_only``). Nếu nạp hoặc chấm điểm lỗi thì trả về ``None`` để người gọi giữ nguyên
thứ tự cũ; câu trả lời không bị hỏng.
"""
import logging
import threading

log = logging.getLogger(__name__)


class Reranker:
    """Bọc ``sentence_transformers.CrossEncoder``, nạp lười và an toàn khi đa luồng."""

    def __init__(self, rcfg):
        self.cfg = rcfg
        self._model = None
        self._failed = False
        self._lock = threading.Lock()

    def _load(self):
        from sentence_transformers import CrossEncoder

        return CrossEncoder(
            self.cfg["model"],
            revision=self.cfg["revision"],
            max_length=int(self.cfg["max_length"]),
            device=self.cfg.get("device", "cpu"),
            local_files_only=True,
        )

    def _get_model(self):
        with self._lock:
            if self._model is None and not self._failed:
                try:
                    self._model = self._load()
                except Exception:
                    self._failed = True  # không thử lại mỗi câu hỏi
                    log.exception("Không nạp được model xếp hạng lại; giữ thứ tự cũ")
            return self._model

    def score(self, query, texts):
        """Điểm liên quan của từng đoạn với câu hỏi (cùng thứ tự ``texts``), hoặc ``None`` nếu lỗi."""
        model = self._get_model()
        if model is None:
            return None
        try:
            return [float(s) for s in model.predict([(query, t) for t in texts], show_progress_bar=False)]
        except Exception:
            log.exception("Xếp hạng lại lỗi; giữ thứ tự cũ")
            return None
