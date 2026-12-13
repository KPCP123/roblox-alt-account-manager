# Roblox Alt Account Manager

A lightweight Windows desktop utility built with `pywebview` (native Edge WebView2) for managing multiple Roblox alternate accounts, launching via Official Roblox / Bloxstrap / Fishstrap, running multiple Roblox instances, and joining cross-account friends through an automated 5-step **Clean Switch** workflow.

## Download

Download the standalone Windows executable (`RobloxAltManager.exe`) from the [Latest Release](https://github.com/justinmartin08/roblox-alt-account-manager/releases/latest) — no Python installation required.

> **Note (`v2.0.1`):** `RobloxAltManager.exe` embeds an Administrator (`--uac-admin`) manifest and custom dark feather icon so `TMAC.exe` runs silently without repeated UAC prompts and **Multi-Instance** mode can clear existing Roblox singleton handles automatically.

## What's New in v2.0.1

- **Expandable Workflow Log**: Drag-resize handle (`96px` to dynamic max, double-click or `ArrowUp`/`ArrowDown` keyboard shortcuts, persisted in `vault.json`) plus a fullscreen toggle (`Esc` to exit) preserving live streaming and scroll position.
- **TMAC Toggle (`Use TMAC`)**: Persisted switch in the **Network & TMAC** header to enable or disable TMAC MAC rotation and TMAC/NIC preflight checks (dims adapter/path controls when off while keeping **Restore MAC** usable if configured).
- **Frameless High-DPI Dark UI (`v2.0.0`)**: Built on native Microsoft Edge WebView2 (`pywebview`), featuring a custom frameless dark titlebar with monochrome feather icon, rounded dark cards, live account search, timestamped monospace Workflow Log, "Silky Smooth" transitions, and procedural "Snappy Pop" Web Audio SFX (with persisted titlebar mute toggle).
- **Multi-Launcher / Bootstrapper Support**: Auto-detects Official Roblox (`%LOCALAPPDATA%\Roblox\Versions`), Bloxstrap, Fishstrap, and registry protocol handlers, plus custom `.exe` browse/persistence and extracted `.exe` icons.
- **Cached Roblox Avatar Headshots**: Fetches account and friend avatar headshots asynchronously in the background and caches them locally under `%LOCALAPPDATA%\RobloxAltManager\avatar_cache\` with a clean monochrome fallback offline.
- **Multi-Instance Mode**: Holds the Windows Roblox singleton mutexes (`ROBLOX_singletonEvent` / `ROBLOX_singletonMutex`), clears existing Roblox singleton handles live when elevated, tracks multiple `Active` accounts simultaneously (auto-clearing once no Roblox windows remain), skips killing active Roblox clients and Error 277-inducing MAC resets while a client is running, and skips locked `LocalStorage` files while wiping unlocked session files.
- **Cross-Account Friends & Join-From-Any-Account**: Aggregates friends and live presence across all saved accounts with cookies, auto-refreshes presence while open, inspects target server status (Public / Full Queue / Private or Restricted), and lets you join an in-game friend's exact server (`RequestGameJob` with `RequestGame` fallback) using any saved account or one-click **Join with Active**.

## Core Workflow

- **DPAPI-Encrypted Vault**: Stores account sessions (`.ROBLOSECURITY` cookies) and optional saved passwords encrypted at rest via Windows DPAPI (`CryptProtectData` / `CryptUnprotectData`) in `%LOCALAPPDATA%\RobloxAltManager\vault.json` using atomic writes. Nothing sensitive is stored or logged in plaintext.
- **One-Click Clean Switch** (5-step sequence, halting immediately on failure):
  1. **Preflight & Process Check**: Verifies prerequisites, launcher executable, and running Roblox/bootstrapper processes (skipped when **Multi-Instance** is ON).
  2. **Clear Active Session**: Resets active account tracking before touching local files (preserved when **Multi-Instance** has an active client running).
  3. **Safe LocalStorage Wipe**: Dynamically resolves `%LOCALAPPDATA%\Roblox\LocalStorage` (guarded against empty env vars, path traversal, and symlinks/junctions) and removes unlocked session files (skipping locked files under **Multi-Instance**).
  4. **MAC Address Rotation & Verification**: Rotates the selected network adapter's MAC via Technitium MAC Address Changer (`TMAC.exe -n "<adapter>" -r02 -re -s`), waits for the adapter to return to `Up`, verifies the MAC changed, and confirms DNS/network connectivity (skipped while another client is active under **Multi-Instance** to prevent Error 277 disconnects).
  5. **Launch Roblox**: Mints a fresh one-time authentication ticket from `auth.roblox.com` and launches via the selected launcher/bootstrapper (`RequestGameJob` / `RequestGame` / Desktop App), marking launched accounts `Active`.
- **Clean Launch (New Account) / Launch Another Account**: Launches a clean client with no account injected and watches `RobloxCookies.dat` (up to 5 minutes) to capture and encrypt your new session automatically.
- **Session Capture & Chrome CSV Import**: Capture the currently logged-in desktop session in one click, or import saved Roblox logins from a Chrome Passwords CSV (passwords encrypted with DPAPI; copy password to clipboard for first-time login).
- **Preflight, Dry Run & MAC Restore**: Test prerequisites without making changes (`Preflight` / `Dry Run`), and restore your adapter's original hardware MAC in one click (`Restore MAC`).

## Requirements

- **OS**: Windows 10 / 11 with Microsoft Edge WebView2 Runtime (preinstalled on Windows 11)
- **Python (source only)**: Python 3.12+ and `pip install -r requirements.txt` (`pywebview>=5.0`)
- **Roblox Launcher**: Official Roblox (`%LOCALAPPDATA%\Roblox\Versions`), Bloxstrap, Fishstrap, or a custom launcher `.exe`
- **Technitium MAC Address Changer (TMAC v6)**: Installed at `C:\Program Files (x86)\Technitium\TMACv6.0\TMAC.exe` (or pick a custom path in the UI)
- **Administrator Privileges**: Required for `TMAC.exe` adapter resets and live Multi-Instance singleton handle closing (embedded via `--uac-admin` in `RobloxAltManager.exe`; click **Run as Admin** in the header when running from source)

## Setup & Running

### Run from Source

```powershell
git clone https://github.com/justinmartin08/roblox-alt-account-manager.git
cd roblox-alt-account-manager
pip install -r requirements.txt
python -m roblox_alt_manager
```

### Run Unit Tests

```powershell
python -m unittest discover -s tests -v
```

### Optional: Build a Standalone Windows `.exe`

```powershell
pip install pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --noconsole --uac-admin --name RobloxAltManager --icon "roblox_alt_manager/app_icon.ico" --add-data "roblox_alt_manager/ui.html;roblox_alt_manager" --add-data "roblox_alt_manager/app_icon.ico;roblox_alt_manager" --hidden-import webview.platforms.winforms --hidden-import webview.platforms.edgechromium --hidden-import clr --hidden-import pythonnet --collect-submodules clr_loader roblox_alt_manager/__main__.py
```

The built executable will appear at `dist\RobloxAltManager.exe`.

## Usage

1. **Select Network Adapter, TMAC & Launcher**: The top panel auto-detects adapters via `Get-NetAdapter` (defaulting to `Wi-Fi`), locates `TMAC.exe`, and detects installed launchers (Official Roblox, Bloxstrap, Fishstrap, or a custom `.exe`). Click **Preflight** to verify prerequisites.
2. **Add Accounts**:
   - **Clean Launch (New Account)** → sign into Roblox → the app auto-captures your session (or click **Capture Session** manually).
   - **+ Add Account** → manually add an account name and `.ROBLOSECURITY` cookie.
   - **Import CSV** → import Roblox entries from a Chrome Passwords CSV export (stored as `Pass Only` until first login + capture; use **Copy Password** to log in on Clean Launch).
3. **Switch, Multi-Instance & Join Friends**:
   - Toggle **Multi-Instance** to keep running Roblox windows open and run multiple accounts side by side (launching additional accounts shows **Launch Another Account** and marks all active accounts).
   - Open **Friends** to browse online/in-game friends across all accounts with saved cookies and click **Join** to check server status and launch into their server on any account.
   - Toggle **Dry Run** to preview the 5 workflow steps without making changes, or click **Clean Switch** to run live.
4. **Restore Original MAC**: Click **Restore MAC** anytime to run `TMAC.exe -n "<adapter>" -m -re -s` and revert to the adapter's hardware MAC.

## Security Notes

- Your local vault lives outside the repository at `%LOCALAPPDATA%\RobloxAltManager\vault.json` (with cached avatars in `%LOCALAPPDATA%\RobloxAltManager\avatar_cache\`) and is encrypted to your Windows user profile using DPAPI (`CRYPTPROTECT_UI_FORBIDDEN`).
- Never commit `vault.json`, exported Chrome CSV files, or `.ROBLOSECURITY` cookies to version control.
