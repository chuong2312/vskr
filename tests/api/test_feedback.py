"""Nút 👍/👎: lưu, ghi đè, xoá, quyền truy cập, CSRF, hạn mức và cascade (STATUS mục 9)."""
import os
import secrets
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.access import accounts, auth
from vskr.access.auth import hash_password
from vskr.api import app, limits

from tests.asgi_client import ASGITestClient

ADMIN_PASSWORD = secrets.token_urlsafe(24)
ORIGIN = {"Origin": "http://localhost"}


def _result():
    return {"answer": "Trả lời", "found": True, "cited": False, "sources": []}


class FeedbackTestBase(unittest.TestCase):
    def setUp(self):
        self.data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.data_dir.cleanup)
        env = mock.patch.dict(os.environ, {
            "VSKR__PATHS__DATA_DIR": self.data_dir.name,
            "VSKR_COOKIE_SECURE": "false",
            "VSKR_ADMIN_USER": "test-admin",
            "VSKR_ADMIN_PASSWORD_HASH": hash_password(ADMIN_PASSWORD),
        })
        env.start()
        self.addCleanup(env.stop)
        with limits._lock:
            limits._feedback_attempts.clear()
        with accounts._registration_lock:
            accounts._registration_attempts.clear()
        with auth._failures_lock:
            auth._failures.clear()
        with auth._sessions_lock:
            auth._sessions.clear()

    def register(self, client, name):
        response = client.post("/api/user/auth/register", json={
            "username": name, "password": "a-long-test-password"}, headers=ORIGIN)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def make_turn(self, username):
        """Tạo người học và một lượt hỏi đáp trực tiếp qua accounts; trả (user_id, turn_id, conversation_id)."""
        user = accounts.register(username, "a-long-test-password")
        saved = accounts.save_exchange(user["user_id"], None, "Câu hỏi?", _result())
        return user["user_id"], saved["turn_id"], saved["conversation_id"]

    def rows(self):
        db = sqlite3.connect(Path(self.data_dir.name) / "accounts.sqlite3")
        self.addCleanup(db.close)
        return db.execute("SELECT turn_id, rating FROM answer_feedback").fetchall()


class TestFeedbackStore(FeedbackTestBase):
    def test_up_then_down_keeps_one_row_with_last_rating(self):
        user_id, turn_id, _ = self.make_turn("fb-store")
        accounts.set_feedback(user_id, turn_id, 1)
        accounts.set_feedback(user_id, turn_id, -1)
        self.assertEqual(self.rows(), [(turn_id, -1)])

    def test_zero_removes_the_row(self):
        user_id, turn_id, _ = self.make_turn("fb-zero")
        accounts.set_feedback(user_id, turn_id, 1)
        accounts.set_feedback(user_id, turn_id, 0)
        self.assertEqual(self.rows(), [])

    def test_other_learners_turn_is_404_and_db_unchanged(self):
        _, turn_id, _ = self.make_turn("fb-owner")
        other = accounts.register("fb-other", "a-long-test-password")
        with self.assertRaises(Exception) as raised:
            accounts.set_feedback(other["user_id"], turn_id, 1)
        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(self.rows(), [])

    def test_deleting_conversation_cascades_to_feedback(self):
        user_id, turn_id, conversation_id = self.make_turn("fb-cascade")
        accounts.set_feedback(user_id, turn_id, -1)
        accounts.delete_conversation(user_id, conversation_id)
        self.assertEqual(self.rows(), [])

    def test_table_has_no_ip_or_identifying_columns(self):
        self.make_turn("fb-schema")
        db = sqlite3.connect(Path(self.data_dir.name) / "accounts.sqlite3")
        self.addCleanup(db.close)
        columns = {row[1] for row in db.execute("PRAGMA table_info(answer_feedback)")}
        self.assertEqual(columns, {"turn_id", "rating", "created_at", "updated_at"})

    def test_get_conversation_returns_turn_id_and_rating(self):
        user_id, turn_id, conversation_id = self.make_turn("fb-read")
        self.assertEqual(accounts.get_conversation(user_id, conversation_id)["turns"][0]["rating"], 0)
        accounts.set_feedback(user_id, turn_id, 1)
        turn = accounts.get_conversation(user_id, conversation_id)["turns"][0]
        self.assertEqual((turn["turn_id"], turn["rating"]), (turn_id, 1))


