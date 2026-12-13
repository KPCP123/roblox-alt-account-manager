# roblox_alt_manager/cleaner.py
from __future__ import annotations

import csv
import io
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

ROBLOX_PROCESS_NAMES = (
    "RobloxPlayerBeta.exe",
    "RobloxPlayerLauncher.exe",
    "RobloxStudioBeta.exe",
    "Bloxstrap.exe",
    "Fishstrap.exe",
)

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def list_roblox_processes(runner: Callable = subprocess.run) -> list[str]:
    proc = runner(
        ["tasklist", "/FO", "CSV", "/NH"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        creationflags=_CREATE_NO_WINDOW,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"tasklist failed (rc={proc.returncode}): {proc.stderr.strip()}")
    targets = {name.lower(): name for name in ROBLOX_PROCESS_NAMES}
    found: set[str] = set()
    for row in csv.reader(io.StringIO(proc.stdout)):
        if row:
            image = row[0].strip().lower()
            if image in targets:
                found.add(targets[image])
    return sorted(found)


def kill_roblox_processes(
    timeout: float = 5.0,
    runner: Callable = subprocess.run,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[str]:
    running = list_roblox_processes(runner=runner)
    if not running:
        return []
    for name in running:
        runner(
            ["taskkill", "/F", "/T", "/IM", name],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            creationflags=_CREATE_NO_WINDOW,
        )
    deadline = time.monotonic() + timeout
    while True:
        remaining = list_roblox_processes(runner=runner)
        if not remaining:
            return running
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Roblox processes still running after kill: {', '.join(remaining)}")
        sleep_fn(0.25)


def validate_local_storage_path(local_appdata: str | None) -> Path:
    if not local_appdata or not str(local_appdata).strip():
        raise ValueError("LOCALAPPDATA is empty or unset")
    raw_base = Path(str(local_appdata).strip())
    if ".." in raw_base.parts:
        raise ValueError(f"Refusing LOCALAPPDATA containing traversal segments: {raw_base}")
    if not raw_base.is_absolute():
        raise ValueError(f"LOCALAPPDATA must be an absolute path: {raw_base}")
    if not raw_base.is_dir():
        raise ValueError(f"LOCALAPPDATA directory does not exist: {raw_base}")

    root = Path(os.path.realpath(raw_base))
    roblox_dir = raw_base / "Roblox"
    target_raw = roblox_dir / "LocalStorage"

    for candidate in (roblox_dir, target_raw):
        if candidate.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(str(candidate))):
            raise ValueError(f"Refusing symlink/junction in LocalStorage path: {candidate}")

    target = Path(os.path.realpath(target_raw))
    if not target.is_relative_to(root):
        raise ValueError(f"Resolved LocalStorage path escapes LOCALAPPDATA: {target}")
    if len(target.parts) < 2 or [p.lower() for p in target.parts[-2:]] != ["roblox", "localstorage"]:
        raise ValueError(f"Target path must end with \\Roblox\\LocalStorage: {target}")
    return target


def wipe_local_storage_detailed(
    local_appdata: str | None = None,
    skip_locked: bool = False,
) -> tuple[Path, int, list[str]]:
    base = local_appdata if local_appdata is not None else os.environ.get("LOCALAPPDATA", "")
    target = validate_local_storage_path(base)
    if not target.exists():
        return target, 0, []
    if not target.is_dir():
        raise ValueError(f"LocalStorage path is not a directory: {target}")

    removed = 0
    skipped: list[str] = []
    for entry in list(target.iterdir()):
        try:
            if hasattr(os.path, "isjunction") and os.path.isjunction(str(entry)):
                os.rmdir(entry)
                removed += 1
            elif entry.is_symlink() or entry.is_file():
                entry.unlink()
                removed += 1
            elif entry.is_dir():
                if skip_locked:
                    locked_inside: list[str] = []

                    def _on_exc(_fn, path_str: str, _exc: BaseException) -> None:
                        locked_inside.append(Path(path_str).name)

                    shutil.rmtree(entry, onexc=_on_exc)
                    if entry.exists():
                        skipped.extend(locked_inside or [entry.name])
                    else:
                        removed += 1
                else:
                    shutil.rmtree(entry)
                    removed += 1
        except OSError as exc:
            if skip_locked:
                skipped.append(entry.name)
                continue
            raise OSError(f"Failed to remove locked or protected path '{entry}': {exc}") from exc
    return target, removed, skipped


def wipe_local_storage(local_appdata: str | None = None, skip_locked: bool = False) -> tuple[Path, int]:
    target, removed, _ = wipe_local_storage_detailed(local_appdata=local_appdata, skip_locked=skip_locked)
    return target, removed
