"""Tải video từ YouTube: yt-dlp được dùng chương trình chạy JavaScript theo ``ingest.js_runtimes`` (deno, node) nhưng
không bao giờ được tải mã từ GitHub/npm; lỗi YouTube chặn tải được đổi thành lời giải thích tiếng Việt.

Có cả trường hợp ngược: lỗi không phải của yt-dlp hoặc lỗi yt-dlp lạ thì không có lời giải thích (giữ thông báo chung),
và người gọi truyền ``remote_components`` cũng bị bỏ.
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yt_dlp
from yt_dlp.utils import DownloadError, ExtractorError

from vskr.pipeline.ingest import explain_download_error, ytdlp_js_runtimes
from vskr.pipeline.safe_ytdlp import make_safe_youtube_dl

BOT = ("ERROR: [youtube] WoVgH33LWfM: Sign in to confirm you’re not a bot. Use --cookies-from-browser or --cookies "
       "for the authentication.")


class TestJsRuntimes(unittest.TestCase):
    def test_config_list_becomes_yt_dlp_option(self):
        self.assertEqual(ytdlp_js_runtimes({"ingest": {"js_runtimes": ["deno", "Node"]}}), {"deno": {}, "node": {}})
        self.assertEqual(ytdlp_js_runtimes({"ingest": {"js_runtimes": []}}), {})

    def test_safe_downloader_keeps_runtimes_and_never_fetches_remote_code(self):
        safe = make_safe_youtube_dl(yt_dlp)({"quiet": True, "js_runtimes": {"deno": {}, "node": {}},
                                             "remote_components": ["ejs:github", "ejs:npm"]})
        self.assertEqual(set(safe.params["js_runtimes"]), {"deno", "node"})
        self.assertEqual(set(safe.params["remote_components"]), set())

    def test_ingest_passes_runtimes_to_both_yt_dlp_calls(self):
        seen = []

        class FakeYDL:
            def __init__(self, params):
                seen.append(dict(params))

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, _url, download=False):
                if download:
                    return {"requested_downloads": [{"filepath": str(source)}]}
                return {"id": "abc", "title": "Bài 1", "duration": 60, "is_live": False}

        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "source.mp4"
            cfg = {"paths": {"data_dir": temp_dir},
                   "ingest": {"max_duration_s": 900, "max_upload_bytes": 1024, "js_runtimes": ["deno", "node"]}}
            with mock.patch.object(yt_dlp, "YoutubeDL", FakeYDL), \
                    mock.patch("vskr.pipeline.ingest._extract_audio"), \
                    mock.patch("vskr.pipeline.ingest.probe_duration", return_value=60):
                from vskr.pipeline.ingest import ingest

                ingest("https://youtube.com/watch?v=abc", cfg)
        self.assertEqual(len(seen), 2)
        for params in seen:
            self.assertEqual(params["js_runtimes"], {"deno": {}, "node": {}})
            self.assertEqual(params["remote_components"], [])


class TestDownloadRefusals(unittest.TestCase):
    def test_known_youtube_refusals_get_a_vietnamese_explanation(self):
        cases = {
            BOT: "YouTube đang chặn tải tự động",
            "ERROR: [youtube] x: Sign in to confirm your age. This video may be inappropriate for some users.": "giới hạn độ tuổi",
            "ERROR: [youtube] x: Video unavailable. This content isn't available, try again later.": "giới hạn lượt tải",
            "ERROR: [youtube] x: Video unavailable. This content isn’t available, try again later.": "giới hạn lượt tải",
            "ERROR: unable to download video data: HTTP Error 429: Too Many Requests": "giới hạn lượt tải",
            "ERROR: [youtube] x: Private video. Sign in if you've been granted access to this video": "riêng tư",
            "ERROR: unable to download video data: HTTP Error 403: Forbidden": "lỗi 403",
            "ERROR: [youtube] x: Video unavailable": "không xem được",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertIn(expected, explain_download_error(DownloadError(text)))
        self.assertIn("Tải tệp lên", explain_download_error(ExtractorError(BOT, expected=True)))

    def test_other_errors_keep_the_generic_message(self):
        self.assertIsNone(explain_download_error(RuntimeError(BOT)))  # không phải lỗi của yt-dlp
        self.assertIsNone(explain_download_error(ValueError("Không hỗ trợ livestream")))
        self.assertIsNone(explain_download_error(DownloadError("ERROR: [generic] Unsupported URL: https://example.com")))
        # "try again later" ở lỗi khác (không phải câu giới hạn lượt tải của YouTube) không bị hiểu nhầm
        self.assertIsNone(explain_download_error(DownloadError("ERROR: Unable to obtain version info; Please try again later")))


if __name__ == "__main__":
    unittest.main()
