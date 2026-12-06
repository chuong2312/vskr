"""/api/ask nhận time_from/time_to và chỉ chuyển mốc xuống service khi đang chọn đúng một video."""
import unittest
from unittest import mock

from vskr.api import app, limits

from tests.asgi_client import ASGITestClient

FAKE = {"answer": "A", "found": True, "cited": False, "sources": []}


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


if __name__ == "__main__":
    unittest.main()
