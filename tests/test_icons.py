# tests/test_icons.py
import struct
import sys
import tempfile
import unittest
from pathlib import Path

from roblox_alt_manager import icons


class TestIcons(unittest.TestCase):
    def test_encode_rgba_png_header_and_dimensions(self):
        rgba = bytes([255, 0, 0, 255] * 16)
        png = icons.encode_rgba_png(4, 4, rgba)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h = struct.unpack(">II", png[16:24])
        self.assertEqual((w, h), (4, 4))
        self.assertTrue(icons.png_to_data_uri(png).startswith("data:image/png;base64,"))

    def test_extract_exe_icon_png_from_python_exe(self):
        png = icons.extract_exe_icon_png(sys.executable, size=16)
        self.assertIsNotNone(png)
        assert png is not None
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h = struct.unpack(">II", png[16:24])
        self.assertEqual((w, h), (16, 16))

    def test_extract_exe_icon_png_handles_missing_and_non_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.exe"
            txt = Path(tmp) / "plain.txt"
            txt.write_text("not an exe", encoding="utf-8")
            self.assertIsNone(icons.extract_exe_icon_png(missing))
            self.assertIsNone(icons.extract_exe_icon_png(tmp))
            self.assertIsNone(icons.extract_exe_icon_png(txt))

    def test_make_fallback_icon_png_user_and_launcher(self):
        for kind in ("user", "launcher"):
            png = icons.make_fallback_icon_png(kind=kind, size=16)
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
            w, h = struct.unpack(">II", png[16:24])
            self.assertEqual((w, h), (16, 16))


if __name__ == "__main__":
    unittest.main()
