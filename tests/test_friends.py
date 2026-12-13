# tests/test_friends.py
import io
import json
import unittest
from email.message import Message
from threading import Event
from unittest.mock import Mock
from urllib.error import HTTPError

from roblox_alt_manager import friends


class _FakeResp:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestFriends(unittest.TestCase):
    def test_switching_accounts_during_a_pause_stops_the_previous_refresh(self):
        switched = Event()
        accounts = [("Alpha", "cookie-a"), ("Beta", "cookie-b")]
        opener = Mock(side_effect=[
            _FakeResp({"id": 1}),
            _FakeResp({"data": [{"id": 7, "name": "Buddy"}]}),
            _FakeResp({"userPresences": []}),
            _FakeResp({"userPresences": []}),
        ])
        options = dict(opener=opener, sleep_fn=lambda _: switched.set(), cancelled=switched.is_set)

        self.assertEqual(friends.aggregate_friends(accounts, **options), ([], []))
        self.assertEqual(opener.call_count, 3)  # Only Alpha's authentication, friends and presence.

        switched.clear()
        buddy = friends.FriendEntry(7, "Buddy", "Buddy", friended_by=["Alpha", "Beta"])
        self.assertEqual(friends.refresh_friends_presence([buddy], dict(accounts), **options), [])
        self.assertEqual(opener.call_count, 4)  # One additional presence request.

    def test_aggregate_friends_dedups_merges_game_id_and_sorts_ingame_first(self):
        def fake_opener(req, timeout=15):
            url = req.full_url
            cookie = dict(req.header_items()).get("Cookie", "")
            if "users/authenticated" in url:
                return _FakeResp({"id": 1 if "cookieA" in cookie else 2})
            if "/users/1/friends" in url:
                return _FakeResp({
                    "data": [
                        {"id": 102, "name": "ZedOffline", "displayName": "Zed"},
                        {"id": 100, "name": "BuddyInGame", "displayName": "Buddy"},
                    ]
                })
            if "/users/2/friends" in url:
                return _FakeResp({
                    "data": [
                        {"id": 100, "name": "BuddyInGame", "displayName": "Buddy"},
                        {"id": 101, "name": "AmyOnline", "displayName": "Amy"},
                    ]
                })
            if "presence/users" in url:
                if "cookieA" in cookie:
                    return _FakeResp({
                        "userPresences": [
                            {"userId": 102, "userPresenceType": 0, "lastLocation": "Offline"},
                            {"userId": 100, "userPresenceType": 2, "lastLocation": "Playing Cool Game", "placeId": 999, "gameId": None},
                        ]
                    })
                return _FakeResp({
                    "userPresences": [
                        {"userId": 100, "userPresenceType": 2, "lastLocation": "Playing Cool Game", "placeId": 999, "gameId": "job-777"},
                        {"userId": 101, "userPresenceType": 1, "lastLocation": "Website"},
                    ]
                })
            raise AssertionError(f"Unexpected URL: {url}")

        entries, warnings = friends.aggregate_friends(
            [("AccA", "cookieA"), ("AccB", "cookieB")],
            opener=fake_opener,
        )
        self.assertEqual(warnings, [])
        self.assertEqual([e.user_id for e in entries], [100, 101, 102])
        self.assertEqual(entries[0].game_id, "job-777")
        self.assertEqual(entries[0].place_id, "999")
        self.assertEqual(entries[0].friended_by, ["AccA", "AccB"])
        self.assertEqual(entries[1].presence_type, 1)
        self.assertEqual(entries[2].presence_type, 0)

    def test_aggregate_friends_survives_401_on_one_account(self):
        def fake_opener(req, timeout=15):
            url = req.full_url
            cookie = dict(req.header_items()).get("Cookie", "")
            if "cookieExpired" in cookie:
                raise HTTPError(url, 401, "Unauthorized", Message(), io.BytesIO(b""))
            if "users/authenticated" in url:
                return _FakeResp({"id": 2})
            if "/users/2/friends" in url:
                return _FakeResp({"data": [{"id": 200, "name": "ValidFriend", "displayName": "ValidFriend"}]})
            if "presence/users" in url:
                return _FakeResp({"userPresences": [{"userId": 200, "userPresenceType": 1, "lastLocation": "Online"}]})
            raise AssertionError(f"Unexpected URL: {url}")

        entries, warnings = friends.aggregate_friends(
            [("ExpiredAlt", "cookieExpired"), ("GoodAlt", "cookieGood")],
            opener=fake_opener,
        )
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].username, "ValidFriend")
        self.assertEqual(len(warnings), 1)
        self.assertIn("ExpiredAlt", warnings[0])

    def test_aggregate_friends_uses_root_place_id_fallback(self):
        def fake_opener(req, timeout=15):
            url = req.full_url
            if "users/authenticated" in url:
                return _FakeResp({"id": 5})
            if "/users/5/friends" in url:
                return _FakeResp({"data": [{"id": 300, "name": "RootFriend", "displayName": "RootFriend"}]})
            if "presence/users" in url:
                return _FakeResp({
                    "userPresences": [
                        {"userId": 300, "userPresenceType": 2, "lastLocation": "Subplace", "placeId": None, "rootPlaceId": 555, "gameId": None}
                    ]
                })
            raise AssertionError(f"Unexpected URL: {url}")

        entries, warnings = friends.aggregate_friends([("Main", "c1")], opener=fake_opener)
        self.assertEqual(warnings, [])
        self.assertEqual(entries[0].place_id, "555")
        self.assertIsNone(entries[0].game_id)

    def test_http_429_retries_with_retry_after_and_succeeds(self):
        attempts = {"friends": 0}
        sleeps: list[float] = []

        def fake_opener(req, timeout=15):
            url = req.full_url
            if "users/authenticated" in url:
                return _FakeResp({"id": 7})
            if "/users/7/friends" in url:
                attempts["friends"] += 1
                if attempts["friends"] == 1:
                    hdrs = Message()
                    hdrs["Retry-After"] = "2"
                    raise HTTPError(url, 429, "Too Many Requests", hdrs, io.BytesIO(b""))
                return _FakeResp({"data": [{"id": 401, "name": "RetryFriend", "displayName": "RetryFriend"}]})
            if "presence/users" in url:
                return _FakeResp({"userPresences": [{"userId": 401, "userPresenceType": 1, "lastLocation": "Website"}]})
            raise AssertionError(f"Unexpected URL: {url}")

        entries, warnings = friends.aggregate_friends(
            [("Main", "c1")],
            opener=fake_opener,
            pace_seconds=0,
            sleep_fn=sleeps.append,
        )
        self.assertEqual(warnings, [])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].username, "RetryFriend")
        self.assertEqual(sleeps, [3.0])

    def test_http_429_exhausted_backs_off_exponentially_and_names_endpoint(self):
        sleeps: list[float] = []

        def fake_opener(req, timeout=15):
            url = req.full_url
            if "users/authenticated" in url:
                return _FakeResp({"id": 8})
            if "/users/8/friends" in url:
                raise HTTPError(url, 429, "Too Many Requests", Message(), io.BytesIO(b""))
            raise AssertionError(f"Unexpected URL: {url}")

        entries, warnings = friends.aggregate_friends(
            [("RateLimitedAlt", "c1")],
            opener=fake_opener,
            pace_seconds=0,
            sleep_fn=sleeps.append,
        )
        self.assertEqual(entries, [])
        self.assertEqual(sleeps, [1.5, 3.0, 6.0, 12.0])
        self.assertEqual(len(warnings), 1)
        self.assertIn("friends", warnings[0])
        self.assertIn("429", warnings[0])

    def test_user_id_cache_avoids_redundant_authenticated_calls(self):
        counts = {"auth": 0, "friends": 0}

        def fake_opener(req, timeout=15):
            url = req.full_url
            if "users/authenticated" in url:
                counts["auth"] += 1
                return _FakeResp({"id": 9})
            if "/users/9/friends" in url:
                counts["friends"] += 1
                return _FakeResp({"data": []})
            raise AssertionError(f"Unexpected URL: {url}")

        cache: dict[str, int] = {}
        friends.aggregate_friends([("Main", "cookie1")], opener=fake_opener, user_id_cache=cache, pace_seconds=0)
        friends.aggregate_friends([("Main", "cookie1")], opener=fake_opener, user_id_cache=cache, pace_seconds=0)
        self.assertEqual(counts["auth"], 1)
        self.assertEqual(counts["friends"], 2)

    def test_hydrates_empty_friend_names_via_users_batch_api(self):
        batch_calls: list[list[int]] = []

        def fake_opener(req, timeout=15):
            url = req.full_url
            if "users/authenticated" in url:
                return _FakeResp({"id": 10})
            if "/users/10/friends" in url:
                return _FakeResp({"data": [{"id": 4479707162, "name": "", "displayName": ""}]})
            if "presence/users" in url:
                return _FakeResp({"userPresences": [{"userId": 4479707162, "userPresenceType": 1, "lastLocation": "Online"}]})
            if url == "https://users.roblox.com/v1/users":
                body = json.loads(req.data.decode("utf-8"))
                batch_calls.append(body["userIds"])
                return _FakeResp({"data": [{"id": 4479707162, "name": "HydratedBuddy", "displayName": "Buddy Display"}]})
            raise AssertionError(f"Unexpected URL: {url}")

        entries, warnings = friends.aggregate_friends([("Main", "c1")], opener=fake_opener, pace_seconds=0)
        self.assertEqual(warnings, [])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].username, "HydratedBuddy")
        self.assertEqual(entries[0].display_name, "Buddy Display")
        self.assertEqual(batch_calls, [[4479707162]])

    def test_check_server_status_distinguishes_public_full_private_and_hidden(self):
        calls: list[str] = []
        hidden = friends.check_server_status("123", None, "cookie", opener=lambda r, timeout=15: calls.append(r.full_url))
        self.assertEqual(hidden["kind"], "private_or_hidden")
        self.assertFalse(hidden["joinable"])
        self.assertEqual(calls, [])

        def mk_opener(resp_payload):
            def _open(req, timeout=15):
                return _FakeResp(resp_payload)
            return _open

        pub = friends.check_server_status("123", "job-1", "cookie", opener=mk_opener({"jobId": "job-1", "status": 2}))
        self.assertEqual(pub["kind"], "public")
        self.assertTrue(pub["joinable"])

        full = friends.check_server_status(
            "123", "job-2", "cookie", opener=mk_opener({"jobId": "JoinGame=123;job-2", "status": 22, "queuePosition": 4})
        )
        self.assertEqual(full["kind"], "full")
        self.assertTrue(full["joinable"])
        self.assertIn("4", full["label"])

        priv = friends.check_server_status(
            "123",
            "job-3",
            "cookie",
            opener=mk_opener({"jobId": None, "status": 5, "message": "Could not find requested game instance"}),
        )
        self.assertEqual(priv["kind"], "private")
        self.assertFalse(priv["joinable"])

    def test_refresh_friends_presence_updates_status_without_touching_friends_endpoint(self):
        seeded = [
            friends.FriendEntry(user_id=10, username="FriendOffline", display_name="FriendOffline", presence_type=0, status_text="Offline", friended_by=["AccA"]),
            friends.FriendEntry(user_id=20, username="FriendPlaying", display_name="FriendPlaying", presence_type=1, status_text="Online", friended_by=["AccA", "AccB"]),
        ]
        urls_called: list[str] = []

        def fake_opener(req, timeout=15):
            url = req.full_url
            urls_called.append(url)
            if "presence/users" not in url:
                raise AssertionError(f"Only presence/users may be called, got: {url}")
            cookie = dict(req.header_items()).get("Cookie", "")
            if "cA" in cookie:
                return _FakeResp({
                    "userPresences": [
                        {"userId": 10, "userPresenceType": 1, "lastLocation": "Website"},
                        {"userId": 20, "userPresenceType": 2, "lastLocation": "Cool Game", "placeId": 555, "gameId": None},
                    ]
                })
            return _FakeResp({
                "userPresences": [
                    {"userId": 20, "userPresenceType": 2, "lastLocation": "Cool Game", "placeId": 555, "gameId": "srv-999"},
                ]
            })

        updated = friends.refresh_friends_presence(
            seeded,
            {"AccA": "cA", "AccB": "cB"},
            opener=fake_opener,
            pace_seconds=0,
        )
        self.assertTrue(all("presence/users" in u for u in urls_called))
        self.assertEqual([e.user_id for e in updated], [20, 10])
        self.assertEqual(updated[0].game_id, "srv-999")
        self.assertEqual(updated[0].place_id, "555")
        self.assertEqual(updated[1].presence_type, 1)


if __name__ == "__main__":
    unittest.main()
