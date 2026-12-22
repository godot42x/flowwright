from __future__ import annotations

import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from flowwright.web_driver import (
    WebDriverError,
    _key_spec,
    find_chrome,
    image_diff_ratio,
    screenshot_metrics,
)
from flowwright.image import read_png_bytes


def png_rgb(width: int, height: int, pixel) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        )

    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            r, g, b = pixel(x, y)
            raw.extend((r & 0xFF, g & 0xFF, b & 0xFF))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + chunk(b"IEND", b"")
    )


class WebDriverCoreTests(unittest.TestCase):
    def test_find_chrome_accepts_explicit_path_and_env(self):
        with tempfile.TemporaryDirectory() as temporary:
            chrome = Path(temporary) / "chrome"
            chrome.write_text("#!/bin/sh\n", encoding="utf-8")
            self.assertEqual(find_chrome(chrome), chrome)
            with mock.patch.dict(os.environ, {"FLOWWRIGHT_CHROME": str(chrome)}):
                self.assertEqual(find_chrome(), chrome)
            with mock.patch.dict(os.environ, {"FLOWWRIGHT_CHROME": str(chrome) + ".missing"}):
                with self.assertRaises(WebDriverError):
                    find_chrome()
        with self.assertRaises(WebDriverError):
            find_chrome("/no/such/chrome")

    def test_key_specs_cover_named_and_character_keys(self):
        self.assertEqual(_key_spec("space")["code"], "Space")
        self.assertEqual(_key_spec("Space")["code"], "Space")
        self.assertEqual(_key_spec("j")["code"], "KeyJ")
        self.assertEqual(_key_spec("j")["text"], "j")
        self.assertEqual(_key_spec("Enter")["vk"], 13)
        with self.assertRaises(WebDriverError):
            _key_spec("not-a-key")

    def test_screenshot_metrics_and_image_ratio_use_core_png_reader(self):
        png = png_rgb(20, 20, lambda x, y: (0, 200, 0) if y >= 10 else (16, 16, 20))
        image, metrics = screenshot_metrics(
            png, {"x": 0, "y": 10, "w": 20, "h": 10, "vw": 20, "vh": 20}
        )
        self.assertEqual((image.width, image.height, image.channels), (20, 20, 3))
        self.assertEqual(metrics["samples"], 50)
        self.assertEqual(metrics["bodyRatio"], 0.0)
        self.assertEqual(metrics["greenRatio"], 1.0)
        changed = png_rgb(20, 20, lambda x, y: (0, 0, 0))
        other = read_png_bytes(changed, "changed")
        self.assertGreater(image_diff_ratio(image, other), 0.0)
        self.assertEqual(image_diff_ratio(image, image), 0.0)
        tiny = read_png_bytes(png_rgb(10, 10, lambda x, y: (0, 0, 0)), "tiny")
        self.assertEqual(image_diff_ratio(image, tiny), 1.0)


if __name__ == "__main__":
    unittest.main()
