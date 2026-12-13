# tests/test_roblox_auth.py
import io
import os
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError, URLError

from roblox_alt_manager import roblox_auth


class _FakeResponse:
    def __init__(self, headers: dict[str, str]):
        self.headers = headers

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestRobloxAuth(unittest.TestCase):
    def test_mint_auth_ticket_csrf_handshake(self):
        calls = []

        def fake_opener(req, timeout=15):
            calls.append(dict(req.header_items()))
            if len(calls) == 1:
                hdrs = Message()
                hdrs["x-csrf-token"] = "csrf-tok-123"
                raise HTTPError(req.full_url, 403, "Forbidden", hdrs, io.BytesIO(b""))
            return _FakeResponse({"rbx-authentication-ticket": "TICKET_ABC_999"})

        ticket = roblox_auth.mint_auth_ticket(
            "test-cookie-value",
            opener=fake_opener,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(ticket, "TICKET_ABC_999")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1].get("X-csrf-token"), "csrf-tok-123")

    def test_mint_auth_ticket_retries_transient_urlerror_and_fails_fast_on_401(self):
        state = {"n": 0}

        def flaky_opener(req, timeout=15):
            state["n"] += 1
            if state["n"] == 1:
                raise URLError("temporary DNS failure")
            if state["n"] == 2:
                hdrs = Message()
                hdrs["x-csrf-token"] = "tok2"
                raise HTTPError(req.full_url, 403, "Forbidden", hdrs, io.BytesIO(b""))
            return _FakeResponse({"rbx-authentication-ticket": "TICKET_OK"})

        ticket = roblox_auth.mint_auth_ticket("cookie", opener=flaky_opener, sleep_fn=lambda _: None)
        self.assertEqual(ticket, "TICKET_OK")
        self.assertEqual(state["n"], 3)

        auth_calls = {"n": 0}

        def unauth_opener(req, timeout=15):
            auth_calls["n"] += 1
            raise HTTPError(req.full_url, 401, "Unauthorized", Message(), io.BytesIO(b""))

        with self.assertRaises(PermissionError):
            roblox_auth.mint_auth_ticket("bad-cookie", opener=unauth_opener, sleep_fn=lambda _: None)
        self.assertEqual(auth_calls["n"], 1)

    def test_mint_auth_ticket_does_not_retry_http_error_after_csrf(self):
        calls = {"n": 0}

        def opener(req, timeout=15):
            calls["n"] += 1
            if calls["n"] == 1:
                hdrs = Message()
                hdrs["x-csrf-token"] = "tok"
                raise HTTPError(req.full_url, 403, "Forbidden", hdrs, io.BytesIO(b""))
            raise HTTPError(req.full_url, 429, "Too Many Requests", Message(), io.BytesIO(b""))

        with self.assertRaises(RuntimeError):
            roblox_auth.mint_auth_ticket("cookie", opener=opener, sleep_fn=lambda _: None)
        self.assertEqual(calls["n"], 2)

    def test_build_launch_uri_app_and_play_modes(self):
        app_uri_1 = roblox_auth.build_launch_uri("T1")
        app_uri_2 = roblox_auth.build_launch_uri("T1")
        self.assertIn("launchmode:app", app_uri_1)
        self.assertIn("gameinfo:T1", app_uri_1)
        self.assertNotIn("placelauncherurl:", app_uri_1)

        # Fresh random browsertrackerid on each launch
        b1 = [p for p in app_uri_1.split("+") if p.startswith("browsertrackerid:")][0]
        b2 = [p for p in app_uri_2.split("+") if p.startswith("browsertrackerid:")][0]
        self.assertNotEqual(b1, b2)

        play_uri = roblox_auth.build_launch_uri("T2", place_id="1818", launch_time_ms=1700000000000, browser_tracker_id=9876543210)
        self.assertIn("launchmode:play", play_uri)
        self.assertIn("launchtime:1700000000000", play_uri)
        self.assertIn("browsertrackerid:9876543210", play_uri)
        self.assertIn("placelauncherurl:https%3A%2F%2Fassetgame.roblox.com%2Fgame%2FPlaceLauncher.ashx", play_uri)
        self.assertIn("placeId%3D1818", play_uri)

    def test_build_launch_uri_request_game_job_and_validation(self):
        import urllib.parse

        job_uri = roblox_auth.build_launch_uri(
            "T3",
            place_id="1818",
            game_id="job-uuid-123",
            launch_time_ms=1700000000000,
            browser_tracker_id=1234567890,
        )
        self.assertIn("launchmode:play", job_uri)
        self.assertIn("request%3DRequestGameJob", job_uri)
        self.assertIn("placeId%3D1818", job_uri)
        self.assertIn("gameId%3Djob-uuid-123", job_uri)

        raw_launcher = [p for p in job_uri.split("+") if p.startswith("placelauncherurl:")][0][len("placelauncherurl:"):]
        decoded = urllib.parse.unquote(raw_launcher)
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(decoded).query)
        self.assertEqual(qs["request"], ["RequestGameJob"])
        self.assertEqual(qs["placeId"], ["1818"])
        self.assertEqual(qs["gameId"], ["job-uuid-123"])
        self.assertEqual(qs["browserTrackerId"], ["1234567890"])
        self.assertEqual(qs["isPlayTogetherGame"], ["false"])

        with self.assertRaises(ValueError):
            roblox_auth.build_launch_uri("T3", place_id=None, game_id="job-uuid-123")

    def test_find_latest_roblox_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            v1 = Path(tmp) / "Roblox" / "Versions" / "version-old"
            v2 = Path(tmp) / "Roblox" / "Versions" / "version-new"
            v1.mkdir(parents=True)
            v2.mkdir(parents=True)
            exe1 = v1 / "RobloxPlayerBeta.exe"
            exe2 = v2 / "RobloxPlayerBeta.exe"
            exe1.write_bytes(b"old")
            exe2.write_bytes(b"new")
            os.utime(exe1, (1000, 1000))
            os.utime(exe2, (2000, 2000))
            self.assertEqual(roblox_auth.find_latest_roblox_exe(tmp), exe2)

    def test_extract_and_read_local_roblox_cookie(self):
        import base64
        import json
        from roblox_alt_manager import dpapi

        sample = (
            ".roblox.com\tTRUE\t/\tFALSE\t1831105380\tRBXEventTrackerV2\tfoo=bar;"
            ".roblox.com\tTRUE\t/\tTRUE\t1831105380\t.ROBLOSECURITY\t_|WARNING:-CAPTURED-TOKEN-123;"
            ".roblox.com\tTRUE\t/\tFALSE\t1831105380\tGuestData\tUserID=-1"
        )
        self.assertEqual(
            roblox_auth.extract_roblosecurity(sample),
            "_|WARNING:-CAPTURED-TOKEN-123",
        )
        with self.assertRaises(ValueError):
            roblox_auth.extract_roblosecurity(".roblox.com\tTRUE\t/\tFALSE\t1\tGuestData\tUserID=-1")

        with tempfile.TemporaryDirectory() as tmp:
            ls = Path(tmp) / "Roblox" / "LocalStorage"
            ls.mkdir(parents=True)
            enc = base64.b64encode(dpapi.protect(sample.encode("utf-8"))).decode("ascii")
            (ls / "RobloxCookies.dat").write_text(
                json.dumps({"CookiesVersion": "1", "CookiesData": enc}),
                encoding="utf-8",
            )
            self.assertEqual(
                roblox_auth.read_local_roblox_cookie(tmp),
                "_|WARNING:-CAPTURED-TOKEN-123",
            )

    def test_wait_for_local_session_polls_and_cancels(self):
        import threading

        attempts = {"n": 0}

        def fake_read():
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise ValueError("not logged in yet")
            return "CAPTURED_COOKIE"

        cancel = threading.Event()
        res = roblox_auth.wait_for_local_session(
            cancel_event=cancel,
            timeout=5.0,
            poll_interval=0.01,
            read_cookie=fake_read,
            get_username=lambda c: "FreshAlt99",
            sleep_fn=lambda _: None,
        )
        self.assertEqual(res, ("FreshAlt99", "CAPTURED_COOKIE"))
        self.assertEqual(attempts["n"], 3)

        cancel_now = threading.Event()
        cancel_now.set()
        self.assertIsNone(
            roblox_auth.wait_for_local_session(
                cancel_event=cancel_now,
                timeout=5.0,
                poll_interval=0.01,
                read_cookie=lambda: "SHOULD_NOT_READ",
                get_username=lambda c: "X",
            )
        )


if __name__ == "__main__":
    unittest.main()
