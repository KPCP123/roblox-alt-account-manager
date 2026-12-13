# Roblox Alt Account Manager v2.0.2

Manage multiple Roblox accounts on Windows, launch Roblox through the official client, Bloxstrap, or Fishstrap, and find friends across all your accounts or just one.

## What's New in v2.0.2

- **Friends by account.** Open **Friends** and choose a name from the **Account** dropdown to see that account's friends. Choose **All accounts** to return to the combined list. Search, status filters, and live updates follow your selection.
- **Button tooltips.** Hover over a button to see what it does. This includes icon buttons, disabled controls, and buttons in dialogs. Some tips change with the current setting.

## Download

Check the [latest published release](https://github.com/KPCP123/roblox-alt-account-manager/releases/latest) for a standalone Windows executable. If v2.0.2 isn't listed yet, [build it from this checkout](#build-the-windows-executable).

Run `RobloxAltManager_2.0.2.exe` without installing Python. Windows asks for administrator permission at startup. You can confirm the version in the title bar or under **Properties → Details** on the EXE.

## Features from v2.0.1 and earlier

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
- **Technitium MAC Address Changer (TMAC v6)** is optional. Turn off **Use TMAC** if you want to leave your network adapter unchanged.
- **Administrator privileges** are required for TMAC adapter resets and some Multi-Instance operations. When running from source, click **Run as Admin** in the header.

## Setup & Running

### Run from Source

Download or clone [the repository](https://github.com/KPCP123/roblox-alt-account-manager) and open PowerShell in the project folder. For v2.0.2, check that `roblox_alt_manager/__init__.py` lists `2.0.2` before running these commands.

```powershell
python -m pip install -r requirements.txt
python -m roblox_alt_manager
```

### Run Unit Tests

```powershell
python -m unittest discover -s tests -v
```

### Build the Windows executable

Run these commands from the project folder on Windows.

```powershell
python -m pip install -r requirements.txt pyinstaller
python build_exe.py
```

The build writes `RobloxAltManager_2.0.2.exe` to the `RAAM_Releases` folder next to the project folder. If that folder doesn't exist, the build uses `dist` inside the project. The filename, title bar, and Windows file and product versions all use `__version__` from `roblox_alt_manager/__init__.py`.

## Usage

1. **Choose a launcher.** Select a detected launcher or browse for a custom executable. If **Use TMAC** is on, check the selected adapter and the path to `TMAC.exe`. Click **Preflight** to verify the settings.
2. **Add Accounts**:
   - **Clean Launch (New Account)** → sign into Roblox → the app auto-captures your session (or click **Capture Session** manually).
   - **+ Add Account** → manually add an account name and `.ROBLOSECURITY` cookie.
   - **Import CSV** → import Roblox entries from a Chrome Passwords CSV export (stored as `Pass Only` until first login + capture; use **Copy Password** to log in on Clean Launch).
3. **Switch, Multi-Instance & Join Friends**:
   - Toggle **Multi-Instance** to keep running Roblox windows open and run multiple accounts side by side (launching additional accounts shows **Launch Another Account** and marks all active accounts).
   - Open **Friends**. The **Account** dropdown starts on **All accounts** and lists individual accounts marked **Ready** or **Active**. **Pass Only** accounts need a saved session before they appear.
   - Choose an account, then search by name or select **All**, **In Game**, or **Online**. **Refresh** reloads the current list.
   - Click **Join** to check server status and choose which account to play with. Filtering the list doesn't switch your active account.
   - Toggle **Dry Run** to preview the 5 workflow steps without making changes, or click **Clean Switch** to run live.
4. **Restore Original MAC**: Click **Restore MAC** anytime to run `TMAC.exe -n "<adapter>" -m -re -s` and revert to the adapter's hardware MAC.

## Security Notes

- Your local vault lives outside the repository at `%LOCALAPPDATA%\RobloxAltManager\vault.json` (with cached avatars in `%LOCALAPPDATA%\RobloxAltManager\avatar_cache\`) and is encrypted to your Windows user profile using DPAPI (`CRYPTPROTECT_UI_FORBIDDEN`).
- Never commit `vault.json`, exported Chrome CSV files, or `.ROBLOSECURITY` cookies to version control.
