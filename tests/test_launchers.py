# tests/test_launchers.py
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from roblox_alt_manager import launchers
from roblox_alt_manager.launchers import LauncherInfo


class TestLaunchers(unittest.TestCase):
    def test_detect_launchers_finds_roblox_bloxstrap_fishstrap_and_dedups_registry(self):
        with tempfile.TemporaryDirectory() as tmp:
            v_old = Path(tmp) / "Roblox" / "Versions" / "version-111"
            v_new = Path(tmp) / "Roblox" / "Versions" / "version-222"
            v_old.mkdir(parents=True)
            v_new.mkdir(parents=True)
            exe_old = v_old / "RobloxPlayerBeta.exe"
            exe_new = v_new / "RobloxPlayerBeta.exe"
            exe_old.write_bytes(b"old")
            exe_new.write_bytes(b"new")
            os.utime(exe_old, (1000, 1000))
            os.utime(exe_new, (2000, 2000))

            blox_dir = Path(tmp) / "Bloxstrap"
            blox_dir.mkdir(parents=True)
            blox_exe = blox_dir / "Bloxstrap.exe"
            blox_exe.write_bytes(b"blox")

            fish_dir = Path(tmp) / "Fishstrap"
            fish_dir.mkdir(parents=True)
            fish_exe = fish_dir / "Fishstrap.exe"
            fish_exe.write_bytes(b"fish")

            # Duplicate registry pointing to blox_exe -> deduplicated
            found_dup = launchers.detect_launchers(
                local_appdata=tmp,
                registry_cmd=f'"{blox_exe}" -player "%1"',
            )
            self.assertEqual([l.id for l in found_dup], ["roblox", "bloxstrap", "fishstrap"])
            self.assertEqual(found_dup[0].exe_path, Path(os.path.realpath(exe_new)))

            # Non-standard registry path -> included as registry
            custom_reg_dir = Path(tmp) / "OtherStrap"
            custom_reg_dir.mkdir(parents=True)
            custom_reg_exe = custom_reg_dir / "CustomStrap.exe"
            custom_reg_exe.write_bytes(b"reg")
            found_reg = launchers.detect_launchers(
                local_appdata=tmp,
                registry_cmd=f'"{custom_reg_exe}" -player "%1"',
            )
            self.assertEqual([l.id for l in found_reg], ["roblox", "bloxstrap", "fishstrap", "registry"])
            self.assertEqual(found_reg[-1].exe_path, Path(os.path.realpath(custom_reg_exe)))

    def test_parse_registry_command_quoted_and_unquoted(self):
        self.assertEqual(
            launchers.parse_registry_command(r'"C:\Path With Spaces\Bloxstrap.exe" -player "%1"'),
            Path(r"C:\Path With Spaces\Bloxstrap.exe"),
        )
        self.assertEqual(
            launchers.parse_registry_command(r"C:\Roblox\RobloxPlayerBeta.exe %1"),
            Path(r"C:\Roblox\RobloxPlayerBeta.exe"),
        )
        self.assertIsNone(launchers.parse_registry_command("   "))
        self.assertIsNone(launchers.parse_registry_command(""))

    def test_build_launch_command_flags(self):
        uri = "roblox-player:1+launchmode:app+gameinfo:TICKET"
        r = LauncherInfo("roblox", "Official Roblox", "roblox", Path(r"C:\RobloxPlayerBeta.exe"))
        b = LauncherInfo("bloxstrap", "Bloxstrap", "bloxstrap", Path(r"C:\Bloxstrap.exe"))
        f = LauncherInfo("fishstrap", "Fishstrap", "fishstrap", Path(r"C:\Fishstrap.exe"))
        c_blox = LauncherInfo("custom", "Custom", "custom", Path(r"D:\Tools\Bloxstrap.exe"))
        c_other = LauncherInfo("custom", "Custom", "custom", Path(r"D:\Tools\MyLauncher.exe"))

        self.assertEqual(launchers.build_launch_command(r, uri), [r"C:\RobloxPlayerBeta.exe", uri])
        self.assertEqual(launchers.build_launch_command(r, None), [r"C:\RobloxPlayerBeta.exe"])

        self.assertEqual(launchers.build_launch_command(b, uri), [r"C:\Bloxstrap.exe", "-player", uri])
        self.assertEqual(launchers.build_launch_command(b, None), [r"C:\Bloxstrap.exe", "-player"])

        self.assertEqual(launchers.build_launch_command(f, uri), [r"C:\Fishstrap.exe", "-player", uri])
        self.assertEqual(launchers.build_launch_command(f, None), [r"C:\Fishstrap.exe", "-player"])

        self.assertEqual(launchers.build_launch_command(c_blox, uri), [r"D:\Tools\Bloxstrap.exe", "-player", uri])
        self.assertEqual(launchers.build_launch_command(c_other, uri), [r"D:\Tools\MyLauncher.exe", uri])
        self.assertEqual(launchers.build_launch_command(c_other, None), [r"D:\Tools\MyLauncher.exe"])

    def test_resolve_and_validate_custom_launcher_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt = Path(tmp) / "not_exe.txt"
            txt.write_text("hi", encoding="utf-8")
            valid_exe = Path(tmp) / "MyBootstrap.exe"
            valid_exe.write_bytes(b"MZ")
            missing = Path(tmp) / "Missing.exe"

            with self.assertRaises(ValueError):
                launchers.validate_custom_launcher_path("")
            with self.assertRaises(ValueError):
                launchers.validate_custom_launcher_path(tmp)
            with self.assertRaises(ValueError):
                launchers.validate_custom_launcher_path(txt)
            with self.assertRaises(FileNotFoundError):
                launchers.validate_custom_launcher_path(missing)

            resolved = launchers.validate_custom_launcher_path(valid_exe)
            self.assertEqual(resolved, valid_exe)

            detected = [LauncherInfo("roblox", "Official Roblox", "roblox", valid_exe)]
            chosen_custom = launchers.resolve_launcher("custom", str(valid_exe), detected)
            self.assertEqual(chosen_custom.id, "custom")
            self.assertEqual(chosen_custom.exe_path, valid_exe)

            fallback = launchers.resolve_launcher("", "", detected)
            self.assertEqual(fallback.id, "roblox")

    def test_spawn_launcher_validates_file_and_spawns_detached(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "Bloxstrap.exe"
            exe.write_bytes(b"MZ")
            info = LauncherInfo("bloxstrap", "Bloxstrap", "bloxstrap", exe)
            calls = []

            def fake_spawner(cmd, **kwargs):
                calls.append((cmd, kwargs))

            cmd = launchers.spawn_launcher(info, "roblox-player:1+launchmode:app", spawner=fake_spawner)
            self.assertEqual(cmd, [str(exe), "-player", "roblox-player:1+launchmode:app"])
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0][1].get("close_fds"))
            expected_flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            self.assertEqual(calls[0][1].get("creationflags"), expected_flags)

            exe.unlink()
            with self.assertRaises(FileNotFoundError):
                launchers.spawn_launcher(info, None, spawner=fake_spawner)


if __name__ == "__main__":
    unittest.main()
