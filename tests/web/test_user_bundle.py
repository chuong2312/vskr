import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.api import app
from vskr.access.auth import hash_password

from tests.asgi_client import ASGITestClient

TEST_HASH = hash_password(secrets.token_urlsafe(24))


class TestUserBundle(unittest.TestCase):
    def test_public_bundle_has_no_admin_or_management_routes(self):
        web_root = Path(__file__).parents[2] / "web" / "user"
        forbidden = ("/api/eval", "/api/graph", "/api/reload", "/admin")
        for path in web_root.rglob("*"):
            if path.is_file() and path.suffix in {".html", ".js", ".css", ".webmanifest"}:
                contents = path.read_text(encoding="utf-8")
                for value in forbidden:
                    self.assertNotIn(value, contents, f"{value} leaked into {path.relative_to(web_root)}")

    def test_chat_scroll_stays_in_thread_and_does_not_force_follow_manual_scroll(self):
        web_root = Path(__file__).parents[2] / "web" / "user"
        styles = (web_root / "styles.css").read_text(encoding="utf-8")
        app = (web_root / "app.js").read_text(encoding="utf-8")

        self.assertIn("grid-template-rows:minmax(0,1fr)", styles)
        self.assertIn("min-height:0; max-width:none", styles)
        self.assertIn("overflow-y:auto; overscroll-behavior-y:contain", styles)
        self.assertIn("position:relative; bottom:auto; flex:none", styles)
        self.assertIn('studyPanel.addEventListener("wheel"', app)
        self.assertIn("thread.contains(target)", app)
        self.assertIn("if (scroll && followThread) scrollThreadToEnd()", app)
        self.assertIn("if (followThread) scrollThreadToEnd()", app)

    def test_conversation_history_has_search_grouping_rename_and_deep_link_controls(self):
        web_root = Path(__file__).parents[2] / "web" / "user"
        page = (web_root / "index.html").read_text(encoding="utf-8")
        app = (web_root / "app.js").read_text(encoding="utf-8")

        self.assertIn('id="new-conversation"', page)
        self.assertIn('id="conversation-search"', page)
        self.assertIn('id="rename-conversation-dialog"', page)
        self.assertIn('method: "PATCH"', app)
        self.assertIn("function conversationGroupTitle(timestamp)", app)
        self.assertIn('searchParams.set("conversation", conversationId)', app)
        self.assertIn('window.addEventListener("popstate"', app)
        self.assertIn("function conversationVideoId(conversation)", app)
        self.assertIn("selectVideo(sourceVideo)", app)
        self.assertIn("state.currentVideo?.video_id || state.preferredConversationVideoId", app)

    def test_video_stage_has_resizing_and_mobile_controls_without_old_video_navigation(self):
        web_root = Path(__file__).parents[2] / "web" / "user"
        page = (web_root / "index.html").read_text(encoding="utf-8")
        app = (web_root / "app.js").read_text(encoding="utf-8")
        styles = (web_root / "styles.css").read_text(encoding="utf-8")

        self.assertIn('id="video-resizer" class="video-resizer" role="separator"', page)
        self.assertIn('id="collapse-lecture"', page)
        self.assertIn('id="show-video-stage"', page)
        self.assertIn('id="expand-video"', page)
        self.assertIn("function currentPlaybackTime()", app)
        self.assertIn('videoResizer.addEventListener("pointermove"', app)
        self.assertIn(".study-panel:has(#lecture-card:not([hidden])) { grid-column:2; }", styles)
        self.assertNotIn('id="video-position"', page)
        self.assertNotIn('id="prev-video"', page)
        self.assertNotIn('id="next-video"', page)

    def test_ask_current_segment_sends_the_mark_as_seconds(self):
        app = (Path(__file__).parents[2] / "web" / "user" / "app.js").read_text(encoding="utf-8")
        self.assertIn("const segmentTime = state.segmentContext;", app)
        self.assertIn("...(sendSegmentTime ? { time_from: Math.floor(segmentTime) } : {})", app)
        self.assertIn("`Tại ${formatTime(segmentTime)}: ${question}`", app)  # chữ vẫn giữ để lịch sử dễ đọc
        # time_from chỉ gửi khi nguồn đang hỏi là đúng video đã bấm nút (không áp mốc của video khác).
        self.assertIn('state.conversationSource.source_type === "video"\n'
                      "    && state.conversationSource.source_id === state.segmentVideoId;", app)
        self.assertIn("state.segmentVideoId = state.currentVideo?.video_id || null;", app)

    def test_user_pwa_shell_is_public_and_does_not_cache_api_or_video(self):
        data_dir = tempfile.TemporaryDirectory()
        try:
            with mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": data_dir.name}):
                with ASGITestClient(app) as client:
                    page = client.get("/")
                    login = client.get("/login")
                    register = client.get("/register")
                    favicon = client.get("/favicon.ico")
                    learner_session = client.get("/api/user/auth/me")
                    manifest = client.get("/manifest.webmanifest")
                    worker = client.get("/sw.js")
                    shared = client.get("/shared/tokens.css")
                    fonts_css = client.get("/shared/fonts.css")
                    font_file = client.get("/shared/fonts/be-vietnam-pro/be-vietnam-pro-vietnamese-400-normal.woff2")
                    icon = client.get("/user/assets/icons/icon.svg")
                    api_client = client.get("/shared/api.js")
                    app_js = client.get("/user/assets/app.js?v=chat-shell-r23")
                    app_css = client.get("/user/assets/styles.css?v=chat-shell-r23")
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.headers.get("cache-control"), "no-cache")
            self.assertIn("Hỏi điều bạn muốn hiểu", page.text)
            self.assertIn('id="user-login" class="quiet-button" href="/login"', page.text)
            self.assertIn('id="user-register" class="primary-button account-register" href="/register"', page.text)
            self.assertIn("Bạn có thể hỏi bài ngay mà không cần tài khoản", page.text)
            self.assertIn("styles.css?v=chat-shell-r23", page.text)
            self.assertIn('href="/shared/fonts.css"', page.text)
            self.assertIn("app.js?v=chat-shell-r23", page.text)
            self.assertEqual(login.status_code, 200)
            self.assertEqual(login.headers.get("cache-control"), "no-store")
            self.assertIn('id="login-tab"', login.text)
            self.assertIn('id="register-tab"', login.text)
            self.assertNotIn("Học cùng bài giảng của bạn", login.text)
            self.assertEqual(register.status_code, 200)
            self.assertEqual(register.headers.get("cache-control"), "no-store")
            self.assertIn("Tạo tài khoản", register.text)
            self.assertIn('id="register-tab"', register.text)
            self.assertNotIn("invite-code", register.text)
            self.assertEqual(favicon.status_code, 200)
            self.assertEqual(favicon.headers.get("content-type"), "image/svg+xml")
            self.assertEqual(learner_session.status_code, 401)
            self.assertEqual(manifest.status_code, 200)
            self.assertIn("application/manifest+json", manifest.headers["content-type"])
            self.assertEqual(worker.status_code, 200)
            self.assertEqual(worker.headers["service-worker-allowed"], "/")
            self.assertEqual(worker.headers.get("cache-control"), "no-cache")
            self.assertEqual(shared.status_code, 200)
            # Font Be Vietnam Pro tự phục vụ (CSP chỉ cho tải từ chính máy chủ).
            self.assertEqual(fonts_css.status_code, 200)
            self.assertIn('font-family: "Be Vietnam Pro"', fonts_css.text)
            self.assertEqual(font_file.status_code, 200)
            self.assertEqual(font_file.headers.get("content-type"), "font/woff2")
            self.assertTrue(font_file.content.startswith(b"wOF2"))
            self.assertEqual(icon.status_code, 200)
            self.assertEqual(api_client.status_code, 200)
            self.assertNotIn('location.assign("/login")', api_client.text)
            self.assertEqual(app_js.status_code, 200)
            self.assertEqual(app_js.headers.get("cache-control"), "no-cache")
            self.assertIn("function conversationGroupTitle(timestamp)", app_js.text)
            # A2: ô nguồn gọn phía trên câu trả lời và thẻ trả lời theo bản demo.
            self.assertIn("function sourceTiles(sources, turnId)", app_js.text)
            self.assertIn('make("div", "answer-card")', app_js.text)
            self.assertIn(".source-tile {", app_css.text)
            # A3: điện thoại có thanh video nhỏ dính trên cùng, mở rộng vẫn dùng .video-expanded.
            self.assertIn(".lecture-card:not(.video-expanded) {", app_css.text)
            self.assertIn(".lecture-card.video-expanded {", app_css.text)
            self.assertIn("compactPlayerQuery", app_js.text)
            self.assertEqual(app_css.status_code, 200)
            self.assertEqual(app_css.headers.get("cache-control"), "no-cache")
            shell = worker.text.split("self.addEventListener(\"install\"", 1)[0]
            self.assertIn('const CACHE_NAME = "vskr-user-shell-v40"', shell)
            self.assertIn('"/user/assets/app.js?v=chat-shell-r23"', shell)
            self.assertIn('"/user/assets/styles.css?v=chat-shell-r23"', shell)
            self.assertIn('"/shared/fonts.css"', shell)
            self.assertIn('"/register"', shell)
            self.assertIn('"/login"', shell)
            self.assertIn('const AUTH_PAGES = new Set(["/login", "/register"])', shell)
            self.assertIn('if (AUTH_PAGES.has(url.pathname))', worker.text)
            self.assertIn('fetch(url.href, { cache: "no-store", credentials: "same-origin" })', worker.text)
            self.assertIn('"/"', shell)
            self.assertNotIn("/api/", shell)
            self.assertNotIn("/api/videos/", shell)
            self.assertIn('url.pathname.startsWith("/api/")', worker.text)
            self.assertNotIn("/admin", worker.text)
        finally:
            data_dir.cleanup()

    def test_unauthenticated_admin_page_and_bundle_do_not_return_admin_code(self):
        data_dir = tempfile.TemporaryDirectory()
        env = {
            "VSKR__PATHS__DATA_DIR": data_dir.name,
            "VSKR_ADMIN_USER": "test-admin",
            "VSKR_ADMIN_PASSWORD_HASH": TEST_HASH,
            "VSKR_COOKIE_SECURE": "false",
        }
        try:
            with mock.patch.dict(os.environ, env):
                with ASGITestClient(app) as client:
                    for path in ("/admin", "/admin/assets/admin.js"):
                        response = client.get(path)
                        self.assertEqual(response.status_code, 303 if path == "/admin" else 401)
                        if path == "/admin":
                            self.assertEqual(response.headers.get("location"), "/admin/login")
                        self.assertNotIn("<html", response.text.lower())
                        self.assertNotIn("function init", response.text)
        finally:
            data_dir.cleanup()

    def test_question_length_limit_syncs_from_server_limits(self):
        app_js = (Path(__file__).parents[2] / "web" / "user" / "app.js").read_text(encoding="utf-8")
        self.assertIn("applyQuestionLimit(session?.limits?.max_question_chars)", app_js)
        self.assertIn("questionInput.maxLength = parsed", app_js)
        self.assertIn("${count}/${maxChars} ký tự", app_js)
        self.assertNotIn("${count}/500 ký tự", app_js)

    def test_part_summaries_use_distinct_source_key_and_show_auto_summary_note(self):
        app_js = (Path(__file__).parents[2] / "web" / "user" / "app.js").read_text(encoding="utf-8")
        self.assertIn('source.part_summary ? "part" : "source"', app_js)
        self.assertIn("part_summary: true", app_js)
        self.assertIn("card.dataset.sourceKey = sourceKey(partSource)", app_js)
        self.assertIn("Tóm tắt tự động từng phần bài giảng", app_js)
