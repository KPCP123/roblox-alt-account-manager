# tests/test_workflow.py
import tempfile
import unittest
from pathlib import Path

from roblox_alt_manager.network import AdapterInfo
from roblox_alt_manager.vault import Vault
from roblox_alt_manager.workflow import WorkflowDeps, WorkflowError, run_clean_switch


class TestWorkflow(unittest.TestCase):
    def _make_vault_and_tmac(self, tmp: str) -> tuple[Vault, str, str]:
        tmac = Path(tmp) / "TMAC.exe"
        tmac.write_bytes(b"fake")
        vault = Vault(Path(tmp) / "vault.json")
        acc = vault.add_account("AltMain", "secret-cookie-abc")
        vault.set_active_account(acc.id)
        return vault, str(tmac), acc.id

    def test_clean_switch_happy_path_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, acc_id = self._make_vault_and_tmac(tmp)
            events: list[str] = []

            def fake_kill():
                events.append("kill")
                return ["RobloxPlayerBeta.exe"]

            def fake_wipe():
                # Step 2 must have cleared active_account_id BEFORE Step 3 wipes LocalStorage
                self.assertIsNone(vault.active_account_id)
                events.append("wipe")
                return Path(tmp) / "Roblox" / "LocalStorage", 4

            def fake_rotate(path, adapter):
                events.append(f"rotate:{adapter}")
                return ("AA-BB-CC-DD-EE-01", "02-11-22-33-44-55")

            def fake_mint(cookie):
                self.assertEqual(cookie, "secret-cookie-abc")
                events.append("mint")
                return "TICKET_1"

            def fake_launch_uri(uri):
                self.assertIn("gameinfo:TICKET_1", uri)
                events.append("launch_uri")

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: ["RobloxPlayerBeta.exe"],
                kill_roblox=fake_kill,
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=fake_wipe,
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                rotate_mac=fake_rotate,
                mint_ticket=fake_mint,
                launch_uri=fake_launch_uri,
                launch_clean=lambda: Path(tmp) / "RobloxPlayerBeta.exe",
            )

            updates = run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                account_id=acc_id,
                place_id="1818",
                deps=deps,
            )
            self.assertEqual(events, ["kill", "wipe", "rotate:Wi-Fi", "mint", "launch_uri"])
            self.assertEqual(vault.active_account_id, acc_id)
            ok_steps = [u.step for u in updates if u.status == "ok"]
            self.assertEqual(ok_steps, [1, 2, 3, 4, 5])

    def test_clean_switch_dry_run_no_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, acc_id = self._make_vault_and_tmac(tmp)
            mutated = []

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: [],
                kill_roblox=lambda: mutated.append("kill") or [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=lambda: mutated.append("wipe") or (Path(tmp), 0),
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                rotate_mac=lambda p, a: mutated.append("rotate") or ("A", "B"),
                mint_ticket=lambda c: mutated.append("mint") or "T",
                launch_uri=lambda u: mutated.append("launch"),
                launch_clean=lambda: mutated.append("clean") or Path(tmp),
            )

            updates = run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                account_id=acc_id,
                dry_run=True,
                deps=deps,
            )
            self.assertEqual(mutated, [])
            self.assertEqual(vault.active_account_id, acc_id)
            self.assertTrue(any(u.status == "skipped" for u in updates))

    def test_clean_switch_halts_on_step4_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, acc_id = self._make_vault_and_tmac(tmp)
            step5_called = []

            def failing_rotate(path, adapter):
                raise RuntimeError("MAC address did not change")

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: [],
                kill_roblox=lambda: [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=lambda: (Path(tmp) / "Roblox" / "LocalStorage", 1),
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                rotate_mac=failing_rotate,
                mint_ticket=lambda c: step5_called.append("mint") or "T",
                launch_uri=lambda u: step5_called.append("launch"),
                launch_clean=lambda: step5_called.append("clean") or Path(tmp),
            )

            seen = []
            with self.assertRaises(WorkflowError) as ctx:
                run_clean_switch(
                    vault=vault,
                    adapter_name="Wi-Fi",
                    tmac_path=tmac,
                    account_id=acc_id,
                    on_step=seen.append,
                    deps=deps,
                )
            self.assertEqual(ctx.exception.step, 4)
            self.assertEqual(step5_called, [])
            self.assertTrue(any(u.step == 4 and u.status == "failed" for u in seen))

    def test_clean_switch_clean_launch_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, _ = self._make_vault_and_tmac(tmp)
            events = []

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: [],
                kill_roblox=lambda: events.append("kill") or [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=lambda: events.append("wipe") or (Path(tmp) / "Roblox" / "LocalStorage", 2),
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                rotate_mac=lambda p, a: events.append("rotate") or ("AA-BB", "02-CC"),
                mint_ticket=lambda c: events.append("mint") or "T",
                launch_uri=lambda u: events.append("launch_uri"),
                launch_clean=lambda: events.append("launch_clean") or Path(tmp) / "RobloxPlayerBeta.exe",
            )

            run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                clean_launch=True,
                deps=deps,
            )
            self.assertEqual(events, ["kill", "wipe", "rotate", "launch_clean"])
            self.assertIsNone(vault.active_account_id)


if __name__ == "__main__":
    unittest.main()
