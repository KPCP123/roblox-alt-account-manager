# roblox_alt_manager/workflow.py
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import cleaner, network, roblox_auth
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


def run_preflight(
    tmac_path: str,
    adapter_name: str,
    deps: WorkflowDeps | None = None,
) -> PreflightReport:
    d = deps or WorkflowDeps()
    errors: list[str] = []

    admin = d.is_admin()
    tmac_ok = bool(tmac_path.strip()) and Path(tmac_path.strip()).is_file()
    if not tmac_ok:
        errors.append(f"TMAC.exe not found at: {tmac_path}")

    adapter: AdapterInfo | None = None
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
    )


def run_clean_switch(
    vault: Vault,
    adapter_name: str,
    tmac_path: str,
    account_id: str | None = None,
    place_id: str | None = None,
    clean_launch: bool = False,
    dry_run: bool = False,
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

    report = run_preflight(tmac_path=tmac_path, adapter_name=adapter_name, deps=d)
    if report.errors:
        fail(1, step1_name, "; ".join(report.errors))

    if dry_run:
        admin_note = "admin" if report.is_admin else "non-admin (will prompt UAC)"
        mac_note = report.adapter.mac if report.adapter else "unknown"
        proc_note = ", ".join(report.running_roblox) if report.running_roblox else "none running"
        emit(1, step1_name, "ok", f"Dry-run preflight OK ({admin_note}, NIC={adapter_name} [{mac_note}], Roblox={proc_note})")
        emit(2, "Clear Active Session", "skipped", "Dry run: would clear active account pointer")
        emit(3, "Wipe LocalStorage", "skipped", f"Dry run: would wipe {report.local_storage_path}")
        emit(4, "Rotate MAC Address", "skipped", f"Dry run: would rotate MAC on '{adapter_name}' via TMAC")
        target_desc = "clean Roblox client" if clean_launch else f"account {account_id}"
        emit(5, "Launch Roblox", "skipped", f"Dry run: would launch {target_desc}")
        return updates

    try:
        killed = d.kill_roblox()
        kill_msg = f"Terminated: {', '.join(killed)}" if killed else "No Roblox processes running"
        emit(1, step1_name, "ok", kill_msg)
    except Exception as exc:
        fail(1, step1_name, exc)

    # Step 2: Logout / Session Clear
    step2_name = "Clear Active Session"
    emit(2, step2_name, "running", "Clearing active account pointer...")
    try:
        vault.set_active_account(None)
        emit(2, step2_name, "ok", "Active session pointer cleared")
    except Exception as exc:
        fail(2, step2_name, exc)

    # Step 3: LocalStorage Cleanup
    step3_name = "Wipe LocalStorage"
    emit(3, step3_name, "running", "Wiping Roblox LocalStorage...")
    try:
        ls_path, removed = d.wipe_local_storage()
        emit(3, step3_name, "ok", f"Removed {removed} item(s) from {ls_path}")
    except Exception as exc:
        fail(3, step3_name, exc)

    # Step 4: MAC Address Rotation
    step4_name = "Rotate MAC Address"
    emit(4, step4_name, "running", f"Rotating MAC on '{adapter_name}' via TMAC...")
    try:
        old_mac, new_mac = d.rotate_mac(tmac_path, adapter_name)
        emit(4, step4_name, "ok", f"MAC rotated & verified: {old_mac} -> {new_mac}")
    except Exception as exc:
        fail(4, step4_name, exc)

    # Step 5: Account Switch / Launch
    step5_name = "Launch Roblox"
    if clean_launch:
        emit(5, step5_name, "running", "Launching clean Roblox client (no account)...")
        try:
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
            uri = roblox_auth.build_launch_uri(ticket, place_id=clean_place or None)
            d.launch_uri(uri)
            vault.set_active_account(account_id)
            mode = f"Place {clean_place}" if clean_place else "Desktop App"
            emit(5, step5_name, "ok", f"Launched Roblox ({mode})")
        except Exception as exc:
            fail(5, step5_name, exc)

    return updates
