# roblox_alt_manager/workflow.py
from __future__ import annotations

import inspect
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import cleaner, launchers, network, roblox_auth
from .launchers import LauncherInfo
from .network import AdapterInfo
from .vault import Vault


class WorkflowError(RuntimeError):
    def __init__(self, step: int, step_name: str, message: str) -> None:
        super().__init__(f"Step {step} ({step_name}) failed: {message}")
        self.step = step
        self.step_name = step_name


@dataclass
class StepUpdate:
    step: int
    name: str
    status: str  # "running" | "ok" | "skipped" | "failed"
    detail: str


@dataclass
class PreflightReport:
    is_admin: bool
    tmac_exists: bool
    tmac_path: str
    adapter: AdapterInfo | None
    local_storage_path: Path | None
    local_storage_ok: bool
    running_roblox: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    launcher: LauncherInfo | None = None
    launcher_ok: bool = True
    tmac_enabled: bool = True


@dataclass
class WorkflowDeps:
    is_admin: Callable[[], bool] = network.is_admin
    list_roblox: Callable[[], list[str]] = cleaner.list_roblox_processes
    kill_roblox: Callable[[], list[str]] = cleaner.kill_roblox_processes
    validate_local_storage: Callable[[], Path] = lambda: cleaner.validate_local_storage_path(
        os.environ.get("LOCALAPPDATA", "")
    )
    wipe_local_storage: Callable[[], tuple[Path, int]] = cleaner.wipe_local_storage
    get_adapter: Callable[[str], AdapterInfo] = network.get_adapter
    rotate_mac: Callable[[str, str], tuple[str, str]] = network.rotate_mac_and_verify
    mint_ticket: Callable[[str], str] = roblox_auth.mint_auth_ticket
    launch_uri: Callable[[str], None] = roblox_auth.launch_uri
    launch_clean: Callable[[], Path] = roblox_auth.launch_clean_client
    spawn_launcher: Callable[[LauncherInfo, str | None], list[str]] = launchers.spawn_launcher


def run_preflight(
    tmac_path: str,
    adapter_name: str,
    launcher: LauncherInfo | None = None,
    tmac_enabled: bool = True,
    deps: WorkflowDeps | None = None,
) -> PreflightReport:
    d = deps or WorkflowDeps()
    errors: list[str] = []

    admin = d.is_admin()
    tmac_ok = bool(tmac_path.strip()) and Path(tmac_path.strip()).is_file()
    if tmac_enabled and not tmac_ok:
        errors.append(f"TMAC.exe not found at: {tmac_path}")

    launcher_ok = True
    if launcher is not None:
        if launcher.exe_path.is_dir():
            launcher_ok = False
            errors.append(f"Launcher path is a directory, not an .exe file: {launcher.exe_path}")
        elif not launcher.exe_path.is_file():
            launcher_ok = False
            errors.append(f"Launcher executable not found: {launcher.exe_path}")

    adapter: AdapterInfo | None = None
    if tmac_enabled:
        if not adapter_name.strip():
            errors.append("No network adapter selected")
        else:
            try:
                adapter = d.get_adapter(adapter_name)
            except Exception as exc:
                errors.append(str(exc))

    ls_path: Path | None = None
    ls_ok = False
    try:
        ls_path = d.validate_local_storage()
        ls_ok = True
    except Exception as exc:
        errors.append(f"LocalStorage path check failed: {exc}")

    running: list[str] = []
    try:
        running = d.list_roblox()
    except Exception as exc:
        errors.append(f"Process check failed: {exc}")

    return PreflightReport(
        is_admin=admin,
        tmac_exists=tmac_ok,
        tmac_path=tmac_path,
        adapter=adapter,
        local_storage_path=ls_path,
        local_storage_ok=ls_ok,
        running_roblox=running,
        errors=errors,
        launcher=launcher,
        launcher_ok=launcher_ok,
        tmac_enabled=tmac_enabled,
    )


