# tests/test_workflow.py
import tempfile
import unittest
from pathlib import Path

from roblox_alt_manager.launchers import LauncherInfo
from roblox_alt_manager.network import AdapterInfo
from roblox_alt_manager.vault import Vault
from roblox_alt_manager.workflow import WorkflowDeps, WorkflowError, run_clean_switch, run_preflight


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

    def test_clean_switch_uses_selected_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, acc_id = self._make_vault_and_tmac(tmp)
            exe = Path(tmp) / "Bloxstrap.exe"
            exe.write_bytes(b"MZ")
            launcher = LauncherInfo("bloxstrap", "Bloxstrap", "bloxstrap", exe)
            spawned = []

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: [],
                kill_roblox=lambda: [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=lambda: (Path(tmp) / "Roblox" / "LocalStorage", 0),
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                rotate_mac=lambda p, a: ("AA-BB", "02-CC"),
                mint_ticket=lambda c: "TICKET_BLOX",
                spawn_launcher=lambda l, uri: spawned.append((l, uri)) or [str(l.exe_path), "-player", uri or ""],
            )

            updates = run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                account_id=acc_id,
                launcher=launcher,
                deps=deps,
            )
            self.assertEqual(len(spawned), 1)
            self.assertEqual(spawned[0][0], launcher)
            self.assertIn("gameinfo:TICKET_BLOX", spawned[0][1])
            self.assertTrue(any(u.step == 5 and "Bloxstrap" in u.detail for u in updates))

    def test_clean_launch_uses_selected_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, _ = self._make_vault_and_tmac(tmp)
            exe = Path(tmp) / "Fishstrap.exe"
            exe.write_bytes(b"MZ")
            launcher = LauncherInfo("fishstrap", "Fishstrap", "fishstrap", exe)
            spawned = []

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: [],
                kill_roblox=lambda: [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=lambda: (Path(tmp) / "Roblox" / "LocalStorage", 0),
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                rotate_mac=lambda p, a: ("AA-BB", "02-CC"),
                spawn_launcher=lambda l, uri: spawned.append((l, uri)) or [str(l.exe_path), "-player"],
            )

            run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                clean_launch=True,
                launcher=launcher,
                deps=deps,
            )
            self.assertEqual(spawned, [(launcher, None)])

    def test_preflight_and_workflow_fail_cleanly_on_missing_or_dir_launcher(self):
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
            )

            for bad_path in (Path(tmp) / "MovedLauncher.exe", Path(tmp)):
                bad_launcher = LauncherInfo("custom", "Custom", "custom", bad_path)
                report = run_preflight(tmac_path=tmac, adapter_name="Wi-Fi", launcher=bad_launcher, deps=deps)
                self.assertFalse(report.launcher_ok)
                self.assertTrue(any("launcher" in e.lower() for e in report.errors))

                with self.assertRaises(WorkflowError) as ctx:
                    run_clean_switch(
                        vault=vault,
                        adapter_name="Wi-Fi",
                        tmac_path=tmac,
                        account_id=acc_id,
                        launcher=bad_launcher,
                        deps=deps,
                    )
                self.assertEqual(ctx.exception.step, 1)
                self.assertEqual(mutated, [])

    def test_multi_instance_with_active_roblox_skips_kill_and_mac_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, acc_id = self._make_vault_and_tmac(tmp)
            exe = Path(tmp) / "RobloxPlayerBeta.exe"
            exe.write_bytes(b"MZ")
            launcher = LauncherInfo("roblox", "Official Roblox", "roblox", exe)
            calls: list = []

            def fake_wipe(skip_locked=False):
                calls.append(("wipe", skip_locked))
                return Path(tmp) / "Roblox" / "LocalStorage", 1

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: ["RobloxPlayerBeta.exe"],
                kill_roblox=lambda: calls.append(("kill",)) or [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=fake_wipe,
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                rotate_mac=lambda p, a: calls.append(("rotate",)) or ("A", "B"),
                mint_ticket=lambda c: "TICKET_MI",
                spawn_launcher=lambda l, uri: calls.append(("spawn", uri)) or [str(l.exe_path)],
            )

            updates = run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                account_id=acc_id,
                launcher=launcher,
                multi_instance=True,
                deps=deps,
            )
            self.assertEqual([c[0] for c in calls], ["wipe", "spawn"])
            self.assertEqual(calls[0], ("wipe", True))
            by_step = {u.step: u.status for u in updates if u.status in ("ok", "skipped")}
            self.assertEqual(by_step[1], "skipped")
            self.assertEqual(by_step[4], "skipped")
            self.assertEqual(by_step[5], "ok")

    def test_multi_instance_with_no_running_roblox_still_rotates_mac(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, acc_id = self._make_vault_and_tmac(tmp)
            exe = Path(tmp) / "RobloxPlayerBeta.exe"
            exe.write_bytes(b"MZ")
            launcher = LauncherInfo("roblox", "Official Roblox", "roblox", exe)
            calls: list = []

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: [],
                kill_roblox=lambda: calls.append("kill") or [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=lambda skip_locked=False: calls.append(("wipe", skip_locked)) or (Path(tmp), 0),
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                rotate_mac=lambda p, a: calls.append("rotate") or ("AA-BB", "02-CC"),
                mint_ticket=lambda c: "TICKET_MI2",
                spawn_launcher=lambda l, uri: calls.append("spawn") or [str(l.exe_path)],
            )

            updates = run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                account_id=acc_id,
                launcher=launcher,
                multi_instance=True,
                deps=deps,
            )
            self.assertEqual(calls, [("wipe", True), "rotate", "spawn"])
            by_step = {u.step: u.status for u in updates if u.status in ("ok", "skipped")}
            self.assertEqual(by_step[1], "skipped")
            self.assertEqual(by_step[4], "ok")
            self.assertEqual(by_step[5], "ok")

    def test_clean_switch_passes_game_id_for_server_join(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, acc_id = self._make_vault_and_tmac(tmp)
            exe = Path(tmp) / "RobloxPlayerBeta.exe"
            exe.write_bytes(b"MZ")
            launcher = LauncherInfo("roblox", "Official Roblox", "roblox", exe)
            spawned: list[str | None] = []

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: [],
                kill_roblox=lambda: [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=lambda skip_locked=False: (Path(tmp), 0),
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                rotate_mac=lambda p, a: ("AA-BB", "02-CC"),
                mint_ticket=lambda c: "TICKET_JOB",
                spawn_launcher=lambda l, uri: spawned.append(uri) or [str(l.exe_path)],
            )

            run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                account_id=acc_id,
                place_id="1818",
                game_id="job-abc-999",
                launcher=launcher,
                deps=deps,
            )
            self.assertEqual(len(spawned), 1)
            assert spawned[0] is not None
            self.assertIn("RequestGameJob", spawned[0])
            self.assertIn("job-abc-999", spawned[0])

            with self.assertRaises(WorkflowError) as ctx:
                run_clean_switch(
                    vault=vault,
                    adapter_name="Wi-Fi",
                    tmac_path=tmac,
                    account_id=acc_id,
                    place_id="",
                    game_id="job-abc-999",
                    launcher=launcher,
                    deps=deps,
                )
            self.assertEqual(ctx.exception.step, 1)

    def test_multi_instance_clean_launch_preserves_active_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, acc_id = self._make_vault_and_tmac(tmp)
            exe = Path(tmp) / "RobloxPlayerBeta.exe"
            exe.write_bytes(b"MZ")
            launcher = LauncherInfo("roblox", "Official Roblox", "roblox", exe)
            spawned = []

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: ["RobloxPlayerBeta.exe"],
                kill_roblox=lambda: [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=lambda skip_locked=False: (Path(tmp) / "Roblox" / "LocalStorage", 0),
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                rotate_mac=lambda p, a: ("AA-BB", "02-CC"),
                spawn_launcher=lambda l, uri: spawned.append((l, uri)) or [str(l.exe_path)],
            )

            updates = run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                clean_launch=True,
                launcher=launcher,
                multi_instance=True,
                deps=deps,
            )
            self.assertEqual(vault.active_account_id, acc_id)
            by_step = {u.step: u.status for u in updates if u.status in ("ok", "skipped")}
            self.assertEqual(by_step[2], "skipped")
            self.assertEqual(by_step[5], "ok")

    def test_multi_instance_step3_logs_removed_and_skipped_locked_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, acc_id = self._make_vault_and_tmac(tmp)
            exe = Path(tmp) / "RobloxPlayerBeta.exe"
            exe.write_bytes(b"MZ")
            launcher = LauncherInfo("roblox", "Official Roblox", "roblox", exe)

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: ["RobloxPlayerBeta.exe"],
                kill_roblox=lambda: [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=lambda skip_locked=False: (
                    Path(tmp) / "Roblox" / "LocalStorage",
                    2,
                    ["memProfStorage1.json"],
                ),
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                mint_ticket=lambda c: "TICKET_MI3",
                spawn_launcher=lambda l, uri: [str(l.exe_path)],
            )

            updates = run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                account_id=acc_id,
                launcher=launcher,
                multi_instance=True,
                deps=deps,
            )
            step3 = [u for u in updates if u.step == 3 and u.status == "ok"][0]
            self.assertIn("2", step3.detail)
            self.assertIn("1", step3.detail)
            self.assertIn("memProfStorage1.json", step3.detail)

    def test_multi_instance_clean_switch_tracks_multiple_active_and_single_resets(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, tmac, acc_a_id = self._make_vault_and_tmac(tmp)
            acc_b = vault.add_account("AltUser2", "cookie-2")
            exe = Path(tmp) / "RobloxPlayerBeta.exe"
            exe.write_bytes(b"MZ")
            launcher = LauncherInfo("roblox", "Official Roblox", "roblox", exe)
            calls = []

            deps = WorkflowDeps(
                is_admin=lambda: True,
                list_roblox=lambda: ["RobloxPlayerBeta.exe"],
                kill_roblox=lambda: calls.append("kill") or ["RobloxPlayerBeta.exe"],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=lambda skip_locked=False: (Path(tmp) / "Roblox" / "LocalStorage", 0),
                get_adapter=lambda name: AdapterInfo(name, "Up", "AA-BB-CC-DD-EE-01"),
                rotate_mac=lambda p, a: ("AA-BB", "02-CC"),
                mint_ticket=lambda c: "TICKET_MI_MULTI",
                spawn_launcher=lambda l, uri: [str(l.exe_path)],
            )

            updates = run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                account_id=acc_b.id,
                launcher=launcher,
                multi_instance=True,
                deps=deps,
            )
            by_step = {u.step: u.status for u in updates if u.status in ("ok", "skipped")}
            self.assertEqual(by_step[2], "skipped")
            self.assertEqual(by_step[5], "ok")
            self.assertEqual(vault.active_account_ids, [acc_a_id, acc_b.id])

            # Single-instance Clean Switch kills Roblox, clears previous active IDs, then sets only acc_a_id.
            run_clean_switch(
                vault=vault,
                adapter_name="Wi-Fi",
                tmac_path=tmac,
                account_id=acc_a_id,
                launcher=launcher,
                multi_instance=False,
                deps=deps,
            )
            self.assertEqual(calls, ["kill"])
            self.assertEqual(vault.active_account_ids, [acc_a_id])
            self.assertEqual(vault.active_account_id, acc_a_id)

    def test_preflight_skips_tmac_and_adapter_checks_when_tmac_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "RobloxPlayerBeta.exe"
            exe.write_bytes(b"MZ")
            launcher = LauncherInfo("roblox", "Official Roblox", "roblox", exe)
            deps = WorkflowDeps(
                is_admin=lambda: False,
                list_roblox=lambda: [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                get_adapter=lambda _name: (_ for _ in ()).throw(AssertionError("get_adapter must not run")),
            )

            report = run_preflight(
                tmac_path=str(Path(tmp) / "missing_TMAC.exe"),
                adapter_name="",
                launcher=launcher,
                tmac_enabled=False,
                deps=deps,
            )
            self.assertEqual(report.errors, [])
            self.assertFalse(report.tmac_enabled)
            self.assertFalse(report.tmac_exists)
            self.assertIsNone(report.adapter)

    def test_clean_switch_skips_wipe_and_mac_rotation_when_tmac_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault, _tmac, acc_id = self._make_vault_and_tmac(tmp)
            exe = Path(tmp) / "RobloxPlayerBeta.exe"
            exe.write_bytes(b"MZ")
            launcher = LauncherInfo("roblox", "Official Roblox", "roblox", exe)
            spawned = []
            deps = WorkflowDeps(
                is_admin=lambda: False,
                list_roblox=lambda: [],
                kill_roblox=lambda: [],
                validate_local_storage=lambda: Path(tmp) / "Roblox" / "LocalStorage",
                wipe_local_storage=lambda **kw: self.fail("Clean Switch must preserve LocalStorage with TMAC off"),
                get_adapter=lambda _name: (_ for _ in ()).throw(AssertionError("get_adapter must not run")),
                rotate_mac=lambda _p, _a: (_ for _ in ()).throw(AssertionError("rotate_mac must not run")),
                mint_ticket=lambda _c: "TICKET_NO_TMAC",
                spawn_launcher=lambda l, uri: spawned.append((l, uri)) or [str(l.exe_path)],
            )
            missing_tmac = str(Path(tmp) / "missing_TMAC.exe")

            dry_updates = run_clean_switch(
                vault=vault,
                adapter_name="",
                tmac_path=missing_tmac,
                account_id=acc_id,
                dry_run=True,
                launcher=launcher,
                tmac_enabled=False,
                deps=deps,
            )
            dry_step3 = next(u for u in dry_updates if u.step == 3)
            self.assertEqual(dry_step3.status, "skipped")
            self.assertIn("TMAC disabled", dry_step3.detail)
            self.assertNotIn("would wipe", dry_step3.detail)
            dry_step4 = [u for u in dry_updates if u.step == 4][0]
            self.assertEqual(dry_step4.status, "skipped")
            self.assertIn("TMAC disabled", dry_step4.detail)

            for multi in (False, True):
                spawned.clear()
                updates = run_clean_switch(
                    vault=vault,
                    adapter_name="",
                    tmac_path=missing_tmac,
                    account_id=acc_id,
                    launcher=launcher,
                    multi_instance=multi,
                    tmac_enabled=False,
                    deps=deps,
                )
                by_step = {u.step: u for u in updates if u.status in ("ok", "skipped")}
                self.assertEqual(by_step[1].status, "skipped" if multi else "ok")
                self.assertEqual([u.status for u in updates if u.step == 3], ["skipped"])
                self.assertIn("TMAC disabled", by_step[3].detail)
                self.assertEqual(by_step[4].status, "skipped")
                self.assertIn("TMAC disabled", by_step[4].detail)
                self.assertEqual(by_step[5].status, "ok")
                self.assertEqual(vault.active_account_id, acc_id)
                self.assertEqual(len(spawned), 1)


if __name__ == "__main__":
    unittest.main()
