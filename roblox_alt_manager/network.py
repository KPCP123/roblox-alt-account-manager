# roblox_alt_manager/network.py
from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SEE_MASK_NOASYNC = 0x00000100
_SW_HIDE = 0
_SW_SHOWNORMAL = 1
_WAIT_OBJECT_0 = 0x00000000
_WAIT_TIMEOUT = 0x00000102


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
        stdin=subprocess.DEVNULL,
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


def relaunch_as_admin(
    executable: str | None = None,
    argv: list[str] | None = None,
    cwd: str | None = None,
    frozen: bool | None = None,
    shell_exec: Callable | None = None,
    wait_process: Callable[[int], int | None] | None = None,
) -> bool:
    """Spawn an elevated copy of the current app via Windows UAC 'runas'."""
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if executable is not None:
        exe = str(executable)
    elif not is_frozen:
        py_path = Path(sys.executable)
        pyw_path = py_path.with_name("pythonw.exe")
        exe = str(pyw_path if pyw_path.is_file() else py_path)
    else:
        exe = sys.executable

    if argv is not None:
        args = list(argv)
    elif is_frozen:
        args = list(sys.argv[1:])
    else:
        args = ["-m", "roblox_alt_manager"]

    if cwd is not None:
        work_dir = cwd
    elif is_frozen:
        work_dir = os.getcwd()
    else:
        work_dir = str(Path(__file__).resolve().parent.parent)

    sei = _ShellExecuteInfoW()
    sei.cbSize = ctypes.sizeof(_ShellExecuteInfoW)
    sei.fMask = _SEE_MASK_NOASYNC | _SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = exe
    sei.lpParameters = subprocess.list2cmdline(args)
    sei.lpDirectory = work_dir
    sei.nShow = _SW_SHOWNORMAL

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if shell_exec is not None:
        ok = shell_exec(sei)
    else:
        ole32 = ctypes.WinDLL("ole32")
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoUninitialize.argtypes = []
        com_hr = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
        try:
            shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfoW)]
            shell32.ShellExecuteExW.restype = wintypes.BOOL
            ok = shell32.ShellExecuteExW(ctypes.byref(sei))
        finally:
            if com_hr in (0, 1):
                ole32.CoUninitialize()
    if not ok:
        err = ctypes.get_last_error()
        raise PermissionError(f"UAC elevation cancelled or failed (WinError {err})")

    h_proc = sei.hProcess
    if h_proc:
        try:
            if wait_process is not None:
                early_rc = wait_process(int(h_proc))
                if early_rc is not None and early_rc != 0:
                    raise RuntimeError(f"Elevated instance exited immediately (code {early_rc})")
            else:
                kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                kernel32.WaitForSingleObject.restype = wintypes.DWORD
                kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
                kernel32.GetExitCodeProcess.restype = wintypes.BOOL
                wait_res = kernel32.WaitForSingleObject(h_proc, 350)
                if wait_res == _WAIT_OBJECT_0:
                    exit_code = wintypes.DWORD(0)
                    kernel32.GetExitCodeProcess(h_proc, ctypes.byref(exit_code))
                    if exit_code.value != 0:
                        raise RuntimeError(f"Elevated instance exited immediately (code {exit_code.value})")
        finally:
            if shell_exec is None:
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                kernel32.CloseHandle(h_proc)
    return True


def run_tmac_elevated(
    tmac_path: str,
    args: list[str],
    timeout: float = 75.0,
    shell_exec: Callable | None = None,
    wait_process: Callable[[int, int], int | None] | None = None,
) -> int:
    exe = Path(tmac_path)
    if not exe.is_file():
        raise FileNotFoundError(f"TMAC executable not found: {tmac_path}")

    admin = is_admin()
    sei = _ShellExecuteInfoW()
    sei.cbSize = ctypes.sizeof(_ShellExecuteInfoW)
    sei.fMask = _SEE_MASK_NOASYNC | _SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "open" if admin else "runas"
    sei.lpFile = str(exe)
    sei.lpParameters = subprocess.list2cmdline(args)
    sei.lpDirectory = str(exe.parent)
    sei.nShow = _SW_HIDE

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    if shell_exec is not None:
        ok = shell_exec(sei)
    else:
        ole32 = ctypes.WinDLL("ole32")
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoUninitialize.argtypes = []
        com_hr = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
        try:
            shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfoW)]
            shell32.ShellExecuteExW.restype = wintypes.BOOL
            ok = shell32.ShellExecuteExW(ctypes.byref(sei))
        finally:
            if com_hr in (0, 1):
                ole32.CoUninitialize()

    if not ok:
        err = ctypes.get_last_error()
        if admin:
            raise PermissionError(f"Launching TMAC failed (WinError {err})")
        raise PermissionError(f"UAC elevation for TMAC failed or was cancelled (WinError {err})")

    handle = sei.hProcess
    if not handle:
        return 0

    timeout_ms = max(1, int(timeout * 1000))
    if wait_process is not None:
        rc = wait_process(int(handle), timeout_ms)
        if rc is None:
            raise TimeoutError(f"TMAC process did not finish within {timeout:.0f}s")
        return int(rc)

    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    try:
        wait_res = kernel32.WaitForSingleObject(handle, timeout_ms)
        if wait_res != _WAIT_OBJECT_0:
            kernel32.TerminateProcess(handle, 1)
            raise TimeoutError(f"TMAC process did not finish within {timeout:.0f}s")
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
    timeout: float = 35.0,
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
    timeout: float = 35.0,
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
