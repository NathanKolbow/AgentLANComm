"""MCP server exposing dual-machine Steam QA, build, deploy, vision, and input tools."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from mcp.server.mcpserver import Context, Image, MCPServer

from .config import load_controller_config
from .client import DualNodeController
from .models import (
    CaptureRequest,
    FocusWindowRequest,
    InputAction,
    InputSequenceRequest,
    LaunchGameRequest,
    LogReadRequest,
    MoveResizeWindowRequest,
    StopGameRequest,
)


def create_mcp_server(config_path: str | None = None) -> MCPServer:
    cfg = load_controller_config(config_path)

    @asynccontextmanager
    async def lifespan(_app: MCPServer) -> AsyncIterator[dict[str, Any]]:
        controller = DualNodeController(cfg)
        try:
            yield {"controller": controller}
        finally:
            await controller.close()

    mcp = MCPServer(
        name="steam-qa-bridge",
        instructions=(
            "Controls two Windows computers running Steam and a multiplayer game for QA. "
            "Use capture_both / capture_screen to visually inspect both Steam and game windows, "
            "start_game / stop_game / open_steam_uri to control lifecycles, "
            "send_input / click_window / hold_key / type_text to play and accept Steam invites, "
            "read_logs to debug errors, and build_game / deploy_build / build_and_deploy to compile "
            "and push updated executables to the secondary machine."
        ),
        lifespan=lifespan,
    )

    def _ctrl(ctx: Context) -> DualNodeController:
        return ctx.request_context.lifespan_context["controller"]

    @mcp.tool()
    async def list_nodes(ctx: Context) -> str:
        """List all configured QA nodes (e.g. local, remote) with health and Steam status."""
        ctrl = _ctrl(ctx)
        out: dict[str, Any] = {}
        for name in ctrl.node_names():
            entry: dict[str, Any] = {}
            try:
                entry["health"] = (await ctrl.health(name)).model_dump()
            except Exception as exc:
                entry["health_error"] = str(exc)
            try:
                entry["steam"] = (await ctrl.steam_status(name)).model_dump()
            except Exception as exc:
                entry["steam_error"] = str(exc)
            out[name] = entry
        return json.dumps(out, indent=2)

    @mcp.tool()
    async def capture_screen(
        ctx: Context,
        node: str,
        target: str = "screen",
        title_contains: str | None = None,
        process_name: str | None = None,
        focus_before_capture: bool = False,
        monitor: int = 1,
        max_width: int = 1440,
        max_height: int = 810,
        format: str = "jpeg",
    ) -> list[Any]:
        """Capture a screenshot of a node's full screen or a specific Steam/game window."""
        ctrl = _ctrl(ctx)
        req = CaptureRequest(
            target="window" if target == "window" else "screen",
            monitor=monitor,
            title_contains=title_contains,
            process_name=process_name,
            focus_before_capture=focus_before_capture,
            max_width=max_width,
            max_height=max_height,
            format="png" if format.lower() == "png" else "jpeg",
        )
        res = await ctrl.capture(node, req)
        meta = res.model_dump(exclude={"image_base64"})
        if not res.ok or not res.image_base64:
            return [json.dumps(meta, indent=2)]
        raw = base64.b64decode(res.image_base64)
        return [
            json.dumps(meta, indent=2),
            Image(data=raw, format=res.format),
        ]

    @mcp.tool()
    async def capture_both(
        ctx: Context,
        nodes: list[str] | None = None,
        target: str = "screen",
        title_contains: str | None = None,
        process_name: str | None = None,
        side_by_side: bool = True,
        max_width: int = 1280,
        max_height: int = 720,
        format: str = "jpeg",
    ) -> list[Any]:
        """Capture screenshots from both machines simultaneously to compare Steam & game state."""
        ctrl = _ctrl(ctx)
        fmt = "png" if format.lower() == "png" else "jpeg"
        req = CaptureRequest(
            target="window" if target == "window" else "screen",
            title_contains=title_contains,
            process_name=process_name,
            max_width=max_width,
            max_height=max_height,
            format=fmt,
        )
        results, composite = await ctrl.capture_many(nodes, req, compose=side_by_side)
        summary = {n: r.model_dump(exclude={"image_base64"}) for n, r in results.items()}
        items: list[Any] = [json.dumps(summary, indent=2)]
        if side_by_side and composite is not None:
            comp_bytes, w, h = composite
            items.append(f"Side-by-side composite ({w}x{h})")
            items.append(Image(data=comp_bytes, format=fmt))
        else:
            for n, r in results.items():
                if r.ok and r.image_base64:
                    items.append(f"Node: {n}")
                    items.append(Image(data=base64.b64decode(r.image_base64), format=r.format))
        return items

    @mcp.tool()
    async def list_windows(
        ctx: Context,
        node: str,
        title_contains: str | None = None,
        process_name: str | None = None,
    ) -> str:
        """List visible windows on a node (titles, PIDs, process names, bounding rects)."""
        ctrl = _ctrl(ctx)
        wins = await ctrl.list_windows(
            node,
            title_contains=title_contains,
            process_name=process_name,
        )
        return json.dumps([w.model_dump() for w in wins], indent=2)

    @mcp.tool()
    async def focus_window(
        ctx: Context,
        node: str,
        title_contains: str | None = None,
        process_name: str | None = None,
        hwnd: int | None = None,
    ) -> str:
        """Restore and bring a window (game or Steam) to the foreground on a node."""
        ctrl = _ctrl(ctx)
        win = await ctrl.focus_window(
            node,
            FocusWindowRequest(hwnd=hwnd, title_contains=title_contains, process_name=process_name),
        )
        return json.dumps(win.model_dump() if win else None, indent=2)

    @mcp.tool()
    async def move_resize_window(
        ctx: Context,
        node: str,
        x: int,
        y: int,
        width: int,
        height: int,
        title_contains: str | None = None,
        process_name: str | None = None,
        hwnd: int | None = None,
    ) -> str:
        """Move and resize a window on a node."""
        ctrl = _ctrl(ctx)
        win = await ctrl.move_resize_window(
            node,
            MoveResizeWindowRequest(
                hwnd=hwnd,
                title_contains=title_contains,
                process_name=process_name,
                x=x,
                y=y,
                width=width,
                height=height,
            ),
        )
        return json.dumps(win.model_dump() if win else None, indent=2)

    @mcp.tool()
    async def steam_status(ctx: Context, node: str | None = None) -> str:
        """Check Steam running state, logged-in account, and game processes/windows."""
        ctrl = _ctrl(ctx)
        targets = [node] if node else ctrl.node_names()
        out = {}
        for n in targets:
            out[n] = (await ctrl.steam_status(n)).model_dump()
        return json.dumps(out, indent=2)

    @mcp.tool()
    async def open_steam_uri(ctx: Context, node: str, uri: str) -> str:
        """Open a steam:// URI on a node (e.g. steam://open/friends, steam://joinlobby/<appid>/<lobbyid>)."""
        ctrl = _ctrl(ctx)
        res = await ctrl.open_steam_uri(node, uri)
        return json.dumps(res, indent=2)

    @mcp.tool()
    async def start_game(
        ctx: Context,
        node: str,
        mode: str | None = None,
        app_id: int | None = None,
        executable: str | None = None,
        args: list[str] | None = None,
        wait_for_window: str | None = None,
        timeout_seconds: float = 20.0,
    ) -> str:
        """Start the game on a node (via steam_uri, steam_applaunch, or executable)."""
        ctrl = _ctrl(ctx)
        game = ctrl._game_for(node)
        req = LaunchGameRequest(
            mode=(mode or game.launch_mode),  # type: ignore[arg-type]
            app_id=app_id if app_id is not None else game.app_id,
            executable=executable or game.executable,
            args=args if args is not None else list(game.default_args),
            working_dir=game.working_dir,
            wait_for_window=wait_for_window or game.window_title_contains,
            timeout_seconds=timeout_seconds,
        )
        res = await ctrl.start_game(node, req)
        return json.dumps(res.model_dump(), indent=2)

    @mcp.tool()
    async def stop_game(
        ctx: Context,
        node: str,
        graceful_timeout: float = 5.0,
        force: bool = True,
    ) -> str:
        """Stop the running game on a node (graceful WM_CLOSE then process tree kill)."""
        ctrl = _ctrl(ctx)
        game = ctrl._game_for(node)
        res = await ctrl.stop_game(
            node,
            StopGameRequest(
                process_names=list(game.process_names),
                window_title=game.window_title_contains,
                graceful_timeout=graceful_timeout,
                force=force,
            ),
        )
        return json.dumps(res.model_dump(), indent=2)

    @mcp.tool()
    async def restart_both_games(ctx: Context, delay_after_stop: float = 1.0) -> str:
        """Stop the game on all configured nodes and launch fresh instances on all of them."""
        ctrl = _ctrl(ctx)
        nodes = ctrl.node_names()
        stop_res = await asyncio.gather(*(ctrl.stop_game(n) for n in nodes), return_exceptions=True)
        if delay_after_stop > 0:
            await asyncio.sleep(delay_after_stop)
        start_res = await asyncio.gather(*(ctrl.start_game(n) for n in nodes), return_exceptions=True)
        return json.dumps(
            {
                "stopped": {
                    n: (str(r) if isinstance(r, Exception) else r.model_dump())
                    for n, r in zip(nodes, stop_res)
                },
                "started": {
                    n: (str(r) if isinstance(r, Exception) else r.model_dump())
                    for n, r in zip(nodes, start_res)
                },
            },
            indent=2,
        )

    @mcp.tool()
    async def send_input(
        ctx: Context,
        node: str,
        actions: list[dict[str, Any]],
        focus_title: str | None = None,
        focus_process: str | None = None,
        delay_between_actions: float = 0.02,
    ) -> str:
        """Send a sequence of keyboard/mouse actions to a node (optionally focusing a window first)."""
        ctrl = _ctrl(ctx)
        focus_req = None
        if focus_title or focus_process:
            focus_req = FocusWindowRequest(title_contains=focus_title, process_name=focus_process)
        parsed = [InputAction.model_validate(a) for a in actions]
        res = await ctrl.send_input(
            node,
            InputSequenceRequest(
                actions=parsed,
                focus_window=focus_req,
                delay_between_actions=delay_between_actions,
            ),
        )
        return json.dumps(res.model_dump(), indent=2)

    @mcp.tool()
    async def click_window(
        ctx: Context,
        node: str,
        x: int,
        y: int,
        button: str = "left",
        clicks: int = 1,
        title_contains: str | None = None,
        process_name: str | None = None,
        coordinate_space: str = "window",
    ) -> str:
        """Focus a window and click at (x, y) in window-relative or screen coordinates."""
        ctrl = _ctrl(ctx)
        focus_req = None
        if title_contains or process_name:
            focus_req = FocusWindowRequest(title_contains=title_contains, process_name=process_name)
        res = await ctrl.send_input(
            node,
            InputSequenceRequest(
                focus_window=focus_req,
                actions=[
                    InputAction(
                        type="mouse_click",
                        x=x,
                        y=y,
                        button=button,  # type: ignore[arg-type]
                        clicks=clicks,
                        coordinate_space="screen" if coordinate_space == "screen" else "window",
                    )
                ],
            ),
        )
        return json.dumps(res.model_dump(), indent=2)

    @mcp.tool()
    async def hold_key(
        ctx: Context,
        node: str,
        key: str,
        duration: float = 0.5,
        title_contains: str | None = None,
        process_name: str | None = None,
    ) -> str:
        """Focus a window and hold a key for the given duration in seconds (e.g. 'w' for 1.5s)."""
        ctrl = _ctrl(ctx)
        focus_req = None
        if title_contains or process_name:
            focus_req = FocusWindowRequest(title_contains=title_contains, process_name=process_name)
        res = await ctrl.send_input(
            node,
            InputSequenceRequest(
                focus_window=focus_req,
                actions=[InputAction(type="key_hold", key=key, duration=duration)],
            ),
        )
        return json.dumps(res.model_dump(), indent=2)

    @mcp.tool()
    async def type_text(
        ctx: Context,
        node: str,
        text: str,
        submit_enter: bool = False,
        title_contains: str | None = None,
        process_name: str | None = None,
    ) -> str:
        """Focus a window and type Unicode text (optionally pressing Enter afterwards)."""
        ctrl = _ctrl(ctx)
        focus_req = None
        if title_contains or process_name:
            focus_req = FocusWindowRequest(title_contains=title_contains, process_name=process_name)
        actions = [InputAction(type="type_text", text=text)]
        if submit_enter:
            actions.append(InputAction(type="key_press", key="enter"))
        res = await ctrl.send_input(
            node,
            InputSequenceRequest(focus_window=focus_req, actions=actions),
        )
        return json.dumps(res.model_dump(), indent=2)

    @mcp.tool()
    async def read_logs(
        ctx: Context,
        node: str,
        path: str | None = None,
        tail_lines: int = 150,
        pattern: str | None = None,
    ) -> str:
        """Read or regex-search game/stdio logs on a node."""
        ctrl = _ctrl(ctx)
        res = await ctrl.read_logs(
            node,
            LogReadRequest(path=path, tail_lines=tail_lines, pattern=pattern),
        )
        return json.dumps(res.model_dump(), indent=2)

    @mcp.tool()
    async def build_game(
        ctx: Context,
        command: str | None = None,
        working_dir: str | None = None,
        stop_local_game_first: bool = True,
    ) -> str:
        """Build/compile the game project on the main computer and return exit code + build log tail."""
        ctrl = _ctrl(ctx)
        res = await ctrl.build_project(
            command=command,
            working_dir=working_dir,
            stop_local_game_first=stop_local_game_first,
        )
        return json.dumps(res.model_dump(), indent=2)

    @mcp.tool()
    async def deploy_build(
        ctx: Context,
        target_node: str = "remote",
        source_dir: str | None = None,
        target_dir: str | None = None,
        prune: bool = False,
        stop_game_first: bool = True,
    ) -> str:
        """Delta-sync updated executable and build files from main PC to the secondary node."""
        ctrl = _ctrl(ctx)
        res = await ctrl.deploy_build(
            target_node,
            source_dir=source_dir,
            target_dir=target_dir,
            prune=prune,
            stop_game_first=stop_game_first,
        )
        return json.dumps(res.model_dump(), indent=2)

    @mcp.tool()
    async def build_and_deploy(
        ctx: Context,
        target_node: str = "remote",
        command: str | None = None,
        working_dir: str | None = None,
        source_dir: str | None = None,
        target_dir: str | None = None,
        prune: bool = False,
        restart_after: bool = True,
    ) -> str:
        """Stop games -> build project locally -> push updated executable to secondary machine -> optionally relaunch both."""
        ctrl = _ctrl(ctx)
        res = await ctrl.build_and_deploy(
            target_node,
            command=command,
            working_dir=working_dir,
            source_dir=source_dir,
            target_dir=target_dir,
            prune=prune,
            restart_after=restart_after,
        )
        return json.dumps(res, indent=2)

    @mcp.tool()
    async def save_qa_snapshot(ctx: Context, label: str = "qa_bug") -> str:
        """Save screenshots, Steam status, window list, and logs from both nodes to an artifact folder."""
        ctrl = _ctrl(ctx)
        res = await ctrl.save_qa_snapshot(label=label)
        return json.dumps(res, indent=2)

    return mcp


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the Steam QA Bridge MCP server (stdio)")
    parser.add_argument("--config", help="Path to controller config JSON")
    args = parser.parse_args(argv)
    server = create_mcp_server(args.config)
    server.run()


if __name__ == "__main__":
    main()
