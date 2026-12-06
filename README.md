# Roblox Alt Account Manager

A lightweight, zero-dependency Windows desktop utility for managing multiple Roblox alternate accounts with an automated 5-step **Clean Switch** workflow.

## Download

Download the standalone Windows executable (`RobloxAltManager.exe`) from the [Latest Release](https://github.com/justinmartin08/roblox-alt-account-manager/releases/latest) — no Python installation required.

> **Note:** `RobloxAltManager.exe` prompts for Administrator (UAC) privileges on launch so `TMAC.exe` can reset your network adapter during MAC rotation.

## What It Does

- **DPAPI-Encrypted Vault**: Stores account sessions (`.ROBLOSECURITY` cookies) and optional saved passwords encrypted at rest via Windows DPAPI (`CryptProtectData` / `CryptUnprotectData`) in `%LOCALAPPDATA%\RobloxAltManager\vault.json` using atomic writes. Nothing sensitive is stored or logged in plaintext.
- **One-Click Clean Switch**: Executes a strict 5-step sequence (halting immediately if any step fails):
  1. **Preflight & Process Check**: Verifies prerequisites and terminates running Roblox processes (`RobloxPlayerBeta.exe`, `RobloxPlayerLauncher.exe`, `RobloxStudioBeta.exe`).
  2. **Clear Active Session**: Clears the app's active account pointer before touching local files.
  3. **Safe LocalStorage Wipe**: Dynamically resolves `%LOCALAPPDATA%\Roblox\LocalStorage` (guarded against empty env vars, path traversal, and symlinks/junctions) and clears its contents.
  4. **MAC Address Rotation & Verification**: Rotates the selected network adapter's MAC via Technitium MAC Address Changer (`TMAC.exe -n "<adapter>" -r02 -re -s`), handles UAC elevation if needed, waits for the adapter to return to `Up`, verifies the MAC actually changed, and waits for DNS/network readiness.
  5. **Launch Roblox**: Mints a fresh one-time authentication ticket from `auth.roblox.com` and launches Roblox via the `roblox-player:` protocol URI (either desktop app or direct join via optional Place ID).
- **Clean Launch (New Account)**: Runs steps 1–4 and launches `RobloxPlayerBeta.exe` cleanly with no account injected, then automatically watches `RobloxCookies.dat` (up to 5 minutes) to capture and encrypt the new session once you log in.
- **Session Capture & Chrome CSV Import**: Capture the currently logged-in desktop session in one click, or import saved Roblox logins from a Chrome Passwords CSV (passwords encrypted with DPAPI; copy password to clipboard for first-time login).
- **Preflight, Dry Run & MAC Restore**: Test prerequisites without making changes (`Preflight` / `Dry Run`), and restore your adapter's original hardware MAC in one click (`Restore MAC`).

## Requirements

- **OS**: Windows 10 / 11
- **Python**: Python 3.12+ (uses only the Python standard library + `tkinter` + Win32 DLLs via `ctypes`; zero third-party packages required)
- **Roblox Desktop Client**: Installed in `%LOCALAPPDATA%\Roblox\Versions`
- **Technitium MAC Address Changer (TMAC v6)**: Installed at `C:\Program Files (x86)\Technitium\TMACv6.0\TMAC.exe` (or pick a custom path in the UI)
- **Administrator Privileges**: Required by `TMAC.exe` to reset the network adapter (the app prompts via UAC automatically if launched non-elevated)

## Setup & Running

### Run from Source

```powershell
git clone https://github.com/justinmartin08/roblox-alt-account-manager.git
cd roblox-alt-account-manager
python -m roblox_alt_manager
```

### Run Unit Tests

```powershell
python -m unittest discover -s tests -v
```

### Optional: Build a Standalone Windows `.exe`

```powershell
pip install pyinstaller
python -m PyInstaller --onefile --noconsole --uac-admin --name RobloxAltManager roblox_alt_manager/__main__.py
```

The built executable will appear at `dist\RobloxAltManager.exe`.

## Usage

1. **Select Network Adapter & TMAC Path**: The top bar auto-detects active adapters via `Get-NetAdapter` (defaulting to `Wi-Fi`) and shows the current MAC address. Click **Preflight** to verify admin status, `TMAC.exe`, NIC, and `LocalStorage` path.
2. **Add Accounts**:
   - **Clean Launch (New Account)** → sign into Roblox → the app auto-captures your session (or click **Capture Session** manually).
   - **Add** → manually add an account name and `.ROBLOSECURITY` cookie.
   - **Import CSV** → import Roblox entries from a Chrome Passwords CSV export (stored as `Pass Only` until first login + capture; use **Copy Pass** or click **Clean Switch** to copy password and run Clean Launch).
3. **Switch Accounts**:
   - Select an account (optionally enter a numeric **Place ID** to join directly).
   - Check **Dry Run** to preview the 5 steps without making changes, or click **Clean Switch** to run live.
4. **Restore Original MAC**: Click **Restore MAC** anytime to run `TMAC.exe -n "<adapter>" -m -re -s` and revert to the adapter's hardware MAC.

## Security Notes

- Your local vault lives outside the repository at `%LOCALAPPDATA%\RobloxAltManager\vault.json` and is encrypted to your Windows user profile using DPAPI (`CRYPTPROTECT_UI_FORBIDDEN`).
- Never commit `vault.json`, exported Chrome CSV files, or `.ROBLOSECURITY` cookies to version control.
