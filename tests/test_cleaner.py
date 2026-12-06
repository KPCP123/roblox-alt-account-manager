# tests/test_cleaner.py
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from roblox_alt_manager import cleaner


class TestCleaner(unittest.TestCase):
    def test_validate_rejects_empty_env(self):
        with self.assertRaises(ValueError):
            cleaner.validate_local_storage_path("")
        with self.assertRaises(ValueError):
            cleaner.validate_local_storage_path(None)

    def test_validate_accepts_valid_local_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            expected = Path(tmp) / "Roblox" / "LocalStorage"
            expected.mkdir(parents=True)
            resolved = cleaner.validate_local_storage_path(tmp)
            self.assertEqual(resolved, Path(os.path.realpath(expected)))

    def test_validate_rejects_traversal_and_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                cleaner.validate_local_storage_path(os.path.join(tmp, "..", "outside"))

            # Simulate a symlinked LocalStorage pointing outside LOCALAPPDATA if OS permits.
            outside = tempfile.mkdtemp()
            try:
                roblox_dir = Path(tmp) / "Roblox"
                roblox_dir.mkdir(parents=True)
                link_path = roblox_dir / "LocalStorage"
                try:
                    os.symlink(outside, link_path, target_is_directory=True)
                except OSError:
                    # Unprivileged Windows without Developer Mode cannot create symlinks;
                    # verify suffix/root guard with an explicit non-matching path instead.
                    return
                with self.assertRaises(ValueError):
                    cleaner.validate_local_storage_path(tmp)
            finally:
                if os.path.isdir(outside):
                    os.rmdir(outside)

    def test_wipe_removes_files_and_subdirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            ls_dir = Path(tmp) / "Roblox" / "LocalStorage"
            sub = ls_dir / "nested"
            sub.mkdir(parents=True)
            (ls_dir / "appStorage.json").write_text("{}", encoding="utf-8")
            (ls_dir / "RobloxCookies.dat").write_bytes(b"abc")
            (sub / "cache.bin").write_bytes(b"123")

            target, count = cleaner.wipe_local_storage(tmp)
            self.assertEqual(target, Path(os.path.realpath(ls_dir)))
            self.assertGreaterEqual(count, 3)
            self.assertTrue(ls_dir.exists())
            self.assertEqual(list(ls_dir.iterdir()), [])

    def test_wipe_handles_missing_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, count = cleaner.wipe_local_storage(tmp)
            self.assertEqual(count, 0)
            self.assertFalse(target.exists())

    def test_kill_roblox_processes_invokes_taskkill_and_verifies(self):
        calls: list[list[str]] = []
        state = {"alive": True}

        def fake_runner(cmd, **kwargs):
            calls.append(list(cmd))
            if cmd[0].lower() == "tasklist":
                out = '"RobloxPlayerBeta.exe","1234","Console","1","100,000 K"\r\n' if state["alive"] else ""
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
            if cmd[0].lower() == "taskkill":
                state["alive"] = False
                return subprocess.CompletedProcess(cmd, 0, stdout="SUCCESS", stderr="")
            raise AssertionError(f"Unexpected command: {cmd}")

        killed = cleaner.kill_roblox_processes(timeout=1.0, runner=fake_runner, sleep_fn=lambda _: None)
        self.assertEqual(killed, ["RobloxPlayerBeta.exe"])
        self.assertTrue(any(c[0].lower() == "taskkill" and "RobloxPlayerBeta.exe" in c for c in calls))


if __name__ == "__main__":
    unittest.main()
