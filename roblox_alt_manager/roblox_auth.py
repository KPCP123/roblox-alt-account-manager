# roblox_alt_manager/roblox_auth.py
from __future__ import annotations

import base64
import json
import os
import secrets
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError

from . import dpapi

_AUTH_TICKET_URL = "https://auth.roblox.com/v1/authentication-ticket"
_AUTH_USER_URL = "https://users.roblox.com/v1/users/authenticated"
_DETACHED_FLAGS = (
    getattr(subprocess, "DETACHED_PROCESS", 0)
    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
)


def _header_ci(headers, name: str) -> str:
    target = name.lower()
    if hasattr(headers, "items"):
        for k, v in headers.items():
            if str(k).lower() == target:
                return str(v).strip()
    return ""


def _normalize_cookie(cookie: str) -> str:
    value = cookie.strip()
    if value.lower().startswith(".roblosecurity="):
        value = value.split("=", 1)[1].strip()
    if not value:
        raise ValueError("Roblox cookie cannot be empty")
    return value


# shortcut: Auth ticket HTTP calls use stdlib urllib without system proxy auto-config, upgrade if corporate proxy support is needed.
def mint_auth_ticket(
    cookie: str,
    opener: Callable = urllib.request.urlopen,
    retries: int = 3,
    retry_delay: float = 1.5,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> str:
    clean_cookie = _normalize_cookie(cookie)
    csrf_token = ""

    def _post(token: str) -> str:
        headers = {
            "Cookie": f".ROBLOSECURITY={clean_cookie}",
            "Referer": "https://www.roblox.com/",
            "User-Agent": "Roblox/WinInet",
            "Content-Length": "0",
        }
        if token:
            headers["X-CSRF-TOKEN"] = token
        req = urllib.request.Request(_AUTH_TICKET_URL, data=b"", headers=headers, method="POST")
        with opener(req, timeout=15) as resp:
            ticket = _header_ci(resp.headers, "rbx-authentication-ticket")
            if not ticket:
                raise RuntimeError("Roblox auth endpoint did not return rbx-authentication-ticket")
            return ticket

    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            return _post(csrf_token)
        except HTTPError as err:
            if err.code == 401:
                raise PermissionError(
                    "Roblox rejected the .ROBLOSECURITY cookie (HTTP 401 — expired or invalid)"
                ) from err
            if err.code == 403 and not csrf_token:
                new_token = _header_ci(err.headers, "x-csrf-token")
                if new_token:
                    csrf_token = new_token
                    try:
                        return _post(csrf_token)
                    except HTTPError as err2:
                        if err2.code == 401:
                            raise PermissionError(
                                "Roblox rejected the .ROBLOSECURITY cookie (HTTP 401 — expired or invalid)"
                            ) from err2
                        raise RuntimeError(
                            f"Roblox auth ticket request failed after CSRF (HTTP {err2.code})"
                        ) from err2
                    except (URLError, OSError) as err2:
                        last_err = err2
                        if attempt + 1 < retries:
                            sleep_fn(retry_delay)
                            continue
                        raise RuntimeError(
                            f"Network error contacting auth.roblox.com after {retries} attempts: {err2}"
                        ) from err2
            raise RuntimeError(f"Roblox auth ticket request failed (HTTP {err.code})") from err
        except (URLError, OSError) as err:
            last_err = err
            if attempt + 1 < retries:
                sleep_fn(retry_delay)
                continue
            raise RuntimeError(f"Network error contacting auth.roblox.com after {retries} attempts: {err}") from err
    raise RuntimeError(f"Failed to mint auth ticket: {last_err}")


def build_launch_uri(
    ticket: str,
    place_id: str | None = None,
    launch_time_ms: int | None = None,
    browser_tracker_id: int | None = None,
    game_id: str | None = None,
) -> str:
    clean_ticket = ticket.strip()
    if not clean_ticket:
        raise ValueError("Auth ticket cannot be empty")
    ts = launch_time_ms if launch_time_ms is not None else int(time.time() * 1000)
    tracker = (
        browser_tracker_id
        if browser_tracker_id is not None
        else secrets.randbelow(9_000_000_000) + 1_000_000_000
    )
    clean_place = (place_id or "").strip()
    clean_game = (game_id or "").strip()
    if clean_game and not clean_place:
        raise ValueError("Place ID is required when launching with a server Game ID")
    if clean_place:
        if not clean_place.isdigit():
            raise ValueError(f"Place ID must be numeric, got: {clean_place!r}")
        if clean_game:
            encoded_game = urllib.parse.quote(clean_game, safe="")
            launcher_url = (
                "https://assetgame.roblox.com/game/PlaceLauncher.ashx"
                f"?request=RequestGameJob&browserTrackerId={tracker}"
                f"&placeId={clean_place}&gameId={encoded_game}&isPlayTogetherGame=false"
            )
        else:
            launcher_url = (
                "https://assetgame.roblox.com/game/PlaceLauncher.ashx"
                f"?request=RequestGame&browserTrackerId={tracker}&placeId={clean_place}"
                "&isPlayTogetherGame=false"
            )
        encoded_launcher = urllib.parse.quote(launcher_url, safe="")
        return (
            f"roblox-player:1+launchmode:play+gameinfo:{clean_ticket}"
            f"+launchtime:{ts}+placelauncherurl:{encoded_launcher}"
            f"+browsertrackerid:{tracker}+robloxLocale:en_us+gameLocale:en_us"
        )
    return (
        f"roblox-player:1+launchmode:app+gameinfo:{clean_ticket}"
        f"+launchtime:{ts}+browsertrackerid:{tracker}"
        "+robloxLocale:en_us+gameLocale:en_us"
    )


def find_latest_roblox_exe(local_appdata: str | None = None) -> Path:
    base = local_appdata if local_appdata is not None else os.environ.get("LOCALAPPDATA", "")
    if not base.strip():
        raise RuntimeError("LOCALAPPDATA environment variable is not set")
    versions_dir = Path(base) / "Roblox" / "Versions"
    if not versions_dir.is_dir():
        raise FileNotFoundError(f"Roblox Versions directory not found: {versions_dir}")
    candidates = [p for p in versions_dir.glob("*/RobloxPlayerBeta.exe") if p.is_file()]
    if not candidates:
        raise FileNotFoundError(f"RobloxPlayerBeta.exe not found under {versions_dir}")
    return max(candidates, key=lambda p: p.stat().st_mtime)


def launch_uri(uri: str) -> None:
    os.startfile(uri)


def launch_clean_client(
    local_appdata: str | None = None,
    spawner: Callable = subprocess.Popen,
) -> Path:
    exe = find_latest_roblox_exe(local_appdata=local_appdata)
    spawner(
        [str(exe)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_DETACHED_FLAGS,
        close_fds=True,
    )
    return exe


def extract_roblosecurity(raw_cookies_text: str) -> str:
    for chunk in raw_cookies_text.replace("\r", "\n").split("\n"):
        for record in chunk.split(";"):
            parts = record.split("\t")
            if len(parts) >= 7 and parts[5].strip().lower() == ".roblosecurity":
                val = parts[6].strip()
                if val:
                    return val
    raise ValueError("No .ROBLOSECURITY cookie found in RobloxCookies.dat — make sure you are logged into Roblox.")


def read_local_roblox_cookie(local_appdata: str | None = None) -> str:
    base = local_appdata if local_appdata is not None else os.environ.get("LOCALAPPDATA", "")
    if not base.strip():
        raise RuntimeError("LOCALAPPDATA environment variable is not set")
    dat_path = Path(base) / "Roblox" / "LocalStorage" / "RobloxCookies.dat"
    if not dat_path.is_file():
        raise FileNotFoundError(f"RobloxCookies.dat not found at {dat_path} — log into Roblox first.")
    data = json.loads(dat_path.read_text(encoding="utf-8"))
    b64 = data.get("CookiesData")
    if not b64:
        raise ValueError("RobloxCookies.dat does not contain CookiesData.")
    raw = dpapi.unprotect(base64.b64decode(b64)).decode("utf-8", errors="replace")
    return extract_roblosecurity(raw)


def get_authenticated_username(cookie: str, opener: Callable = urllib.request.urlopen) -> str:
    clean_cookie = _normalize_cookie(cookie)
    req = urllib.request.Request(
        _AUTH_USER_URL,
        headers={
            "Cookie": f".ROBLOSECURITY={clean_cookie}",
            "User-Agent": "Roblox/WinInet",
        },
        method="GET",
    )
    with opener(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    name = str(payload.get("name") or "").strip()
    if not name:
        raise RuntimeError("Roblox authenticated user response did not include a username.")
    return name


def wait_for_local_session(
    cancel_event: threading.Event,
    timeout: float = 300.0,
    poll_interval: float = 3.0,
    read_cookie: Callable[[], str] = read_local_roblox_cookie,
    get_username: Callable[[str], str] = get_authenticated_username,
    sleep_fn: Callable[[float], None] | None = None,
) -> tuple[str, str] | None:
    """Poll RobloxCookies.dat until a valid logged-in session appears, returning (username, cookie) or None."""
    deadline = time.monotonic() + timeout
    while not cancel_event.is_set():
        try:
            cookie = read_cookie()
            username = get_username(cookie)
            return username, cookie
        except (FileNotFoundError, ValueError, OSError, RuntimeError):
            pass
        if time.monotonic() >= deadline:
            return None
        if sleep_fn is not None:
            sleep_fn(poll_interval)
        else:
            cancel_event.wait(poll_interval)
    return None
