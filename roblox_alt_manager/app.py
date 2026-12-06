# roblox_alt_manager/app.py
from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Callable

from . import network, roblox_auth
from .vault import DEFAULT_TMAC_PATH, Vault
from .workflow import StepUpdate, WorkflowError, run_clean_switch, run_preflight


class _AddAccountDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.title("Add Account")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.result: tuple[str, str] | None = None

        frame = ttk.Frame(self, padding=12)
        frame.grid(sticky="nsew")

        ttk.Label(frame, text="Name:").grid(row=0, column=0, sticky="w", pady=(0, 6))
        self._name = tk.StringVar()
        name_entry = ttk.Entry(frame, textvariable=self._name, width=36)
        name_entry.grid(row=0, column=1, sticky="ew", pady=(0, 6))

        ttk.Label(frame, text=".ROBLOSECURITY:").grid(row=1, column=0, sticky="w", pady=(0, 8))
        self._cookie = tk.StringVar()
        self._cookie_entry = ttk.Entry(frame, textvariable=self._cookie, show="*", width=36)
        self._cookie_entry.grid(row=1, column=1, sticky="ew", pady=(0, 8))

        btns = ttk.Frame(frame)
        btns.grid(row=2, column=0, columnspan=2, sticky="e")
        ttk.Button(btns, text="Cancel", command=self._cancel).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Save", command=self._ok).pack(side="right")

        self.bind("<Return>", lambda _: self._ok())
        self.bind("<Escape>", lambda _: self._cancel())
        name_entry.focus_set()

    def _ok(self) -> None:
        name = self._name.get().strip()
        cookie = self._cookie.get().strip()
        if not name or not cookie:
            messagebox.showwarning("Missing Fields", "Name and .ROBLOSECURITY cookie are required.", parent=self)
            return
        self.result = (name, cookie)
        self._cookie.set("")
        self.destroy()

    def _cancel(self) -> None:
        self._cookie.set("")
        self.destroy()