class TestFeedbackMigration(FeedbackTestBase):
    def test_existing_database_without_feedback_table_gets_it(self):
        """DB tạo trước khi có tính năng (chưa có bảng answer_feedback) vẫn dùng được, lượt cũ vẫn được bấm."""
        user_id, turn_id, _ = self.make_turn("fb-old-db")
        db = sqlite3.connect(Path(self.data_dir.name) / "accounts.sqlite3")
        db.execute("DROP TABLE answer_feedback")
        db.execute("PRAGMA user_version = 0")  # DB cũ chưa có số phiên bản lược đồ
        db.commit()
        db.close()
        accounts.set_feedback(user_id, turn_id, -1)
        self.assertEqual(self.rows(), [(turn_id, -1)])


class TestFeedbackRoute(FeedbackTestBase):
    def learner_headers(self, registered):
        return {**ORIGIN, "X-CSRF-Token": registered["csrf_token"]}

    def own_turn(self, client):
        user = accounts.get_session(client.cookies.get(accounts.COOKIE_NAME))
        return accounts.save_exchange(user["user_id"], None, "Hỏi", _result())["turn_id"]

    def test_learner_can_rate_and_change_rating(self):
        with ASGITestClient(app, authenticated_learner=False) as client:
            registered = self.register(client, "fb-route")
            turn_id = self.own_turn(client)
            headers = self.learner_headers(registered)
            first = client.put("/api/feedback", json={"turn_id": turn_id, "rating": 1}, headers=headers)
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json(), {"turn_id": turn_id, "rating": 1})
            client.put("/api/feedback", json={"turn_id": turn_id, "rating": -1}, headers=headers)
            self.assertEqual(self.rows(), [(turn_id, -1)])
            client.put("/api/feedback", json={"turn_id": turn_id, "rating": 0}, headers=headers)
            self.assertEqual(self.rows(), [])

    def test_ask_returns_turn_id_that_can_be_rated(self):
        with limits._lock:
            limits._ask_attempts.clear()   # bộ đếm câu hỏi theo IP nằm trong RAM, test khác có thể đã dùng gần hết
        fake = {"answer": "Dựa trên bài giảng [1].", "found": True, "cited": True, "sources": []}
        with mock.patch("vskr.api.public.handlers.ask.ask", return_value=fake), \
                ASGITestClient(app, authenticated_learner=False) as client:
            registered = self.register(client, "fb-ask")
            headers = self.learner_headers(registered)
            answer = client.post("/api/ask", json={"question": "Hỏi bài"}, headers=headers)
            self.assertEqual(answer.status_code, 200, answer.text)
            turn_id = answer.json()["turn_id"]
            rated = client.put("/api/feedback", json={"turn_id": turn_id, "rating": -1}, headers=headers)
        self.assertEqual(rated.status_code, 200, rated.text)
        self.assertEqual(self.rows(), [(turn_id, -1)])

    def test_other_learners_turn_is_404_over_http(self):
        _, turn_id, _ = self.make_turn("fb-victim")
        with ASGITestClient(app, authenticated_learner=False) as client:
            registered = self.register(client, "fb-attacker")
            response = client.put("/api/feedback", json={"turn_id": turn_id, "rating": -1},
                                  headers=self.learner_headers(registered))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.rows(), [])

    def test_guest_without_session_is_rejected(self):
        with ASGITestClient(app, authenticated_learner=False) as client:
            response = client.put("/api/feedback", json={"turn_id": "x", "rating": 1}, headers=ORIGIN)
        self.assertEqual(response.status_code, 401)

    def test_admin_session_is_rejected(self):
        with ASGITestClient(app, authenticated_learner=False) as client:
            login = client.post("/api/auth/login", json={"username": "test-admin", "password": ADMIN_PASSWORD},
                                headers=ORIGIN)
            self.assertEqual(login.status_code, 200, login.text)
            response = client.put("/api/feedback", json={"turn_id": "x", "rating": 1},
                                  headers={**ORIGIN, "X-CSRF-Token": login.json()["csrf_token"]})
        self.assertIn(response.status_code, (401, 403))

    def test_missing_csrf_or_wrong_origin_is_403(self):
        _, turn_id, _ = self.make_turn("fb-csrf-owner")
        with ASGITestClient(app, authenticated_learner=False) as client:
            registered = self.register(client, "fb-csrf")
            body = {"turn_id": turn_id, "rating": 1}
            no_csrf = client.put("/api/feedback", json=body, headers=ORIGIN)
            bad_origin = client.put("/api/feedback", json=body, headers={
                "Origin": "http://evil.example", "X-CSRF-Token": registered["csrf_token"]})
        self.assertEqual(no_csrf.status_code, 403)
        self.assertEqual(bad_origin.status_code, 403)

    def test_invalid_rating_or_long_turn_id_is_422(self):
        with ASGITestClient(app, authenticated_learner=False) as client:
            headers = self.learner_headers(self.register(client, "fb-422"))
            for body in ({"turn_id": "a", "rating": 2}, {"turn_id": "a", "rating": "up"},
                         {"turn_id": "a" * 65, "rating": 1}, {"turn_id": "", "rating": 1}):
                with self.subTest(body=body):
                    self.assertEqual(client.put("/api/feedback", json=body, headers=headers).status_code, 422)

    def test_rate_limit_returns_429_with_retry_after(self):
        with mock.patch.dict(os.environ, {"VSKR__LIMITS__USER": "{feedback_per_hour: 3}"}):
            with ASGITestClient(app, authenticated_learner=False) as client:
                registered = self.register(client, "fb-limit")
                turn_id = self.own_turn(client)
                headers = self.learner_headers(registered)
                statuses = [client.put("/api/feedback", json={"turn_id": turn_id, "rating": 1}, headers=headers)
                            for _ in range(4)]
        self.assertEqual([r.status_code for r in statuses], [200, 200, 200, 429])
        self.assertGreaterEqual(int(statuses[-1].headers["Retry-After"]), 1)

    def test_default_limit_is_120_per_hour(self):
        from vskr.config import load_config
        self.assertEqual(load_config()["limits"]["user"]["feedback_per_hour"], 120)


