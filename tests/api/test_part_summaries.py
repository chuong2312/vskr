"""Kiểm thử API /api/ask và lưu trữ SQLite cho mục Diễn biến từng phần (part_summaries)."""
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.access import accounts, auth
from vskr.api import app, limits

from tests.asgi_client import ASGITestClient

ORIGIN = {"Origin": "http://localhost"}


class TestPartSummariesAPI(unittest.TestCase):
    def setUp(self):
        self.data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.data_dir.cleanup)
        env = mock.patch.dict(os.environ, {
            "VSKR__PATHS__DATA_DIR": self.data_dir.name,
            "VSKR_COOKIE_SECURE": "false",
        })
        env.start()
        self.addCleanup(env.stop)
        with limits._lock:
            limits._ask_attempts.clear()
        with accounts._registration_lock:
            accounts._registration_attempts.clear()
        with auth._failures_lock:
            auth._failures.clear()

    def _register_and_login(self, client, username="part-learner"):
        res = client.post(
            "/api/user/auth/register",
            json={"username": username, "password": "a-long-test-password"},
            headers=ORIGIN,
        )
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["csrf_token"]

    def test_ask_returns_sanitized_part_summaries_and_persists_in_conversation(self):
        fake_result = {
            "answer": "Tóm tắt chung [1]",
            "found": True,
            "cited": True,
            "no_sources": False,
            "sources": [
                {
                    "n": 1,
                    "source_type": "video",
                    "video_id": "vid1",
                    "youtube_id": "yt123",
                    "title": "Bài 1",
                    "start": 60.0,
                    "end": 180.0,
                    "label": "01:00-03:00",
                    "text": "Tóm tắt tự động: Phần 1",
                    "link": "https://youtu.be/yt123?t=60",
                    "cited": True,
                }
            ],
            "part_summaries": [
                {
                    "n": 1,
                    "source_type": "video",
                    "video_id": "vid1",
                    "youtube_id": "yt123",
                    "title": "Bài 1",
                    "start": 60.0,
                    "end": 120.0,
                    "label": "01:00-02:00",
                    "text": "Giới thiệu SQL.",
                    "link": "https://youtu.be/yt123?t=60",
                    "extra_secret": "drop-me",
                },
                {
                    "n": 2,
                    "source_type": "video",
                    "video_id": "vid1",
                    "youtube_id": "yt123",
                    "title": "Bài 1",
                    "start": 120.0,
                    "end": 180.0,
                    "label": "02:00-03:00",
                    "text": "Tạo bảng.",
                    "link": "javascript:alert(1)",
                },
            ],
        }
        with mock.patch("vskr.api.public.handlers.library.source_is_visible", return_value=True), \
                mock.patch("vskr.api.public.handlers.ask.ask", return_value=fake_result):
            with ASGITestClient(app, authenticated_learner=False) as client:
                csrf = self._register_and_login(client)
                ask_res = client.post(
                    "/api/ask",
                    json={"question": "Từ 01:00 đến 03:00 giảng gì?", "source_id": "vid1", "source_type": "video"},
                    headers={**ORIGIN, "X-CSRF-Token": csrf},
                )
                self.assertEqual(ask_res.status_code, 200, ask_res.text)
                body = ask_res.json()
                self.assertEqual(len(body["part_summaries"]), 2)
                self.assertNotIn("extra_secret", body["part_summaries"][0])
                self.assertEqual(body["part_summaries"][0]["link"], "https://www.youtube.com/watch?v=yt123&t=60s")
                self.assertIsNone(body["part_summaries"][1]["link"])
                conv_id = body["conversation_id"]

                conv_res = client.get(f"/api/conversations/{conv_id}")
                self.assertEqual(conv_res.status_code, 200, conv_res.text)
                turn = conv_res.json()["turns"][0]
                self.assertEqual(turn["part_summaries"], body["part_summaries"])

    def test_no_sources_omits_part_summaries(self):
        fake_result = {
            "answer": "Không tìm thấy.",
            "found": False,
            "cited": False,
            "no_sources": True,
            "sources": [],
            "part_summaries": [{"n": 1, "source_type": "video", "video_id": "v", "start": 0, "end": 10,
                                "label": "00:00-00:10", "text": "x", "link": "https://youtu.be/v?t=0"}],
        }
        with mock.patch("vskr.api.public.handlers.library.source_is_visible", return_value=True), \
                mock.patch("vskr.api.public.handlers.ask.ask", return_value=fake_result):
            with ASGITestClient(app, authenticated_learner=False) as client:
                res = client.post(
                    "/api/ask",
                    json={"question": "Từ 00:00 đến 01:00 nói gì?", "source_id": "v", "source_type": "video"},
                )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertNotIn("part_summaries", res.json())

    def test_legacy_database_without_part_summaries_column_migrates_cleanly(self):
        db_path = Path(self.data_dir.name) / "accounts.sqlite3"
        conn = sqlite3.connect(db_path)
        try:
            conn.executescript("""
                CREATE TABLE users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    disabled INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE conversations (
                    conversation_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    source_id TEXT,
                    source_type TEXT NOT NULL DEFAULT 'library',
                    project_id TEXT,
                    scope_type TEXT NOT NULL DEFAULT 'library'
                );
                CREATE TABLE conversation_turns (
                    turn_id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    found INTEGER NOT NULL,
                    cited INTEGER NOT NULL,
                    sources_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
            """)
            conn.execute(
                "INSERT INTO users(user_id, username, password_hash, created_at) VALUES (?, ?, ?, ?)",
                ("u1", "legacy_user", "hash", 1000),
            )
            conn.execute(
                "INSERT INTO conversations(conversation_id, user_id, title, created_at, updated_at, source_id, source_type, scope_type) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("c1", "u1", "Cũ", 1000, 1000, "vid1", "video", "source"),
            )
            conn.execute(
                "INSERT INTO conversation_turns(turn_id, conversation_id, question, answer, found, cited, sources_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("t1", "c1", "Hỏi cũ?", "Đáp cũ.", 1, 0, json.dumps([]), 1000),
            )
            conn.commit()
        finally:
            conn.close()

        conv = accounts.get_conversation("u1", "c1")
        self.assertEqual(len(conv["turns"]), 1)
        self.assertNotIn("part_summaries", conv["turns"][0])

        saved = accounts.save_exchange(
            "u1", "c1", "Hỏi mới?",
            {
                "answer": "Đáp mới.", "found": True, "cited": True, "sources": [],
                "part_summaries": [{"n": 1, "start": 0.0, "end": 60.0, "label": "00:00-01:00", "text": "Mở đầu"}],
            },
            source_id="vid1", source_type="video", scope_type="source",
        )
        conv_after = accounts.get_conversation("u1", saved["conversation_id"])
        self.assertEqual(len(conv_after["turns"]), 2)
        self.assertNotIn("part_summaries", conv_after["turns"][0])
        self.assertEqual(conv_after["turns"][1]["part_summaries"][0]["text"], "Mở đầu")


if __name__ == "__main__":
    unittest.main()
