# roblox_alt_manager/friends.py
from __future__ import annotations

import hashlib
import json
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.error import HTTPError

from . import roblox_auth

_AUTH_USER_URL = "https://users.roblox.com/v1/users/authenticated"
_FRIENDS_URL = "https://friends.roblox.com/v1/users/{user_id}/friends"
_PRESENCE_URL = "https://presence.roblox.com/v1/presence/users"
_USERS_BATCH_URL = "https://users.roblox.com/v1/users"
_GAMEJOIN_INSTANCE_URL = "https://gamejoin.roblox.com/v1/join-game-instance"

# Presence sort rank: In Game (2) -> Online (1) -> In Studio (3) -> Offline (0)
_PRESENCE_RANK = {2: 0, 1: 1, 3: 2, 0: 3}


@dataclass
class FriendEntry:
    user_id: int
    username: str
    display_name: str
    presence_type: int = 0
    status_text: str = "Offline"
    place_id: str | None = None
    game_id: str | None = None
    friended_by: list[str] = field(default_factory=list)


class EndpointHTTPError(RuntimeError):
    def __init__(self, endpoint: str, code: int, reason: str = "") -> None:
        self.endpoint = endpoint
        self.code = code
        self.reason = reason
        super().__init__(f"{endpoint}: HTTP {code}" + (f" ({reason})" if reason else ""))


def _parse_retry_after(headers, buffer_seconds: float = 1.0) -> float | None:
    if headers is None:
        return None
    raw = headers.get("Retry-After") or headers.get("x-ratelimit-reset")
    if raw is None:
        return None
    try:
        val = float(str(raw).strip())
    except ValueError:
        return None
    return max(0.5, min(val + buffer_seconds, 65.0))


