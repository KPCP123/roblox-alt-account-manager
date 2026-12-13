# tests/test_vault.py
import os
import tempfile
import unittest
from pathlib import Path

from roblox_alt_manager import dpapi
from roblox_alt_manager.vault import Vault


class TestDpapiAndVault(unittest.TestCase):
    def test_dpapi_round_trip(self):
        secret = b"_|WARNING:-DO-NOT-SHARE-THIS-SECRET-COOKIE"
        blob = dpapi.protect(secret)
        self.assertNotEqual(blob, secret)
        self.assertNotIn(secret, blob)
        self.assertEqual(dpapi.unprotect(blob), secret)

    def test_dpapi_rejects_tampered_blob(self):
        blob = bytearray(dpapi.protect(b"hello-dpapi"))
        blob[-1] ^= 0xFF
        with self.assertRaises(OSError):
            dpapi.unprotect(bytes(blob))

    def test_vault_crud_and_no_plaintext_on_disk(self):
        secret_cookie = "_|WARNING:-DO-NOT-SHARE-TEST-COOKIE-999"
        with tempfile.TemporaryDirectory() as tmp:
            vault_path = Path(tmp) / "vault.json"
            vault = Vault(vault_path)
            acc = vault.add_account("AltOne", secret_cookie)

            raw = vault_path.read_bytes()
            self.assertNotIn(secret_cookie.encode("utf-8"), raw)

            reloaded = Vault(vault_path)
            accounts = reloaded.list_accounts()
            self.assertEqual(len(accounts), 1)
            self.assertEqual(accounts[0].name, "AltOne")
            self.assertEqual(reloaded.get_cookie(acc.id), secret_cookie)

            reloaded.rename_account(acc.id, "AltRenamed")
            reloaded.set_active_account(acc.id)
            self.assertEqual(Vault(vault_path).active_account_id, acc.id)

            reloaded.set_active_account(None)
            self.assertIsNone(Vault(vault_path).active_account_id)

            reloaded.remove_account(acc.id)
            self.assertEqual(Vault(vault_path).list_accounts(), [])

    def test_vault_atomic_save_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault_path = Path(tmp) / "vault.json"
            vault = Vault(vault_path)
            vault.add_account("Alpha", "cookie-a")
            vault.add_account("Beta", "cookie-b")
            files = sorted(p.name for p in Path(tmp).iterdir())
            self.assertEqual(files, ["vault.json"])

    def test_import_chrome_csv_filters_dedups_and_encrypts(self):
        csv_body = (
            "name,url,username,password,note\n"
            "roblox,android://hash@com.roblox.client/,AltUser1,OldPass1,\n"
            "roblox.com,https://www.roblox.com/login,altuser1,NewWebPass1,\n"
            "roblox.com,https://www.roblox.com/CreateAccount,AltUser2,SecretPass2,\n"
            "google.com,https://accounts.google.com/,OtherUser,IgnoreMePass,\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "Chrome Passwords.csv"
            csv_path.write_text(csv_body, encoding="utf-8-sig")
            vault_path = Path(tmp) / "vault.json"
            vault = Vault(vault_path)

            added, skipped = vault.import_chrome_csv(csv_path)
            self.assertEqual((added, skipped), (2, 0))
            added2, skipped2 = vault.import_chrome_csv(csv_path)
            self.assertEqual((added2, skipped2), (0, 2))

            raw = vault_path.read_bytes()
            self.assertNotIn(b"NewWebPass1", raw)
            self.assertNotIn(b"SecretPass2", raw)
            self.assertNotIn(b"OtherUser", raw)

            reloaded = Vault(vault_path)
            by_name = {a.name.lower(): a for a in reloaded.list_accounts()}
            self.assertEqual(reloaded.get_password(by_name["altuser1"].id), "NewWebPass1")
            self.assertEqual(reloaded.get_password(by_name["altuser2"].id), "SecretPass2")
            self.assertFalse(reloaded.has_cookie(by_name["altuser1"].id))

            acc_upd1, created_upd1 = reloaded.attach_or_add_cookie("altuser1", "cookie-attached-1")
            self.assertFalse(created_upd1)
            self.assertTrue(Vault(vault_path).has_cookie(acc_upd1.id))
            self.assertEqual(Vault(vault_path).get_cookie(acc_upd1.id), "cookie-attached-1")

            acc_upd, created_upd = reloaded.attach_or_add_cookie("ALTUSER2", "cookie-captured-2")
            self.assertFalse(created_upd)
            self.assertEqual(acc_upd.id, by_name["altuser2"].id)
            self.assertEqual(Vault(vault_path).get_cookie(acc_upd.id), "cookie-captured-2")

            acc_new, created_new = reloaded.attach_or_add_cookie("BrandNewAlt", "cookie-new-3")
            self.assertTrue(created_new)
            self.assertEqual(Vault(vault_path).get_cookie(acc_new.id), "cookie-new-3")

    def test_vault_persists_launcher_prefs_and_loads_legacy_vault(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault_path = Path(tmp) / "vault.json"
            vault = Vault(vault_path)
            vault.launcher_id = "custom"
            vault.custom_launcher_path = r"C:\Apps\Bloxstrap\Bloxstrap.exe"
            vault.save()

            reloaded = Vault(vault_path)
            self.assertEqual(reloaded.launcher_id, "custom")
            self.assertEqual(reloaded.custom_launcher_path, r"C:\Apps\Bloxstrap\Bloxstrap.exe")

            legacy_path = Path(tmp) / "legacy_vault.json"
            legacy_path.write_text('{"tmac_path": "C:\\\\TMAC.exe", "accounts": []}', encoding="utf-8")
            legacy = Vault(legacy_path)
            self.assertEqual(legacy.launcher_id, "")
            self.assertEqual(legacy.custom_launcher_path, "")
            self.assertFalse(legacy.multi_instance)

    def test_vault_persists_multi_instance(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault_path = Path(tmp) / "vault.json"
            v = Vault(vault_path)
            self.assertFalse(v.multi_instance)
            v.multi_instance = True
            v.save()
            self.assertTrue(Vault(vault_path).multi_instance)

    def test_vault_persists_sfx_enabled_and_defaults_true(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy_path = Path(tmp) / "legacy.json"
            legacy_path.write_text('{"accounts": []}', encoding="utf-8")
            self.assertTrue(Vault(legacy_path).sfx_enabled)

            vault_path = Path(tmp) / "vault.json"
            v = Vault(vault_path)
            self.assertTrue(v.sfx_enabled)
            v.sfx_enabled = False
            v.save()
            self.assertFalse(Vault(vault_path).sfx_enabled)

    def test_vault_tracks_multiple_active_accounts_and_clears_on_reset_or_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault_path = Path(tmp) / "vault.json"
            v = Vault(vault_path)
            a = v.add_account("AltOne", "cookie-1")
            b = v.add_account("AltTwo", "cookie-2")

            v.set_active_account(a.id)
            v.add_active_account(b.id)
            self.assertEqual(v.active_account_ids, [a.id, b.id])
            self.assertEqual(v.active_account_id, b.id)

            reloaded = Vault(vault_path)
            self.assertEqual(reloaded.active_account_ids, [a.id, b.id])
            self.assertEqual(reloaded.active_account_id, b.id)

            # Adding an existing active ID deduplicates and moves it to the end.
            reloaded.add_active_account(a.id)
            self.assertEqual(reloaded.active_account_ids, [b.id, a.id])

            reloaded.remove_account(a.id)
            self.assertEqual(reloaded.active_account_ids, [b.id])
            self.assertEqual(reloaded.active_account_id, b.id)

            reloaded.set_active_account(None)
            self.assertEqual(reloaded.active_account_ids, [])
            self.assertIsNone(reloaded.active_account_id)

            # Legacy vault JSON with only active_account_id populates active_account_ids.
            legacy_path = Path(tmp) / "legacy_active.json"
            legacy_path.write_text(
                f'{{"active_account_id": "{b.id}", "accounts": [{{"id": "{b.id}", "name": "AltTwo"}}]}}',
                encoding="utf-8",
            )
            legacy = Vault(legacy_path)
            self.assertEqual(legacy.active_account_ids, [b.id])
            self.assertEqual(legacy.active_account_id, b.id)

    def test_vault_persists_tmac_enabled_and_defaults_true(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy_path = Path(tmp) / "legacy.json"
            legacy_path.write_text('{"accounts": []}', encoding="utf-8")
            self.assertTrue(Vault(legacy_path).tmac_enabled)

            vault_path = Path(tmp) / "vault.json"
            v = Vault(vault_path)
            self.assertTrue(v.tmac_enabled)
            v.tmac_enabled = False
            v.save()
            self.assertFalse(Vault(vault_path).tmac_enabled)

    def test_vault_persists_log_height_and_defaults_142(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy_path = Path(tmp) / "legacy.json"
            legacy_path.write_text('{"accounts": []}', encoding="utf-8")
            self.assertEqual(Vault(legacy_path).log_height, 142)

            vault_path = Path(tmp) / "vault.json"
            v = Vault(vault_path)
            self.assertEqual(v.log_height, 142)
            v.log_height = 240
            v.save()
            self.assertEqual(Vault(vault_path).log_height, 240)


if __name__ == "__main__":
    unittest.main()
