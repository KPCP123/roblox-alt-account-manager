# tests/test_network.py
import json
import socket
import unittest
import unittest.mock

from roblox_alt_manager import network


class TestNetwork(unittest.TestCase):
    def test_build_tmac_args_rotate(self):
        self.assertEqual(
            network.build_tmac_args("Wi-Fi"),
            ["-n", "Wi-Fi", "-r02", "-re", "-s"],
        )

    def test_build_tmac_args_restore(self):
        self.assertEqual(
            network.build_tmac_args("Wi-Fi", restore=True),
            ["-n", "Wi-Fi", "-m", "-re", "-s"],
        )

    def test_parse_net_adapters_json_single_and_list(self):
        single = json.dumps({
            "Name": "Wi-Fi",
            "Status": "Up",
            "MacAddress": "AA-BB-CC-DD-EE-01",
            "InterfaceDescription": "Generic Wi-Fi Adapter",
        })
        parsed_single = network.parse_net_adapters_json(single)
        self.assertEqual(len(parsed_single), 1)
        self.assertEqual(parsed_single[0].name, "Wi-Fi")
        self.assertEqual(parsed_single[0].mac, "AA-BB-CC-DD-EE-01")

        many = json.dumps([
            {"Name": "Wi-Fi", "Status": "Up", "MacAddress": "AA-BB-CC-DD-EE-01", "InterfaceDescription": "WiFi"},
            {"Name": "Ethernet", "Status": "Disconnected", "MacAddress": "AA-BB-CC-DD-EE-02", "InterfaceDescription": "Eth"},
        ])
        parsed_many = network.parse_net_adapters_json(many)
        self.assertEqual([a.name for a in parsed_many], ["Wi-Fi", "Ethernet"])
        self.assertEqual(network.parse_net_adapters_json("  "), [])

    def test_rotate_mac_verifies_change_and_connectivity(self):
        snapshots = iter([
            network.AdapterInfo("Wi-Fi", "Up", "AA-BB-CC-DD-EE-01"),
            network.AdapterInfo("Wi-Fi", "Disconnected", "AA-BB-CC-DD-EE-01"),
            network.AdapterInfo("Wi-Fi", "Up", "02-11-22-33-44-55"),
        ])
        tmac_calls = []
        connectivity_calls = []

        old_mac, new_mac = network.rotate_mac_and_verify(
            tmac_path=r"C:\TMAC.exe",
            adapter_name="Wi-Fi",
            timeout=5.0,
            get_adapter_fn=lambda _: next(snapshots),
            run_tmac_fn=lambda path, args: tmac_calls.append((path, args)) or 0,
            wait_conn_fn=lambda: connectivity_calls.append(True) or True,
            sleep_fn=lambda _: None,
        )
        self.assertEqual((old_mac, new_mac), ("AA-BB-CC-DD-EE-01", "02-11-22-33-44-55"))
        self.assertEqual(tmac_calls, [(r"C:\TMAC.exe", ["-n", "Wi-Fi", "-r02", "-re", "-s"])])
        self.assertEqual(len(connectivity_calls), 1)

    def test_rotate_mac_fails_when_mac_unchanged(self):
        with self.assertRaises(RuntimeError) as ctx:
            network.rotate_mac_and_verify(
                tmac_path=r"C:\TMAC.exe",
                adapter_name="Wi-Fi",
                timeout=0.05,
                get_adapter_fn=lambda _: network.AdapterInfo("Wi-Fi", "Up", "AA-BB-CC-DD-EE-01"),
                run_tmac_fn=lambda path, args: 0,
                wait_conn_fn=lambda: True,
                sleep_fn=lambda _: None,
            )
        self.assertIn("did not change", str(ctx.exception).lower())

    def test_wait_for_connectivity_retries_transient_dns(self):
        attempts = {"n": 0}

        def fake_resolver(host, port):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise socket.gaierror("temporary dns failure")
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("128.116.0.1", 443))]

        ok = network.wait_for_connectivity(
            timeout=5.0,
            resolver=fake_resolver,
            sleep_fn=lambda _: None,
        )
        self.assertTrue(ok)
        self.assertEqual(attempts["n"], 3)

    def test_relaunch_as_admin_uses_runas_and_module_args(self):
        from pathlib import Path
        seen = []

        def ok_exec(sei):
            seen.append((sei.lpVerb, sei.lpFile, sei.lpParameters, sei.lpDirectory, sei.fMask, sei.nShow))
            return 1

        self.assertTrue(
            network.relaunch_as_admin(
                executable=r"C:\Python\python.exe",
                cwd=None,
                frozen=False,
                shell_exec=ok_exec,
            )
        )
        expected_dir = str(Path(network.__file__).resolve().parent.parent)
        self.assertEqual(
            seen[0],
            ("runas", r"C:\Python\python.exe", "-m roblox_alt_manager", expected_dir, 0x00000140, 1),
        )

        seen.clear()
        self.assertTrue(
            network.relaunch_as_admin(
                executable=r"C:\App\RobloxAltManager.exe",
                argv=["--minimized"],
                cwd=r"C:\App",
                frozen=True,
                shell_exec=ok_exec,
            )
        )
        self.assertEqual(seen[0], ("runas", r"C:\App\RobloxAltManager.exe", "--minimized", r"C:\App", 0x00000140, 1))

        with self.assertRaises(PermissionError):
            network.relaunch_as_admin(
                executable=r"C:\Python\python.exe",
                cwd=r"C:\Work",
                frozen=False,
                shell_exec=lambda _sei: 0,
            )

    def test_relaunch_as_admin_prefers_pythonw_and_detects_early_crash(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            py = Path(tmp) / "python.exe"
            pyw = Path(tmp) / "pythonw.exe"
            py.write_bytes(b"MZ")
            pyw.write_bytes(b"MZ")
            seen = []

            def fake_exec(sei):
                seen.append(sei.lpFile)
                sei.hProcess = 1234
                return 1

            with unittest.mock.patch.object(network.sys, "executable", str(py)):
                self.assertTrue(
                    network.relaunch_as_admin(
                        frozen=False,
                        shell_exec=fake_exec,
                        wait_process=lambda _h: None,
                    )
                )
            self.assertEqual(seen[0], str(pyw))

            with self.assertRaises(RuntimeError):
                network.relaunch_as_admin(
                    executable=str(py),
                    frozen=False,
                    shell_exec=fake_exec,
                    wait_process=lambda _h: 1,
                )

    def test_run_tmac_elevated_uses_open_when_admin_and_runas_when_non_admin(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            fake_tmac = Path(tmp) / "TMAC.exe"
            fake_tmac.write_bytes(b"MZ")
            seen_exec: list[tuple] = []
            seen_wait: list[tuple[int, int]] = []

            def ok_exec(sei):
                seen_exec.append(
                    (sei.lpVerb, sei.lpFile, sei.lpParameters, sei.lpDirectory, sei.fMask, sei.nShow)
                )
                sei.hProcess = 4321
                return 1

            def ok_wait(handle, timeout_ms):
                seen_wait.append((handle, timeout_ms))
                return 0

            with unittest.mock.patch("roblox_alt_manager.network.is_admin", return_value=True):
                rc = network.run_tmac_elevated(
                    str(fake_tmac),
                    ["-n", "Wi-Fi", "-r02", "-re", "-s"],
                    shell_exec=ok_exec,
                    wait_process=ok_wait,
                )

            self.assertEqual(rc, 0)
            self.assertEqual(
                seen_exec[0],
                ("open", str(fake_tmac), "-n Wi-Fi -r02 -re -s", str(fake_tmac.parent), 0x00000140, 0),
            )
            self.assertEqual(seen_wait[0], (4321, 75000))

            seen_exec.clear()
            with unittest.mock.patch("roblox_alt_manager.network.is_admin", return_value=False):
                rc2 = network.run_tmac_elevated(
                    str(fake_tmac),
                    ["-n", "Wi-Fi", "-r02", "-re", "-s"],
                    shell_exec=ok_exec,
                    wait_process=lambda _h, _ms: 3,
                )

            self.assertEqual(rc2, 3)
            self.assertEqual(seen_exec[0][0], "runas")

    def test_run_tmac_elevated_raises_timeout_and_permission_errors(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            fake_tmac = Path(tmp) / "TMAC.exe"
            fake_tmac.write_bytes(b"MZ")

            def ok_exec(sei):
                sei.hProcess = 99
                return 1

            with unittest.mock.patch("roblox_alt_manager.network.is_admin", return_value=True):
                with self.assertRaises(TimeoutError) as ctx:
                    network.run_tmac_elevated(
                        str(fake_tmac),
                        ["-n", "Wi-Fi", "-r02", "-re", "-s"],
                        timeout=75.0,
                        shell_exec=ok_exec,
                        wait_process=lambda _h, _ms: None,
                    )
                self.assertIn("75s", str(ctx.exception))

                with self.assertRaises(PermissionError):
                    network.run_tmac_elevated(
                        str(fake_tmac),
                        ["-n", "Wi-Fi", "-r02", "-re", "-s"],
                        shell_exec=lambda _sei: 0,
                    )

    def test_list_adapters_passes_stdin_devnull(self):
        import subprocess

        seen: list[dict] = []

        def fake_runner(cmd, **kwargs):
            seen.append(dict(kwargs))
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

        self.assertEqual(network.list_adapters(runner=fake_runner), [])
        self.assertEqual(seen[0].get("stdin"), subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
