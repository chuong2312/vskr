"""/api/ask và /api/admin/ask nhận mốc thời gian; /api/admin/ask kiểm tra video_id, time_from/time_to còn public.py giữ nguyên."""
from types import SimpleNamespace
import unittest
from unittest import mock

from vskr.access import auth
from vskr.api import app, handlers, limits

from tests.asgi_client import ASGITestClient

FAKE = {"answer": "A", "found": True, "cited": False, "sources": [], "mode": "hybrid", "timing": {"retrieve_s": 0.01, "llm_s": 0.02}}


class TestAskTimeFields(unittest.TestCase):
    def setUp(self):
        # Mỗi lần POST /api/ask được đếm theo IP trong RAM (10 câu/phút); xoá để test này và test sau không bị 429.
        with limits._lock:
            limits._ask_attempts.clear()

    def tearDown(self):
        with limits._lock:
            limits._ask_attempts.clear()

    def _post(self, body, visible=True, learner=True):
        with mock.patch("vskr.api.public.handlers.library.source_is_visible", return_value=visible), \
                mock.patch("vskr.api.public.handlers.ask.ask", return_value=FAKE) as ask:
            with ASGITestClient(app, authenticated_learner=learner) as client:
                response = client.post("/api/ask", json=body)
        return response, ask

    def test_invalid_time_fields_are_rejected_with_422(self):
        base = {"question": "Hỏi", "source_id": "v", "source_type": "video"}
        for extra in ({"time_from": -1}, {"time_from": 10, "time_to": 5}, {"time_to": 5},
                      {"time_from": 10**9}, {"time_from": 1, "time_to": 10**9}, {"time_from": "abc"}):
            with self.subTest(extra=extra):
                response, ask = self._post({**base, **extra})
                self.assertEqual(response.status_code, 422, response.text)
                ask.assert_not_called()

    def test_time_fields_reach_the_service_for_a_single_video(self):
        response, ask = self._post({"question": "Tại 36:59: đến đoạn 1:04:48 là đang làm gì", "source_id": "vid",
                                    "source_type": "video", "time_from": 2219, "time_to": 3888})
        self.assertEqual(response.status_code, 200, response.text)
        kwargs = ask.call_args.kwargs
        self.assertEqual((kwargs["time_video_id"], kwargs["time_from"], kwargs["time_to"]), ("vid", 2219, 3888))
        self.assertEqual(ask.call_args.args[0].question, "Tại 36:59: đến đoạn 1:04:48 là đang làm gì")

    def test_question_without_time_fields_still_names_the_video_so_text_marks_are_read(self):
        response, ask = self._post({"question": "Tại 38:50: làm gì", "source_id": "vid", "source_type": "video"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(ask.call_args.kwargs["time_video_id"], "vid")
        self.assertIsNone(ask.call_args.kwargs["time_from"])

    def test_only_a_guest_is_flagged_as_guest(self):
        body = {"question": "từ 00:00 đến 40:00 nói gì", "source_id": "vid", "source_type": "video"}
        response, ask = self._post(body, learner=False)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIs(ask.call_args.kwargs["guest"], True)
        response, ask = self._post(body)   # phiên đã đăng nhập (admin của ASGITestClient)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIs(ask.call_args.kwargs["guest"], False)

    def test_no_video_selected_means_no_time_video(self):
        response, ask = self._post({"question": "Tại 38:50: làm gì", "time_from": 2330})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(ask.call_args.kwargs["time_video_id"])

    def test_document_source_gets_no_time_video(self):
        response, ask = self._post({"question": "Hỏi", "source_id": "doc", "source_type": "document",
                                    "time_from": 10})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(ask.call_args.kwargs["time_video_id"])


class TestAdminAskTimeFields(unittest.TestCase):
    """Kiểm tra phạm vi video_id và mốc time_from/time_to trên /api/admin/ask."""

    def _post_admin(self, body, meta=None):
        service = SimpleNamespace(
            meta={"vid1": {"video_id": "vid1", "title": "Bài 1"}} if meta is None else meta,
            ask=mock.Mock(return_value=FAKE),
        )
        previous_overrides = dict(app.dependency_overrides)
        app.dependency_overrides[auth.require_admin] = lambda: None
        try:
            with mock.patch.dict(handlers.runtime.state, {"service": service, "error": None}):
                with ASGITestClient(app, authenticated_learner=False) as client:
                    response = client.post("/api/admin/ask", json=body)
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous_overrides)
        return response, service

    def test_admin_ask_passes_video_and_time_range_to_service(self):
        response, service = self._post_admin({
            "question": "Tóm tắt đoạn này",
            "mode": "hybrid_graph",
            "video_id": "vid1",
            "time_from": 120,
            "time_to": 300,
        })
        self.assertEqual(response.status_code, 200, response.text)
        kwargs = service.ask.call_args.kwargs
        self.assertEqual(kwargs["mode"], "hybrid_graph")
        self.assertTrue(kwargs["admin"])
        self.assertEqual(kwargs["allowed_sources"], {"vid1"})
        self.assertEqual((kwargs["time_video_id"], kwargs["time_from"], kwargs["time_to"]), ("vid1", 120, 300))

    def test_admin_ask_supports_single_video_without_time_or_with_time_from_only(self):
        response, service = self._post_admin({"question": "Tại 05:00 nói gì?", "video_id": "vid1"})
        self.assertEqual(response.status_code, 200, response.text)
        kwargs = service.ask.call_args.kwargs
        self.assertEqual(kwargs["allowed_sources"], {"vid1"})
        self.assertEqual((kwargs["time_video_id"], kwargs["time_from"], kwargs["time_to"]), ("vid1", None, None))

        response, service = self._post_admin({"question": "Đoạn này nói gì?", "video_id": "vid1", "time_from": 0})
        self.assertEqual(response.status_code, 200, response.text)
        kwargs = service.ask.call_args.kwargs
        self.assertEqual((kwargs["time_video_id"], kwargs["time_from"], kwargs["time_to"]), ("vid1", 0, None))

    def test_admin_ask_without_video_searches_all_sources(self):
        response, service = self._post_admin({"question": "Học phần này dạy gì?", "video_id": "  "})
        self.assertEqual(response.status_code, 200, response.text)
        kwargs = service.ask.call_args.kwargs
        self.assertIsNone(kwargs["allowed_sources"])
        self.assertIsNone(kwargs["time_video_id"])
        self.assertIsNone(kwargs["time_from"])
        self.assertIsNone(kwargs["time_to"])

    def test_admin_ask_rejects_missing_video_or_invalid_time_with_422(self):
        invalid_cases = [
            {"question": "Hỏi", "time_from": 10},
            {"question": "Hỏi", "video_id": "   ", "time_from": 10, "time_to": 20},
            {"question": "Hỏi", "time_to": 20},
            {"question": "Hỏi", "video_id": "vid1", "time_to": 20},
            {"question": "Hỏi", "video_id": "vid1", "time_from": -1},
            {"question": "Hỏi", "video_id": "vid1", "time_from": 50, "time_to": 10},
            {"question": "Hỏi", "video_id": "vid1", "time_from": 10**9},
            {"question": "Hỏi", "video_id": "vid1", "time_from": 10, "time_to": 10**9},
            {"question": "Hỏi", "video_id": "vid1", "time_from": "abc"},
        ]
        for body in invalid_cases:
            with self.subTest(body=body):
                response, service = self._post_admin(body)
                self.assertEqual(response.status_code, 422, response.text)
                service.ask.assert_not_called()

    def test_admin_ask_unknown_video_returns_404_and_releases_service(self):
        with handlers.runtime._service_use_lock:
            handlers.runtime._active_service_users.clear()
        response, service = self._post_admin({"question": "Hỏi", "video_id": "khong-ton-tai", "time_from": 10})
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["detail"], "Không tìm thấy video.")
        service.ask.assert_not_called()
        with handlers.runtime._service_use_lock:
            self.assertEqual(sum(handlers.runtime._active_service_users.values()), 0)

    def test_public_ask_flow_is_unaffected_when_use_request_mode_is_false(self):
        service = SimpleNamespace(meta={"pub1": {}}, ask=mock.Mock(return_value=FAKE))
        req = handlers.ask.AskRequest(question="Hỏi", video_id="ignored", time_from=999, time_to=1)
        with mock.patch.dict(handlers.runtime.state, {"service": service, "error": None}):
            result = handlers.ask.ask(
                req,
                use_request_mode=False,
                mode_override="hybrid",
                allowed_sources={"pub1"},
                time_video_id="pub1",
                time_from=10,
                time_to=20,
            )
        self.assertEqual(result, FAKE)
        kwargs = service.ask.call_args.kwargs
        self.assertEqual(kwargs["allowed_sources"], {"pub1"})
        self.assertEqual((kwargs["time_video_id"], kwargs["time_from"], kwargs["time_to"]), ("pub1", 10, 20))


if __name__ == "__main__":
    unittest.main()
