import os
import json
import sqlite3
import tempfile
import unittest
from http.cookies import SimpleCookie
from pathlib import Path
from unittest import mock

import numpy as np
from fastapi import HTTPException
from fastapi.responses import Response

from vskr.access import accounts
from vskr.access.accounts import COOKIE_NAME
from vskr.api import app
from vskr.api import handlers
from vskr.retrieval.bm25 import BM25, tokenize
from vskr.retrieval.index import Index
from vskr.service import Service
from tests.asgi_client import ASGITestClient


class TestLearnerAccounts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        with accounts._registration_lock:
            accounts._registration_attempts.clear()
        with accounts._guest_identity_lock:
            accounts._guest_identity_attempts.clear()
        self.env = {
            "VSKR__PATHS__DATA_DIR": self.temp.name,
            "VSKR_USER_INVITE_CODE": "class-invite-2026",
            "VSKR_COOKIE_SECURE": "false",
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_guest_owner_ids_are_token_opaque_and_distinct(self):
        with mock.patch.dict(os.environ, self.env):
            token_a = "guest-token-a"
            token_b = "guest-token-b"
            owner_a = accounts.guest_owner_id(token_a)
            owner_b = accounts.guest_owner_id(token_b)

        self.assertNotEqual(owner_a, owner_b)
        self.assertNotIn(token_a, owner_a)
        self.assertNotIn(token_b, owner_b)

    def test_guest_cookie_expiry_is_set_for_browsers(self):
        response = Response()
        with mock.patch.dict(os.environ, self.env):
            accounts.set_guest_cookie(response, "guest-cookie-token")

        cookie = SimpleCookie()
        cookie.load(response.headers["set-cookie"])
        self.assertEqual(cookie[accounts.GUEST_COOKIE_NAME]["max-age"], str(30 * 24 * 60 * 60))
        self.assertTrue(cookie[accounts.GUEST_COOKIE_NAME]["httponly"])

    def test_logout_cookie_deletion_uses_the_same_attributes_as_login(self):
        login, logout = Response(), Response()
        accounts.set_cookie(login, "token")
        accounts.clear_cookie(logout)
        set_header = login.headers["set-cookie"].lower()
        clear_header = logout.headers["set-cookie"].lower()
        self.assertIn("samesite=strict", set_header)
        self.assertIn("samesite=strict", clear_header)
        self.assertIn("max-age=0", clear_header)

    def test_self_registration_ignores_legacy_invite_setting_and_logout_revokes_session(self):
        with mock.patch.dict(os.environ, self.env):
            with ASGITestClient(app, authenticated_learner=False) as client:
                catalog = client.get("/api/catalog")
                self.assertEqual(catalog.status_code, 200)
                self.assertEqual(catalog.json(), {"videos": [], "documents": []})
                self.assertEqual(client.get("/api/user/auth/config").json(), {"registration_enabled": True})
                created = client.post("/api/user/auth/register", json={
                    "username": "minhanh", "password": "a-long-test-password",
                }, headers={"Origin": "http://localhost"})
                self.assertEqual(created.status_code, 200, created.text)
                self.assertIn(COOKIE_NAME, client.cookies)
                self.assertEqual(client.get("/api/user/auth/me").json()["username"], "minhanh")
                csrf = created.json()["csrf_token"]
                logout = client.post("/api/user/auth/logout", headers={
                    "Origin": "http://localhost", "X-CSRF-Token": csrf,
                })
                self.assertEqual(logout.status_code, 200, logout.text)
                self.assertEqual(client.get("/api/user/auth/me").status_code, 401)

    def test_open_registration_creates_account_without_invite(self):
        env = {key: value for key, value in self.env.items() if key != "VSKR_USER_INVITE_CODE"}
        with mock.patch.dict(os.environ, env, clear=True):
            with ASGITestClient(app, authenticated_learner=False) as client:
                config = client.get("/api/user/auth/config")
                self.assertEqual(config.json(), {"registration_enabled": True})
                created = client.post("/api/user/auth/register", json={
                    "username": "new-learner", "password": "a-long-test-password",
                }, headers={"Origin": "http://localhost"})
                self.assertEqual(created.status_code, 200, created.text)
                self.assertEqual(client.get("/api/user/auth/me").json()["username"], "new-learner")

    def test_registration_attempts_are_limited_per_ip(self):
        ip = "192.0.2.90"
        for attempt in range(accounts.REGISTRATION_LIMIT):
            accounts.check_registration_rate(ip, now=100 + attempt)
        with self.assertRaises(HTTPException) as raised:
            accounts.check_registration_rate(ip, now=110)
        self.assertEqual(raised.exception.status_code, 429)
        self.assertGreater(int(raised.exception.headers["Retry-After"]), 0)
        accounts.check_registration_rate("192.0.2.91", now=110)

    def test_project_creation_is_capped_per_owner(self):
        with mock.patch.dict(os.environ, self.env):
            for number in range(accounts.PROJECTS_PER_OWNER_LIMIT):
                accounts.create_project("g:project-owner", f"Project {number}")
            with self.assertRaises(HTTPException) as raised:
                accounts.create_project("g:project-owner", "One too many")

        self.assertEqual(raised.exception.status_code, 429)

    def test_guest_identity_creation_is_limited_per_ip(self):
        ip = "192.0.2.93"
        for attempt in range(accounts.GUEST_IDENTITY_LIMIT):
            accounts.check_guest_identity_rate(ip, now=100 + attempt)
        with self.assertRaises(HTTPException) as raised:
            accounts.check_guest_identity_rate(ip, now=110)
        self.assertEqual(raised.exception.status_code, 429)

    def test_ingest_usage_is_limited_persistently(self):
        with mock.patch.dict(os.environ, self.env):
            for _ in range(3):
                accounts.reserve_ingest_job("g:guest", 3, now=100)
            with self.assertRaises(HTTPException) as raised:
                accounts.reserve_ingest_job("g:guest", 3, now=100)
        self.assertEqual(raised.exception.status_code, 429)

    def test_guest_owner_migration_replaces_legacy_tokens_in_projects_and_index(self):
        token = "legacy-guest-secret"
        legacy_owner = f"g:{token}"
        with mock.patch.dict(os.environ, self.env):
            project = accounts.create_project(legacy_owner, "Legacy")
            video_meta = Path(self.temp.name) / "videos" / "old-video" / "meta.json"
            video_meta.parent.mkdir(parents=True)
            video_meta.write_text(json.dumps({"owner_id": legacy_owner}), encoding="utf-8")
            legacy_public_meta = Path(self.temp.name) / "videos" / "legacy-public" / "meta.json"
            legacy_public_meta.parent.mkdir(parents=True)
            legacy_public_meta.write_text(json.dumps({"video_id": "legacy-public"}), encoding="utf-8")
            legacy_owned_meta = Path(self.temp.name) / "videos" / "legacy-owned" / "meta.json"
            legacy_owned_meta.parent.mkdir(parents=True)
            legacy_owned_meta.write_text(json.dumps({"video_id": "legacy-owned"}), encoding="utf-8")
            chunks = Path(self.temp.name) / "index" / "chunks.json"
            chunks.parent.mkdir(parents=True)
            chunks.write_text(json.dumps([
                {"owner_id": legacy_owner},
                {"video_id": "legacy-owned", "owner_id": legacy_owner},
            ]), encoding="utf-8")

            public_owner = accounts.guest_owner_id(token)
            accounts.migrate_legacy_guest_owners()
            stable_files = (
                video_meta.read_bytes(),
                legacy_public_meta.read_bytes(),
                legacy_owned_meta.read_bytes(),
                chunks.read_bytes(),
            )
            accounts.migrate_legacy_guest_owners()

            self.assertTrue(public_owner.startswith("g:h:"))
            self.assertNotIn(token, public_owner)
            self.assertEqual(accounts.list_projects(public_owner)[0]["project_id"], project["project_id"])
            self.assertNotIn(token, video_meta.read_text(encoding="utf-8"))
            self.assertNotIn(token, chunks.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(video_meta.read_text(encoding="utf-8"))["owner_id"], public_owner)
            self.assertEqual(json.loads(video_meta.read_text(encoding="utf-8"))["visibility"], "private")
            self.assertEqual(json.loads(legacy_public_meta.read_text(encoding="utf-8"))["visibility"], "public")
            owned_meta = json.loads(legacy_owned_meta.read_text(encoding="utf-8"))
            self.assertEqual(owned_meta["owner_id"], public_owner)
            self.assertEqual(owned_meta["visibility"], "private")
            self.assertEqual(json.loads(chunks.read_text(encoding="utf-8"))[0]["owner_id"], public_owner)
            self.assertEqual(stable_files, (
                video_meta.read_bytes(),
                legacy_public_meta.read_bytes(),
                legacy_owned_meta.read_bytes(),
                chunks.read_bytes(),
            ))

    def test_self_registration_only_requires_a_unique_username(self):
        with mock.patch.dict(os.environ, self.env):
            with ASGITestClient(app, authenticated_learner=False) as client:
                payload = {"username": "student1", "password": "a-long-test-password"}
                headers = {"Origin": "http://localhost"}
                self.assertEqual(client.post("/api/user/auth/register", json=payload, headers=headers).status_code, 200)
                duplicate = client.post("/api/user/auth/register", json=payload, headers=headers)
                self.assertEqual(duplicate.status_code, 409)

    def test_conversation_history_is_persisted_and_private_to_the_account(self):
        env = {**self.env, "VSKR_ADMIN_USER": "", "VSKR_ADMIN_PASSWORD_HASH": ""}
        result = {
            "answer": "Vector là biểu diễn số [1].", "found": True, "cited": True,
            "sources": [{"n": 1, "source_type": "video", "video_id": "shared-video",
                         "title": "Đại số", "start": 12, "end": 24,
                         "label": "0:12-0:24", "text": "Vector được biểu diễn bằng số.",
                         "link": "https://www.youtube.com/watch?v=abc&t=12s", "cited": True}],
        }
        with mock.patch.dict(os.environ, env), mock.patch.object(handlers.ask, "ask", return_value=result):
            with ASGITestClient(app, authenticated_learner=False) as client:
                headers = {"Origin": "http://localhost"}
                learner_a = client.post("/api/user/auth/register", json={
                    "username": "learner-a", "password": "a-long-test-password",
                }, headers=headers).json()
                csrf_a = learner_a["csrf_token"]
                answer = client.post("/api/ask", json={"question": "Vector là gì?"}, headers={
                    **headers, "X-CSRF-Token": csrf_a,
                })
                self.assertEqual(answer.status_code, 200, answer.text)
                conversation_id = answer.json()["conversation_id"]
                saved = client.get(f"/api/conversations/{conversation_id}")
                self.assertEqual(saved.status_code, 200)
                self.assertEqual(saved.json()["turns"][0]["question"], "Vector là gì?")
                self.assertEqual(saved.json()["turns"][0]["sources"][0]["video_id"], "shared-video")
                renamed = client.patch(f"/api/conversations/{conversation_id}", json={
                    "title": "  Ôn   tập   vector  ",
                }, headers={**headers, "X-CSRF-Token": csrf_a})
                self.assertEqual(renamed.status_code, 200, renamed.text)
                self.assertEqual(renamed.json()["title"], "Ôn tập vector")
                self.assertEqual(client.get("/api/conversations").json()[0]["title"], "Ôn tập vector")
                self.assertEqual(client.post("/api/user/auth/logout", headers={
                    **headers, "X-CSRF-Token": csrf_a,
                }).status_code, 200)

                learner_b = client.post("/api/user/auth/register", json={
                    "username": "learner-b", "password": "a-long-test-password",
                }, headers=headers).json()
                self.assertNotEqual(learner_a["user"]["user_id"], learner_b["user"]["user_id"])
                self.assertEqual(client.get("/api/conversations").json(), [])
                self.assertEqual(client.get(f"/api/conversations/{conversation_id}").status_code, 404)
                forbidden_rename = client.patch(f"/api/conversations/{conversation_id}", json={
                    "title": "Không thuộc về tài khoản này",
                }, headers={**headers, "X-CSRF-Token": learner_b["csrf_token"]})
                self.assertEqual(forbidden_rename.status_code, 404)

    def test_answer_is_returned_if_saving_conversation_history_fails(self):
        result = {
            "answer": "Gradient là độ dốc của hàm số [1].", "found": True, "cited": True,
            "sources": [{"n": 1, "source_type": "video", "video_id": "shared-video",
                         "title": "Giải tích", "start": 5, "end": 10,
                         "label": "0:05-0:10", "text": "Gradient biểu thị độ dốc.",
                         "link": "https://www.youtube.com/watch?v=abc&t=5s", "cited": True}],
        }
        with mock.patch.dict(os.environ, self.env), \
                mock.patch.object(handlers.ask, "ask", return_value=result), \
                mock.patch.object(accounts, "save_exchange", side_effect=sqlite3.OperationalError("disk I/O error")):
            with ASGITestClient(app, authenticated_learner=False) as client:
                headers = {"Origin": "http://localhost"}
                signup = client.post("/api/user/auth/register", json={
                    "username": "history-failure", "password": "a-long-test-password",
                }, headers=headers)
                response = client.post("/api/ask", json={"question": "Gradient là gì?"}, headers={
                    **headers, "X-CSRF-Token": signup.json()["csrf_token"],
                })

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["answer"], result["answer"])
        self.assertFalse(response.json()["history_saved"])
        self.assertIn("lịch sử", response.json()["history_message"].lower())

    def test_conversation_scope_is_persisted_and_immutable(self):
        with mock.patch.dict(os.environ, self.env):
            user = accounts.register("scope-user", "a-long-test-password")
            user_id = user["user_id"]
            source = accounts.create_conversation(
                user_id, "Video A", "video-a", "video", scope_type="source"
            )
            library = accounts.create_conversation(
                user_id, "Thư viện", None, "library", scope_type="library"
            )
            self.assertEqual(source["scope_type"], "source")
            self.assertEqual(library["scope_type"], "library")
            self.assertEqual(accounts.get_conversation(user_id, source["conversation_id"])["scope_type"], "source")
            with self.assertRaises(HTTPException) as raised:
                accounts.save_exchange(
                    user_id, source["conversation_id"], "Câu hỏi",
                    {"answer": "A", "found": True, "cited": False, "sources": []},
                    source_id="video-b", source_type="video", scope_type="source",
                )
            self.assertEqual(raised.exception.status_code, 409)

    def test_notice_flag_survives_reopening_the_conversation(self):
        with mock.patch.dict(os.environ, self.env):
            user_id = accounts.register("notice-user", "a-long-test-password")["user_id"]
            saved = accounts.save_exchange(
                user_id, None, "Khoảng 0:00-3:00 làm gì?",
                {"answer": "Khoảng quá dài.", "found": False, "cited": False, "sources": [], "notice": True},
                source_id="video-a", source_type="video", scope_type="source")
            accounts.save_exchange(
                user_id, saved["conversation_id"], "Câu thường",
                {"answer": "Không rõ.", "found": False, "cited": False, "sources": []},
                source_id="video-a", source_type="video", scope_type="source")
            turns = accounts.get_conversation(user_id, saved["conversation_id"])["turns"]
        self.assertIs(turns[0].get("notice"), True)
        self.assertNotIn("notice", turns[1])

    def test_old_database_without_notice_column_still_opens(self):
        with mock.patch.dict(os.environ, self.env):
            user_id = accounts.register("old-db-user", "a-long-test-password")["user_id"]
            saved = accounts.save_exchange(
                user_id, None, "Câu cũ", {"answer": "A", "found": True, "cited": False, "sources": []},
                source_id="video-a", source_type="video", scope_type="source")
            path = Path(self.temp.name) / "accounts.sqlite3"
            # Giả lập cơ sở dữ liệu trước khi có cột notice: dựng lại bảng không có cột đó.
            db = sqlite3.connect(path)
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("ALTER TABLE conversation_turns DROP COLUMN notice")
            db.execute("PRAGMA user_version = 0")  # DB cũ chưa có số phiên bản lược đồ
            db.commit()
            columns = {row[1] for row in db.execute("PRAGMA table_info(conversation_turns)")}
            db.close()
            self.assertNotIn("notice", columns)
            turns = accounts.get_conversation(user_id, saved["conversation_id"])["turns"]
            self.assertEqual(turns[0]["answer"], "A")
            self.assertNotIn("notice", turns[0])
            accounts.save_exchange(
                user_id, saved["conversation_id"], "Câu mới",
                {"answer": "B", "found": False, "cited": False, "sources": [], "notice": True},
                source_id="video-a", source_type="video", scope_type="source")
            turns = accounts.get_conversation(user_id, saved["conversation_id"])["turns"]
        self.assertIs(turns[1].get("notice"), True)

    def test_learner_retrieval_only_receives_shared_and_owned_chunks(self):
        chunks = [
            {"chunk_id": "shared:1", "video_id": "shared", "text": "shared topic"},
            {"chunk_id": "mine:1", "video_id": "mine", "owner_id": "user-a", "text": "private topic"},
            {"chunk_id": "theirs:1", "video_id": "theirs", "owner_id": "user-b", "text": "secret topic"},
        ]
        index = Index(chunks, np.asarray([[1., 0.], [0., 1.], [.5, .5]]),
                      BM25([tokenize(chunk["text"]) for chunk in chunks]), {},
                      {"version": 1, "nodes": [], "edges": []})
        service = object.__new__(Service)
        service.index = index
        # Chủ ghi trong meta như dữ liệu thật (index.py chép owner_id của meta xuống đoạn); chủ chỉ ghi trên đoạn
        # không còn mở quyền xem (kế hoạch 07, D1; ghim ở tests/access/test_owner_rule.py).
        service.meta = {
            "shared": {"title": "Shared", "visibility": "public"},
            "mine": {"title": "Mine", "owner_id": "user-a", "visibility": "private"},
            "theirs": {"title": "Theirs", "owner_id": "user-b", "visibility": "private"},
        }
        service.document_meta = {}
        service.cfg = {"retrieval": {"mode": "hybrid", "top_k": 3}, "llm": {}}
        service.embedder = mock.Mock()
        service.embedder.encode_query.return_value = np.asarray([1., 0.])
        service.retriever = None
        observed = {}

        def answer(_question, hits, _cfg, **_kwargs):
            observed["chunks"] = [hit["chunk"]["chunk_id"] for hit in hits]
            return {"answer": "ok", "found": True, "cited": False, "source_ns": []}

        with mock.patch("vskr.service.answer_question", side_effect=answer):
            result = service.ask("private topic", owner_id="user-a")
        self.assertEqual(set(observed["chunks"]), {"shared:1", "mine:1"})
        self.assertNotIn("theirs:1", observed["chunks"])
        self.assertEqual(result["answer"], "ok")

        observed.clear()
        with mock.patch("vskr.service.answer_question", side_effect=answer):
            service.ask("shared topic", shared_only=True)
        self.assertEqual(set(observed["chunks"]), {"shared:1"})

    def test_public_owned_chunks_are_queryable_by_other_learners_and_guests(self):
        chunks = [
            {"chunk_id": "public:1", "video_id": "public", "owner_id": "user-a", "text": "public topic"},
            {"chunk_id": "private:1", "video_id": "private", "owner_id": "user-a", "text": "private topic"},
        ]
        index = Index(chunks, np.asarray([[1., 0.], [0., 1.]]),
                      BM25([tokenize(chunk["text"]) for chunk in chunks]), {},
                      {"version": 1, "nodes": [], "edges": []})
        service = object.__new__(Service)
        service.index = index
        service.meta = {
            "public": {"video_id": "public", "owner_id": "user-a", "visibility": "public"},
            "private": {"video_id": "private", "owner_id": "user-a", "visibility": "private"},
        }
        service.document_meta = {}
        service.cfg = {"retrieval": {"mode": "hybrid", "top_k": 3}, "llm": {}}
        service.embedder = mock.Mock()
        service.embedder.encode_query.return_value = np.asarray([1., 0.])
        service.retriever = None
        observed = {}

        def answer(_question, hits, _cfg, **_kwargs):
            observed["chunks"] = [hit["chunk"]["chunk_id"] for hit in hits]
            return {"answer": "ok", "found": True, "cited": False, "source_ns": []}

        with mock.patch("vskr.service.answer_question", side_effect=answer):
            service.ask("public topic", owner_id="user-b")
        self.assertEqual(observed["chunks"], ["public:1"])
        observed.clear()
        with mock.patch("vskr.service.answer_question", side_effect=answer):
            service.ask("public topic", owner_id="g:guest", shared_only=True)
        self.assertEqual(observed["chunks"], ["public:1"])

    def test_anonymous_service_queries_fail_closed_and_project_scope_checks_visibility(self):
        chunks = [
            {"chunk_id": "public:1", "video_id": "public", "project_id": "p1", "text": "public topic"},
            {"chunk_id": "private:1", "video_id": "private", "owner_id": "user-a",
             "project_id": "p1", "text": "private topic"},
        ]
        index = Index(chunks, np.asarray([[1., 0.], [0., 1.]]),
                      BM25([tokenize(chunk["text"]) for chunk in chunks]), {},
                      {"version": 1, "nodes": [], "edges": []})
        service = object.__new__(Service)
        service.index = index
        service.meta = {
            "public": {"video_id": "public", "visibility": "public"},
            "private": {"video_id": "private", "owner_id": "user-a", "visibility": "private"},
        }
        service.document_meta = {}
        service.cfg = {"retrieval": {"mode": "hybrid", "top_k": 3}, "llm": {}}
        service.embedder = mock.Mock()
        service.embedder.encode_query.return_value = np.asarray([1., 0.])
        service.retriever = None
        observed = {}

        def answer(_question, hits, _cfg, **_kwargs):
            observed["chunks"] = [hit["chunk"]["chunk_id"] for hit in hits]
            return {"answer": "ok", "found": bool(hits), "cited": False, "source_ns": []}

        with mock.patch("vskr.service.answer_question", side_effect=answer):
            service.ask("topic")
        self.assertEqual(observed["chunks"], ["public:1"])

        observed.clear()
        with mock.patch("vskr.service.answer_question", side_effect=answer):
            service.ask("topic", project_id="p1")
        self.assertEqual(observed["chunks"], ["public:1"])

        observed.clear()
        with mock.patch("vskr.service.answer_question", side_effect=answer):
            service.ask("topic", admin=True)
        self.assertEqual(set(observed["chunks"]), {"public:1", "private:1"})
