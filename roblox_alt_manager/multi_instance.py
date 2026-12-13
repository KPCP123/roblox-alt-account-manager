# roblox_alt_manager/multi_instance.py
from __future__ import annotations

import csv
import ctypes
import io
import os
import subprocess
import threading
from ctypes import wintypes
from typing import Callable

ROBLOX_SINGLETON_MUTEXES = ("ROBLOX_singletonEvent", "ROBLOX_singletonMutex")

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PROCESS_DUP_HANDLE = 0x0040
_DUPLICATE_CLOSE_SOURCE = 0x00000001
_DUPLICATE_SAME_ACCESS = 0x00000002
_SYSTEM_EXTENDED_HANDLE_INFORMATION = 64
_OBJECT_NAME_INFORMATION = 1
_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004


class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("MaximumLength", wintypes.USHORT),
        ("Buffer", ctypes.c_void_p),
    ]


class _SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX(ctypes.Structure):
    _fields_ = [
        ("Object", ctypes.c_void_p),
        ("UniqueProcessId", ctypes.c_size_t),
        ("HandleValue", ctypes.c_size_t),
        ("GrantedAccess", wintypes.ULONG),
        ("CreatorBackTraceIndex", wintypes.USHORT),
        ("ObjectTypeIndex", wintypes.USHORT),
        ("HandleAttributes", wintypes.ULONG),
        ("Reserved", wintypes.ULONG),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_ntdll = ctypes.WinDLL("ntdll")

_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateEventW.restype = wintypes.HANDLE
_kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
_kernel32.ReleaseMutex.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.DuplicateHandle.argtypes = [
    wintypes.HANDLE,
    wintypes.HANDLE,
    wintypes.HANDLE,
    ctypes.POINTER(wintypes.HANDLE),
    wintypes.DWORD,
    wintypes.BOOL,
    wintypes.DWORD,
]
_kernel32.DuplicateHandle.restype = wintypes.BOOL
_kernel32.GetCurrentProcess.argtypes = []
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE

_ntdll.NtQuerySystemInformation.argtypes = [
    wintypes.ULONG,
    ctypes.c_void_p,
    wintypes.ULONG,
    ctypes.POINTER(wintypes.ULONG),
]
_ntdll.NtQuerySystemInformation.restype = ctypes.c_long
_ntdll.NtQueryObject.argtypes = [
    wintypes.HANDLE,
    wintypes.ULONG,
    ctypes.c_void_p,
    wintypes.ULONG,
    ctypes.POINTER(wintypes.ULONG),
]
_ntdll.NtQueryObject.restype = ctypes.c_long


def list_roblox_player_pids(runner: Callable = subprocess.run) -> set[int]:
    """Return PIDs for running RobloxPlayerBeta.exe processes."""
    proc = runner(
        ["tasklist", "/FI", "IMAGENAME eq RobloxPlayerBeta.exe", "/FO", "CSV", "/NH"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        creationflags=_CREATE_NO_WINDOW,
    )
    if proc.returncode != 0:
        return set()
    pids: set[int] = set()
    my_pid = os.getpid()
    for row in csv.reader(io.StringIO(proc.stdout)):
        if len(row) >= 2 and row[0].strip().lower() == "robloxplayerbeta.exe":
            try:
                pid = int(row[1].strip())
                if pid > 0 and pid != my_pid:
                    pids.add(pid)
            except ValueError:
                continue
    return pids


def close_handles_in_pids(
    target_pids: set[int],
    target_names: tuple[str, ...] = ROBLOX_SINGLETON_MUTEXES,
) -> int:
    """Close named Event/Mutant handles matching `target_names` inside `target_pids`."""
    pids = {int(p) for p in target_pids if int(p) > 0 and int(p) != os.getpid()}
    needles = tuple("\\" + n.lower() for n in target_names if n)
    if not pids or not needles:
        return 0

    h_ev = _kernel32.CreateEventW(None, False, False, None)
    h_mx = _kernel32.CreateMutexW(None, False, None)
    try:
        buf_size = 1024 * 1024
        ret_len = wintypes.ULONG(0)
        buf = None
        for _ in range(10):
            candidate = ctypes.create_string_buffer(buf_size)
            st = _ntdll.NtQuerySystemInformation(
                _SYSTEM_EXTENDED_HANDLE_INFORMATION,
                candidate,
                buf_size,
                ctypes.byref(ret_len),
            ) & 0xFFFFFFFF
            if st == _STATUS_INFO_LENGTH_MISMATCH:
                buf_size = max(buf_size * 2, ret_len.value + 65536)
                continue
            if st != 0:
                return 0
            buf = candidate
            break
        if buf is None:
            return 0

        num = ctypes.c_size_t.from_buffer(buf, 0).value
        entries = (_SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX * num).from_buffer(buf, ctypes.sizeof(ctypes.c_size_t) * 2)

        my_pid = os.getpid()
        probe_vals = {v for v in (h_ev, h_mx) if v}
        type_indices: set[int] = set()
        for idx in range(num):
            e = entries[idx]
            if e.UniqueProcessId == my_pid and e.HandleValue in probe_vals:
                type_indices.add(e.ObjectTypeIndex)
                if len(type_indices) >= len(probe_vals):
                    break
        if not type_indices:
            return 0
    finally:
        if h_ev:
            _kernel32.CloseHandle(h_ev)
        if h_mx:
            _kernel32.CloseHandle(h_mx)

    closed = 0
    cur_proc = _kernel32.GetCurrentProcess()
    name_buf = ctypes.create_string_buffer(2048)
    name_ret = wintypes.ULONG(0)

    for pid in sorted(pids):
        h_proc = _kernel32.OpenProcess(_PROCESS_DUP_HANDLE, False, pid)
        if not h_proc:
            continue
        try:
            for idx in range(num):
                e = entries[idx]
                if e.UniqueProcessId != pid or e.ObjectTypeIndex not in type_indices:
                    continue
                dup = wintypes.HANDLE()
                if not _kernel32.DuplicateHandle(
                    h_proc,
                    wintypes.HANDLE(e.HandleValue),
                    cur_proc,
                    ctypes.byref(dup),
                    0,
                    False,
                    _DUPLICATE_SAME_ACCESS,
                ):
                    continue
                matched = False
                try:
                    st = _ntdll.NtQueryObject(
                        dup,
                        _OBJECT_NAME_INFORMATION,
                        name_buf,
                        len(name_buf),
                        ctypes.byref(name_ret),
                    ) & 0xFFFFFFFF
                    if st == 0:
                        us = _UNICODE_STRING.from_buffer(name_buf, 0)
                        if us.Length and us.Buffer:
                            obj_name = ctypes.wstring_at(us.Buffer, us.Length // 2).lower()
                            matched = any(obj_name.endswith(n) for n in needles)
                finally:
                    _kernel32.CloseHandle(dup)

                if matched:
                    close_dup = wintypes.HANDLE()
                    if _kernel32.DuplicateHandle(
                        h_proc,
                        wintypes.HANDLE(e.HandleValue),
                        cur_proc,
                        ctypes.byref(close_dup),
                        0,
                        False,
                        _DUPLICATE_CLOSE_SOURCE,
                    ):
                        if close_dup.value:
                            _kernel32.CloseHandle(close_dup)
                        closed += 1
        finally:
            _kernel32.CloseHandle(h_proc)

    return closed


def close_roblox_singleton_handles(
    target_names: tuple[str, ...] = ROBLOX_SINGLETON_MUTEXES,
) -> int:
    return close_handles_in_pids(list_roblox_player_pids(), target_names=target_names)


class MultiInstanceGuard:
    """Holds Roblox singleton mutexes on a dedicated thread so ownership stays valid across UI calls."""

    def __init__(self, mutex_names: tuple[str, ...] = ROBLOX_SINGLETON_MUTEXES) -> None:
        self._mutex_names = tuple(mutex_names)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None
        self._done_event: threading.Event | None = None
        self._active = False
        self._owned_names: tuple[str, ...] = ()
        self._blocked_names: tuple[str, ...] = ()

    @property
    def is_active(self) -> bool:
        with self._lock:
            return self._active

    @property
    def owns_all(self) -> bool:
        with self._lock:
            return (
                self._active
                and len(self._blocked_names) == 0
                and len(self._owned_names) == len(self._mutex_names)
            )

    @property
    def blocked_names(self) -> tuple[str, ...]:
        with self._lock:
            return self._blocked_names

    def enable(self) -> bool:
        with self._lock:
            if self._active and self._thread is not None and self._thread.is_alive():
                return True

            ready = threading.Event()
            stop = threading.Event()
            done = threading.Event()
            result: dict[str, object] = {"ok": False, "owned": (), "blocked": ()}

            def _holder_loop() -> None:
                handles: list[tuple[wintypes.HANDLE, bool]] = []
                owned_names: list[str] = []
                blocked_names: list[str] = []
                try:
                    for name in self._mutex_names:
                        h = _kernel32.CreateMutexW(None, True, name)
                        err = ctypes.get_last_error()
                        if not h:
                            # E.g. ERROR_INVALID_HANDLE (6) when Roblox already holds a Win32 Event by this name.
                            blocked_names.append(name)
                            continue
                        # ERROR_ALREADY_EXISTS (183): handle opened, not initial owner.
                        owned = err != 183
                        handles.append((h, owned))
                        if owned:
                            owned_names.append(name)
                        else:
                            blocked_names.append(name)
                    result["owned"] = tuple(owned_names)
                    result["blocked"] = tuple(blocked_names)
                    result["ok"] = True
                finally:
                    ready.set()
                try:
                    stop.wait()
                finally:
                    for h, owned in handles:
                        if owned:
                            _kernel32.ReleaseMutex(h)
                        _kernel32.CloseHandle(h)
                    done.set()

            thread = threading.Thread(target=_holder_loop, daemon=True, name="MultiInstanceMutexHolder")
            self._thread = thread
            self._stop_event = stop
            self._done_event = done
            thread.start()
            ready.wait(timeout=3.0)
            self._active = bool(result["ok"])
            self._owned_names = result["owned"]  # type: ignore[assignment]
            self._blocked_names = result["blocked"]  # type: ignore[assignment]
            if not self._active:
                stop.set()
                done.wait(timeout=3.0)
                self._thread = None
                self._stop_event = None
                self._done_event = None
                self._owned_names = ()
                self._blocked_names = ()
            return self._active

    def disable(self) -> None:
        with self._lock:
            stop = self._stop_event
            done = self._done_event
            thread = self._thread
            self._active = False
            self._owned_names = ()
            self._blocked_names = ()
            self._stop_event = None
            self._done_event = None
            self._thread = None
        if stop is not None:
            stop.set()
        if done is not None:
            done.wait(timeout=3.0)
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    def ensure_owned(self) -> bool:
        """Re-attempt acquiring any previously blocked singleton handles (e.g. after old Roblox exited)."""
        if self.owns_all:
            return True
        if not self.is_active:
            return False
        self.disable()
        self.enable()
        return self.owns_all

    def set_enabled(self, enabled: bool) -> bool:
        if enabled:
            return self.enable()
        self.disable()
        return False
