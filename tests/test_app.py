# tests/test_app.py
import json
import re
import tempfile
import unittest
import uuid
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, patch

from roblox_alt_manager.app import BridgeAPI, _resolve_ui_html_path
from roblox_alt_manager.friends import FriendEntry
from roblox_alt_manager.launchers import LauncherInfo
from roblox_alt_manager.multi_instance import MultiInstanceGuard
from roblox_alt_manager.vault import Account, Vault
from roblox_alt_manager.workflow import WorkflowDeps


class TestApp(unittest.TestCase):
    def test_all_buttons_have_hover_descriptions(self):
        html = _resolve_ui_html_path().read_text(encoding="utf-8")
        buttons = re.findall(r"<button\b[^>]*>", html)
        self.assertTrue(buttons)
        for button in buttons:
            self.assertRegex(button, r'\stitle="\S[^"]*"')

        # Each dialog can reuse names like "cancel", so check each creation separately.
        parts = re.split(r'(\w+)\s*=\s*document\.createElement\("button"\)', html)
        self.assertGreater(len(parts), 1)
        for name, body in zip(parts[1::2], parts[2::2]):
            self.assertRegex(body, rf"\b{name}\.title\s*=\s*\S")

    def test_ui_html_has_frameless_titlebar_toggles_and_no_forbidden_controls(self):
        ui_path = Path(__file__).resolve().parent.parent / "roblox_alt_manager" / "ui.html"
        self.assertTrue(ui_path.is_file())
        html = ui_path.read_text(encoding="utf-8")

        for required in (
            "pywebview-drag-region",
            "Dry Run",
            "Multi-Instance",
            "+ Add Account",
            "Capture Session",
            "Import CSV",
            "Copy Password",
            "Rename",
            "Remove",
            "Clean Switch",
            "Clean Launch (New Account)",
            "Friends",
            "btn-sfx",
            "--ease: cubic-bezier(0.22, 1, 0.36, 1)",
            "AudioContext",
            "Launch Another Account",
            "btn-elevate",
            "Run as Admin",
            "Join with Active",
            "refresh_friends_presence",
            "check_friend_server",
            "background: #1a1a1e;",
            "border: 1px solid #2e2e34;",
        ):
            self.assertIn(required, html)

        self.assertNotIn("#93c5fd", html.lower())
        self.assertNotIn("rgba(96, 165, 250", html.lower())

        lower = html.lower()
        for forbidden in ("set cookie", "set tag"):
            self.assertNotIn(forbidden, lower)

    def test_ui_html_has_tmac_toggle_and_expandable_log_accessibility(self):
        ui_path = Path(__file__).resolve().parent.parent / "roblox_alt_manager" / "ui.html"
        html = ui_path.read_text(encoding="utf-8")
        for required in (
            'id="toggle-tmac"',
            'role="switch"',
            'aria-checked',
            'id="log-resize-handle"',
            'role="separator"',
            'aria-orientation="horizontal"',
            'id="btn-log-fullscreen"',
            'aria-expanded',
            'aria-live="polite"',
            "set_log_height",
            "prefers-reduced-motion",
            ":focus-visible",
            "overscroll-behavior: contain",
            "renderTmacState",
        ):
            self.assertIn(required, html)

    def test_bridge_api_account_crud_and_custom_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "v.json"
            exe = Path(tmp) / "CustomStrap.exe"
            exe.write_bytes(b"MZ")
            guard = MultiInstanceGuard(mutex_names=(f"TestApp_{uuid.uuid4().hex}",))
            api = BridgeAPI(
                vault=Vault(vpath),
                guard=guard,
                auto_load_adapters=False,
                enable_avatars=False,
            )
            try:
                secret_cookie = "SECRET_COOKIE_DO_NOT_LEAK"
                added = api.add_account("AltAlpha", secret_cookie)
                self.assertTrue(added["ok"])
                acc_id = added["account"]["id"]

                state = api.get_state()
                dumped = json.dumps(state)
                self.assertNotIn(secret_cookie, dumped)
                self.assertEqual(len(state["accounts"]), 1)
                self.assertEqual(state["accounts"][0]["name"], "AltAlpha")
                self.assertEqual(state["accounts"][0]["status"], "Ready")

                ren = api.rename_account(acc_id, "AltRenamed")
                self.assertTrue(ren["ok"])
                self.assertEqual(api.get_state()["accounts"][0]["name"], "AltRenamed")

                res_l = api.set_custom_launcher(str(exe))
                self.assertTrue(res_l["ok"])
                self.assertTrue(res_l["launcher"]["icon"].startswith("data:image/png;base64,"))
                self.assertEqual(Vault(vpath).launcher_id, "custom")
                self.assertEqual(Vault(vpath).custom_launcher_path, str(exe))

                rem = api.remove_account(acc_id)
                self.assertTrue(rem["ok"])
                self.assertEqual(api.get_state()["accounts"], [])
            finally:
                api.shutdown()

    def test_bridge_api_multi_instance_toggle_persists_and_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "v.json"
            guard = MultiInstanceGuard(mutex_names=(f"TestAppMI_{uuid.uuid4().hex}",))
            api = BridgeAPI(
                vault=Vault(vpath),
                guard=guard,
                auto_load_adapters=False,
                enable_avatars=False,
            )
            try:
                self.assertFalse(guard.is_active)
                res_on = api.set_multi_instance(True)
                self.assertTrue(res_on["ok"])
                self.assertTrue(res_on["multi_instance"])
                self.assertTrue(guard.is_active)
                self.assertTrue(Vault(vpath).multi_instance)

                res_off = api.set_multi_instance(False)
                self.assertTrue(res_off["ok"])
                self.assertFalse(res_off["multi_instance"])
                self.assertFalse(guard.is_active)
                self.assertFalse(Vault(vpath).multi_instance)
            finally:
                api.shutdown()

    def test_bridge_api_blocks_workflow_when_no_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "v.json"
            guard = MultiInstanceGuard(mutex_names=(f"TestAppNoL_{uuid.uuid4().hex}",))
            api = BridgeAPI(
                vault=Vault(vpath),
                guard=guard,
                auto_load_adapters=False,
                enable_avatars=False,
            )
            try:
                api._launchers = []
                api._selected_launcher_id = ""
                with patch("roblox_alt_manager.app.run_clean_switch") as mock_run:
                    res = api.clean_launch("", False)
                    self.assertFalse(res["ok"])
                    self.assertIn("launcher", res["error"].lower())
                    mock_run.assert_not_called()
            finally:
                api.shutdown()

    def test_bridge_api_sfx_toggle_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "v.json"
            guard = MultiInstanceGuard(mutex_names=(f"TestAppSfx_{uuid.uuid4().hex}",))
            api = BridgeAPI(
                vault=Vault(vpath),
                guard=guard,
                auto_load_adapters=False,
                enable_avatars=False,
            )
            try:
                self.assertTrue(api.get_state()["sfx_enabled"])
                res = api.set_sfx_enabled(False)
                self.assertTrue(res["ok"])
                self.assertFalse(res["sfx_enabled"])
                self.assertFalse(api.get_state()["sfx_enabled"])
                self.assertFalse(Vault(vpath).sfx_enabled)
            finally:
                api.shutdown()

    def test_bridge_api_join_friend_forwards_game_id_and_logs_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "v.json"
            exe = Path(tmp) / "RobloxPlayerBeta.exe"
            exe.write_bytes(b"MZ")
            vault = Vault(vpath)
            acc = vault.add_account("AltJoiner", "cookie-join")
            guard = MultiInstanceGuard(mutex_names=(f"TestAppJoin_{uuid.uuid4().hex}",))
            api = BridgeAPI(
                vault=vault,
                guard=guard,
                auto_load_adapters=False,
                enable_avatars=False,
            )
            api._launchers = [LauncherInfo("roblox", "Official Roblox", "roblox", exe)]
            api._selected_launcher_id = "roblox"
            try:
                calls: list[dict] = []
                logs: list[str] = []

                def fake_run(**kwargs):
                    calls.append(kwargs)
                    return []

                with patch("roblox_alt_manager.app.run_clean_switch", side_effect=fake_run), patch.object(
                    api, "_log", side_effect=lambda txt, level="": logs.append(txt)
                ):
                    res1 = api.join_friend(acc.id, "1818", "job-1", True, "FriendOne")
                    self.assertTrue(res1["ok"])
                    import time
                    for _ in range(50):
                        if len(calls) >= 1 and not api._busy:
                            break
                        time.sleep(0.02)
                    self.assertEqual(calls[0]["place_id"], "1818")
                    self.assertEqual(calls[0]["game_id"], "job-1")

                    res2 = api.join_friend(acc.id, "1818", "", True, "PrivateFriend")
                    self.assertTrue(res2["ok"])
                    for _ in range(50):
                        if len(calls) >= 2 and not api._busy:
                            break
                        time.sleep(0.02)
                    self.assertIsNone(calls[1]["game_id"])
                    self.assertTrue(any("RequestGame" in line or "hidden" in line.lower() for line in logs))
            finally:
                api.shutdown()

    def _friends_api(self):
        vault = Mock(spec=Vault, multi_instance=False)
        vault.list_accounts.return_value = [Account("a", "Alpha", "saved"), Account("b", "Beta", "saved")]
        vault.get_cookie.side_effect = {"a": "cookie-a", "b": "cookie-b"}.__getitem__
        with patch.object(BridgeAPI, "_detect_and_select_launcher"):
            api = BridgeAPI(vault=vault, guard=Mock(), auto_load_adapters=False, enable_avatars=False)
        api._emit = Mock()
        self.addCleanup(api.shutdown)
        return api

    @patch.object(Thread, "start", Thread.run)
    def test_friends_and_presence_use_only_the_selected_account(self):
        api = self._friends_api()
        entries = [FriendEntry(7, "Buddy", "Buddy", friended_by=["Beta"])]
        with patch("roblox_alt_manager.friends.aggregate_friends", return_value=(entries, [])) as load, patch(
            "roblox_alt_manager.friends.refresh_friends_presence", return_value=entries
        ) as refresh:
            self.assertTrue(api.load_friends("b")["ok"])
            self.assertEqual(load.call_args.args[0], [("Beta", "cookie-b")])
            api._vault.list_accounts.return_value[1].name = "Renamed"
            self.assertTrue(api.refresh_friends_presence()["ok"])
            self.assertEqual(refresh.call_args.args, (entries, {"Beta": "cookie-b"}))

        events = [(call.args[0], call.kwargs["account_id"]) for call in api._emit.call_args_list]
        self.assertEqual(events, [("friends", "b"), ("friends_presence", "b")])

    @patch.object(Thread, "start", Thread.run)
    def test_switching_friends_ignores_an_older_load_that_finishes_last(self):
        api = self._friends_api()
        current = FriendEntry(2, "New", "New", friended_by=["Beta"])

        def load(accounts, **kwargs):
            if accounts[0][0] == "Alpha":
                api.load_friends("b")  # Finish Beta before Alpha returns.
                return [FriendEntry(1, "Old", "Old", friended_by=["Alpha"])], []
            return [current], []

        with patch("roblox_alt_manager.friends.aggregate_friends", side_effect=load):
            self.assertTrue(api.load_friends("a")["ok"])
        api._emit.assert_called_once()
        self.assertEqual(api._emit.call_args.kwargs["account_id"], "b")
        self.assertEqual(api._friends_entries, [current])

    def test_bridge_api_load_friends_reports_checked_and_pass_only_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "v.json"
            csv_path = Path(tmp) / "pw.csv"
            csv_path.write_text(
                "name,url,username,password\nroblox.com,https://www.roblox.com,PassUserOne,pw1\nroblox.com,https://www.roblox.com,PassUserTwo,pw2\n",
                encoding="utf-8",
            )
            vault = Vault(vpath)
            vault.add_account("CookieUser", "cookie-one")
            vault.import_chrome_csv(str(csv_path))

            guard = MultiInstanceGuard(mutex_names=(f"TestAppFriends_{uuid.uuid4().hex}",))
            api = BridgeAPI(
                vault=vault,
                guard=guard,
                auto_load_adapters=False,
                enable_avatars=False,
            )
            try:
                agg_calls: list[dict] = []
                emitted: list[tuple[str, dict]] = []

                def fake_agg(accounts, **kwargs):
                    agg_calls.append({"accounts": accounts, **kwargs})
                    return [], []

                def fake_emit(ev_type, **data):
                    emitted.append((ev_type, data))

                with patch("roblox_alt_manager.app.friends.aggregate_friends", side_effect=fake_agg), patch.object(
                    api, "_emit", side_effect=fake_emit
                ):
                    res = api.load_friends()
                    self.assertTrue(res["ok"])
                    import time
                    for _ in range(50):
                        if not api._friends_loading and any(t == "friends" for t, _ in emitted):
                            break
                        time.sleep(0.02)

                self.assertEqual(len(agg_calls), 1)
                self.assertIsInstance(agg_calls[0].get("user_id_cache"), dict)
                friends_events = [d for t, d in emitted if t == "friends"]
                self.assertEqual(len(friends_events), 1)
                self.assertEqual(friends_events[0]["checked_count"], 1)
                self.assertEqual(friends_events[0]["pass_only_count"], 2)
            finally:
                api.shutdown()

    def test_bridge_api_state_reports_admin_and_roblox_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "v.json"
            guard = MultiInstanceGuard(mutex_names=(f"TestAppAdmin_{uuid.uuid4().hex}",))
            api = BridgeAPI(
                vault=Vault(vpath),
                guard=guard,
                auto_load_adapters=False,
                enable_avatars=False,
            )
            try:
                with patch("roblox_alt_manager.app.network.is_admin", return_value=False), patch(
                    "roblox_alt_manager.app.cleaner.list_roblox_processes",
                    return_value=["RobloxPlayerBeta.exe"],
                ):
                    st = api.get_state()
                    self.assertFalse(st["is_admin"])
                    self.assertTrue(st["roblox_running"])
                    self.assertEqual(api.check_roblox_running(), {"ok": True, "running": True})
            finally:
                api.shutdown()

    def test_bridge_api_refresh_friends_presence_and_check_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "v.json"
            vault = Vault(vpath)
            acc = vault.add_account("CheckerAlt", "cookie-chk")
            guard = MultiInstanceGuard(mutex_names=(f"TestAppPres_{uuid.uuid4().hex}",))
            api = BridgeAPI(
                vault=vault,
                guard=guard,
                auto_load_adapters=False,
                enable_avatars=False,
            )
            try:
                from roblox_alt_manager import friends

                api._friends_entries = [
                    friends.FriendEntry(
                        user_id=77,
                        username="FriendX",
                        display_name="FriendX",
                        presence_type=1,
                        status_text="Online",
                        friended_by=["CheckerAlt"],
                    )
                ]
                with patch(
                    "roblox_alt_manager.app.friends.check_server_status",
                    return_value={"kind": "private", "label": "Private / Restricted Server", "detail": "VIP", "joinable": False},
                ) as mock_chk:
                    srv = api.check_friend_server(acc.id, "1234", "srv-abc")
                    self.assertTrue(srv["ok"])
                    self.assertEqual(srv["kind"], "private")
                    mock_chk.assert_called_once_with("1234", "srv-abc", "cookie-chk")

                emitted: list[tuple[str, dict]] = []
                refreshed_entry = friends.FriendEntry(
                    user_id=77,
                    username="FriendX",
                    display_name="FriendX",
                    presence_type=2,
                    status_text="Cool Experience",
                    place_id="999",
                    game_id="srv-xyz",
                    friended_by=["CheckerAlt"],
                )
                with patch(
                    "roblox_alt_manager.app.friends.refresh_friends_presence",
                    return_value=[refreshed_entry],
                ), patch.object(api, "_emit", side_effect=lambda t, **d: emitted.append((t, d))):
                    r = api.refresh_friends_presence()
                    self.assertTrue(r["ok"])
                    import time
                    for _ in range(50):
                        if any(t == "friends_presence" for t, _ in emitted) and not api._friends_loading:
                            break
                        time.sleep(0.02)
                pres_evs = [d for t, d in emitted if t == "friends_presence"]
                self.assertEqual(len(pres_evs), 1)
                self.assertEqual(pres_evs[0]["friends"][0]["place_id"], "999")
            finally:
                api.shutdown()

    def test_bridge_api_multi_instance_warns_when_roblox_already_owns_singleton(self):
        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "v.json"
            guard = MultiInstanceGuard(mutex_names=(f"TestAppMIWarn_{uuid.uuid4().hex}",))
            api = BridgeAPI(
                vault=Vault(vpath),
                guard=guard,
                auto_load_adapters=False,
                enable_avatars=False,
            )
            try:
                logs: list[tuple[str, str]] = []
                with patch.object(guard, "set_enabled", return_value=True), patch.object(
                    guard, "ensure_owned", return_value=False
                ), patch.object(
                    type(guard), "owns_all", new_callable=lambda: property(lambda self: False)
                ), patch(
                    "roblox_alt_manager.app.network.is_admin", return_value=False
                ), patch.object(
                    api, "_log", side_effect=lambda txt, level="": logs.append((txt, level))
                ):
                    res = api.set_multi_instance(True)
                    self.assertTrue(res["ok"])
                    self.assertIn("run as admin", res.get("warning", "").lower())
                    self.assertTrue(any(lvl == "skipped" and "run as admin" in msg.lower() for msg, lvl in logs))

                logs.clear()
                owned_state = {"val": False}

                def fake_ensure():
                    owned_state["val"] = True
                    return True

                with patch.object(guard, "set_enabled", return_value=True), patch.object(
                    guard, "ensure_owned", side_effect=fake_ensure
                ), patch.object(
                    type(guard), "owns_all", new_callable=lambda: property(lambda self: owned_state["val"])
                ), patch(
                    "roblox_alt_manager.app.network.is_admin", return_value=True
                ), patch(
                    "roblox_alt_manager.app.multi_instance.close_roblox_singleton_handles", return_value=2
                ) as mock_close, patch.object(
                    api, "_log", side_effect=lambda txt, level="": logs.append((txt, level))
                ):
                    res2 = api.set_multi_instance(True)
                    self.assertTrue(res2["ok"])
                    self.assertNotIn("warning", res2)
                    mock_close.assert_called_once()
                    self.assertTrue(any(lvl == "ok" and "2" in msg for msg, lvl in logs))
            finally:
                api.shutdown()

    def test_resolve_ui_html_path_supports_frozen_meipass(self):
        import sys
        from roblox_alt_manager.app import _resolve_ui_html_path

        unfrozen = _resolve_ui_html_path()
        self.assertTrue(unfrozen.is_file())
        self.assertEqual(unfrozen.name, "ui.html")

        with tempfile.TemporaryDirectory() as tmp:
            bundled = Path(tmp) / "roblox_alt_manager" / "ui.html"
            bundled.parent.mkdir(parents=True)
            bundled.write_text("<html></html>", encoding="utf-8")
            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "_MEIPASS", tmp, create=True
            ):
                resolved = _resolve_ui_html_path()
                self.assertEqual(resolved, bundled)

    def test_resolve_asset_path_finds_app_icon_ico_in_source_and_frozen(self):
        import sys
        from roblox_alt_manager.app import _resolve_asset_path

        ico = _resolve_asset_path("app_icon.ico")
        self.assertTrue(ico.is_file(), f"Missing icon asset: {ico}")
        self.assertTrue(ico.read_bytes().startswith(b"\x00\x00\x01\x00"))

        with tempfile.TemporaryDirectory() as tmp:
            bundled = Path(tmp) / "roblox_alt_manager" / "app_icon.ico"
            bundled.parent.mkdir(parents=True)
            bundled.write_bytes(b"\x00\x00\x01\x00")
            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "_MEIPASS", tmp, create=True
            ):
                self.assertEqual(_resolve_asset_path("app_icon.ico"), bundled)

    def test_bridge_api_marks_multiple_active_and_clears_when_no_roblox_running(self):
        import time

        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "v.json"
            vault = Vault(vpath)
            a = vault.add_account("Alpha", "cookie-a")
            b = vault.add_account("Beta", "cookie-b")
            vault.set_active_account(a.id)
            vault.add_active_account(b.id)
            guard = MultiInstanceGuard(mutex_names=(f"TestAppMultiActive_{uuid.uuid4().hex}",))
            api = BridgeAPI(
                vault=vault,
                guard=guard,
                auto_load_adapters=False,
                enable_avatars=False,
            )
            try:
                with patch(
                    "roblox_alt_manager.app.cleaner.list_roblox_processes",
                    return_value=["RobloxPlayerBeta.exe"],
                ):
                    st = api.get_state()
                    statuses = {row["id"]: row["status"] for row in st["accounts"]}
                    self.assertEqual(statuses[a.id], "Active")
                    self.assertEqual(statuses[b.id], "Active")

                emitted = []
                # Within launch grace window, empty process list must not wipe active IDs prematurely.
                api._last_launch_monotonic = time.monotonic()
                with patch("roblox_alt_manager.app.cleaner.list_roblox_processes", return_value=[]), patch.object(
                    api, "_emit", side_effect=lambda t, **kw: emitted.append((t, kw))
                ):
                    res_grace = api.check_roblox_running()
                    self.assertEqual(res_grace, {"ok": True, "running": False})
                    self.assertEqual(vault.active_account_ids, [a.id, b.id])
                    self.assertEqual(emitted, [])

                # Outside grace window, no running Roblox processes clears active status and emits state.
                api._last_launch_monotonic = 0.0
                with patch("roblox_alt_manager.app.cleaner.list_roblox_processes", return_value=[]), patch.object(
                    api, "_emit", side_effect=lambda t, **kw: emitted.append((t, kw))
                ):
                    res = api.check_roblox_running()
                    self.assertEqual(res, {"ok": True, "running": False})
                    self.assertEqual(vault.active_account_ids, [])
                    state_events = [kw["state"] for t, kw in emitted if t == "state"]
                    self.assertEqual(len(state_events), 1)
                    statuses_after = {row["id"]: row["status"] for row in state_events[0]["accounts"]}
                    self.assertEqual(statuses_after[a.id], "Ready")
                    self.assertEqual(statuses_after[b.id], "Ready")
            finally:
                api.shutdown()

    @patch.object(Thread, "start", Thread.run)
    def test_switch_and_join_preserve_local_storage_with_tmac_off(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", LOCALAPPDATA=tmp):
            storage = Path(tmp) / "Roblox" / "LocalStorage"
            storage.mkdir(parents=True)
            settings = storage / "appStorage.json"
            exe = Path(tmp) / "RobloxPlayerBeta.exe"
            exe.touch()
            vault = Vault(Path(tmp) / "vault.json")
            account = vault.add_account("Test", "fake-cookie")
            api = BridgeAPI(vault=vault, guard=Mock(), auto_load_adapters=False, enable_avatars=False)
            self.addCleanup(api.shutdown)
            api._launchers = [LauncherInfo("roblox", "Official Roblox", "roblox", exe)]
            api.set_tmac_enabled(False)
            at_launch: list[bool] = []

            def fake_spawn(launcher, uri):
                at_launch.append(settings.exists())
                return [str(launcher.exe_path)]

            deps = WorkflowDeps(
                is_admin=lambda: False,
                list_roblox=lambda: [],
                kill_roblox=lambda: [],
                mint_ticket=lambda cookie: "test-ticket",
                spawn_launcher=fake_spawn,
            )
            with patch("roblox_alt_manager.workflow.WorkflowDeps", return_value=deps), patch.object(
                api, "_start_session_watcher"
            ):
                for action, args, preserved in (
                    (api.clean_switch, (account.id, "1818"), True),
                    (api.clean_launch, (), False),
                    (api.join_friend, (account.id, "1818", "job-1"), True),
                    (api.join_friend, (account.id, "1818", ""), True),
                ):
                    with self.subTest(action=action.__name__, args=args):
                        settings.write_text("{}", encoding="utf-8")
                        at_launch.clear()
                        self.assertTrue(action(*args)["ok"])
                        self.assertEqual(at_launch, [preserved])

    def test_bridge_api_tmac_toggle_persists_and_wires_preflight_and_workflow(self):
        import time
        from roblox_alt_manager.launchers import LauncherInfo

        with tempfile.TemporaryDirectory() as tmp:
            vpath = Path(tmp) / "v.json"
            vault = Vault(vpath)
            tmac_file = Path(tmp) / "TMAC.exe"
            tmac_file.write_bytes(b"MZ")
            vault.tmac_path = str(tmac_file)
            vault.adapter_name = "Wi-Fi"
            acc = vault.add_account("TmacAlt", "cookie-tmac")
            exe = Path(tmp) / "RobloxPlayerBeta.exe"
            exe.write_bytes(b"MZ")

            guard = MultiInstanceGuard(mutex_names=(f"TestAppTmac_{uuid.uuid4().hex}",))
            api = BridgeAPI(
                vault=vault,
                guard=guard,
                auto_load_adapters=False,
                enable_avatars=False,
            )
            api._launchers = [LauncherInfo("roblox", "Official Roblox", "roblox", exe)]
            api._selected_launcher_id = "roblox"
            try:
                st0 = api.get_state()
                self.assertTrue(st0["tmac_enabled"])
                self.assertTrue(st0["tmac_available"])

                res_off = api.set_tmac_enabled(False)
                self.assertEqual(res_off, {"ok": True, "tmac_enabled": False, "tmac_available": True})
                self.assertFalse(Vault(vpath).tmac_enabled)

                res_bad_path = api.set_tmac_path(str(Path(tmp) / "missing_TMAC.exe"))
                self.assertEqual(res_bad_path, {"ok": True, "tmac_available": False})
                res_good_path = api.set_tmac_path(str(tmac_file))
                self.assertEqual(res_good_path, {"ok": True, "tmac_available": True})

                # Clean switch forwards tmac_enabled=False.
                switch_calls = []
                with patch(
                    "roblox_alt_manager.app.run_clean_switch",
                    side_effect=lambda **kw: switch_calls.append(kw) or [],
                ):
                    r = api.clean_switch(acc.id, "", True)
                    self.assertTrue(r["ok"])
                    for _ in range(50):
                        if switch_calls and not api._busy:
                            break
                        time.sleep(0.02)
                self.assertEqual(len(switch_calls), 1)
                self.assertFalse(switch_calls[0]["tmac_enabled"])

                # Preflight forwards tmac_enabled=False and logs Disabled without error.
                logs = []
                from roblox_alt_manager.workflow import PreflightReport
                pre_calls = []

                def fake_pre(**kw):
                    pre_calls.append(kw)
                    return PreflightReport(
                        is_admin=False,
                        tmac_exists=True,
                        tmac_path=kw["tmac_path"],
                        adapter=None,
                        local_storage_path=Path(tmp),
                        local_storage_ok=True,
                        running_roblox=[],
                        errors=[],
                        launcher=kw["launcher"],
                        launcher_ok=True,
                        tmac_enabled=kw["tmac_enabled"],
                    )

                with patch("roblox_alt_manager.app.run_preflight", side_effect=fake_pre), patch.object(
                    api, "_log", side_effect=lambda txt, lvl="": logs.append((txt, lvl))
                ):
                    r_pre = api.run_preflight()
                    self.assertTrue(r_pre["ok"])
                    for _ in range(50):
                        if pre_calls and not api._busy:
                            break
                        time.sleep(0.02)
                self.assertFalse(pre_calls[0]["tmac_enabled"])
                self.assertTrue(any("TMAC: Disabled" in msg for msg, _ in logs))

                # Restore MAC remains usable while tmac_enabled=False when valid tmac_path & adapter exist.
                restore_calls = []
                with patch(
                    "roblox_alt_manager.app.network.restore_mac_and_verify",
                    side_effect=lambda **kw: restore_calls.append(kw) or ("02-11", "AA-BB"),
                ), patch("roblox_alt_manager.app.network.list_adapters", return_value=[]):
                    r_rest = api.restore_mac()
                    self.assertTrue(r_rest["ok"])
                    for _ in range(50):
                        if restore_calls and not api._busy:
                            break
                        time.sleep(0.02)
                self.assertEqual(len(restore_calls), 1)
                self.assertEqual(restore_calls[0]["adapter_name"], "Wi-Fi")

                # Log height persists in vault (since pywebview html= mode denies localStorage).
                r_lh = api.set_log_height(260)
                self.assertEqual(r_lh, {"ok": True, "log_height": 260})
                self.assertEqual(Vault(vpath).log_height, 260)
                self.assertEqual(api.get_state()["log_height"], 260)
            finally:
                api.shutdown()


if __name__ == "__main__":
    unittest.main()
