# roblox_alt_manager/app.py
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable

import webview

from . import APP_NAME, __version__, avatars, cleaner, friends, icons, launchers, multi_instance, network, roblox_auth
from .launchers import LauncherInfo
from .multi_instance import MultiInstanceGuard
from .vault import DEFAULT_TMAC_PATH, Vault
from .workflow import StepUpdate, WorkflowError, run_clean_switch, run_preflight

_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_LAUNCH_GRACE_SECONDS = 15.0

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.argtypes = []
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_user32.SetClipboardData.restype = wintypes.HANDLE
_user32.CloseClipboard.argtypes = []
_user32.CloseClipboard.restype = wintypes.BOOL

_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalFree.restype = wintypes.HGLOBAL


# shortcut: Win32 clipboard via ctypes CF_UNICODETEXT instead of pyperclip, upgrade if non-Windows support is ever needed.
def copy_to_clipboard(text: str) -> None:
    encoded = (text + "\x00").encode("utf-16-le")
    hmem = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(encoded))
    if not hmem:
        raise ctypes.WinError(ctypes.get_last_error())
    ptr = _kernel32.GlobalLock(hmem)
    if not ptr:
        _kernel32.GlobalFree(hmem)
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        ctypes.memmove(ptr, encoded, len(encoded))
    finally:
        _kernel32.GlobalUnlock(hmem)

    if not _user32.OpenClipboard(None):
        _kernel32.GlobalFree(hmem)
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        _user32.EmptyClipboard()
        if not _user32.SetClipboardData(_CF_UNICODETEXT, hmem):
            _kernel32.GlobalFree(hmem)
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        _user32.CloseClipboard()