def _request_json(
    url: str,
    *,
    endpoint: str,
    cookie: str | None = None,
    method: str = "GET",
    payload: dict | None = None,
    opener: Callable = urllib.request.urlopen,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_attempts: int = 5,
    base_backoff: float = 1.5,
) -> dict:
    headers = {
        "User-Agent": "Roblox/WinInet",
        "Accept": "application/json",
    }
    if cookie is not None:
        headers["Cookie"] = f".ROBLOSECURITY={roblox_auth._normalize_cookie(cookie)}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Referer"] = "https://www.roblox.com/"

    for attempt in range(max_attempts):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with opener(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except HTTPError as err:
            if err.code == 429 and attempt + 1 < max_attempts:
                retry_after = _parse_retry_after(err.headers, buffer_seconds=1.0)
                delay = retry_after if retry_after is not None else min(base_backoff * (2 ** attempt), 12.0)
                sleep_fn(delay)
                continue
            raise EndpointHTTPError(endpoint, err.code, str(err.reason or "")) from err
    raise EndpointHTTPError(endpoint, 429, "Too Many Requests")


def fetch_account_user_id(
    cookie: str,
    opener: Callable = urllib.request.urlopen,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> int:
    data = _request_json(
        _AUTH_USER_URL,
        endpoint="users/authenticated",
        cookie=cookie,
        opener=opener,
        sleep_fn=sleep_fn,
    )
    uid = data.get("id")
    if not isinstance(uid, int):
        raise RuntimeError("Authenticated user payload did not include integer 'id'")
    return uid


def fetch_friends_for_user(
    user_id: int,
    cookie: str,
    opener: Callable = urllib.request.urlopen,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[dict]:
    data = _request_json(
        _FRIENDS_URL.format(user_id=user_id),
        endpoint="friends",
        cookie=cookie,
        opener=opener,
        sleep_fn=sleep_fn,
    )
    items = data.get("data", [])
    return list(items) if isinstance(items, list) else []


def fetch_presences(
    user_ids: list[int],
    cookie: str,
    opener: Callable = urllib.request.urlopen,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[int, dict]:
    out: dict[int, dict] = {}
    if not user_ids:
        return out
    for i in range(0, len(user_ids), 50):
        chunk = user_ids[i : i + 50]
        data = _request_json(
            _PRESENCE_URL,
            endpoint="presence/users",
            cookie=cookie,
            method="POST",
            payload={"userIds": chunk},
            opener=opener,
            sleep_fn=sleep_fn,
        )
        for p in data.get("userPresences", []):
            uid = p.get("userId")
            if isinstance(uid, int):
                out[uid] = p
    return out


def fetch_users_by_ids(
    user_ids: list[int],
    opener: Callable = urllib.request.urlopen,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[int, tuple[str, str]]:
    """Resolve usernames and display names for friend payloads where Roblox omitted them."""
    out: dict[int, tuple[str, str]] = {}
    if not user_ids:
        return out
    for i in range(0, len(user_ids), 100):
        chunk = user_ids[i : i + 100]
        data = _request_json(
            _USERS_BATCH_URL,
            endpoint="users",
            method="POST",
            payload={"userIds": chunk, "excludeBannedUsers": False},
            opener=opener,
            sleep_fn=sleep_fn,
        )
        for u in data.get("data", []):
            uid = u.get("id")
            name = str(u.get("name") or "").strip()
            disp = str(u.get("displayName") or name).strip()
            if isinstance(uid, int) and name:
                out[uid] = (name, disp)
    return out


def check_server_status(
    place_id: str,
    game_id: str | None,
    cookie: str,
    opener: Callable = urllib.request.urlopen,
) -> dict[str, Any]:
    """Probe gamejoin.roblox.com to classify a server as public, full/queued, private/closed, or hidden."""
    clean_place = str(place_id or "").strip()
    clean_game = str(game_id or "").strip()
    if not clean_game:
        return {
            "kind": "private_or_hidden",
            "label": "Private / Hidden Server",
            "detail": "Server ID is hidden by privacy settings — joining opens the place only.",
            "joinable": False,
        }
    if not clean_place.isdigit():
        return {
            "kind": "unknown",
            "label": "Status Unverified",
            "detail": f"Invalid place ID: {clean_place!r}",
            "joinable": True,
        }
    try:
        data = _request_json(
            _GAMEJOIN_INSTANCE_URL,
            endpoint="gamejoin/instance",
            cookie=cookie,
            method="POST",
            payload={"placeId": int(clean_place), "gameId": clean_game, "isTeleport": False},
            opener=opener,
            max_attempts=2,
        )
    except Exception as exc:
        return {
            "kind": "unknown",
            "label": "Status Unverified",
            "detail": str(exc),
            "joinable": True,
        }

    status = data.get("status")
    msg = str(data.get("message") or "").strip()
    if status == 2:
        return {
            "kind": "public",
            "label": "Public Server",
            "detail": "Server is open and joinable.",
            "joinable": True,
        }
    if status == 22:
        q_pos = int(data.get("queuePosition") or 0)
        q_txt = f" \u2022 Queue #{q_pos}" if q_pos > 0 else ""
        return {
            "kind": "full",
            "label": f"Public Server (Full{q_txt})",
            "detail": "Server is currently full — Roblox will place you in the join queue.",
            "joinable": True,
        }
    if status in (5, 10, 12):
        return {
            "kind": "private",
            "label": "Private / Restricted Server",
            "detail": msg or "Likely a Private (VIP) server, restricted, or closed — joining may fail or land in another server.",
            "joinable": False,
        }
    return {
        "kind": "unknown",
        "label": f"Server Status ({status})",
        "detail": msg or "Could not verify server type.",
        "joinable": True,
    }


def _status_label(presence_type: int, last_loc: str) -> str:
    if presence_type == 2:
        return last_loc or "In Game"
    if presence_type == 3:
        return last_loc or "In Studio"
    if presence_type == 1:
        return "Online"
    return "Offline"


def _extract_presence_fields(pres: dict) -> tuple[int, str, str | None, str | None]:
    p_type = int(pres.get("userPresenceType") or 0)
    last_loc = str(pres.get("lastLocation") or "").strip()
    raw_place = pres.get("placeId") if pres.get("placeId") is not None else pres.get("rootPlaceId")
    place_id = str(raw_place).strip() if raw_place is not None else None
    if place_id == "":
        place_id = None
    raw_game = pres.get("gameId")
    game_id = str(raw_game).strip() if raw_game is not None else None
    if game_id == "":
        game_id = None
    return p_type, last_loc, place_id, game_id


def _merge_presence_into_entry(entry: FriendEntry, pres: dict) -> None:
    p_type, last_loc, place_id, game_id = _extract_presence_fields(pres)
    if _PRESENCE_RANK.get(p_type, 9) < _PRESENCE_RANK.get(entry.presence_type, 9):
        entry.presence_type = p_type
        entry.status_text = _status_label(p_type, last_loc)
    elif p_type == entry.presence_type and last_loc and entry.status_text in ("In Game", "In Studio", "Online", "Offline"):
        entry.status_text = _status_label(p_type, last_loc)
    if not entry.place_id and place_id:
        entry.place_id = place_id
    if not entry.game_id and game_id:
        entry.game_id = game_id


# shortcut: Sequential per-account crawl with polite pacing; Roblox caps friends at 20 req/60s/IP so burst concurrency triggers 429s.
def aggregate_friends(
    accounts: list[tuple[str, str]],
    opener: Callable = urllib.request.urlopen,
    *,
    user_id_cache: dict[str, int] | None = None,
    cancelled: Callable[[], bool] | None = None,
    pace_seconds: float = 0.65,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[list[FriendEntry], list[str]]:
    merged: dict[int, FriendEntry] = {}
    warnings: list[str] = []

    for idx, (acc_name, cookie) in enumerate(accounts):
        if idx > 0 and pace_seconds > 0:
            sleep_fn(pace_seconds)
        if cancelled and cancelled():
            return [], []
        cache_key = (
            hashlib.sha256(roblox_auth._normalize_cookie(cookie).encode("utf-8")).hexdigest()
            if user_id_cache is not None
            else None
        )
        try:
            if user_id_cache is not None and cache_key in user_id_cache:
                my_id = user_id_cache[cache_key]
            else:
                my_id = fetch_account_user_id(cookie, opener=opener, sleep_fn=sleep_fn)
                if user_id_cache is not None and cache_key is not None:
                    user_id_cache[cache_key] = my_id
            raw_friends = fetch_friends_for_user(my_id, cookie, opener=opener, sleep_fn=sleep_fn)
            friend_ids = [int(f["id"]) for f in raw_friends if isinstance(f.get("id"), int)]
            presences = fetch_presences(friend_ids, cookie, opener=opener, sleep_fn=sleep_fn)
        except EndpointHTTPError as err:
            if err.code == 401:
                if user_id_cache is not None and cache_key is not None:
                    user_id_cache.pop(cache_key, None)
                warnings.append(f"{acc_name}: cookie expired or invalid ({err.endpoint}: HTTP 401)")
            else:
                warnings.append(f"{acc_name}: Roblox API error ({err.endpoint}: HTTP {err.code})")
            continue
        except Exception as exc:
            warnings.append(f"{acc_name}: {exc}")
            continue

        for f in raw_friends:
            uid = f.get("id")
            if not isinstance(uid, int):
                continue
            username = str(f.get("name") or "").strip()
            display = str(f.get("displayName") or username).strip()
            pres = presences.get(uid, {})

            existing = merged.get(uid)
            if existing is None:
                p_type, last_loc, place_id, game_id = _extract_presence_fields(pres)
                merged[uid] = FriendEntry(
                    user_id=uid,
                    username=username,
                    display_name=display,
                    presence_type=p_type,
                    status_text=_status_label(p_type, last_loc),
                    place_id=place_id,
                    game_id=game_id,
                    friended_by=[acc_name],
                )
            else:
                if acc_name not in existing.friended_by:
                    existing.friended_by.append(acc_name)
                if not existing.username and username:
                    existing.username = username
                if not existing.display_name and display:
                    existing.display_name = display
                _merge_presence_into_entry(existing, pres)

    if cancelled and cancelled():
        return [], []
    missing_ids = [uid for uid, e in merged.items() if not e.username]
    if missing_ids:
        try:
            profiles = fetch_users_by_ids(missing_ids, opener=opener, sleep_fn=sleep_fn)
            for uid in missing_ids:
                if uid in profiles:
                    merged[uid].username, merged[uid].display_name = profiles[uid]
        except EndpointHTTPError as err:
            warnings.append(f"User lookup: Roblox API error ({err.endpoint}: HTTP {err.code})")
        except Exception as exc:
            warnings.append(f"User lookup: {exc}")

    for e in merged.values():
        if not e.username:
            e.username = f"User {e.user_id}"
        if not e.display_name:
            e.display_name = e.username

    ordered = sorted(
        merged.values(),
        key=lambda e: (_PRESENCE_RANK.get(e.presence_type, 9), e.display_name.lower(), e.username.lower()),
    )
    return ordered, warnings


def refresh_friends_presence(
    entries: list[FriendEntry],
    accounts_by_name: dict[str, str],
    opener: Callable = urllib.request.urlopen,
    *,
    pace_seconds: float = 0.15,
    sleep_fn: Callable[[float], None] = time.sleep,
    cancelled: Callable[[], bool] | None = None,
) -> list[FriendEntry]:
    """Refresh only presence/game/server fields for known friends without hitting /friends."""
    acc_to_fids: dict[str, list[int]] = {}
    seen_per_acc: dict[str, set[int]] = {}
    for entry in entries:
        for acc_name in entry.friended_by:
            if acc_name in accounts_by_name:
                bucket = seen_per_acc.setdefault(acc_name, set())
                if entry.user_id not in bucket:
                    bucket.add(entry.user_id)
                    acc_to_fids.setdefault(acc_name, []).append(entry.user_id)

    per_friend_presences: dict[int, list[dict]] = {}
    for idx, (acc_name, fids) in enumerate(acc_to_fids.items()):
        if idx > 0 and pace_seconds > 0:
            sleep_fn(pace_seconds)
        if cancelled and cancelled():
            return []
        try:
            pres_map = fetch_presences(fids, accounts_by_name[acc_name], opener=opener, sleep_fn=sleep_fn)
        except Exception:
            continue
        for uid, pres in pres_map.items():
            per_friend_presences.setdefault(uid, []).append(pres)

    updated: list[FriendEntry] = []
    for entry in entries:
        fresh_list = per_friend_presences.get(entry.user_id)
        if fresh_list:
            p_type, last_loc, place_id, game_id = _extract_presence_fields(fresh_list[0])
            clone = FriendEntry(
                user_id=entry.user_id,
                username=entry.username,
                display_name=entry.display_name,
                presence_type=p_type,
                status_text=_status_label(p_type, last_loc),
                place_id=place_id,
                game_id=game_id,
                friended_by=list(entry.friended_by),
            )
            for extra in fresh_list[1:]:
                _merge_presence_into_entry(clone, extra)
            updated.append(clone)
        else:
            updated.append(
                FriendEntry(
                    user_id=entry.user_id,
                    username=entry.username,
                    display_name=entry.display_name,
                    presence_type=entry.presence_type,
                    status_text=entry.status_text,
                    place_id=entry.place_id,
                    game_id=entry.game_id,
                    friended_by=list(entry.friended_by),
                )
            )

    return sorted(
        updated,
        key=lambda e: (_PRESENCE_RANK.get(e.presence_type, 9), e.display_name.lower(), e.username.lower()),
    )
