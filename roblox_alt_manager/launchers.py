# roblox_alt_manager/launchers.py
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None  # type: ignore[assignment]

_DETACHED_FLAGS = (
    getattr(subprocess, "DETACHED_PROCESS", 0)
    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
)
_PLAYER_FLAG_KINDS = frozenset({"bloxstrap", "fishstrap"})


@dataclass(frozen=True)
class LauncherInfo:
    id: str
    name: str
    kind: str  # "roblox" | "bloxstrap" | "fishstrap" | "custom"
    exe_path: Path


def _infer_kind(exe_path: Path) -> str:
    stem = exe_path.stem.lower()
    if stem == "bloxstrap":
        return "bloxstrap"
    if stem == "fishstrap":
        return "fishstrap"
    if stem in ("robloxplayerbeta", "robloxplayerlauncher"):
        return "roblox"
    return "custom"


def parse_registry_command(command: str) -> Path | None:
    text = command.strip()
    if not text:
        return None
    if text.startswith('"'):
        end = text.find('"', 1)
        token = text[1:end] if end > 1 else text.strip('"')
    else:
        token = text.split(None, 1)[0]
    token = token.strip()
    return Path(token) if token else None


def read_roblox_protocol_command() -> str | None:
    if winreg is None:
        return None
    lookups = (
        (winreg.HKEY_CURRENT_USER, r"Software\Classes\roblox-player\shell\open\command"),
        (winreg.HKEY_CLASSES_ROOT, r"roblox-player\shell\open\command"),
    )
    for hive, subkey in lookups:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                val, _ = winreg.QueryValueEx(key, "")
                if isinstance(val, str) and val.strip():
                    return val.strip()
        except OSError:
            continue
    return None


def detect_launchers(
    local_appdata: str | None = None,
    registry_cmd: str | None = None,
) -> list[LauncherInfo]:
    # Isolate tests that pass an explicit local_appdata from reading host registry unless registry_cmd is given.
    reg_cmd = registry_cmd if (registry_cmd is not None or local_appdata is not None) else read_roblox_protocol_command()
    base = local_appdata if local_appdata is not None else os.environ.get("LOCALAPPDATA", "")

    found: list[LauncherInfo] = []
    seen_paths: set[str] = set()

    def _add(launcher_id: str, name: str, kind: str, exe: Path) -> None:
        resolved = Path(os.path.realpath(exe))
        key = os.path.normcase(str(resolved))
        if key in seen_paths or not resolved.is_file():
            return
        seen_paths.add(key)
        found.append(LauncherInfo(id=launcher_id, name=name, kind=kind, exe_path=resolved))

    if base.strip():
        root = Path(base)
        versions_dir = root / "Roblox" / "Versions"
        if versions_dir.is_dir():
            candidates = [p for p in versions_dir.glob("*/RobloxPlayerBeta.exe") if p.is_file()]
            if candidates:
                newest = max(candidates, key=lambda p: p.stat().st_mtime)
                _add("roblox", "Official Roblox", "roblox", newest)

        blox_exe = root / "Bloxstrap" / "Bloxstrap.exe"
        if blox_exe.is_file():
            _add("bloxstrap", "Bloxstrap", "bloxstrap", blox_exe)

        fish_exe = root / "Fishstrap" / "Fishstrap.exe"
        if fish_exe.is_file():
            _add("fishstrap", "Fishstrap", "fishstrap", fish_exe)

    if reg_cmd:
        reg_exe = parse_registry_command(reg_cmd)
        if reg_exe is not None and reg_exe.is_file():
            kind = _infer_kind(reg_exe)
            label = {
                "roblox": "Official Roblox (Protocol)",
                "bloxstrap": "Bloxstrap (Protocol)",
                "fishstrap": "Fishstrap (Protocol)",
            }.get(kind, f"{reg_exe.stem} (Protocol)")
            _add("registry", label, kind, reg_exe)

    return found


def validate_custom_launcher_path(path: str | Path) -> Path:
    raw = str(path).strip() if path is not None else ""
    if not raw:
        raise ValueError("Custom launcher path cannot be empty")
    candidate = Path(raw)
    if candidate.is_dir():
        raise ValueError(f"Custom launcher path is a directory, not an .exe file: {candidate}")
    if not candidate.is_file():
        raise FileNotFoundError(f"Custom launcher executable not found: {candidate}")
    if candidate.suffix.lower() != ".exe":
        raise ValueError(f"Custom launcher must be an .exe file: {candidate}")
    return candidate


def resolve_launcher(
    selected_id: str,
    custom_path: str,
    detected: list[LauncherInfo],
) -> LauncherInfo:
    if selected_id == "custom":
        exe = validate_custom_launcher_path(custom_path)
        return LauncherInfo(id="custom", name=f"Custom ({exe.name})", kind="custom", exe_path=exe)

    for item in detected:
        if item.id == selected_id:
            return item

    if detected:
        return detected[0]

    if custom_path.strip():
        exe = validate_custom_launcher_path(custom_path)
        return LauncherInfo(id="custom", name=f"Custom ({exe.name})", kind="custom", exe_path=exe)

    raise FileNotFoundError("No Roblox launcher detected. Select a custom launcher .exe.")


def build_launch_command(launcher: LauncherInfo, uri: str | None = None) -> list[str]:
    needs_player_flag = (
        launcher.kind in _PLAYER_FLAG_KINDS
        or (launcher.kind == "custom" and launcher.exe_path.stem.lower() in _PLAYER_FLAG_KINDS)
    )
    cmd = [str(launcher.exe_path)]
    if needs_player_flag:
        cmd.append("-player")
    if uri:
        cmd.append(uri)
    return cmd


def spawn_launcher(
    launcher: LauncherInfo,
    uri: str | None = None,
    spawner: Callable = subprocess.Popen,
) -> list[str]:
    if not launcher.exe_path.is_file():
        raise FileNotFoundError(f"Launcher executable not found: {launcher.exe_path}")
    cmd = build_launch_command(launcher, uri=uri)
    spawner(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_DETACHED_FLAGS,
        close_fds=True,
    )
    return cmd
