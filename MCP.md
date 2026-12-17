# `steam-qa` MCP Server — Setup & Usage Guide

The `steam-qa` MCP server (`steam-qa-mcp`) exposes tools over stdio so AI agents (Claude Code, Antigravity, or any MCP-compatible client) can build your game, sync updated binaries to a secondary PC, inspect both Steam/game windows visually, send keyboard/mouse input to both players, and read logs across both machines.

---

## 1. Prerequisites

1. Clone and install dependencies in this repository on the **Main PC**:
   ```powershell
   cd C:\Users\Nathan\repos\AgentLANComm
   uv sync
   ```
2. Pair the **Main PC** with the **Secondary PC** (see [SETUP.md](SETUP.md) for the full Hunted runbook):
   ```powershell
   uv run steam-qa init-controller `
     --remote-url "http://<SECONDARY_PC_IP>:7777" `
     --token "<TOKEN_FROM_SECONDARY_PC>" `
     --game-name "YourGame" ...
   ```
   *(Even before pairing a remote node, `steam-qa-mcp` starts cleanly with the `"local"` node active.)*

---

## 2. Setting Up the MCP Server

Find the path to `uv.exe` on your machine (`where.exe uv`). On Windows with WinGet it is typically:
`C:\Users\Nathan\AppData\Local\Microsoft\WinGet\Links\uv.exe`

### Option A — Claude Code (CLI)

Register `steam-qa` at user scope (available in every repo, including `~/repos/Hunted`):

```powershell
claude mcp add --scope user --transport stdio steam-qa -- `
  "C:\Users\Nathan\AppData\Local\Microsoft\WinGet\Links\uv.exe" `
  --directory "C:\Users\Nathan\repos\AgentLANComm" `
  run steam-qa-mcp
```

Verify registration:

```powershell
claude mcp get steam-qa
claude mcp list
```

To register for a single project only (creates `.mcp.json` in the current directory):

```powershell
claude mcp add --scope project --transport stdio steam-qa -- `
  "C:\Users\Nathan\AppData\Local\Microsoft\WinGet\Links\uv.exe" `
  --directory "C:\Users\Nathan\repos\AgentLANComm" `
  run steam-qa-mcp
```

### Option B — Antigravity

Edit `%USERPROFILE%\.gemini\config\mcp_config.json` and add `"steam-qa"` under `"mcpServers"`:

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

Restart Antigravity (or reload MCP servers) to load the 20 `steam-qa` tools.

### Option C — Custom Controller Config Path

By default `steam-qa-mcp` reads `%USERPROFILE%\.steam-qa\controller.json` (or `./steam-qa.controller.json`, or `STEAM_QA_CONTROLLER_CONFIG`). To point at a specific config file, pass `--config`:

```text
uv --directory C:\Users\Nathan\repos\AgentLANComm run steam-qa-mcp --config C:\path\to\controller.json
```

---

## 3. Verifying the Server Over Stdio

You can confirm `steam-qa-mcp` starts and advertises all 20 tools without launching an agent:

```powershell
python -c "import json,subprocess; p=subprocess.Popen([r'C:\Users\Nathan\AppData\Local\Microsoft\WinGet\Links\uv.exe','--directory',r'C:\Users\Nathan\repos\AgentLANComm','run','steam-qa-mcp'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True); p.stdin.write(json.dumps({'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2024-11-05','capabilities':{},'clientInfo':{'name':'check','version':'1.0'}}})+'\n'+json.dumps({'jsonrpc':'2.0','method':'notifications/initialized'})+'\n'+json.dumps({'jsonrpc':'2.0','id':2,'method':'tools/list','params':{}})+'\n'); p.stdin.flush(); p.stdin.close(); print(p.stdout.read())"
```

---

## 4. MCP Tool Reference & Usage

Every node-scoped tool takes `node` (`"local"` for the Main PC or `"remote"` for the Secondary PC, or whichever node names are configured in `controller.json`).

### Discovery & Status
- **`list_nodes()`** — Returns health, screen resolution, Steam running state, active Steam user (`steam_id_64`, `persona_name`), and running game processes/windows for every configured node.
- **`steam_status(node=None)`** — Checks Steam + game status for one node (or all nodes if `node` is omitted).
- **`list_windows(node, title_contains=None, process_name=None)`** — Lists visible windows with `hwnd`, `title`, `pid`, `process_name`, `rect`, `is_minimized`, and `is_foreground`.

### Seeing Both Screens (Vision)
- **`capture_both(nodes=None, target="screen", title_contains=None, process_name=None, side_by_side=True, max_width=1280, max_height=720, format="jpeg")`** — Captures both machines concurrently and returns a labeled side-by-side image (or individual images when `side_by_side=False`).
- **`capture_screen(node, target="screen", title_contains=None, process_name=None, focus_before_capture=False, monitor=1, max_width=1440, max_height=810, format="jpeg")`** — Captures one machine's full monitor or a specific Steam/game window (`target="window"`). Use `format="png"` when reading small text or lobby codes.

### Window Management & Game / Steam Lifecycle
- **`focus_window(node, title_contains=None, process_name=None, hwnd=None)`** — Restores a minimized window and brings it to the foreground.
- **`move_resize_window(node, x, y, width, height, title_contains=None, process_name=None, hwnd=None)`** — Repositions/resizes a window.
- **`open_steam_uri(node, uri)`** — Opens a `steam://` URI (e.g., `steam://open/friends` or `steam://joinlobby/<app_id>/<lobby_id>`).
- **`start_game(node, mode=None, app_id=None, executable=None, args=None, wait_for_window=None, timeout_seconds=20.0)`** — Launches the game using `steam_uri`, `steam_applaunch`, or `executable` mode.
- **`stop_game(node, graceful_timeout=5.0, force=True)`** — Sends `WM_CLOSE` to game windows, waits `graceful_timeout`, then force-kills remaining game process trees.
- **`restart_both_games(delay_after_stop=1.0)`** — Stops and relaunches the game on all configured nodes.

