"""Khoá GPU có ưu tiên: thứ tự cấp, hết hạn, chống đói, và việc câu hỏi/job xin đúng lớp."""
import json
import tempfile
import threading
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest import mock

from vskr.api import handlers
from vskr.api.handlers import gpu_lock
from vskr.api.handlers.gpu_lock import BATCH, INTERACTIVE, PriorityGpuLock

WAIT = 2.0  # giây tối đa chờ một sự kiện; test chỉ dùng Event nên thường xong ngay


class SpyLock(PriorityGpuLock):
    """Khoá thật nhưng ghi lại lớp ưu tiên của mỗi lần xin."""

    def __init__(self, burst=5):
        super().__init__(burst)
        self.priorities = []

    def acquire(self, blocking=True, timeout=-1, priority=BATCH):
        self.priorities.append(priority)
        return super().acquire(blocking, timeout, priority)


class Harness:
    """Chạy các luồng xin khoá và ghi lại thứ tự được cấp."""

    def __init__(self, lock):
        self.lock = lock
        self.order = []
        self.threads = []
        self._guard = threading.Lock()

    def start(self, name, priority, timeout=WAIT, hold=None):
        """Bắt đầu một luồng xin khoá và chỉ trả về khi luồng đã xếp hàng (``waiting`` tăng)."""
        before = sum(self.lock.waiting().values())
        got = threading.Event()
        done = threading.Event()
        result = {}

        def run():
            ok = self.lock.acquire(timeout=timeout, priority=priority)
            result["ok"] = ok
            if ok:
                with self._guard:
                    self.order.append(name)
                got.set()
                if hold is not None:
                    hold.wait(WAIT)
                self.lock.release()
            done.set()

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.threads.append(thread)
        deadline = threading.Event()
        for _ in range(400):
            if sum(self.lock.waiting().values()) > before or done.is_set():
                break
            deadline.wait(0.005)
        return SimpleNamespace(got=got, done=done, result=result)

    def join(self):
        for thread in self.threads:
            thread.join(WAIT)
            assert not thread.is_alive()


