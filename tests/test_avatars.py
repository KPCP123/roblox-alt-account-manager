# tests/test_avatars.py
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from urllib.error import URLError

from roblox_alt_manager import avatars

_FAKE_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake"


class _FakeResp:
    def __init__(self, body: bytes):
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestAvatars(unittest.TestCase):
    def test_cache_path_sanitizes_traversal_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(os.path.realpath(tmp))
            p1 = avatars.cache_path_for(r"../evil\..\name", root)
            p2 = avatars.cache_path_for("...", root)
            self.assertTrue(p1.resolve().is_relative_to(root))
            self.assertTrue(p2.resolve().is_relative_to(root))
            self.assertEqual(p1.suffix, ".png")

    def test_fetch_avatars_batch_downloads_caches_and_reuses_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            calls: list[str] = []

            def fake_opener(req, timeout=10):
                url = req.full_url if hasattr(req, "full_url") else str(req)
                calls.append(url)
                if "users.roblox.com" in url:
                    return _FakeResp(json.dumps({"data": [{"requestedUsername": "AltOne", "id": 42}]}).encode())
                if "thumbnails.roblox.com" in url:
                    return _FakeResp(
                        json.dumps(
                            {"data": [{"targetId": 42, "state": "Completed", "imageUrl": "https://tr.rbxcdn.com/42.png"}]}
                        ).encode()
                    )
                if "tr.rbxcdn.com" in url:
                    return _FakeResp(_FAKE_PNG)
                raise AssertionError(f"Unexpected URL: {url}")

            first = avatars.fetch_avatars_batch(["AltOne"], cache_dir=cache_dir, opener=fake_opener)
            self.assertEqual(len(calls), 3)
            self.assertIn("altone", first)
            self.assertTrue(first["altone"].startswith("data:image/png;base64,"))

            # Second call hits disk cache with 0 network calls
            calls.clear()
            second = avatars.fetch_avatars_batch(["AltOne"], cache_dir=cache_dir, opener=fake_opener)
            self.assertEqual(calls, [])
            self.assertEqual(second["altone"], first["altone"])

    def test_fetch_avatars_batch_handles_offline_gracefully(self):
        with tempfile.TemporaryDirectory() as tmp:
            def offline_opener(req, timeout=10):
                raise URLError("offline")

            res = avatars.fetch_avatars_batch(["AltOne", "AltTwo"], cache_dir=Path(tmp), opener=offline_opener)
            self.assertEqual(res, {})

    def test_fetch_avatars_by_ids_chunks_by_100_skips_users_api_and_streams_batches(self):
        with tempfile.TemporaryDirectory() as tmp:
            users = [(1000 + i, f"User{i}") for i in range(105)]
            thumb_chunks: list[list[str]] = []
            batches: list[dict[str, str]] = []

            def fake_opener(req, timeout=10):
                url = req.full_url if hasattr(req, "full_url") else str(req)
                if "users.roblox.com" in url:
                    raise AssertionError("fetch_avatars_by_ids must not call users.roblox.com")
                if "thumbnails.roblox.com" in url:
                    ids_str = url.split("userIds=")[1].split("&")[0]
                    id_list = [x for x in ids_str.split(",") if x]
                    thumb_chunks.append(id_list)
                    return _FakeResp(
                        json.dumps({
                            "data": [
                                {"targetId": int(uid), "state": "Completed", "imageUrl": f"https://tr.rbxcdn.com/{uid}.png"}
                                for uid in id_list
                            ]
                        }).encode()
                    )
                if "tr.rbxcdn.com" in url:
                    return _FakeResp(_FAKE_PNG)
                raise AssertionError(f"Unexpected URL: {url}")

            res = avatars.fetch_avatars_by_ids(
                users,
                cache_dir=Path(tmp),
                opener=fake_opener,
                on_batch=lambda chunk: batches.append(chunk),
            )
            self.assertEqual(len(thumb_chunks), 2)
            self.assertEqual(len(thumb_chunks[0]), 100)
            self.assertEqual(len(thumb_chunks[1]), 5)
            self.assertEqual(len(batches), 2)
            self.assertEqual(len(batches[0]), 100)
            self.assertEqual(len(batches[1]), 5)
            self.assertEqual(len(res), 105)
            self.assertIn("user0", res)
            self.assertIn("user104", res)


if __name__ == "__main__":
    unittest.main()