class AltManagerApp:
    def __init__(self, root: tk.Tk, vault: Vault | None = None, auto_load_adapters: bool = True) -> None:
        self.root = root
        self.root.title("Roblox Alt Account Manager")
        self.root.geometry("840x580")
        self.root.minsize(760, 480)

        self.vault = vault if vault is not None else Vault()
        self._busy = False
        self._closing = False
        self._watch_cancel: threading.Event | None = None
        self._ui_queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._pump_after_id: str | None = None
        self._adapters: list[network.AdapterInfo] = []
        self._action_widgets: list[ttk.Widget] = []

        self._adapter_var = tk.StringVar(value=self.vault.adapter_name or "Wi-Fi")
        self._mac_var = tk.StringVar(value="MAC: --")
        self._tmac_var = tk.StringVar(value=self.vault.tmac_path or DEFAULT_TMAC_PATH)
        self._place_var = tk.StringVar()
        self._dry_run_var = tk.BooleanVar(value=False)

        self._build_ui()
        self._refresh_account_tree()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._pump_after_id = self.root.after(30, self._drain_ui_queue)
        if auto_load_adapters:
            self.root.after(50, self._refresh_adapters)

    def _post_ui(self, fn: Callable[[], None]) -> None:
        if not self._closing:
            self._ui_queue.put(fn)

    def _drain_ui_queue(self) -> None:
        if self._closing:
            return
        while True:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            if self._closing:
                return
            try:
                fn()
            except tk.TclError:
                return
        if not self._closing:
            self._pump_after_id = self.root.after(30, self._drain_ui_queue)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)
        outer.rowconfigure(3, weight=1)

        # Row 0: Network & TMAC inline bar
        net_frame = ttk.LabelFrame(outer, text="Network & TMAC", padding=8)
        net_frame.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        net_frame.columnconfigure(1, weight=1)

        ttk.Label(net_frame, text="Adapter:").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self._adapter_combo = ttk.Combobox(net_frame, textvariable=self._adapter_var, state="readonly", width=22)
        self._adapter_combo.grid(row=0, column=1, sticky="ew", padx=(0, 6))
        self._adapter_combo.bind("<<ComboboxSelected>>", lambda _: self._update_selected_mac())

        ttk.Label(net_frame, textvariable=self._mac_var, width=26).grid(row=0, column=2, sticky="w", padx=(0, 6))
        btn_refresh = ttk.Button(net_frame, text="Refresh NICs", command=self._refresh_adapters)
        btn_refresh.grid(row=0, column=3, padx=(0, 4))
        btn_preflight = ttk.Button(net_frame, text="Preflight", command=self._on_preflight)
        btn_preflight.grid(row=0, column=4, padx=(0, 4))
        btn_restore = ttk.Button(net_frame, text="Restore MAC", command=self._on_restore_mac)
        btn_restore.grid(row=0, column=5)

        ttk.Label(net_frame, text="TMAC.exe:").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=(6, 0))
        ttk.Entry(net_frame, textvariable=self._tmac_var).grid(
            row=1, column=1, columnspan=4, sticky="ew", padx=(0, 6), pady=(6, 0)
        )
        btn_browse = ttk.Button(net_frame, text="Browse...", command=self._browse_tmac)
        btn_browse.grid(row=1, column=5, pady=(6, 0))

        # Row 1: Account Vault
        acc_frame = ttk.LabelFrame(outer, text="Accounts (DPAPI Encrypted)", padding=8)
        acc_frame.grid(row=1, column=0, sticky="nsew", pady=(0, 8))
        acc_frame.columnconfigure(0, weight=1)
        acc_frame.rowconfigure(0, weight=1)

        self._tree = ttk.Treeview(acc_frame, columns=("name", "status"), show="headings", selectmode="browse")
        self._tree.heading("name", text="Account")
        self._tree.heading("status", text="Status")
        self._tree.column("name", width=340)
        self._tree.column("status", width=120, anchor="center")
        self._tree.grid(row=0, column=0, sticky="nsew")

        tree_scroll = ttk.Scrollbar(acc_frame, orient="vertical", command=self._tree.yview)
        tree_scroll.grid(row=0, column=1, sticky="ns")
        self._tree.configure(yscrollcommand=tree_scroll.set)

        acc_btns = ttk.Frame(acc_frame)
        acc_btns.grid(row=0, column=2, sticky="ns", padx=(8, 0))
        btn_add = ttk.Button(acc_btns, text="Add", width=13, command=self._on_add_account)
        btn_capture = ttk.Button(acc_btns, text="Capture Session", width=13, command=self._on_capture_session)
        btn_import = ttk.Button(acc_btns, text="Import CSV", width=13, command=self._on_import_csv)
        btn_copy_pw = ttk.Button(acc_btns, text="Copy Pass", width=13, command=self._on_copy_password)
        btn_rename = ttk.Button(acc_btns, text="Rename", width=13, command=self._on_rename_account)
        btn_remove = ttk.Button(acc_btns, text="Remove", width=13, command=self._on_remove_account)
        for idx, b in enumerate((btn_add, btn_capture, btn_import, btn_copy_pw, btn_rename, btn_remove)):
            r, c = divmod(idx, 2)
            b.grid(row=r, column=c, sticky="ew", padx=(0, 4 if c == 0 else 0), pady=(0, 4))

        # Row 2: Switch Actions
        act_frame = ttk.Frame(outer)
        act_frame.grid(row=2, column=0, sticky="ew", pady=(0, 8))

        ttk.Label(act_frame, text="Place ID (optional):").pack(side="left", padx=(0, 4))
        ttk.Entry(act_frame, textvariable=self._place_var, width=16).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(act_frame, text="Dry Run", variable=self._dry_run_var).pack(side="left", padx=(0, 10))

        btn_clean_launch = ttk.Button(act_frame, text="Clean Launch (New Account)", command=self._on_clean_launch)
        btn_clean_launch.pack(side="right")
        btn_switch = ttk.Button(act_frame, text="Clean Switch", command=self._on_clean_switch)
        btn_switch.pack(side="right", padx=(0, 6))

        # Row 3: Live Status Log
        log_frame = ttk.LabelFrame(outer, text="Workflow Log", padding=6)
        log_frame.grid(row=3, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)

        self._log = tk.Text(log_frame, height=10, state="disabled", wrap="word", font=("Consolas", 9))
        self._log.grid(row=0, column=0, sticky="nsew")
        self._log.tag_configure("ok", foreground="#1b7f3b")
        self._log.tag_configure("failed", foreground="#c62828")
        self._log.tag_configure("skipped", foreground="#666666")
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self._log.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self._log.configure(yscrollcommand=log_scroll.set)

        self._action_widgets = [
            btn_refresh,
            btn_preflight,
            btn_restore,
            btn_browse,
            btn_add,
            btn_capture,
            btn_import,
            btn_copy_pw,
            btn_rename,
            btn_remove,
            btn_switch,
            btn_clean_launch,
        ]

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for w in self._action_widgets:
            w.configure(state=state)

    def _log_line(self, text: str, level: str | None = None) -> None:
        self._log.configure(state="normal")
        if level:
            self._log.insert("end", text + "\n", level)
        else:
            self._log.insert("end", text + "\n")
        self._log.see("end")
        self._log.configure(state="disabled")

    def _persist_network_prefs(self) -> None:
        tmac = self._tmac_var.get().strip() or DEFAULT_TMAC_PATH
        adapter = self._adapter_var.get().strip()
        if tmac != self.vault.tmac_path or adapter != self.vault.adapter_name:
            self.vault.tmac_path = tmac
            self.vault.adapter_name = adapter
            self.vault.save()

    def _refresh_account_tree(self) -> None:
        selected = self._selected_account_id()
        for item in self._tree.get_children():
            self._tree.delete(item)
        for acc in self.vault.list_accounts():
            if acc.id == self.vault.active_account_id:
                status = "Active"
            elif acc.cookie_b64:
                status = "Ready"
            else:
                status = "Pass Only"
            self._tree.insert("", "end", iid=acc.id, values=(acc.name, status))
        if selected and self._tree.exists(selected):
            self._tree.selection_set(selected)

    def _selected_account_id(self) -> str | None:
        sel = self._tree.selection()
        return sel[0] if sel else None

    def _update_selected_mac(self) -> None:
        name = self._adapter_var.get().strip().lower()
        for a in self._adapters:
            if a.name.lower() == name:
                self._mac_var.set(f"MAC: {a.mac or '--'} ({a.status})")
                return
        self._mac_var.set("MAC: --")

    def _run_bg(self, fn: Callable[[], None], on_done: Callable[[], None] | None = None) -> None:
        if self._busy or self._closing:
            return
        self._set_busy(True)

        def worker() -> None:
            try:
                fn()
            finally:
                def finish() -> None:
                    self._set_busy(False)
                    if on_done is not None:
                        on_done()

                self._post_ui(finish)

        threading.Thread(target=worker, daemon=True).start()

    def _refresh_adapters(self) -> None:
        def task() -> None:
            try:
                adapters = network.list_adapters()
            except Exception as exc:
                msg = str(exc)
                self._post_ui(lambda m=msg: self._log_line(f"[NIC] Failed to list adapters: {m}", "failed"))
                return

            def apply() -> None:
                self._adapters = adapters
                names = [a.name for a in adapters if a.name]
                self._adapter_combo.configure(values=names)
                current = self._adapter_var.get().strip()
                if current not in names and names:
                    up_adapters = [a.name for a in adapters if a.status.lower() == "up"]
                    default_nic = "Wi-Fi" if "Wi-Fi" in up_adapters else (up_adapters[0] if up_adapters else names[0])
                    self._adapter_var.set(default_nic)
                self._update_selected_mac()

            self._post_ui(apply)

        self._run_bg(task)

    def _browse_tmac(self) -> None:
        chosen = filedialog.askopenfilename(
            title="Select TMAC.exe",
            filetypes=[("Executables", "*.exe"), ("All files", "*.*")],
        )
        if chosen:
            self._tmac_var.set(chosen)
            self._persist_network_prefs()

    def _on_add_account(self) -> None:
        dlg = _AddAccountDialog(self.root)
        self.root.wait_window(dlg)
        if not dlg.result:
            return
        name, cookie = dlg.result
        try:
            acc = self.vault.add_account(name=name, cookie=cookie)
            self._refresh_account_tree()
            self._log_line(f"[Vault] Added account '{acc.name}'", "ok")
        except Exception as exc:
            messagebox.showerror("Vault Error", str(exc), parent=self.root)

    def _stop_session_watcher(self) -> None:
        if self._watch_cancel is not None:
            self._watch_cancel.set()
            self._watch_cancel = None

    def _on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._stop_session_watcher()
        if self._pump_after_id is not None:
            try:
                self.root.after_cancel(self._pump_after_id)
            except tk.TclError:
                pass
            self._pump_after_id = None
        for step in (self.root.withdraw, self.root.quit, self.root.destroy):
            try:
                step()
            except tk.TclError:
                pass

    def _start_session_watcher(self) -> None:
        self._stop_session_watcher()
        cancel = threading.Event()
        self._watch_cancel = cancel
        self._log_line("[Auto-Capture] Watching RobloxCookies.dat for login (up to 5 min)...")

        def watch() -> None:
            found = roblox_auth.wait_for_local_session(cancel_event=cancel, timeout=300.0, poll_interval=3.0)
            if cancel.is_set() or self._closing:
                return
            if found is None:
                self._post_ui(
                    lambda: self._log_line(
                        "[Auto-Capture] Timed out waiting for login (you can still click 'Capture Session' anytime).",
                        "skipped",
                    )
                )
                return
            username, cookie = found

            def apply() -> None:
                if cancel.is_set() or self._closing:
                    return
                acc, created = self.vault.attach_or_add_cookie(username, cookie)
                self.vault.set_active_account(acc.id)
                self._refresh_account_tree()
                action = "Imported new account" if created else "Upgraded account to Ready"
                self._log_line(f"[Auto-Capture] {action}: '{acc.name}' (cookie encrypted in vault).", "ok")

            self._post_ui(apply)

        threading.Thread(target=watch, daemon=True).start()

    def _on_capture_session(self) -> None:
        self._stop_session_watcher()

        def task() -> None:
            self._post_ui(lambda: self._log_line("[Capture] Reading active session from RobloxCookies.dat..."))
            try:
                cookie = roblox_auth.read_local_roblox_cookie()
                username = roblox_auth.get_authenticated_username(cookie)
            except Exception as exc:
                msg = str(exc)
                self._post_ui(lambda m=msg: self._log_line(f"[Capture] Failed: {m}", "failed"))
                return

            def apply() -> None:
                acc, created = self.vault.attach_or_add_cookie(username, cookie)
                self.vault.set_active_account(acc.id)
                self._refresh_account_tree()
                action = "Added new account" if created else "Upgraded existing account to Ready"
                self._log_line(f"[Capture] {action}: '{acc.name}' (cookie encrypted in vault).", "ok")

            self._post_ui(apply)

        self._run_bg(task)

    def _on_import_csv(self) -> None:
        chosen = filedialog.askopenfilename(
            title="Select Chrome Passwords CSV",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if not chosen:
            return
        try:
            added, skipped = self.vault.import_chrome_csv(chosen)
            self._refresh_account_tree()
            self._log_line(
                f"[Vault] Imported {added} Roblox accounts from CSV ({skipped} duplicates skipped).",
                "ok",
            )
        except Exception as exc:
            messagebox.showerror("Import Error", str(exc), parent=self.root)

    def _on_copy_password(self) -> None:
        acc_id = self._selected_account_id()
        if not acc_id:
            messagebox.showinfo("Select Account", "Select an account to copy its password.", parent=self.root)
            return
        try:
            pw = self.vault.get_password(acc_id)
        except Exception as exc:
            messagebox.showinfo("No Password", str(exc), parent=self.root)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(pw)
        self.root.update_idletasks()
        self._log_line("[Vault] Copied account password to clipboard.", "ok")

    def _on_rename_account(self) -> None:
        acc_id = self._selected_account_id()
        if not acc_id:
            messagebox.showinfo("Select Account", "Select an account to rename.", parent=self.root)
            return
        new_name = simpledialog.askstring("Rename Account", "New account name:", parent=self.root)
        if new_name and new_name.strip():
            self.vault.rename_account(acc_id, new_name.strip())
            self._refresh_account_tree()
            self._log_line(f"[Vault] Renamed account to '{new_name.strip()}'", "ok")

    def _on_remove_account(self) -> None:
        acc_id = self._selected_account_id()
        if not acc_id:
            messagebox.showinfo("Select Account", "Select an account to remove.", parent=self.root)
            return
        if not messagebox.askyesno("Remove Account", "Delete selected account from vault?", parent=self.root):
            return
        self.vault.remove_account(acc_id)
        self._refresh_account_tree()
        self._log_line("[Vault] Account removed.", "ok")

    def _on_preflight(self) -> None:
        self._persist_network_prefs()
        tmac = self._tmac_var.get().strip()
        adapter = self._adapter_var.get().strip()

        def task() -> None:
            report = run_preflight(tmac_path=tmac, adapter_name=adapter)

            def show() -> None:
                self._log_line("--- Preflight Check ---")
                self._log_line(f"  Admin: {'Yes' if report.is_admin else 'No (TMAC will prompt UAC)'}")
                self._log_line(f"  TMAC: {'OK' if report.tmac_exists else 'MISSING'} ({report.tmac_path})")
                if report.adapter:
                    self._log_line(f"  NIC: {report.adapter.name} | {report.adapter.status} | {report.adapter.mac}")
                else:
                    self._log_line(f"  NIC: Not found ({adapter})", "failed")
                self._log_line(
                    f"  LocalStorage: {'OK' if report.local_storage_ok else 'INVALID'} ({report.local_storage_path})"
                )
                procs = ", ".join(report.running_roblox) if report.running_roblox else "None"
                self._log_line(f"  Running Roblox: {procs}")
                if report.errors:
                    for err in report.errors:
                        self._log_line(f"  ERROR: {err}", "failed")
                else:
                    self._log_line("  Preflight passed.", "ok")

            self._post_ui(show)

        self._run_bg(task)

    def _on_restore_mac(self) -> None:
        self._persist_network_prefs()
        tmac = self._tmac_var.get().strip()
        adapter = self._adapter_var.get().strip()
        restored = {"ok": False}

        def task() -> None:
            self._post_ui(lambda: self._log_line(f"[MAC] Restoring original MAC on '{adapter}'..."))
            try:
                old_mac, new_mac = network.restore_mac_and_verify(tmac_path=tmac, adapter_name=adapter)
                restored["ok"] = True
                self._post_ui(
                    lambda om=old_mac, nm=new_mac: self._log_line(f"[MAC] Restored: {om} -> {nm}", "ok")
                )
            except Exception as exc:
                msg = str(exc)
                self._post_ui(lambda m=msg: self._log_line(f"[MAC] Restore failed: {m}", "failed"))

        self._run_bg(task, on_done=lambda: self._refresh_adapters() if restored["ok"] else None)

    def _start_workflow(self, clean_launch: bool) -> None:
        self._stop_session_watcher()
        self._persist_network_prefs()
        acc_id = None if clean_launch else self._selected_account_id()
        if not clean_launch and not acc_id:
            messagebox.showinfo("Select Account", "Select an account first, or click 'Clean Launch (New Account)'.", parent=self.root)
            return
        if not clean_launch and acc_id and not self.vault.has_cookie(acc_id):
            acc_name = next((a.name for a in self.vault.list_accounts() if a.id == acc_id), "this account")
            has_pw = self.vault.has_password(acc_id)
            if has_pw:
                go = messagebox.askyesno(
                    "First-Time Login Needed",
                    f"'{acc_name}' only has a saved password (no session captured yet).\n\n"
                    "Click Yes to copy its password and run Clean Launch now.\n"
                    "After signing into Roblox, it will auto-capture (or click 'Capture Session') — "
                    "future switches will be 1-click automatic.",
                    parent=self.root,
                )
                if go:
                    pw = self.vault.get_password(acc_id)
                    self.root.clipboard_clear()
                    self.root.clipboard_append(pw)
                    self.root.update_idletasks()
                    self._log_line(f"[Vault] Copied password for '{acc_name}' to clipboard.", "ok")
                    self._start_workflow(clean_launch=True)
                return
            messagebox.showinfo(
                "Session Needed",
                f"'{acc_name}' has no captured session yet. Log into Roblox and click 'Capture Session'.",
                parent=self.root,
            )
            return
        tmac = self._tmac_var.get().strip()
        adapter = self._adapter_var.get().strip()
        place_id = self._place_var.get().strip() or None
        dry_run = self._dry_run_var.get()
        should_refresh = {"ok": False}

        def on_step(upd: StepUpdate) -> None:
            level = upd.status if upd.status in ("ok", "failed", "skipped") else None
            line = f"[Step {upd.step}/5 | {upd.status.upper()}] {upd.name}: {upd.detail}"
            self._post_ui(lambda l=line, lv=level: self._log_line(l, lv))

        def task() -> None:
            mode_label = "Clean Launch" if clean_launch else "Clean Switch"
            if dry_run:
                mode_label += " (DRY RUN)"
            self._post_ui(lambda lbl=mode_label: self._log_line(f"=== Starting {lbl} ==="))
            try:
                run_clean_switch(
                    vault=self.vault,
                    adapter_name=adapter,
                    tmac_path=tmac,
                    account_id=acc_id,
                    place_id=place_id,
                    clean_launch=clean_launch,
                    dry_run=dry_run,
                    on_step=on_step,
                )
                should_refresh["ok"] = not dry_run
                self._post_ui(
                    lambda lbl=mode_label: (
                        self._refresh_account_tree(),
                        self._log_line(f"=== {lbl} Complete ===", "ok"),
                    )
                )
            except WorkflowError as exc:
                msg = str(exc)
                self._post_ui(
                    lambda m=msg: (
                        self._refresh_account_tree(),
                        self._log_line(f"=== Halted: {m} ===", "failed"),
                    )
                )
            except Exception as exc:
                msg = str(exc)
                self._post_ui(lambda m=msg: self._log_line(f"=== Unexpected error: {m} ===", "failed"))

        def on_workflow_done() -> None:
            if should_refresh["ok"]:
                self._refresh_adapters()
                if clean_launch:
                    self._start_session_watcher()

        self._run_bg(task, on_done=on_workflow_done)

    def _on_clean_switch(self) -> None:
        self._start_workflow(clean_launch=False)

    def _on_clean_launch(self) -> None:
        self._start_workflow(clean_launch=True)


def main() -> None:
    root = tk.Tk()
    AltManagerApp(root)
    try:
        root.mainloop()
    finally:
        # Ensure daemon threads blocked in subprocess/HTTP calls cannot hang process exit.
        os._exit(0)