def run_clean_switch(
    vault: Vault,
    adapter_name: str,
    tmac_path: str,
    account_id: str | None = None,
    place_id: str | None = None,
    clean_launch: bool = False,
    dry_run: bool = False,
    launcher: LauncherInfo | None = None,
    multi_instance: bool = False,
    tmac_enabled: bool = True,
    game_id: str | None = None,
    on_step: Callable[[StepUpdate], None] | None = None,
    deps: WorkflowDeps | None = None,
) -> list[StepUpdate]:
    d = deps or WorkflowDeps()
    updates: list[StepUpdate] = []

    def emit(step: int, name: str, status: str, detail: str) -> None:
        upd = StepUpdate(step=step, name=name, status=status, detail=detail)
        updates.append(upd)
        if on_step:
            on_step(upd)

    def fail(step: int, name: str, exc: Exception | str) -> None:
        msg = str(exc)
        emit(step, name, "failed", msg)
        raise WorkflowError(step, name, msg)

    # Step 1: Preflight & Process Check
    step1_name = "Preflight & Process Check"
    emit(1, step1_name, "running", "Checking prerequisites and Roblox processes...")
    if not clean_launch and not account_id:
        fail(1, step1_name, "Select an account or use Clean Launch (New Account)")
    clean_place = (place_id or "").strip()
    if clean_place and not clean_place.isdigit():
        fail(1, step1_name, f"Place ID must be numeric, got: {clean_place!r}")
    clean_game = (game_id or "").strip()
    if clean_game and not clean_place:
        fail(1, step1_name, "Place ID is required when launching with a server Game ID")

    report = run_preflight(
        tmac_path=tmac_path,
        adapter_name=adapter_name,
        launcher=launcher,
        tmac_enabled=tmac_enabled,
        deps=d,
    )
    if report.errors:
        fail(1, step1_name, "; ".join(report.errors))

    preserve_storage = not tmac_enabled and not clean_launch
    if dry_run:
        admin_note = "admin" if report.is_admin else ("non-admin (will prompt UAC)" if tmac_enabled else "non-admin")
        nic_note = f"NIC={adapter_name} [{report.adapter.mac if report.adapter else 'unknown'}]" if tmac_enabled else "TMAC=disabled"
        proc_note = ", ".join(report.running_roblox) if report.running_roblox else "none running"
        emit(1, step1_name, "ok", f"Dry-run preflight OK ({admin_note}, {nic_note}, Roblox={proc_note})")
        emit(2, "Clear Active Session", "skipped", "Dry run: would clear active account pointer")
        if preserve_storage:
            emit(3, "Wipe LocalStorage", "skipped", "Dry run: would keep Roblox LocalStorage (TMAC disabled)")
        else:
            emit(3, "Wipe LocalStorage", "skipped", f"Dry run: would wipe {report.local_storage_path}")
        if not tmac_enabled:
            emit(4, "Rotate MAC Address", "skipped", "Dry run: would skip MAC rotation (TMAC disabled)")
        elif multi_instance and report.running_roblox:
            emit(4, "Rotate MAC Address", "skipped", "Dry run: would skip MAC rotation (Multi-Instance active client running)")
        else:
            emit(4, "Rotate MAC Address", "skipped", f"Dry run: would rotate MAC on '{adapter_name}' via TMAC")
        launcher_note = f" via {launcher.name}" if launcher else ""
        target_desc = "clean Roblox client" if clean_launch else f"account {account_id}"
        emit(5, "Launch Roblox", "skipped", f"Dry run: would launch {target_desc}{launcher_note}")
        return updates

    if multi_instance:
        running_note = ", ".join(report.running_roblox) if report.running_roblox else "none"
        emit(1, step1_name, "skipped", f"Skipped process kill (Multi-Instance enabled; running: {running_note})")
    else:
        try:
            killed = d.kill_roblox()
            kill_msg = f"Terminated: {', '.join(killed)}" if killed else "No Roblox processes running"
            emit(1, step1_name, "ok", kill_msg)
        except Exception as exc:
            fail(1, step1_name, exc)

    # Step 2: Logout / Session Clear
    step2_name = "Clear Active Session"
    if multi_instance and report.running_roblox:
        emit(2, step2_name, "skipped", "Preserved active account status (Multi-Instance active client running)")
    else:
        emit(2, step2_name, "running", "Clearing active account pointer...")
        try:
            vault.set_active_account(None)
            emit(2, step2_name, "ok", "Active session pointer cleared")
        except Exception as exc:
            fail(2, step2_name, exc)

    # Step 3: LocalStorage Cleanup
    step3_name = "Wipe LocalStorage"
    if preserve_storage:
        emit(3, step3_name, "skipped", "Kept Roblox LocalStorage (TMAC disabled)")
    else:
        emit(3, step3_name, "running", "Wiping Roblox LocalStorage...")
        try:
            if multi_instance and d.wipe_local_storage is cleaner.wipe_local_storage:
                wipe_res = cleaner.wipe_local_storage_detailed(skip_locked=True)
            elif multi_instance and "skip_locked" in inspect.signature(d.wipe_local_storage).parameters:
                wipe_res = d.wipe_local_storage(skip_locked=True)  # type: ignore[call-arg]
            else:
                wipe_res = d.wipe_local_storage()
            if len(wipe_res) == 3:  # type: ignore[arg-type]
                ls_path, removed, skipped = wipe_res  # type: ignore[misc]
            else:
                ls_path, removed = wipe_res  # type: ignore[misc]
                skipped = []
            if skipped:
                preview = ", ".join(skipped[:4]) + (", ..." if len(skipped) > 4 else "")
                detail = f"Removed {removed} unlocked item(s), skipped {len(skipped)} locked ({preview}) in {ls_path}"
            else:
                detail = f"Removed {removed} item(s) from {ls_path}"
            emit(3, step3_name, "ok", detail)
        except Exception as exc:
            fail(3, step3_name, exc)

    # Step 4: MAC Address Rotation
    step4_name = "Rotate MAC Address"
    if not tmac_enabled:
        emit(4, step4_name, "skipped", "Skipped MAC rotation (TMAC disabled)")
    elif multi_instance and report.running_roblox:
        emit(
            4,
            step4_name,
            "skipped",
            "Skipped MAC rotation (Multi-Instance active client running — avoids Error 277 disconnect)",
        )
    else:
        emit(4, step4_name, "running", f"Rotating MAC on '{adapter_name}' via TMAC...")
        try:
            old_mac, new_mac = d.rotate_mac(tmac_path, adapter_name)
            emit(4, step4_name, "ok", f"MAC rotated & verified: {old_mac} -> {new_mac}")
        except Exception as exc:
            fail(4, step4_name, exc)

    # Step 5: Account Switch / Launch
    step5_name = "Launch Roblox"
    if launcher is not None and not launcher.exe_path.is_file():
        fail(5, step5_name, f"Launcher executable not found: {launcher.exe_path}")
    if clean_launch:
        emit(5, step5_name, "running", "Launching clean Roblox client (no account)...")
        try:
            if launcher is not None:
                d.spawn_launcher(launcher, None)
                emit(5, step5_name, "ok", f"Launched clean client via {launcher.name}")
            else:
                exe = d.launch_clean()
                emit(5, step5_name, "ok", f"Launched clean client: {exe.name}")
        except Exception as exc:
            fail(5, step5_name, exc)
    else:
        emit(5, step5_name, "running", "Minting auth ticket and launching Roblox...")
        try:
            assert account_id is not None
            cookie = vault.get_cookie(account_id)
            ticket = d.mint_ticket(cookie)
            uri = roblox_auth.build_launch_uri(
                ticket,
                place_id=clean_place or None,
                game_id=clean_game or None,
            )
            if launcher is not None:
                d.spawn_launcher(launcher, uri)
            else:
                d.launch_uri(uri)
            if multi_instance and report.running_roblox:
                vault.add_active_account(account_id)
            else:
                vault.set_active_account(account_id)
            if clean_place and clean_game:
                mode = f"Place {clean_place} (Job {clean_game[:8]})"
            elif clean_place:
                mode = f"Place {clean_place}"
            else:
                mode = "Desktop App"
            via = f" via {launcher.name}" if launcher else ""
            emit(5, step5_name, "ok", f"Launched Roblox ({mode}{via})")
        except Exception as exc:
            fail(5, step5_name, exc)

    return updates