class BridgeAPI:
    def __init__(
        self,
        vault: Vault | None = None,
        guard: MultiInstanceGuard | None = None,
        auto_load_adapters: bool = True,
        enable_avatars: bool = True,
    ) -> None:
        self._vault = vault if vault is not None else Vault()
        self._guard = guard if guard is not None else MultiInstanceGuard()
        self._window: webview.Window | None = None
        self._maximized = False
        self._closing = False
        self._busy = False
        self._busy_lock = threading.Lock()
        self._friends_loading = False
        self._friends_lock = threading.Lock()
        self._friends_entries: list[friends.FriendEntry] = []
        self._friends_account_id = ""
        self._friends_gen = 0
        self._friend_user_id_cache: dict[str, int] = {}
        self._watch_cancel: threading.Event | None = None
        self._last_launch_monotonic: float = 0.0
        self._adapters: list[network.AdapterInfo] = []
        self._launchers: list[LauncherInfo] = []
        self._selected_launcher_id: str = ""
        self._fallback_launcher_uri = icons.png_to_data_uri(icons.make_fallback_icon_png("launcher", size=16))
        self._icon_cache: dict[str, str] = {}
        self._auto_load_adapters = auto_load_adapters
        self._enable_avatars = enable_avatars

        self._detect_and_select_launcher()
        if self._vault.multi_instance:
            self._guard.enable()

    def attach_window(self, window: webview.Window) -> None:
        self._window = window

    def on_shown(self) -> None:
        if self._auto_load_adapters:
            self.refresh_adapters()
        if self._enable_avatars:
            self._fetch_avatars_async()

    def _emit(self, event_type: str, **data: Any) -> None:
        win = self._window
        if self._closing or win is None:
            return
        payload = json.dumps({"type": event_type, **data})
        try:
            win.evaluate_js(f"window.__ramEvent({payload})")
        except Exception:
            pass

    def _log(self, text: str, level: str = "") -> None:
        self._emit("log", text=text, level=level)

    def _launcher_icon_uri(self, exe_path: Path) -> str:
        key = str(exe_path)
        if key in self._icon_cache:
            return self._icon_cache[key]
        png = icons.extract_exe_icon_png(exe_path, size=16)
        uri = icons.png_to_data_uri(png) if png else self._fallback_launcher_uri
        self._icon_cache[key] = uri
        return uri

    def _detect_and_select_launcher(self) -> None:
        self._launchers = launchers.detect_launchers()
        if self._vault.launcher_id == "custom" and self._vault.custom_launcher_path.strip():
            self._selected_launcher_id = "custom"
            return
        for item in self._launchers:
            if item.id == self._vault.launcher_id:
                self._selected_launcher_id = item.id
                return
        self._selected_launcher_id = self._launchers[0].id if self._launchers else ""

    def _selected_launcher(self) -> LauncherInfo | None:
        if self._selected_launcher_id == "custom" and self._vault.custom_launcher_path.strip():
            p = Path(self._vault.custom_launcher_path.strip())
            return LauncherInfo("custom", f"Custom ({p.name})", "custom", p)
        for item in self._launchers:
            if item.id == self._selected_launcher_id:
                return item
        return self._launchers[0] if self._launchers else None

    def _serialize_launcher(self, info: LauncherInfo) -> dict[str, str]:
        return {
            "id": info.id,
            "name": info.name,
            "kind": info.kind,
            "exe_path": str(info.exe_path),
            "icon": self._launcher_icon_uri(info.exe_path),
        }

    def _serialize_accounts(self) -> tuple[list[dict[str, str]], dict[str, str]]:
        rows: list[dict[str, str]] = []
        av_map: dict[str, str] = {}
        active_ids = set(self._vault.active_account_ids)
        for acc in self._vault.list_accounts():
            if acc.id in active_ids:
                status = "Active"
            elif acc.cookie_b64:
                status = "Ready"
            else:
                status = "Pass Only"
            rows.append({"id": acc.id, "name": acc.name, "status": status})
            if self._enable_avatars:
                try:
                    cached = avatars.get_cached_avatar_data_uri(acc.name)
                    if cached:
                        av_map[acc.name.lower()] = cached
                except Exception:
                    pass
        return rows, av_map

    def _has_running_roblox(self) -> bool:
        try:
            return bool(cleaner.list_roblox_processes())
        except Exception:
            return False

    def _sync_active_accounts(self, roblox_running: bool) -> bool:
        if roblox_running or self._busy or not self._vault.active_account_ids:
            return False
        if self._last_launch_monotonic > 0 and (time.monotonic() - self._last_launch_monotonic) < _LAUNCH_GRACE_SECONDS:
            return False
        self._vault.set_active_account(None)
        return True

    def check_roblox_running(self) -> dict[str, Any]:
        running = self._has_running_roblox()
        if self._sync_active_accounts(running):
            self._emit("state", state=self._build_state(running))
        return {"ok": True, "running": running}

    def relaunch_as_admin(self) -> dict[str, Any]:
        if network.is_admin():
            return {"ok": True, "already_admin": True}
        try:
            network.relaunch_as_admin()
        except Exception as exc:
            self._log(f"[Admin] Elevation failed: {exc}", "failed")
            return {"ok": False, "error": str(exc)}
        self._log("[Admin] Relaunching as Administrator — closing non-admin window...", "ok")
        threading.Timer(0.25, self.close_window).start()
        return {"ok": True}

    def _tmac_available(self) -> bool:
        raw = (self._vault.tmac_path or DEFAULT_TMAC_PATH).strip()
        return bool(raw) and Path(raw).is_file()

    def _build_state(self, roblox_running: bool) -> dict[str, Any]:
        accounts_list, av_map = self._serialize_accounts()
        cur_l = self._selected_launcher()
        return {
            "tmac_path": self._vault.tmac_path or DEFAULT_TMAC_PATH,
            "tmac_enabled": bool(self._vault.tmac_enabled),
            "tmac_available": self._tmac_available(),
            "adapter_name": self._vault.adapter_name or "Wi-Fi",
            "adapters": [
                {"name": a.name, "status": a.status, "mac": a.mac}
                for a in self._adapters
            ],
            "launchers": [self._serialize_launcher(l) for l in self._launchers],
            "selected_launcher": self._serialize_launcher(cur_l) if cur_l else None,
            "accounts": accounts_list,
            "avatars": av_map,
            "multi_instance": bool(self._vault.multi_instance),
            "sfx_enabled": bool(self._vault.sfx_enabled),
            "log_height": int(self._vault.log_height),
            "is_admin": network.is_admin(),
            "roblox_running": roblox_running,
        }

    def get_state(self) -> dict[str, Any]:
        running = self._has_running_roblox()
        self._sync_active_accounts(running)
        return self._build_state(running)

    def _fetch_avatars_async(self) -> None:
        names = [a.name for a in self._vault.list_accounts()]
        if not names:
            return

        def worker() -> None:
            fetched = avatars.fetch_avatars_batch(names)
            if fetched and not self._closing:
                self._emit("avatars", avatars=fetched)

        threading.Thread(target=worker, daemon=True).start()

    def _run_bg(self, fn: Callable[[], None]) -> bool:
        with self._busy_lock:
            if self._busy or self._closing:
                return False
            self._busy = True
        self._emit("busy", busy=True)

        def worker() -> None:
            try:
                fn()
            finally:
                with self._busy_lock:
                    self._busy = False
                self._emit("busy", busy=False)

        threading.Thread(target=worker, daemon=True).start()
        return True

    def refresh_adapters(self) -> dict[str, Any]:
        def task() -> None:
            try:
                found = network.list_adapters()
            except Exception as exc:
                self._log(f"[NIC] Failed to list adapters: {exc}", "failed")
                return
            self._adapters = found
            names = [a.name for a in found if a.name]
            current = (self._vault.adapter_name or "").strip()
            if current not in names and names:
                up = [a.name for a in found if a.status.lower() == "up"]
                current = "Wi-Fi" if "Wi-Fi" in up else (up[0] if up else names[0])
                self._vault.adapter_name = current
                self._vault.save()
            self._emit(
                "adapters",
                adapters=[{"name": a.name, "status": a.status, "mac": a.mac} for a in found],
                adapter_name=current or "Wi-Fi",
            )

        self._run_bg(task)
        return {"ok": True}

    def select_adapter(self, name: str) -> dict[str, Any]:
        self._vault.adapter_name = name.strip()
        self._vault.save()
        return {"ok": True}

    def set_tmac_path(self, path: str) -> dict[str, Any]:
        self._vault.tmac_path = path.strip() or DEFAULT_TMAC_PATH
        self._vault.save()
        return {"ok": True, "tmac_available": self._tmac_available()}

    def set_log_height(self, height: int) -> dict[str, Any]:
        try:
            clamped = max(96, min(900, int(height)))
        except (TypeError, ValueError):
            clamped = 142
        self._vault.log_height = clamped
        self._vault.save()
        return {"ok": True, "log_height": clamped}

    def set_tmac_enabled(self, enabled: bool) -> dict[str, Any]:
        val = bool(enabled)
        self._vault.tmac_enabled = val
        self._vault.save()
        if val:
            self._log("[TMAC] Enabled — MAC address rotation active.", "ok")
        else:
            self._log(
                "[TMAC] Disabled — MAC rotation and TMAC checks skipped. Clean Switch and Join Friend keep LocalStorage.",
                "skipped",
            )
        return {"ok": True, "tmac_enabled": val, "tmac_available": self._tmac_available()}

    def browse_tmac(self) -> dict[str, Any]:
        win = self._window
        if win is None:
            return {"ok": False}
        chosen = win.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=False,
            file_types=("Executables (*.exe)", "All files (*.*)"),
        )
        if chosen:
            path = str(chosen[0])
            self._vault.tmac_path = path
            self._vault.save()
            return {"ok": True, "tmac_path": path, "tmac_available": self._tmac_available()}
        return {"ok": False}

    def select_launcher(self, launcher_id: str) -> dict[str, Any]:
        for item in self._launchers:
            if item.id == launcher_id:
                self._selected_launcher_id = item.id
                self._vault.launcher_id = item.id
                self._vault.save()
                return {"ok": True, "launcher": self._serialize_launcher(item)}
        return {"ok": False, "error": f"Launcher not found: {launcher_id}"}

    def set_custom_launcher(self, path: str) -> dict[str, Any]:
        try:
            validated = launchers.validate_custom_launcher_path(path)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        self._selected_launcher_id = "custom"
        self._vault.launcher_id = "custom"
        self._vault.custom_launcher_path = str(validated)
        self._vault.save()
        info = LauncherInfo("custom", f"Custom ({validated.name})", "custom", validated)
        return {"ok": True, "launcher": self._serialize_launcher(info)}

    def browse_launcher(self) -> dict[str, Any]:
        win = self._window
        if win is None:
            return {"ok": False}
        chosen = win.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=False,
            file_types=("Executables (*.exe)", "All files (*.*)"),
        )
        if not chosen:
            return {"ok": False}
        res = self.set_custom_launcher(str(chosen[0]))
        if res["ok"]:
            self._log(f"[Launcher] Selected custom executable: {chosen[0]}", "ok")
        return res

    def add_account(self, name: str, cookie: str) -> dict[str, Any]:
        try:
            acc = self._vault.add_account(name=name, cookie=cookie)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        self._log(f"[Vault] Added account '{acc.name}'", "ok")
        if self._enable_avatars:
            self._fetch_avatars_async()
        return {"ok": True, "account": {"id": acc.id, "name": acc.name, "status": "Ready"}}

    def rename_account(self, account_id: str, new_name: str) -> dict[str, Any]:
        try:
            self._vault.rename_account(account_id, new_name)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        self._log(f"[Vault] Renamed account to '{new_name.strip()}'", "ok")
        if self._enable_avatars:
            self._fetch_avatars_async()
        return {"ok": True}

    def remove_account(self, account_id: str) -> dict[str, Any]:
        try:
            self._vault.remove_account(account_id)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        self._log("[Vault] Account removed.", "ok")
        return {"ok": True}

    def copy_password(self, account_id: str) -> dict[str, Any]:
        try:
            pw = self._vault.get_password(account_id)
            copy_to_clipboard(pw)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        self._log("[Vault] Copied account password to clipboard.", "ok")
        return {"ok": True}

    def import_csv(self) -> dict[str, Any]:
        win = self._window
        if win is None:
            return {"ok": False}
        chosen = win.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=False,
            file_types=("CSV files (*.csv)", "All files (*.*)"),
        )
        if not chosen:
            return {"ok": False}
        try:
            added, skipped = self._vault.import_chrome_csv(str(chosen[0]))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        self._log(f"[Vault] Imported {added} Roblox accounts from CSV ({skipped} duplicates skipped).", "ok")
        if self._enable_avatars and added:
            self._fetch_avatars_async()
        return {"ok": True, "added": added, "skipped": skipped}

    def _stop_session_watcher(self) -> None:
        if self._watch_cancel is not None:
            self._watch_cancel.set()
            self._watch_cancel = None

    def _start_session_watcher(self) -> None:
        self._stop_session_watcher()
        cancel = threading.Event()
        self._watch_cancel = cancel
        self._log("[Auto-Capture] Watching RobloxCookies.dat for login (up to 5 min)...")

        def watch() -> None:
            found = roblox_auth.wait_for_local_session(cancel_event=cancel, timeout=300.0, poll_interval=3.0)
            if cancel.is_set() or self._closing:
                return
            if found is None:
                self._log(
                    "[Auto-Capture] Timed out waiting for login (you can still click 'Capture Session' anytime).",
                    "skipped",
                )
                return
            username, cookie = found
            acc, created = self._vault.attach_or_add_cookie(username, cookie)
            if self._vault.multi_instance and self._has_running_roblox():
                self._vault.add_active_account(acc.id)
            else:
                self._vault.set_active_account(acc.id)
            self._last_launch_monotonic = time.monotonic()
            action = "Imported new account" if created else "Upgraded account to Ready"
            self._log(f"[Auto-Capture] {action}: '{acc.name}' (cookie encrypted in vault).", "ok")
            self._emit("state", state=self.get_state())
            if self._enable_avatars:
                self._fetch_avatars_async()

        threading.Thread(target=watch, daemon=True).start()

    def capture_session(self) -> dict[str, Any]:
        self._stop_session_watcher()

        def task() -> None:
            self._log("[Capture] Reading active session from RobloxCookies.dat...")
            try:
                cookie = roblox_auth.read_local_roblox_cookie()
                username = roblox_auth.get_authenticated_username(cookie)
            except Exception as exc:
                self._log(f"[Capture] Failed: {exc}", "failed")
                return
            acc, created = self._vault.attach_or_add_cookie(username, cookie)
            if self._vault.multi_instance and self._has_running_roblox():
                self._vault.add_active_account(acc.id)
            else:
                self._vault.set_active_account(acc.id)
            self._last_launch_monotonic = time.monotonic()
            action = "Added new account" if created else "Upgraded existing account to Ready"
            self._log(f"[Capture] {action}: '{acc.name}' (cookie encrypted in vault).", "ok")
            self._emit("state", state=self.get_state())
            if self._enable_avatars:
                self._fetch_avatars_async()

        self._run_bg(task)
        return {"ok": True}

    def set_sfx_enabled(self, enabled: bool) -> dict[str, Any]:
        val = bool(enabled)
        self._vault.sfx_enabled = val
        self._vault.save()
        return {"ok": True, "sfx_enabled": val}

    def _serialize_friend_entries(
        self,
        entries: list[friends.FriendEntry],
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        av_map: dict[str, str] = {}
        serialized: list[dict[str, Any]] = []
        for f in entries:
            if self._enable_avatars and " " not in f.username:
                try:
                    cached = avatars.get_cached_avatar_data_uri(f.username)
                    if cached:
                        av_map[f.username.lower()] = cached
                except Exception:
                    pass
            serialized.append(
                {
                    "user_id": f.user_id,
                    "username": f.username,
                    "display_name": f.display_name,
                    "presence_type": f.presence_type,
                    "status_text": f.status_text,
                    "place_id": f.place_id,
                    "game_id": f.game_id,
                    "friended_by": f.friended_by,
                }
            )
        return serialized, av_map

    def load_friends(self, account_id: str = "") -> dict[str, Any]:
        with self._friends_lock:
            if self._closing or (self._friends_loading and self._friends_account_id == account_id):
                return {"ok": False, "error": "Friends refresh already in progress."}
            self._friends_loading = True
            self._friends_account_id = account_id
            self._friends_entries = []
            self._friends_gen += 1
            gen = self._friends_gen

        def worker() -> None:
            try:
                if self._friends_gen != gen:
                    return
                all_accounts = self._vault.list_accounts()
                if account_id:
                    all_accounts = [a for a in all_accounts if a.id == account_id]
                pass_only_count = sum(1 for acc in all_accounts if not acc.cookie_b64)
                acc_cookies: list[tuple[str, str]] = []
                for acc in all_accounts:
                    if acc.cookie_b64:
                        try:
                            acc_cookies.append((acc.name, self._vault.get_cookie(acc.id)))
                        except Exception:
                            continue

                if acc_cookies:
                    entries, warnings = friends.aggregate_friends(
                        acc_cookies,
                        user_id_cache=self._friend_user_id_cache,
                        cancelled=lambda: self._closing or self._friends_gen != gen,
                    )
                else:
                    entries = []
                    warnings = ["No saved session for this account." if account_id else "No accounts with a saved cookie yet."]

                serialized, av_map = self._serialize_friend_entries(entries)
                with self._friends_lock:
                    if self._friends_gen != gen:
                        return
                    self._friends_entries = entries
                for warning in warnings:
                    self._log(f"[Friends] {warning}", "skipped")
                self._emit(
                    "friends",
                    account_id=account_id,
                    friends=serialized,
                    warnings=warnings,
                    avatars=av_map,
                    checked_count=len(acc_cookies),
                    pass_only_count=pass_only_count,
                )

                if self._enable_avatars and entries and not self._closing:
                    id_name_pairs = [
                        (f.user_id, f.username)
                        for f in entries
                        if f.user_id > 0 and " " not in f.username and f.username.lower() not in av_map
                    ]
                    if id_name_pairs:
                        def fetch_av() -> None:
                            def on_batch(chunk: dict[str, str]) -> None:
                                if not self._closing and self._friends_gen == gen:
                                    self._emit("avatars", avatars=chunk)

                            avatars.fetch_avatars_by_ids(id_name_pairs, on_batch=on_batch)

                        threading.Thread(target=fetch_av, daemon=True).start()
            except Exception as exc:
                if self._friends_gen == gen:
                    self._emit("friends", account_id=account_id, friends=[], warnings=[str(exc)])
            finally:
                with self._friends_lock:
                    if self._friends_gen == gen:
                        self._friends_loading = False

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def refresh_friends_presence(self) -> dict[str, Any]:
        with self._friends_lock:
            if self._friends_loading or self._closing or not self._friends_entries:
                return {"ok": False}
            self._friends_loading = True
            entries_snapshot = list(self._friends_entries)
            account_id = self._friends_account_id
            gen = self._friends_gen

        def worker() -> None:
            try:
                if self._friends_gen != gen:
                    return
                acc_map: dict[str, str] = {}
                needed_names = {name for e in entries_snapshot for name in e.friended_by}
                if account_id:
                    # The saved account can be renamed while the drawer is closed.
                    acc_map = dict.fromkeys(needed_names, self._vault.get_cookie(account_id))
                else:
                    for acc in self._vault.list_accounts():
                        if acc.name in needed_names and acc.cookie_b64:
                            try:
                                acc_map[acc.name] = self._vault.get_cookie(acc.id)
                            except Exception:
                                continue
                if not acc_map:
                    return
                updated = friends.refresh_friends_presence(
                    entries_snapshot, acc_map, cancelled=lambda: self._closing or self._friends_gen != gen
                )
                serialized, av_map = self._serialize_friend_entries(updated)
                with self._friends_lock:
                    if self._friends_gen != gen:
                        return
                    self._friends_entries = updated
                self._emit("friends_presence", account_id=account_id, friends=serialized, avatars=av_map)
            except Exception:
                pass
            finally:
                with self._friends_lock:
                    if self._friends_gen == gen:
                        self._friends_loading = False

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def check_friend_server(self, account_id: str, place_id: str, game_id: str = "") -> dict[str, Any]:
        cookie: str | None = None
        if account_id:
            try:
                cookie = self._vault.get_cookie(account_id)
            except Exception:
                cookie = None
        if cookie is None:
            for acc in self._vault.list_accounts():
                if acc.cookie_b64:
                    try:
                        cookie = self._vault.get_cookie(acc.id)
                        break
                    except Exception:
                        continue
        if cookie is None:
            return {
                "ok": True,
                "kind": "unknown",
                "label": "Status Unverified",
                "detail": "No saved session cookie available to inspect this server.",
                "joinable": True,
            }
        status = friends.check_server_status(place_id, game_id or None, cookie)
        return {"ok": True, **status}

    def join_friend(
        self,
        account_id: str,
        place_id: str,
        game_id: str = "",
        dry_run: bool = False,
        friend_name: str = "",
    ) -> dict[str, Any]:
        clean_place = str(place_id or "").strip()
        if not clean_place:
            return {"ok": False, "error": "Friend is not in a joinable place."}
        clean_game = str(game_id or "").strip() or None
        if clean_game is None:
            who = friend_name.strip() or "friend"
            self._log(
                f"[Join] Server job ID for '{who}' is hidden by privacy settings — falling back to RequestGame (Place {clean_place}).",
                "skipped",
            )
        return self._launch_workflow(
            clean_launch=False,
            account_id=account_id,
            place_id=clean_place,
            dry_run=bool(dry_run),
            game_id=clean_game,
            joining_friend=True,
        )

    def _claim_multi_instance_lock(self) -> tuple[bool, int]:
        if self._guard.owns_all:
            return True, 0
        if network.is_admin():
            closed = multi_instance.close_roblox_singleton_handles()
            owns = self._guard.ensure_owned()
            return owns, closed
        return self._guard.ensure_owned(), 0

    def set_multi_instance(self, enabled: bool) -> dict[str, Any]:
        want = bool(enabled)
        ok = self._guard.set_enabled(want)
        if want and not ok:
            return {"ok": False, "error": "Failed to acquire Windows Roblox singleton mutexes."}
        self._vault.multi_instance = want
        self._vault.save()
        if want:
            owns, closed = self._claim_multi_instance_lock()
            if owns and closed > 0:
                self._log(
                    f"[Multi-Instance] Enabled — cleared {closed} existing Roblox singleton handle(s) and acquired lock.",
                    "ok",
                )
                return {"ok": True, "multi_instance": True}
            if not owns:
                if network.is_admin():
                    warn = (
                        "Multi-Instance enabled, but could not clear the existing Roblox singleton lock. "
                        "Close running Roblox window(s) first, then launch with Multi-Instance ON."
                    )
                else:
                    warn = (
                        "Multi-Instance enabled, but Roblox is already running and owns the singleton lock. "
                        "Click 'Run as Admin' to clear it live, or close existing Roblox window(s) before launching."
                    )
                self._log(f"[Multi-Instance] {warn}", "skipped")
                return {"ok": True, "multi_instance": True, "warning": warn}
        msg = (
            "[Multi-Instance] Enabled — holding Roblox singleton mutexes."
            if want
            else "[Multi-Instance] Disabled — released singleton mutexes."
        )
        self._log(msg, "ok" if want else "skipped")
        return {"ok": True, "multi_instance": want}

    def run_preflight(self) -> dict[str, Any]:
        tmac = self._vault.tmac_path or DEFAULT_TMAC_PATH
        adapter = self._vault.adapter_name or "Wi-Fi"
        tmac_enabled = bool(self._vault.tmac_enabled)
        launcher = self._selected_launcher()

        def task() -> None:
            report = run_preflight(
                tmac_path=tmac,
                adapter_name=adapter,
                launcher=launcher,
                tmac_enabled=tmac_enabled,
            )
            self._log("--- Preflight Check ---")
            if tmac_enabled:
                self._log(f"  Admin: {'Yes' if report.is_admin else 'No (TMAC will prompt UAC)'}")
                self._log(f"  TMAC: {'OK' if report.tmac_exists else 'MISSING'} ({report.tmac_path})")
            else:
                self._log(f"  Admin: {'Yes' if report.is_admin else 'No'}")
                self._log("  TMAC: Disabled (MAC rotation skipped)", "skipped")
            if launcher is not None:
                l_state = "OK" if report.launcher_ok else "INVALID"
                self._log(f"  Launcher: {launcher.name} [{l_state}] ({launcher.exe_path})")
            else:
                self._log("  Launcher: MISSING (no launcher detected — click Browse)", "failed")
            if not tmac_enabled:
                self._log("  NIC: Skipped (TMAC disabled)", "skipped")
            elif report.adapter:
                self._log(f"  NIC: {report.adapter.name} | {report.adapter.status} | {report.adapter.mac}")
            else:
                self._log(f"  NIC: Not found ({adapter})", "failed")
            self._log(
                f"  LocalStorage: {'OK' if report.local_storage_ok else 'INVALID'} ({report.local_storage_path})"
            )
            procs = ", ".join(report.running_roblox) if report.running_roblox else "None"
            self._log(f"  Running Processes: {procs}")
            self._log(f"  Multi-Instance: {'Enabled' if self._vault.multi_instance else 'Disabled'}")
            if report.errors:
                for err in report.errors:
                    self._log(f"  ERROR: {err}", "failed")
            else:
                self._log("  Preflight passed.", "ok")

        self._run_bg(task)
        return {"ok": True}

    def restore_mac(self) -> dict[str, Any]:
        tmac = self._vault.tmac_path or DEFAULT_TMAC_PATH
        adapter = self._vault.adapter_name or "Wi-Fi"

        def task() -> None:
            self._log(f"[MAC] Restoring original MAC on '{adapter}'...")
            try:
                old_mac, new_mac = network.restore_mac_and_verify(tmac_path=tmac, adapter_name=adapter)
                self._log(f"[MAC] Restored: {old_mac} -> {new_mac}", "ok")
                try:
                    found = network.list_adapters()
                    self._adapters = found
                    self._emit(
                        "adapters",
                        adapters=[{"name": a.name, "status": a.status, "mac": a.mac} for a in found],
                        adapter_name=adapter,
                    )
                except Exception:
                    pass
            except Exception as exc:
                self._log(f"[MAC] Restore failed: {exc}", "failed")

        self._run_bg(task)
        return {"ok": True}

    def _launch_workflow(
        self,
        *,
        clean_launch: bool,
        account_id: str | None,
        place_id: str,
        dry_run: bool,
        game_id: str | None = None,
        joining_friend: bool = False,
    ) -> dict[str, Any]:
        launcher = self._selected_launcher()
        if launcher is None:
            return {
                "ok": False,
                "error": "No Roblox launcher detected. Click the folder icon next to Launcher to select an .exe.",
            }
        self._stop_session_watcher()
        tmac = self._vault.tmac_path or DEFAULT_TMAC_PATH
        adapter = self._vault.adapter_name or "Wi-Fi"
        tmac_enabled = bool(self._vault.tmac_enabled)
        multi = bool(self._vault.multi_instance)
        clean_place = place_id.strip() or None

        def on_step(upd: StepUpdate) -> None:
            level = upd.status if upd.status in ("ok", "failed", "skipped") else ""
            self._log(f"[Step {upd.step}/5 | {upd.status.upper()}] {upd.name}: {upd.detail}", level)

        def task() -> None:
            mode_label = "Clean Launch" if clean_launch else "Clean Switch"
            if joining_friend:
                mode_label = "Join Friend"
            if dry_run:
                mode_label += " (DRY RUN)"
            self._log(f"=== Starting {mode_label} ===")
            if multi and not dry_run and not self._guard.owns_all:
                owns, closed = self._claim_multi_instance_lock()
                if owns and closed > 0:
                    self._log(
                        f"[Multi-Instance] Cleared {closed} existing Roblox singleton handle(s) before launch.",
                        "ok",
                    )
                elif not owns:
                    hint = (
                        "Click 'Run as Admin' or close running Roblox window(s) first."
                        if not network.is_admin()
                        else "Close running Roblox window(s) first."
                    )
                    self._log(
                        f"[Multi-Instance] Existing Roblox window owns ROBLOX_singletonEvent — {hint}",
                        "skipped",
                    )
            try:
                run_clean_switch(
                    vault=self._vault,
                    adapter_name=adapter,
                    tmac_path=tmac,
                    account_id=account_id,
                    place_id=clean_place,
                    clean_launch=clean_launch,
                    dry_run=dry_run,
                    launcher=launcher,
                    multi_instance=multi,
                    tmac_enabled=tmac_enabled,
                    game_id=game_id,
                    on_step=on_step,
                )
                self._log(f"=== {mode_label} Complete ===", "ok")
                self._emit("workflow_result", ok=True, clean_launch=clean_launch)
                if not dry_run:
                    self._last_launch_monotonic = time.monotonic()
                    self._emit("state", state=self._build_state(True))
                else:
                    self._emit("state", state=self._build_state(self._has_running_roblox() if self._vault.multi_instance else False))
                if not dry_run:
                    if tmac_enabled:
                        try:
                            found = network.list_adapters()
                            self._adapters = found
                            self._emit(
                                "adapters",
                                adapters=[{"name": a.name, "status": a.status, "mac": a.mac} for a in found],
                                adapter_name=adapter,
                            )
                        except Exception:
                            pass
                    if clean_launch:
                        self._start_session_watcher()
            except WorkflowError as exc:
                self._log(f"=== Halted: {exc} ===", "failed")
                self._emit("state", state=self.get_state())
            except Exception as exc:
                self._log(f"=== Unexpected error: {exc} ===", "failed")

        self._run_bg(task)
        return {"ok": True}

    def clean_switch(self, account_id: str, place_id: str = "", dry_run: bool = False) -> dict[str, Any]:
        return self._launch_workflow(
            clean_launch=False,
            account_id=account_id,
            place_id=place_id,
            dry_run=bool(dry_run),
        )

    def clean_launch(self, place_id: str = "", dry_run: bool = False) -> dict[str, Any]:
        return self._launch_workflow(
            clean_launch=True,
            account_id=None,
            place_id=place_id,
            dry_run=bool(dry_run),
        )

    def minimize_window(self) -> None:
        if self._window is not None:
            self._window.minimize()

    def toggle_maximize(self) -> None:
        if self._window is None:
            return
        if self._maximized:
            self._window.restore()
            self._maximized = False
        else:
            self._window.maximize()
            self._maximized = True

    def close_window(self) -> None:
        win = self._window
        self.shutdown()
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    def shutdown(self) -> None:
        self._closing = True
        self._stop_session_watcher()
        self._guard.disable()


def _resolve_asset_path(filename: str) -> Path:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidate = Path(meipass) / "roblox_alt_manager" / filename
            if candidate.is_file():
                return candidate
    return Path(__file__).resolve().parent / filename


def _resolve_ui_html_path() -> Path:
    return _resolve_asset_path("ui.html")


def main() -> None:
    ui_path = _resolve_ui_html_path()
    icon_path = _resolve_asset_path("app_icon.ico")
    title = f"{APP_NAME} v{__version__}"
    html_text = ui_path.read_text(encoding="utf-8").replace("{{APP_TITLE}}", title)
    api = BridgeAPI()
    window = webview.create_window(
        title,
        html=html_text,
        js_api=api,
        width=980,
        height=740,
        min_size=(880, 680),
        frameless=True,
        easy_drag=False,
        background_color="#0c0c0e",
    )
    assert window is not None
    api.attach_window(window)
    window.events.shown += api.on_shown
    window.events.closed += api.shutdown
    try:
        webview.start(
            gui="edgechromium",
            icon=str(icon_path) if icon_path.is_file() else None,
        )
    finally:
        api.shutdown()
        # Ensure daemon threads blocked in subprocess/HTTP calls cannot hang process exit.
        os._exit(0)
