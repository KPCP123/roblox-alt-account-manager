# roblox_alt_manager/network.py
from __future__ import annotations

import ctypes
import json
import socket
import subprocess
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SW_HIDE = 0
_WAIT_OBJECT_0 = 0x00000000


class _ShellExecuteInfoW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


@dataclass
class AdapterInfo:
    name: str
    status: str
    mac: str
    description: str = ""


def parse_net_adapters_json(raw_json: str) -> list[AdapterInfo]:
    text = raw_json.strip()
    if not text:
        return []
    parsed = json.loads(text)
    items = [parsed] if isinstance(parsed, dict) else list(parsed)
    result: list[AdapterInfo] = []
    for item in items:
        result.append(
            AdapterInfo(
                name=str(item.get("Name") or "").strip(),
                status=str(item.get("Status") or "").strip(),
                mac=str(item.get("MacAddress") or "").strip().upper(),
                description=str(item.get("InterfaceDescription") or "").strip(),
            )
        )
    return result


# shortcut: PowerShell Get-NetAdapter subprocess (~300ms) instead of ctypes GetAdaptersAddresses struct marshaling, upgrade if polling feels slow.
def list_adapters(runner: Callable = subprocess.run) -> list[AdapterInfo]:
    ps_cmd = (
        "Get-NetAdapter | "
        "Select-Object Name, Status, MacAddress, InterfaceDescription | "
        "ConvertTo-Json -Compress"
    )
    proc = runner(
        ["powershell", "-NoProfile", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        creationflags=_CREATE_NO_WINDOW,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Get-NetAdapter failed (rc={proc.returncode}): {proc.stderr.strip()}")
    return parse_net_adapters_json(proc.stdout)


def get_adapter(name: str, runner: Callable = subprocess.run) -> AdapterInfo:
    target = name.strip()
    if not target:
        raise ValueError("Adapter name cannot be empty")
    for adapter in list_adapters(runner=runner):
        if adapter.name.lower() == target.lower():
            return adapter
    raise LookupError(f"Network adapter not found: {target}")


def build_tmac_args(adapter_name: str, restore: bool = False) -> list[str]:
    clean = adapter_name.strip()
    if not clean:
        raise ValueError("Adapter name cannot be empty")
    flag = "-m" if restore else "-r02"
    return ["-n", clean, flag, "-re", "-s"]


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def run_tmac_elevated(tmac_path: str, args: list[str], timeout: float = 30.0) -> int:
    exe = Path(tmac_path)
    if not exe.is_file():
        raise FileNotFoundError(f"TMAC executable not found: {tmac_path}")

    if is_admin():
        proc = subprocess.run(
            [str(exe), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
        return proc.returncode

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    sei = _ShellExecuteInfoW()
    sei.cbSize = ctypes.sizeof(_ShellExecuteInfoW)
    sei.fMask = _SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = str(exe)
    sei.lpParameters = subprocess.list2cmdline(args)
    sei.nShow = _SW_HIDE

    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = ctypes.get_last_error()
        raise PermissionError(f"UAC elevation for TMAC failed or was cancelled (WinError {err})")

    handle = sei.hProcess
    if not handle:
        return 0
    try:
        wait_res = kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        if wait_res != _WAIT_OBJECT_0:
            raise TimeoutError(f"Elevated TMAC process did not finish within {timeout:.0f}s")
        exit_code = wintypes.DWORD(0)
        kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        return int(exit_code.value)
    finally:
        kernel32.CloseHandle(handle)


def wait_for_connectivity(
    host: str = "auth.roblox.com",
    port: int = 443,
    timeout: float = 15.0,
    resolver: Callable = socket.getaddrinfo,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        try:
            resolver(host, port)
            return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            sleep_fn(0.5)


def rotate_mac_and_verify(
    tmac_path: str,
    adapter_name: str,
    timeout: float = 25.0,
    get_adapter_fn: Callable[[str], AdapterInfo] = get_adapter,
    run_tmac_fn: Callable[[str, list[str]], int] = run_tmac_elevated,
    wait_conn_fn: Callable[[], bool] = wait_for_connectivity,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[str, str]:
    before = get_adapter_fn(adapter_name)
    old_mac = before.mac.upper()
    args = build_tmac_args(adapter_name, restore=False)
    rc = run_tmac_fn(tmac_path, args)
    if rc != 0:
        raise RuntimeError(f"TMAC exited with code {rc}")

    deadline = time.monotonic() + timeout
    last_seen = before
    while True:
        last_seen = get_adapter_fn(adapter_name)
        if last_seen.status.lower() == "up" and last_seen.mac and last_seen.mac.upper() != old_mac:
            if not wait_conn_fn():
                raise RuntimeError(
                    f"MAC rotated ({old_mac} -> {last_seen.mac}), but DNS/network connectivity did not recover in time"
                )
            return old_mac, last_seen.mac.upper()
        if time.monotonic() >= deadline:
            if last_seen.status.lower() != "up":
                raise RuntimeError(
                    f"Adapter '{adapter_name}' did not reconnect within {timeout:.0f}s (status={last_seen.status})"
                )
            raise RuntimeError(
                f"MAC address for '{adapter_name}' did not change (still {last_seen.mac or old_mac}). "
                "Verify TMAC permissions or adapter MAC-override support."
            )
        sleep_fn(0.75)


def restore_mac_and_verify(
    tmac_path: str,
    adapter_name: str,
    timeout: float = 25.0,
    get_adapter_fn: Callable[[str], AdapterInfo] = get_adapter,
    run_tmac_fn: Callable[[str, list[str]], int] = run_tmac_elevated,
    wait_conn_fn: Callable[[], bool] = wait_for_connectivity,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[str, str]:
    before = get_adapter_fn(adapter_name)
    old_mac = before.mac.upper()
    args = build_tmac_args(adapter_name, restore=True)
    rc = run_tmac_fn(tmac_path, args)
    if rc != 0:
        raise RuntimeError(f"TMAC restore exited with code {rc}")

    deadline = time.monotonic() + timeout
    while True:
        current = get_adapter_fn(adapter_name)
        if current.status.lower() == "up":
            wait_conn_fn()
            return old_mac, current.mac.upper()
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"Adapter '{adapter_name}' did not reconnect after MAC restore (status={current.status})"
            )
        sleep_fn(0.75)
