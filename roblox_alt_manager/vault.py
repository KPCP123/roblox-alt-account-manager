# roblox_alt_manager/vault.py
from __future__ import annotations

import base64
import csv
import json
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from . import dpapi

DEFAULT_TMAC_PATH = r"C:\Program Files (x86)\Technitium\TMACv6.0\TMAC.exe"


@dataclass
class Account:
    id: str
    name: str
    cookie_b64: str = ""
    password_b64: str = ""


def default_vault_path() -> Path:
    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_appdata:
        raise RuntimeError("LOCALAPPDATA environment variable is not set")
    return Path(local_appdata) / "RobloxAltManager" / "vault.json"


class Vault:
    def __init__(self, path: Path | None = None) -> None:
        self.path: Path = Path(path) if path is not None else default_vault_path()
        self.tmac_path: str = DEFAULT_TMAC_PATH
        self.adapter_name: str = ""
        self.launcher_id: str = ""
        self.custom_launcher_path: str = ""
        self.multi_instance: bool = False
        self.sfx_enabled: bool = True
        self.tmac_enabled: bool = True
        self.log_height: int = 142
        self.active_account_id: str | None = None
        self.active_account_ids: list[str] = []
        self._accounts: list[Account] = []
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.tmac_path = data.get("tmac_path") or DEFAULT_TMAC_PATH
        self.adapter_name = data.get("adapter_name") or ""
        self.launcher_id = data.get("launcher_id") or ""
        self.custom_launcher_path = data.get("custom_launcher_path") or ""
        self.multi_instance = bool(data.get("multi_instance", False))
        self.sfx_enabled = bool(data.get("sfx_enabled", True))
        self.tmac_enabled = bool(data.get("tmac_enabled", True))
        try:
            self.log_height = max(96, int(data.get("log_height") or 142))
        except (TypeError, ValueError):
            self.log_height = 142
        raw_ids = data.get("active_account_ids")
        if isinstance(raw_ids, list):
            seen_ids: list[str] = []
            for item in raw_ids:
                s = str(item or "").strip()
                if s and s not in seen_ids:
                    seen_ids.append(s)
            self.active_account_ids = seen_ids
        elif data.get("active_account_id"):
            self.active_account_ids = [str(data["active_account_id"])]
        else:
            self.active_account_ids = []
        self.active_account_id = self.active_account_ids[-1] if self.active_account_ids else None
        self._accounts = [
            Account(
                id=str(item["id"]),
                name=str(item["name"]),
                cookie_b64=str(item.get("cookie_b64", "")),
                password_b64=str(item.get("password_b64", "")),
            )
            for item in data.get("accounts", [])
        ]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "tmac_path": self.tmac_path,
            "adapter_name": self.adapter_name,
            "launcher_id": self.launcher_id,
            "custom_launcher_path": self.custom_launcher_path,
            "multi_instance": bool(self.multi_instance),
            "sfx_enabled": bool(self.sfx_enabled),
            "tmac_enabled": bool(self.tmac_enabled),
            "log_height": int(self.log_height),
            "active_account_id": self.active_account_id,
            "active_account_ids": list(self.active_account_ids),
            "accounts": [asdict(acc) for acc in self._accounts],
        }
        # Atomic write via sibling temp file so interrupted writes never corrupt saved accounts.
        fd, tmp_name = tempfile.mkstemp(dir=self.path.parent, prefix=".vault_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, self.path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    def list_accounts(self) -> list[Account]:
        return list(self._accounts)

    def _find(self, account_id: str) -> Account:
        for acc in self._accounts:
            if acc.id == account_id:
                return acc
        raise KeyError(f"Account not found: {account_id}")

    def add_account(self, name: str, cookie: str = "", password: str = "") -> Account:
        clean_name = name.strip()
        clean_cookie = cookie.strip()
        clean_password = password.strip()
        if not clean_name:
            raise ValueError("Account name cannot be empty")
        if not clean_cookie and not clean_password:
            raise ValueError("Cookie or password is required")
        cookie_b64 = (
            base64.b64encode(dpapi.protect(clean_cookie.encode("utf-8"))).decode("ascii")
            if clean_cookie
            else ""
        )
        password_b64 = (
            base64.b64encode(dpapi.protect(clean_password.encode("utf-8"))).decode("ascii")
            if clean_password
            else ""
        )
        acc = Account(
            id=uuid.uuid4().hex[:12],
            name=clean_name,
            cookie_b64=cookie_b64,
            password_b64=password_b64,
        )
        self._accounts.append(acc)
        self.save()
        return acc

    def attach_or_add_cookie(self, name: str, cookie: str) -> tuple[Account, bool]:
        """Attach cookie to an existing account matching `name` (case-insensitive) or add new.
        Returns (account, created)."""
        clean_name = name.strip()
        clean_cookie = cookie.strip()
        if not clean_name:
            raise ValueError("Account name cannot be empty")
        if not clean_cookie:
            raise ValueError("Cookie cannot be empty")
        for acc in self._accounts:
            if acc.name.lower() == clean_name.lower():
                acc.cookie_b64 = base64.b64encode(dpapi.protect(clean_cookie.encode("utf-8"))).decode("ascii")
                self.save()
                return acc, False
        return self.add_account(name=clean_name, cookie=clean_cookie), True

    def has_cookie(self, account_id: str) -> bool:
        return bool(self._find(account_id).cookie_b64)

    def has_password(self, account_id: str) -> bool:
        return bool(self._find(account_id).password_b64)

    def get_password(self, account_id: str) -> str:
        acc = self._find(account_id)
        if not acc.password_b64:
            raise ValueError(f"Account '{acc.name}' has no password saved.")
        blob = base64.b64decode(acc.password_b64.encode("ascii"))
        return dpapi.unprotect(blob).decode("utf-8")

    def import_chrome_csv(self, csv_path: Path | str) -> tuple[int, int]:
        path = Path(csv_path)
        if not path.is_file():
            raise FileNotFoundError(f"CSV file not found: {path}")

        candidates: dict[str, tuple[str, str, int]] = {}
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                url = (row.get("url") or "").strip().lower()
                site = (row.get("name") or "").strip().lower()
                if "roblox.com" not in url and "com.roblox.client" not in url and "roblox" not in site:
                    continue
                username = (row.get("username") or "").strip()
                password = (row.get("password") or "").strip()
                if not username or not password:
                    continue
                key = username.lower()
                # Prefer web login entries over android app entries when deduplicating.
                priority = 2 if "roblox.com" in url else 1
                prev = candidates.get(key)
                if prev is None or priority >= prev[2]:
                    candidates[key] = (username, password, priority)

        existing = {acc.name.lower() for acc in self._accounts}
        added = 0
        skipped = 0
        for key, (username, password, _prio) in candidates.items():
            if key in existing:
                skipped += 1
                continue
            enc_pw = base64.b64encode(dpapi.protect(password.encode("utf-8"))).decode("ascii")
            self._accounts.append(
                Account(
                    id=uuid.uuid4().hex[:12],
                    name=username,
                    cookie_b64="",
                    password_b64=enc_pw,
                )
            )
            existing.add(key)
            added += 1

        if added:
            self.save()
        return added, skipped

    def rename_account(self, account_id: str, new_name: str) -> None:
        clean_name = new_name.strip()
        if not clean_name:
            raise ValueError("Account name cannot be empty")
        acc = self._find(account_id)
        acc.name = clean_name
        self.save()

    def remove_account(self, account_id: str) -> None:
        acc = self._find(account_id)
        self._accounts.remove(acc)
        if account_id in self.active_account_ids:
            self.active_account_ids = [aid for aid in self.active_account_ids if aid != account_id]
        self.active_account_id = self.active_account_ids[-1] if self.active_account_ids else None
        self.save()

    def get_cookie(self, account_id: str) -> str:
        acc = self._find(account_id)
        if not acc.cookie_b64:
            raise ValueError(f"Account '{acc.name}' has no .ROBLOSECURITY cookie saved yet.")
        blob = base64.b64decode(acc.cookie_b64.encode("ascii"))
        return dpapi.unprotect(blob).decode("utf-8")

    def set_active_account(self, account_id: str | None) -> None:
        if account_id is None:
            self.active_account_ids = []
            self.active_account_id = None
        else:
            self._find(account_id)
            self.active_account_ids = [account_id]
            self.active_account_id = account_id
        self.save()

    def add_active_account(self, account_id: str) -> None:
        self._find(account_id)
        self.active_account_ids = [aid for aid in self.active_account_ids if aid != account_id]
        self.active_account_ids.append(account_id)
        self.active_account_id = account_id
        self.save()