### Controlling Input (Keyboard & Mouse)
All input tools use Win32 `SendInput` with hardware scan codes (`KEYEVENTF_SCANCODE`), so DirectInput/RawInput/Godot/Unreal/Unity games receive input reliably.

- **`click_window(node, x, y, button="left", clicks=1, title_contains=None, process_name=None, coordinate_space="window")`** — Focuses the target window and clicks at `(x, y)` relative to the window's top-left corner (`"window"`) or absolute desktop (`"screen"`).
- **`hold_key(node, key, duration=0.5, title_contains=None, process_name=None)`** — Focuses the target window and holds a key (e.g., `"w"`, `"space"`, `"lshift"`) for `duration` seconds.
- **`type_text(node, text, submit_enter=False, title_contains=None, process_name=None)`** — Types Unicode text and optionally presses Enter.
- **`send_input(node, actions, focus_title=None, focus_process=None, delay_between_actions=0.02)`** — Executes an ordered list of input actions in one round-trip. Supported action `type`s:
  - `key_press`, `key_down`, `key_up`, `key_hold` (`key`, `duration`)
  - `hotkey` (`keys`: e.g. `["shift", "tab"]` to toggle Steam Overlay)
  - `type_text` (`text`)
  - `mouse_move` (`x`, `y`, `coordinate_space`), `mouse_move_rel` (`dx`, `dy` for 3D camera look)
  - `mouse_click`, `mouse_down`, `mouse_up` (`x`, `y`, `button`, `clicks`, `coordinate_space`)
  - `mouse_scroll` (`delta`)
  - `mouse_drag` (`x`, `y`, `end_x`, `end_y`, `button`, `duration`)
  - `sleep` (`seconds`)

Example `send_input` payload to walk forward, turn the 3D camera right, and jump:
```json
[
  {"type": "key_down", "key": "w"},
  {"type": "sleep", "seconds": 0.8},
  {"type": "mouse_move_rel", "dx": 220, "dy": 0},
  {"type": "key_press", "key": "space", "duration": 0.08},
  {"type": "sleep", "seconds": 0.4},
  {"type": "key_up", "key": "w"}
]
```

### Build, Sync & Debugging
- **`build_game(command=None, working_dir=None, stop_local_game_first=True)`** — Runs the local build command and returns `exit_code`, `duration_seconds`, `log_file`, and `output_tail`.
- **`deploy_build(target_node="remote", source_dir=None, target_dir=None, prune=False, stop_game_first=True)`** — Stops any running game on `target_node`, compares SHA-256 manifests, and uploads only modified/new files.
- **`build_and_deploy(target_node="remote", command=None, working_dir=None, source_dir=None, target_dir=None, prune=False, restart_after=True)`** — Full loop: stop local game -> build locally -> stop remote game -> delta-sync to remote -> optionally relaunch both machines.
- **`read_logs(node, path=None, tail_lines=150, pattern=None)`** — Tails or regex-searches configured game logs and managed stdout/stderr logs.
- **`save_qa_snapshot(label="qa_bug")`** — Saves both screenshots, side-by-side composite, Steam status, window list, and log tails into a timestamped folder under `~/.steam-qa/artifacts/`.