class TestPriorityGpuLock(unittest.TestCase):
    def test_interactive_beats_batch_on_release(self):
        lock = PriorityGpuLock(100)
        lock.acquire()
        h = Harness(lock)
        h.start("batch", BATCH)  # xếp hàng trước
        h.start("ask", INTERACTIVE)  # đến sau nhưng được trước
        lock.release()
        h.join()
        self.assertEqual(h.order, ["ask", "batch"])

    def test_fifo_within_class(self):
        lock = PriorityGpuLock(100)
        lock.acquire()
        h = Harness(lock)
        for name in ("i1", "i2", "i3"):
            h.start(name, INTERACTIVE)
        for name in ("b1", "b2"):
            h.start(name, BATCH)
        lock.release()
        h.join()
        self.assertEqual(h.order, ["i1", "i2", "i3", "b1", "b2"])

    def test_timeout_removes_waiter_and_does_not_block_others(self):
        lock = PriorityGpuLock(100)
        lock.acquire()
        h = Harness(lock)
        gone = h.start("gone", INTERACTIVE, timeout=0.05)  # đứng đầu hàng nhưng sẽ hết hạn
        self.assertTrue(gone.done.wait(WAIT))
        self.assertFalse(gone.result["ok"])
        self.assertEqual(lock.waiting(), {INTERACTIVE: 0, BATCH: 0})
        h.start("batch", BATCH)
        lock.release()
        h.join()
        self.assertEqual(h.order, ["batch"])
        self.assertFalse(lock.locked())

    def test_timeout_of_head_wakes_next_waiter_when_lock_free(self):
        """Đầu hàng hết hạn lúc khoá đã rảnh nhưng lượt chưa tới: người sau phải được đánh thức."""
        lock = PriorityGpuLock(100)
        lock.acquire()
        h = Harness(lock)
        h.start("i", INTERACTIVE, timeout=0.05)
        h.start("b", BATCH)
        lock.release()
        h.join()
        self.assertIn("b", h.order)
        self.assertFalse(lock.locked())

    def test_zero_timeout_and_nonblocking_fail_when_held(self):
        lock = PriorityGpuLock(100)
        lock.acquire()
        self.assertFalse(lock.acquire(timeout=0))
        self.assertFalse(lock.interactive.acquire(timeout=0))
        self.assertFalse(lock.acquire(blocking=False))
        self.assertEqual(lock.waiting(), {INTERACTIVE: 0, BATCH: 0})
        lock.release()
        self.assertTrue(lock.acquire(timeout=0))

    def test_anti_starvation_burst(self):
        lock = PriorityGpuLock(2)
        lock.acquire()
        h = Harness(lock)
        for name in ("i1", "i2", "i3", "i4"):
            h.start(name, INTERACTIVE)
        h.start("b1", BATCH)
        lock.release()
        h.join()
        # Hai lần tương tác liên tiếp rồi tới lượt bước nền, sau đó quay lại các câu hỏi còn lại.
        self.assertEqual(h.order, ["i1", "i2", "b1", "i3", "i4"])

    def test_streak_does_not_count_without_batch_waiting(self):
        lock = PriorityGpuLock(2)
        for _ in range(5):
            self.assertTrue(lock.interactive.acquire(timeout=0))
            lock.release()
        lock.acquire()
        h = Harness(lock)
        h.start("i1", INTERACTIVE)
        h.start("b1", BATCH)
        lock.release()
        h.join()
        self.assertEqual(h.order, ["i1", "b1"])

    def test_with_releases_on_exception(self):
        lock = PriorityGpuLock(5)
        with self.assertRaises(ValueError):
            with lock:
                self.assertTrue(lock.locked())
                raise ValueError("x")
        self.assertFalse(lock.locked())
        with self.assertRaises(ValueError):
            with lock.interactive:
                raise ValueError("x")
        self.assertFalse(lock.locked())

    def test_locked_and_release_unheld(self):
        lock = PriorityGpuLock(5)
        self.assertFalse(lock.locked())
        lock.acquire()
        self.assertTrue(lock.locked())
        lock.release()
        self.assertFalse(lock.locked())
        with self.assertRaises(RuntimeError):
            lock.release()

    def test_waiting_counts_by_class(self):
        lock = PriorityGpuLock(5)
        lock.acquire()
        h = Harness(lock)
        h.start("i1", INTERACTIVE)
        h.start("i2", INTERACTIVE)
        h.start("b1", BATCH)
        self.assertEqual(lock.waiting(), {INTERACTIVE: 2, BATCH: 1})
        lock.release()
        h.join()
        self.assertEqual(lock.waiting(), {INTERACTIVE: 0, BATCH: 0})

    def test_burst_may_be_callable(self):
        lock = PriorityGpuLock(lambda: 1)
        lock.acquire()
        h = Harness(lock)
        h.start("i1", INTERACTIVE)
        h.start("i2", INTERACTIVE)
        h.start("b1", BATCH)
        lock.release()
        h.join()
        self.assertEqual(h.order, ["i1", "b1", "i2"])