class TestAdminFeedback(FeedbackTestBase):
    def test_admin_lists_rated_turns_without_identifying_fields(self):
        user_id, turn_id, conversation_id = self.make_turn("fb-admin-view")
        accounts.set_feedback(user_id, turn_id, -1)
        other_id, other_turn, _ = self.make_turn("fb-admin-up")
        accounts.set_feedback(other_id, other_turn, 1)
        with ASGITestClient(app, authenticated_learner=False) as client:
            login = client.post("/api/auth/login", json={"username": "test-admin", "password": ADMIN_PASSWORD},
                                headers=ORIGIN)
            self.assertEqual(login.status_code, 200, login.text)
            down = client.get("/api/admin/feedback")
            up = client.get("/api/admin/feedback?rating=1")
            bad = client.get("/api/admin/feedback?rating=5")
        self.assertEqual(down.status_code, 200, down.text)
        body = down.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["items"][0]["question"], "Câu hỏi?")
        self.assertEqual(up.json()["total"], 1)
        self.assertEqual(bad.status_code, 422)
        raw = down.text
        for forbidden in (user_id, turn_id, conversation_id, "user_id", "conversation_id", "turn_id"):
            self.assertNotIn(forbidden, raw)

    def admin_client(self):
        client = ASGITestClient(app, authenticated_learner=False)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        login = client.post("/api/auth/login", json={"username": "test-admin", "password": ADMIN_PASSWORD},
                            headers=ORIGIN)
        self.assertEqual(login.status_code, 200, login.text)
        return client

    def test_admin_sees_only_the_rating_day(self):
        user_id, turn_id, _ = self.make_turn("fb-admin-day")
        accounts.set_feedback(user_id, turn_id, -1)
        item = self.admin_client().get("/api/admin/feedback").json()["items"][0]
        self.assertRegex(item["rated_on"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertNotIn("updated_at", item)
        self.assertNotIn("created_at", item)

    def test_admin_pagination_is_bounded(self):
        for n in range(3):
            user_id, turn_id, _ = self.make_turn(f"fb-page-{n}")
            accounts.set_feedback(user_id, turn_id, -1)
        client = self.admin_client()
        for query in ("limit=0", "limit=201", "offset=-1"):
            self.assertEqual(client.get(f"/api/admin/feedback?{query}").status_code, 422, query)
        page = client.get("/api/admin/feedback?limit=2&offset=2").json()
        self.assertEqual((page["total"], len(page["items"])), (3, 1))

    def test_learner_and_anonymous_cannot_read_admin_feedback(self):
        with ASGITestClient(app, authenticated_learner=False) as client:
            self.assertEqual(client.get("/api/admin/feedback").status_code, 401)
            self.register(client, "fb-not-admin")
            self.assertEqual(client.get("/api/admin/feedback").status_code, 401)


if __name__ == "__main__":
    unittest.main()
