# tests/test_network.py
import json
import socket
import unittest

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


if __name__ == "__main__":
    unittest.main()
