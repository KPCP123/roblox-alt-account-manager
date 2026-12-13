# tests/test_multi_instance.py
import ctypes
import threading
import unittest
import uuid
from ctypes import wintypes

from roblox_alt_manager.multi_instance import MultiInstanceGuard

_WAIT_OBJECT_0 = 0x00000000
_WAIT_TIMEOUT = 0x00000102

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
_kernel32.ReleaseMutex.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


def _probe_mutex_state(name: str) -> int:
    """Try acquiring `name` from a separate thread; returns WaitForSingleObject result."""
    result: list[int] = []

    def _run() -> None:
        h = _kernel32.CreateMutexW(None, False, name)
        if not h:
            result.append(-1)
            return
        try:
            rc = _kernel32.WaitForSingleObject(h, 0)
            result.append(int(rc))
            if rc == _WAIT_OBJECT_0:
                _kernel32.ReleaseMutex(h)
        finally:
            _kernel32.CloseHandle(h)

    t = threading.Thread(target=_run)
    t.start()
    t.join(timeout=2.0)
    return result[0] if result else -1


class TestMultiInstanceGuard(unittest.TestCase):
    def test_guard_acquires_and_releases_real_win32_mutexes(self):
        suffix = uuid.uuid4().hex
        names = (f"TestRobloxAltMgr_A_{suffix}", f"TestRobloxAltMgr_B_{suffix}")
        guard = MultiInstanceGuard(mutex_names=names)
        try:
            self.assertFalse(guard.is_active)
            self.assertTrue(guard.enable())
            self.assertTrue(guard.is_active)
            for name in names:
                self.assertEqual(_probe_mutex_state(name), _WAIT_TIMEOUT)

            guard.disable()
            self.assertFalse(guard.is_active)
            for name in names:
                self.assertEqual(_probe_mutex_state(name), _WAIT_OBJECT_0)
        finally:
            guard.disable()

    def test_guard_enable_disable_idempotent(self):
        suffix = uuid.uuid4().hex
        guard = MultiInstanceGuard(mutex_names=(f"TestRobloxAltMgr_Idem_{suffix}",))
        try:
            self.assertTrue(guard.enable())
            self.assertTrue(guard.enable())
            self.assertTrue(guard.is_active)
            guard.disable()
            guard.disable()
            self.assertFalse(guard.is_active)
        finally:
            guard.disable()

    def test_guard_detects_existing_event_or_mutex_owner_and_recovers_via_ensure_owned(self):
        suffix = uuid.uuid4().hex
        ev_name = f"TestRobloxAltMgr_Ev_{suffix}"
        mx_name = f"TestRobloxAltMgr_Mx_{suffix}"

        _kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        _kernel32.CreateEventW.restype = wintypes.HANDLE

        ext_ev = _kernel32.CreateEventW(None, True, False, ev_name)
        self.assertTrue(ext_ev)

        ext_mx_ready = threading.Event()
        ext_mx_release = threading.Event()

        def hold_external_mutex():
            h = _kernel32.CreateMutexW(None, True, mx_name)
            ext_mx_ready.set()
            ext_mx_release.wait(timeout=5.0)
            if h:
                _kernel32.ReleaseMutex(h)
                _kernel32.CloseHandle(h)

        ext_thread = threading.Thread(target=hold_external_mutex, daemon=True)
        ext_thread.start()
        ext_mx_ready.wait(timeout=2.0)

        guard = MultiInstanceGuard(mutex_names=(ev_name, mx_name))
        try:
            self.assertTrue(guard.enable())
            self.assertFalse(guard.owns_all)
            self.assertIn(ev_name, guard.blocked_names)
            self.assertIn(mx_name, guard.blocked_names)

            _kernel32.CloseHandle(ext_ev)
            ext_ev = None
            ext_mx_release.set()
            ext_thread.join(timeout=2.0)

            self.assertTrue(guard.ensure_owned())
            self.assertTrue(guard.owns_all)
            self.assertEqual(guard.blocked_names, ())
            self.assertEqual(_probe_mutex_state(ev_name), _WAIT_TIMEOUT)
        finally:
            guard.disable()
            ext_mx_release.set()
            if ext_ev:
                _kernel32.CloseHandle(ext_ev)

    def test_close_remote_singleton_handles_frees_event_from_child_process(self):
        import subprocess
        import sys
        from roblox_alt_manager import multi_instance

        ev_name = f"TestSingletonClose_{uuid.uuid4().hex}"
        child_code = (
            "import ctypes, time; "
            "k32 = ctypes.WinDLL('kernel32'); "
            f"h = k32.CreateEventW(None, True, False, {ev_name!r}); "
            "print('READY', h, flush=True); "
            "time.sleep(10)"
        )
        proc = subprocess.Popen([sys.executable, "-c", child_code], stdout=subprocess.PIPE, text=True)
        guard = MultiInstanceGuard(mutex_names=(ev_name,))
        try:
            line = proc.stdout.readline().strip()
            self.assertTrue(line.startswith("READY"))

            self.assertTrue(guard.enable())
            self.assertFalse(guard.owns_all)

            closed = multi_instance.close_handles_in_pids({proc.pid}, target_names=(ev_name,))
            self.assertEqual(closed, 1)

            self.assertTrue(guard.ensure_owned())
            self.assertTrue(guard.owns_all)
            self.assertEqual(_probe_mutex_state(ev_name), _WAIT_TIMEOUT)
        finally:
            guard.disable()
            proc.kill()
            proc.wait()


if __name__ == "__main__":
    unittest.main()