class TestUsersOfTheLock(unittest.TestCase):
    def test_runtime_lock_is_priority_lock_with_configured_burst(self):
        self.assertIsInstance(handlers.runtime._gpu_model_lock, PriorityGpuLock)
        self.assertGreaterEqual(handlers.runtime._gpu_interactive_burst(), 1)

    def test_status_reports_waiting_counts(self):
        lock = PriorityGpuLock(5)
        lock.acquire()
        h = Harness(lock)
        h.start("i1", INTERACTIVE)
        h.start("b1", BATCH)
        h.start("b2", BATCH)
        with mock.patch.object(handlers.runtime, "_gpu_model_lock", lock):
            status = handlers.runtime.status()
        self.assertTrue(status["gpu_busy"])
        self.assertEqual(status["gpu_waiting"], {INTERACTIVE: 1, BATCH: 2})
        lock.release()
        h.join()

    def test_ask_handler_uses_interactive_view_and_configured_wait(self):
        captured = {}

        def fake_ask(question, **kwargs):
            captured.update(kwargs)
            return {"answer": "ok", "sources": []}

        service = SimpleNamespace(ask=fake_ask, meta={})
        req = handlers.ask.AskRequest(question="Câu hỏi?")  # model thật: có đủ trường (kể cả `intent`) với giá trị mặc định
        env = {"VSKR__LIMITS__ASK_GPU_WAIT_S": "7"}
        with mock.patch.dict("os.environ", env), \
                mock.patch.dict(handlers.runtime.state, {"service": service, "error": None}):
            handlers.ask.ask(req, use_request_mode=False)
        view = captured["llm_lock"]
        self.assertIsInstance(view, gpu_lock._InteractiveView)
        self.assertEqual(captured["lock_timeout"], 7)
        # View xin ở lớp tương tác: được trước bước nền đang chờ.
        lock = handlers.runtime._gpu_model_lock
        spy = []
        with mock.patch.object(lock, "acquire", side_effect=lambda *a, **k: spy.append(k.get("priority")) or True):
            view.acquire(timeout=0)
        self.assertEqual(spy, [INTERACTIVE])

    def _video_cfg(self, temp_dir, **extra):
        vdir = Path(temp_dir) / "videos" / "vid1"
        vdir.mkdir(parents=True)
        (vdir / "meta.json").write_text(json.dumps({"has_video_file": True}), encoding="utf-8")
        return {"paths": {"data_dir": temp_dir}, "slide_change": {"method": "diff"}, **extra}

    def test_vlm_step_acquires_as_batch(self):
        spy = SpyLock()
        with tempfile.TemporaryDirectory() as temp_dir:
            cfg = self._video_cfg(temp_dir, ocr={"enabled": False}, vlm={"enabled": True})
            with mock.patch.object(handlers.jobs, "_gpu_model_lock", spy), \
                    mock.patch("vskr.pipeline.steps.run_step"):
                handlers.jobs._run_vlm_step(cfg, "job1", "vid1", [], True)
        self.assertEqual(spy.priorities, [BATCH])

    def test_ocr_step_acquires_as_batch(self):
        spy = SpyLock()
        with tempfile.TemporaryDirectory() as temp_dir:
            cfg = self._video_cfg(temp_dir, ocr={"enabled": True}, vlm={"enabled": False})
            with mock.patch.object(handlers.jobs, "_gpu_model_lock", spy), \
                    mock.patch("vskr.pipeline.frames.run"), mock.patch("vskr.pipeline.steps.run_step"):
                handlers.jobs._run_frame_ocr_steps(cfg, "job1", "vid1", [])
        self.assertEqual(spy.priorities, [BATCH])

    def test_slide_steps_acquire_as_batch(self):
        spy = SpyLock()
        with tempfile.TemporaryDirectory() as temp_dir:
            cfg = self._video_cfg(temp_dir, code_text={"ingest": True})
            with mock.patch.object(handlers.jobs, "_gpu_model_lock", spy), \
                    mock.patch("vskr.pipeline.slide_change.run"), \
                    mock.patch("vskr.pipeline.slide_ocr.run_methods"):
                handlers.jobs._run_slide_steps(cfg, "job1", "vid1", [])
        # slide_ocr, slide_classify, code_text; bước dò slide chỉ dùng CPU nên không xin khoá
        self.assertEqual(spy.priorities, [BATCH, BATCH, BATCH])

    # Bước ASR (cả video) được kiểm ở tests/pipeline/test_ocr_pipeline.py::TestIngestJobOrder.


if __name__ == "__main__":
    unittest.main()
