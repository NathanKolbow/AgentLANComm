# AgentLANComm Setup Guide for **Hunted**

This guide sets up **AgentLANComm** (`steam-qa-bridge`) across two Windows computers so an AI agent on the **Main PC** can build **Hunted** (`~/repos/Hunted`), sync updated executables to the **Secondary PC**, see both Steam and game windows, control both players, and inspect logs over a real Steam connection.

---

## Architecture Summary

| Role | Machine | Runs | Steam Account |
| :--- | :--- | :--- | :--- |
| **Main PC (`local`)** | Dev machine with `~/repos/Hunted` | Antigravity + `steam-qa-mcp` | Steam Account A |
| **Secondary PC (`remote`)** | QA peer machine | `steam-qa node` (port `7777`) | Steam Account B (Steam friend of Account A) |

### Hunted Project Details (Verified)

- **Engine**: Godot 4.7 (`C:\Program Files (x86)\Godot\Godot.exe`)
- **Steam App ID**: `480` (`steam_appid.txt` — Spacewar test AppID)
- **Window Title**: `Hunted`
- **Executable / Process**: `Hunted.exe` (and `Hunted.console.exe`)
- **Export Preset**: `"Windows Desktop"` (from `export_presets.cfg`)
- **Godot Log Path**: `%APPDATA%\Godot\app_userdata\Hunted\logs\*.log`

---

## Part 1 — Secondary Computer Setup (Agent Runbook)

> **If you are an AI agent running on the secondary computer**, execute the steps below in order, then report back the machine's **LAN IP** and **Auth Token** to the user so they can pair the Main PC.

### 1.1 Install Prerequisites (`git` and `uv`)

Run in PowerShell:

```powershell
# Verify or install Git
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    winget install --id Git.Git -e --source winget --accept-package-agreements --accept-source-agreements
}

# Verify or install uv (manages Python 3.12 + project virtualenv automatically)
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}

git --version
uv --version
```

