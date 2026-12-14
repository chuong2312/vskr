"""Khoá GPU có ưu tiên: câu hỏi (tương tác) xếp trước bước job (nền) thay vì cùng chờ một ổ khoá.

GPU 8 GB chỉ chạy một thứ mỗi lúc, nên vẫn là một khoá loại trừ lẫn nhau. Khác ``threading.Lock`` ở chỗ có hai
lớp người chờ (flow control theo ưu tiên, kiểu hàng đợi tương tác trước tác vụ nền):

- ``interactive``: câu hỏi của người học/admin;
- ``batch``: các bước job (ASR, OCR, VLM, slide...). Đây cũng là lớp mặc định của ``acquire()`` và ``with``,
  nên mọi chỗ cũ dùng như ``threading.Lock`` vẫn chạy y nguyên.

Khi khoá được nhả, người chờ ``interactive`` được phục vụ trước (FIFO trong lớp); ``batch`` chỉ được khi không còn
``interactive`` nào chờ. Chống đói: sau ``burst`` lần cấp liên tiếp cho ``interactive`` trong lúc có ``batch`` đang chờ,
lần cấp kế tiếp thuộc về ``batch``. Khoá không giữ lại được: ai giữ khoá cũng có thể gọi ``release()`` (giống ``Lock``).
``acquire(blocking=False)`` trả ``False`` khi còn người đang xếp hàng, kể cả lúc khoá vừa rảnh (người chờ đã có lượt trước).
"""
import threading
import time
from collections import deque

INTERACTIVE = "interactive"
BATCH = "batch"


class PriorityGpuLock:
    """Khoá loại trừ hai lớp ưu tiên; ``burst`` là số lần cấp liên tiếp tối đa cho lớp tương tác khi lớp nền đang chờ."""

    def __init__(self, burst):
        """``burst``: số nguyên (>= 1) hoặc hàm không tham số trả số nguyên, được đọc lại mỗi lần có người xin khoá."""
        self._burst_source = burst
        self._burst = 1
        self._cond = threading.Condition(threading.Lock())
        self._held = False
        self._queues = {INTERACTIVE: deque(), BATCH: deque()}
        self._streak = 0  # số lần cấp liên tiếp cho lớp tương tác trong lúc có lớp nền chờ

    def _next_class(self):
        """Lớp được cấp khi khoá rảnh, hoặc ``None`` nếu không ai chờ. Gọi khi đang giữ ``_cond``."""
        interactive, batch = self._queues[INTERACTIVE], self._queues[BATCH]
        if interactive and batch:
            return BATCH if self._streak >= self._burst else INTERACTIVE
        if interactive:
            return INTERACTIVE
        if batch:
            return BATCH
        return None

    def _my_turn(self, kind, ticket):
        return (not self._held and self._next_class() == kind and self._queues[kind][0] is ticket)

    def acquire(self, blocking=True, timeout=-1, priority=BATCH):
        """Xin khoá; trả ``True`` nếu được. ``timeout`` âm hoặc ``None`` là chờ vô hạn (như ``Lock.acquire``)."""
        if priority not in self._queues:
            raise ValueError("priority phải là 'interactive' hoặc 'batch'")
        burst = self._burst_source() if callable(self._burst_source) else self._burst_source
        ticket = object()
        deadline = None
        if blocking and timeout is not None and timeout >= 0:
            deadline = time.monotonic() + timeout
        with self._cond:
            self._burst = max(1, int(burst))
            self._queues[priority].append(ticket)
            try:
                while not self._my_turn(priority, ticket):
                    if not blocking:
                        return False
                    if deadline is None:
                        self._cond.wait()
                        continue
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    self._cond.wait(remaining)
                self._held = True
                if priority == INTERACTIVE and self._queues[BATCH]:
                    self._streak += 1
                else:
                    self._streak = 0
                return True
            finally:
                # Thành công hay hết hạn đều rời hàng đợi; đổi đầu hàng thì đánh thức người khác kiểm lại lượt.
                self._queues[priority].remove(ticket)
                self._cond.notify_all()

    def release(self):
        """Nhả khoá và đánh thức người chờ để lớp được ưu tiên nhận."""
        with self._cond:
            if not self._held:
                raise RuntimeError("release một khoá GPU chưa được giữ")
            self._held = False
            self._cond.notify_all()

    def locked(self):
        """``True`` nếu đang có ai giữ khoá."""
        with self._cond:
            return self._held

    def waiting(self):
        """Số người đang chờ theo lớp: ``{"interactive": n, "batch": m}``."""
        with self._cond:
            return {kind: len(queue) for kind, queue in self._queues.items()}

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_exc):
        self.release()
        return False

    @property
    def interactive(self):
        """Góc nhìn dành cho câu hỏi: cùng khoá nhưng ``acquire`` luôn xin ở lớp ``interactive``."""
        return _InteractiveView(self)


class _InteractiveView:
    """Bộ chuyển để truyền cho ``Service.ask(llm_lock=...)`` mà không phải sửa ``service.py``."""

    def __init__(self, lock):
        self._lock = lock

    def acquire(self, blocking=True, timeout=-1):
        return self._lock.acquire(blocking, timeout, priority=INTERACTIVE)

    def release(self):
        self._lock.release()

    def locked(self):
        return self._lock.locked()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_exc):
        self.release()
        return False
