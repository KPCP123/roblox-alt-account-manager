# roblox_alt_manager/avatars.py
from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import json
import os
import re
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError

_PNG_HEADER = b"\x89PNG\r\n\x1a\n"
_USERS_API_URL = "https://users.roblox.com/v1/usernames/users"
_THUMBNAILS_URL = (
    "https://thumbnails.roblox.com/v1/users/avatar-headshot"
    "?userIds={ids}&size=150x150&format=Png&isCircular=true"
)
_HEADERS = {"User-Agent": "Roblox/WinInet", "Accept": "application/json"}


def default_avatar_cache_dir() -> Path:
    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_appdata:
        raise RuntimeError("LOCALAPPDATA environment variable is not set")
    return Path(local_appdata) / "RobloxAltManager" / "avatar_cache"


def cache_path_for(username: str, cache_dir: Path) -> Path:
    root = Path(os.path.realpath(cache_dir))
    clean = username.strip().lower()
    safe = re.sub(r"[^a-z0-9_]", "_", clean)
    if not safe or safe != clean:
        digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:10]
        stem = f"{safe[:32]}_{digest}" if safe else f"user_{digest}"
    else:
        stem = safe
    target = Path(os.path.realpath(root / f"{stem}.png"))
    if not target.is_relative_to(root):
        raise ValueError(f"Avatar cache path escapes root: {target}")
    return target


def _read_cached_png(path: Path, max_age_seconds: float) -> bytes | None:
    try:
        st = path.stat()
        if time.time() - st.st_mtime > max_age_seconds:
            return None
        raw = path.read_bytes()
        if not raw.startswith(_PNG_HEADER):
            return None
        return raw
    except OSError:
        return None


def _write_atomic_png(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".av_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def get_cached_avatar_data_uri(
    username: str,
    cache_dir: Path | None = None,
    max_age_seconds: float = 86400.0,
) -> str | None:
    if not username.strip():
        return None
    root = cache_dir if cache_dir is not None else default_avatar_cache_dir()
    path = cache_path_for(username, root)
    raw = _read_cached_png(path, max_age_seconds)
    if raw is None:
        return None
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _download_thumbnails_for_id_map(
    id_to_key: dict[int, str],
    root: Path,
    opener: Callable,
    sleep_fn: Callable[[float], None],
) -> dict[str, str]:
    if not id_to_key:
        return {}
    ids_csv = ",".join(str(uid) for uid in id_to_key)
    thumb_payload = None
    for attempt in range(2):
        try:
            t_req = urllib.request.Request(_THUMBNAILS_URL.format(ids=ids_csv), headers=_HEADERS, method="GET")
            with opener(t_req, timeout=10) as resp:
                thumb_payload = json.loads(resp.read().decode("utf-8"))
            break
        except HTTPError as err:
            if err.code == 429 and attempt == 0:
                raw_ra = err.headers.get("Retry-After") if err.headers is not None else None
                try:
                    delay = max(0.5, min(float(str(raw_ra).strip()), 15.0)) if raw_ra is not None else 1.5
                except ValueError:
                    delay = 1.5
                sleep_fn(delay)
                continue
            return {}
        except Exception:
            return {}

    if not isinstance(thumb_payload, dict):
        return {}

    targets: list[tuple[str, str]] = []
    for entry in thumb_payload.get("data", []):
        if str(entry.get("state") or "") != "Completed":
            continue
        uid = entry.get("targetId")
        img_url = str(entry.get("imageUrl") or "").strip()
        if isinstance(uid, int) and uid in id_to_key and img_url.startswith("https://"):
            targets.append((id_to_key[uid], img_url))

    if not targets:
        return {}

    def _fetch_one(item: tuple[str, str]) -> tuple[str, str] | None:
        key, img_url = item
        try:
            img_req = urllib.request.Request(img_url, headers={"User-Agent": "Roblox/WinInet"}, method="GET")
            with opener(img_req, timeout=10) as resp:
                png_bytes = resp.read()
            if not png_bytes.startswith(_PNG_HEADER):
                return None
            _write_atomic_png(cache_path_for(key, root), png_bytes)
            return key, "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
        except Exception:
            return None

    chunk_out: dict[str, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for res in pool.map(_fetch_one, targets):
            if res is not None:
                chunk_out[res[0]] = res[1]
    return chunk_out


def fetch_avatars_by_ids(
    users: list[tuple[int, str]],
    cache_dir: Path | None = None,
    max_age_seconds: float = 86400.0,
    opener: Callable = urllib.request.urlopen,
    on_batch: Callable[[dict[str, str]], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, str]:
    """Fetch circular 150x150 avatars directly by user_id (chunked by 100), skipping users.roblox.com."""
    root = cache_dir if cache_dir is not None else default_avatar_cache_dir()
    result: dict[str, str] = {}
    uncached: list[tuple[int, str]] = []
    seen_keys: set[str] = set()

    for uid, name in users:
        clean = name.strip()
        key = clean.lower()
        if not isinstance(uid, int) or uid <= 0 or not clean or key in seen_keys:
            continue
        seen_keys.add(key)
        cached = get_cached_avatar_data_uri(clean, cache_dir=root, max_age_seconds=max_age_seconds)
        if cached is not None:
            result[key] = cached
        else:
            uncached.append((uid, key))

    for start in range(0, len(uncached), 100):
        chunk = uncached[start : start + 100]
        id_to_key = {uid: key for uid, key in chunk}
        chunk_res = _download_thumbnails_for_id_map(id_to_key, root, opener, sleep_fn)
        if chunk_res:
            result.update(chunk_res)
            if on_batch is not None:
                on_batch(chunk_res)

    return result


# shortcut: Batch avatar lookup uses public Roblox Users/Thumbnails API with 24h local file cache, upgrade if rate-limited on >100 accounts.
def fetch_avatars_batch(
    usernames: list[str],
    cache_dir: Path | None = None,
    max_age_seconds: float = 86400.0,
    opener: Callable = urllib.request.urlopen,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, str]:
    root = cache_dir if cache_dir is not None else default_avatar_cache_dir()
    result: dict[str, str] = {}
    uncached: list[str] = []
    seen: set[str] = set()

    for name in usernames:
        clean = name.strip()
        key = clean.lower()
        if not clean or key in seen:
            continue
        seen.add(key)
        cached = get_cached_avatar_data_uri(clean, cache_dir=root, max_age_seconds=max_age_seconds)
        if cached is not None:
            result[key] = cached
        else:
            uncached.append(clean)

    if not uncached:
        return result

    for start in range(0, len(uncached), 100):
        chunk = uncached[start : start + 100]
        try:
            body = json.dumps({"usernames": chunk, "excludeBannedUsers": False}).encode("utf-8")
            req = urllib.request.Request(
                _USERS_API_URL,
                data=body,
                headers={"Content-Type": "application/json", **_HEADERS},
                method="POST",
            )
            with opener(req, timeout=10) as resp:
                users_payload = json.loads(resp.read().decode("utf-8"))
        except Exception:
            continue

        id_to_key: dict[int, str] = {}
        for entry in users_payload.get("data", []):
            req_name = str(entry.get("requestedUsername") or "").strip().lower()
            uid = entry.get("id")
            if req_name and isinstance(uid, int):
                id_to_key[uid] = req_name

        result.update(_download_thumbnails_for_id_map(id_to_key, root, opener, sleep_fn))

    return result