*(If `uv` was freshly installed and isn't found in a new shell, restart PowerShell or ensure `%USERPROFILE%\.local\bin` is in `PATH`.)*

### 1.2 Ensure Steam Is Installed and Logged Into Account B

1. Make sure **Steam** is running and logged into a **different Steam account** than the Main PC.
2. Confirm both Steam accounts are **Steam Friends** (required for Steam lobbies/invites under App ID `480`).
3. Make sure the Windows user stays signed in with an active desktop session (no lock screen, so Win32 screen capture and `SendInput` work). Disable sleep/auto-lock in Windows Power Settings if running unattended QA sessions.

### 1.3 Clone `AgentLANComm` and Install Dependencies

```powershell
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\repos" | Out-Null
Set-Location "$env:USERPROFILE\repos"
git clone https://github.com/NathanKolbow/AgentLANComm.git
Set-Location "$env:USERPROFILE\repos\AgentLANComm"
uv sync
```

### 1.4 Initialize the Node Config for **Hunted**

Create the target game directory and generate `node.json` (with an auto-generated Bearer auth token):

```powershell
$huntedDir = "$env:USERPROFILE\SteamQA\Hunted"
New-Item -ItemType Directory -Force -Path $huntedDir | Out-Null

uv run steam-qa init-node `
  --name remote `
  --host 0.0.0.0 `
  --port 7777 `
  --game-name "Hunted" `
  --app-id 480 `
  --launch-mode executable `
  --executable "$huntedDir\Hunted.exe" `
  --process-name "Hunted.exe" `
  --process-name "Hunted.console.exe" `
  --window-title "Hunted" `
  --build-dir "$huntedDir" `
  --log-path "%APPDATA%\Godot\app_userdata\Hunted\logs\*.log"
```

Note the **Auth token** printed in the terminal output (also saved in `%USERPROFILE%\.steam-qa\node.json`).

### 1.5 Open Windows Firewall for Port `7777`

Run in an **elevated (Administrator) PowerShell** (allow on Private/LAN networks):

```powershell
New-NetFirewallRule `
  -DisplayName "AgentLANComm Steam QA Node (7777)" `
  -Direction Inbound `
  -LocalPort 7777 `
  -Protocol TCP `
  -Action Allow `
  -Profile Private
```

*(If your network is marked Public or you use Tailscale/ZeroTier, adjust `-Profile` or allow the VPN interface accordingly.)*

### 1.6 Check This Machine's LAN IP & Start the Daemon

```powershell
# Find IPv4 address on your LAN / VPN
Get-NetIPAddress -AddressFamily IPv4 |
  Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
  Select-Object InterfaceAlias, IPAddress

# Start the QA daemon (keep this terminal open while testing)
Set-Location "$env:USERPROFILE\repos\AgentLANComm"
uv run steam-qa node
```

The node is ready when Uvicorn prints `Uvicorn running on http://0.0.0.0:7777`.

---

## Part 2 — Main Computer Setup

### 2.1 Prerequisites

1. **Git**, **uv**, **Godot 4.7** (`C:\Program Files (x86)\Godot\Godot.exe`), and **Steam** (logged into Account A).
2. In Godot (`C:\Program Files (x86)\Godot\Godot.exe`), ensure the **Windows Desktop export templates** for Godot 4.7 are installed (`Editor -> Manage Export Templates`) so `--headless --export-debug` succeeds.
3. Clone or open `C:\Users\Nathan\repos\AgentLANComm` and run `uv sync`.

### 2.2 Pair With the Secondary Computer & Configure Hunted Builds

Create a clean build output directory (`C:\Users\Nathan\repos\Hunted\build`) so `deploy_build` only syncs the compiled executable, `.dll`s, and `steam_appid.txt` (instead of the entire Godot source tree).

Run on the **Main PC** (replace `<SECONDARY_PC_IP>` and `<TOKEN>` from Part 1):

```powershell
Set-Location "C:\Users\Nathan\repos\AgentLANComm"

$buildCmd = 'if not exist build mkdir build & "C:\Program Files (x86)\Godot\Godot.exe" --headless --path . --export-debug "Windows Desktop" "build/Hunted.exe" & copy /Y steam_appid.txt build\steam_appid.txt'

uv run steam-qa init-controller `
  --remote-name remote `
  --remote-url "http://<SECONDARY_PC_IP>:7777" `
  --token "<TOKEN>" `
  --game-name "Hunted" `
  --app-id 480 `
  --launch-mode executable `
  --executable "C:\Users\Nathan\repos\Hunted\build\Hunted.exe" `
  --process-name "Hunted.exe" `
  --process-name "Hunted.console.exe" `
  --window-title "Hunted" `
  --build-dir "C:\Users\Nathan\repos\Hunted\build" `
  --build-command $buildCmd `
  --build-dir-src "C:\Users\Nathan\repos\Hunted" `
  --build-output-dir "C:\Users\Nathan\repos\Hunted\build" `
  --log-path "%APPDATA%\Godot\app_userdata\Hunted\logs\*.log"
```

> **Note on `launch_mode`:** `executable` mode launches `Hunted.exe` directly with `SteamAppId=480` and `steam_appid.txt` so it connects to the running Steam client while capturing Godot's stdout/stderr log and enabling instant sync of updated builds without needing a Steam depot upload.

### 2.3 Register the MCP Server in Antigravity & Claude Code

Full MCP setup and tool usage instructions are in [MCP.md](MCP.md).

**Antigravity** (`C:\Users\Nathan\.gemini\config\mcp_config.json`):

```json
{
  "mcpServers": {
    "steam-qa": {
      "command": "C:\\Users\\Nathan\\AppData\\Local\\Microsoft\\WinGet\\Links\\uv.exe",
      "args": [
        "--directory",
        "C:\\Users\\Nathan\\repos\\AgentLANComm",
        "run",
        "steam-qa-mcp"
      ]
    }
  }
}
```

**Claude Code**:

```powershell
claude mcp add --scope user --transport stdio steam-qa -- `
  "C:\Users\Nathan\AppData\Local\Microsoft\WinGet\Links\uv.exe" `
  --directory "C:\Users\Nathan\repos\AgentLANComm" `
  run steam-qa-mcp
```

Restart Antigravity or start a new Claude Code session to load the `steam-qa` tools.

---

## Part 3 — Verify Everything Works

Run these checks from `C:\Users\Nathan\repos\AgentLANComm` on the **Main PC**:

```powershell
# 1. Verify both nodes are reachable and see both Steam accounts
uv run steam-qa status

# 2. Export Hunted locally, push Hunted.exe + DLLs to the secondary PC, and launch both instances
uv run steam-qa deploy --build --restart

# 3. Capture a side-by-side screenshot of both PCs
uv run steam-qa capture --out test_both.jpg
```

If `steam-qa status` returns `steam_running: true` and distinct `active_user` Steam accounts on both `local` and `remote`, and `test_both.jpg` shows both **Hunted** windows, the pipeline is ready for agent-driven multiplayer QA.

---

## Troubleshooting

- **Remote connection times out**: Verify `uv run steam-qa node` is running on the secondary PC, Windows Firewall allows TCP `7777` on the active network profile, and both PCs are on the same LAN/VPN.
- **`401` / `403` Auth Error**: Confirm `--token` in `~/.steam-qa/controller.json` matches `auth_token` in the secondary PC's `~/.steam-qa/node.json`.
- **Steamworks fails to initialize (`SteamSvc` disconnected)**: Ensure Steam is logged in on both PCs, `steam_appid.txt` (`480`) exists next to `Hunted.exe` on both machines, and `steam_api64.dll` + `libgodotsteam.windows.template_debug.x86_64.dll` are present in `build/` (Godot copies GDExtension DLLs automatically on export; if any DLL is missing, add `& copy /Y *.dll build\` to `--build-command`).
- **Locked `.exe` during deploy**: `deploy_build` automatically calls `stop_game` on the target node first (`WM_CLOSE` + process-tree kill). If a stray `Hunted.exe` or `Hunted.console.exe` stays open, close it and retry `deploy_build`.
