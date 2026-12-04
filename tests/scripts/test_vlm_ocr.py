"""scripts/eval/vlm_ocr.py: chép chữ bằng VLM (giả lập model, không cần GPU)."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from scripts.eval import vlm_ocr
from vskr.pipeline import vlm


class TestVlmOcr(unittest.TestCase):
    def test_answer_lines_drop_blanks_and_code_fences(self):
        answer = "```text\nCREATE DATABASE SQLDBQuery1\n\n  -- Tạo DB 2  \n```"
        self.assertEqual(vlm_ocr.answer_lines(answer), ["CREATE DATABASE SQLDBQuery1", "-- Tạo DB 2"])
        self.assertEqual(vlm_ocr.answer_lines(None), [])

    def test_transcribe_asks_once_per_image_with_the_verbatim_prompt(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for name in ("img_02.jpg", "img_01.jpg"):
            Image.new("RGB", (2560, 1440), "white").save(tmp / name)
        prompts, sizes = [], []

        def caption(_torch, _processor, _model, image, prompt, _max_tokens):
            prompts.append(prompt)
            sizes.append(image.size)
            return "Hệ điều hành\nTiến trình"

        images = sorted(tmp.iterdir())
        with mock.patch.object(vlm, "_caption", side_effect=caption):
            result = vlm_ocr.transcribe(images, (None, None, None), 1280 * 720, 64, log=lambda line: None)
        self.assertEqual(list(result), ["img_01.jpg", "img_02.jpg"])
        self.assertEqual(result["img_01.jpg"], ["Hệ điều hành", "Tiến trình"])
        self.assertEqual(prompts, [vlm_ocr.PROMPT] * 2)
        self.assertLessEqual(sizes[0][0] * sizes[0][1], 1280 * 720)  # ảnh lớn được thu nhỏ


if __name__ == "__main__":
    unittest.main()
