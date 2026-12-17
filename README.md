# Steam QA Bridge (`steam-qa-bridge`)

Dual-machine Steam multiplayer QA pipeline and **Model Context Protocol (MCP)** server so AI agents can **build**, **deploy**, **see**, **play**, **start/stop**, and **debug** your game across **two Windows PCs connected over real Steam networking**.

## Architecture

- **Main Computer (`local`)**: Runs your IDE/AI agent + `steam-qa-mcp` (MCP server) + `DualNodeController`.
  - Executes local builds (`build_game`), controls the local Steam + game instance directly, and talks to the secondary machine over authenticated HTTP.
- **Secondary Computer (`remote`)**: Runs `steam-qa node` (FastAPI HTTP daemon) logged into a second Steam account.
  - Receives delta-synced builds (`deploy_build` / `build_and_deploy`), captures screenshots of Steam & the game, sends hardware-scancode Win32 `SendInput` keyboard/mouse events, starts/stops the game via Steam or direct executable, and streams/searches log files.

## Features

- **See both screens simultaneously (`capture_both`, `capture_screen`)**: Captures full screen or specific Steam/game windows via `mss` + Win32 `PrintWindow` fallback, optionally returning a labeled side-by-side composite directly as an MCP image.
- **Steam & Game Lifecycle (`steam_status`, `open_steam_uri`, `start_game`, `stop_game`, `restart_both_games`)**:
  - Reads active Steam account (`steam_id_64`, `persona_name`) from Windows Registry + `loginusers.vdf`.
  - Launches via `steam://rungameid/<app_id>`, `steam.exe -applaunch <app_id>`, or direct executable (with `SteamAppId` env + stdout/stderr capture).
  - Opens Steam Friends or lobbies (`steam://open/friends`, `steam://joinlobby/<app_id>/<lobby_id>`).
  - Stops games cleanly (`WM_CLOSE` then process-tree kill).
- **Play & Navigate Menus (`send_input`, `click_window`, `hold_key`, `type_text`)**:
  - Uses Win32 `SendInput` with hardware scan codes (`KEYEVENTF_SCANCODE`), extended keys, relative mouse movement for 3D cameras, window-relative coordinates, and multi-step action macros.
- **Build & Deploy Pipeline (`build_game`, `deploy_build`, `build_and_deploy`)**:
  - Runs your project's build command locally, captures build logs, stops running game instances to avoid `.exe`/`.dll` file locks, and SHA-256 delta-syncs only changed files to the secondary computer.
- **Debug & Bug Artifacts (`read_logs`, `save_qa_snapshot`)**:
  - Tails and regex-searches engine/game/stdio logs across both machines, and exports full timestamped QA snapshots (both screenshots + side-by-side + Steam/window state + logs).

---

## Installation

On **both** Windows machines (Python 3.11+):

```powershell
cd C:\Users\Nathan\repos\AgentLANComm
uv sync
```

*(Or with pip: `pip install -e .`)*

---

## Setup Guide

### 1. Secondary Computer (`remote`)

1. Initialize the remote node config (creates a random Bearer auth token):

```powershell
uv run steam-qa init-node `
  --name remote `
  --port 7777 `
  --game-name "MyCoopGame" `
  --app-id 480 `
  --launch-mode executable `
  --executable "C:\SteamQA\MyCoopGame\MyCoopGame.exe" `
  --build-dir "C:\SteamQA\MyCoopGame" `
  --window-title "MyCoopGame" `
  --log-path "C:\SteamQA\MyCoopGame\Saved\Logs\*.log"
```

2. Allow TCP port `7777` on Windows Firewall (on your private LAN or Tailscale interface):

```powershell
New-NetFirewallRule -DisplayName "Steam QA Node 7777" -Direction Inbound -LocalPort 7777 -Protocol TCP -Action Allow -Profile Private
```

3. Start the node daemon:

```powershell
uv run steam-qa node
```

### 2. Main Computer (`local`)

1. Pair with the secondary machine (using the token printed by `init-node`):

```powershell
uv run steam-qa init-controller `
  --remote-url "http://192.168.1.50:7777" `
  --token "<TOKEN_FROM_REMOTE>" `
  --game-name "MyCoopGame" `
  --app-id 480 `
  --launch-mode executable `
  --executable "C:\Dev\MyCoopGame\Build\MyCoopGame.exe" `
  --build-dir "C:\Dev\MyCoopGame\Build" `
  --build-command "cmake --build build --config Release" `
  --build-dir-src "C:\Dev\MyCoopGame" `
  --build-output-dir "C:\Dev\MyCoopGame\Build" `
  --window-title "MyCoopGame"
```

2. Verify connectivity & Steam status on both machines:

```powershell
uv run steam-qa status
uv run steam-qa capture --out test_both.jpg
```

3. Register the MCP server (for both **Antigravity** and **Claude Code** — see [MCP.md](MCP.md) for full setup and tool usage):

**Antigravity** (`~/.gemini/config/mcp_config.json`):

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

See [SETUP.md](SETUP.md) for the Hunted-specific dual-PC setup runbook and [MCP.md](MCP.md) for the full MCP tool reference.

---

## Development & QA Loop Example

Once connected, an AI QA agent can:
1. Call `build_and_deploy(restart_after=True)` after editing game code — it compiles locally, stops the old game on both PCs, delta-uploads the updated `.exe` and assets to the remote PC, and launches both instances under their respective Steam accounts.
2. Call `capture_both()` to see both main menus side-by-side.
3. Click "Host Lobby" on `local` (`click_window(node="local", ...)`), read the lobby ID or Steam invite on `remote`, accept via `open_steam_uri` or `click_window(node="remote", ...)`.
4. Drive both players simultaneously (`hold_key`, `send_input`), capture screenshots (`capture_both`), and inspect logs (`read_logs`) for desyncs, disconnects, or errors.
5. Call `save_qa_snapshot(label="lobby_desync")` whenever a bug reproduces.
