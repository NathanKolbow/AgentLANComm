"""Command-line interface for initializing, running, and testing Steam QA Bridge."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sys
from pathlib import Path

from .client import DualNodeController
from .config import (
    BuildConfig,
    ControllerConfig,
    GameProfile,
    NodeServerConfig,
    RemoteNodeTarget,
    load_controller_config,
    save_controller_config,
    save_node_config,
)
from .models import CaptureRequest


def _cmd_init_node(args: argparse.Namespace) -> int:
    game = GameProfile(
        name=args.game_name,
        app_id=args.app_id,
        executable=args.executable,
        launch_mode=args.launch_mode,
        process_names=args.process_name or [],
        window_title_contains=args.window_title,
        log_paths=args.log_path or [],
        build_dir=args.build_dir,
    )
    cfg = NodeServerConfig(
        node_name=args.name,
        host=args.host,
        port=args.port,
        allow_remote_sync=not args.disable_sync,
        allow_arbitrary_paths=args.allow_arbitrary_paths,
        game=game,
    )
    if args.token:
        cfg.auth_token = args.token
    saved = save_node_config(cfg, args.config)
    print(f"Saved node config to: {saved}")
    print(f"Auth token: {cfg.auth_token}")
    print("\nStart this remote node with:")
    print(f"  steam-qa node --config \"{saved}\"")
    print("\nOn your main computer, pair it with:")
    print(
        f"  steam-qa init-controller --remote-url http://<THIS_PC_IP>:{cfg.port} "
        f"--token \"{cfg.auth_token}\" --game-name \"{game.name}\""
        + (f" --app-id {game.app_id}" if game.app_id else "")
    )
    return 0


def _cmd_init_controller(args: argparse.Namespace) -> int:
    game = GameProfile(
        name=args.game_name,
        app_id=args.app_id,
        executable=args.executable,
        launch_mode=args.launch_mode,
        process_names=args.process_name or [],
        window_title_contains=args.window_title,
        log_paths=args.log_path or [],
        build_dir=args.build_dir,
    )
    build = BuildConfig(
        command=args.build_command,
        working_dir=args.build_dir_src,
        output_dir=args.build_output_dir or args.build_dir,
    )
    nodes: dict[str, RemoteNodeTarget] = {
        "local": RemoteNodeTarget(name="local", mode="local"),
    }
    if args.remote_url:
        nodes[args.remote_name] = RemoteNodeTarget(
            name=args.remote_name,
            mode="http",
            url=args.remote_url,
            auth_token=args.token,
        )

    cfg = ControllerConfig(default_game=game, build=build, nodes=nodes)
    saved = save_controller_config(cfg, args.config)
    print(f"Saved controller config to: {saved}")

    mcp_snippet = {
        "mcpServers": {
            "steam-qa": {
                "command": sys.executable,
                "args": ["-m", "steam_qa.mcp_server", "--config", str(saved)],
            }
        }
    }
    print("\nAntigravity ~/.gemini/config/mcp_config.json snippet:")
    print(json.dumps(mcp_snippet, indent=2))
    return 0


async def _run_async(args: argparse.Namespace) -> int:
    cfg = load_controller_config(args.config)
    ctrl = DualNodeController(cfg)
    try:
        if args.command == "status":
            out = {}
            for name in ctrl.node_names():
                entry = {}
                try:
                    entry["health"] = (await ctrl.health(name)).model_dump()
                except Exception as exc:
                    entry["health_error"] = str(exc)
                try:
                    entry["steam"] = (await ctrl.steam_status(name)).model_dump()
                except Exception as exc:
                    entry["steam_error"] = str(exc)
                out[name] = entry
            print(json.dumps(out, indent=2))
            return 0

        if args.command == "capture":
            nodes = [args.node] if args.node else ctrl.node_names()
            req = CaptureRequest(
                target="window" if args.window else "screen",
                title_contains=args.window,
                format="png" if args.out.lower().endswith(".png") else "jpeg",
            )
            results, composite = await ctrl.capture_many(nodes, req, compose=(len(nodes) > 1))
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            if composite is not None:
                comp_bytes, w, h = composite
                out_path.write_bytes(comp_bytes)
                print(f"Saved side-by-side capture ({w}x{h}) to {out_path}")
                return 0
            for n, res in results.items():
                if res.ok and res.image_base64:
                    out_path.write_bytes(base64.b64decode(res.image_base64))
                    print(f"Saved {n} capture ({res.width}x{res.height}) to {out_path}")
                    return 0
            print(json.dumps({n: r.model_dump() for n, r in results.items()}, indent=2))
            return 1

        if args.command == "start":
            targets = [args.node] if args.node else ctrl.node_names()
            res = await asyncio.gather(*(ctrl.start_game(n) for n in targets))
            print(json.dumps({n: r.model_dump() for n, r in zip(targets, res)}, indent=2))
            return 0

        if args.command == "stop":
            targets = [args.node] if args.node else ctrl.node_names()
            res = await asyncio.gather(*(ctrl.stop_game(n) for n in targets))
            print(json.dumps({n: r.model_dump() for n, r in zip(targets, res)}, indent=2))
            return 0

        if args.command == "build":
            res = await ctrl.build_project(command=args.build_cmd, working_dir=args.cwd)
            print(json.dumps(res.model_dump(), indent=2))
            return 0 if res.ok else 1

        if args.command == "deploy":
            if args.build:
                res = await ctrl.build_and_deploy(
                    args.node,
                    source_dir=args.source_dir,
                    target_dir=args.target_dir,
                    prune=args.prune,
                    restart_after=args.restart,
                )
                print(json.dumps(res, indent=2))
                return 0 if res.get("ok") else 1
            res = await ctrl.deploy_build(
                args.node,
                source_dir=args.source_dir,
                target_dir=args.target_dir,
                prune=args.prune,
            )
            print(json.dumps(res.model_dump(), indent=2))
            return 0 if res.ok else 1

        if args.command == "snapshot":
            res = await ctrl.save_qa_snapshot(label=args.label)
            print(json.dumps(res, indent=2))
            return 0

        return 1
    finally:
        await ctrl.close()


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="Path to config JSON")

    parser = argparse.ArgumentParser(prog="steam-qa", description="Steam Dual-Node QA Bridge CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_in = sub.add_parser("init-node", parents=[common], help="Create configuration for the secondary QA PC")
    p_in.add_argument("--name", default="remote")
    p_in.add_argument("--host", default="0.0.0.0")
    p_in.add_argument("--port", type=int, default=7777)
    p_in.add_argument("--token", help="Explicit auth token (auto-generated if omitted)")
    p_in.add_argument("--game-name", default="MySteamGame")
    p_in.add_argument("--app-id", type=int)
    p_in.add_argument("--executable")
    p_in.add_argument("--launch-mode", default="steam_uri", choices=["steam_uri", "steam_applaunch", "executable"])
    p_in.add_argument("--process-name", action="append")
    p_in.add_argument("--window-title")
    p_in.add_argument("--log-path", action="append")
    p_in.add_argument("--build-dir", help="Directory where synced builds are stored on this PC")
    p_in.add_argument("--disable-sync", action="store_true")
    p_in.add_argument("--allow-arbitrary-paths", action="store_true")

    p_ic = sub.add_parser("init-controller", parents=[common], help="Create controller config on the main PC")
    p_ic.add_argument("--remote-name", default="remote")
    p_ic.add_argument("--remote-url", help="Base URL of remote node, e.g. http://192.168.1.50:7777")
    p_ic.add_argument("--token", help="Auth token from remote node")
    p_ic.add_argument("--game-name", default="MySteamGame")
    p_ic.add_argument("--app-id", type=int)
    p_ic.add_argument("--executable")
    p_ic.add_argument("--launch-mode", default="steam_uri", choices=["steam_uri", "steam_applaunch", "executable"])
    p_ic.add_argument("--process-name", action="append")
    p_ic.add_argument("--window-title")
    p_ic.add_argument("--log-path", action="append")
    p_ic.add_argument("--build-dir", help="Local game build directory")
    p_ic.add_argument("--build-command", help="Command to compile/package the game locally")
    p_ic.add_argument("--build-dir-src", help="Working directory for the build command")
    p_ic.add_argument("--build-output-dir", help="Output directory containing compiled executable & assets")

    p_node = sub.add_parser("node", parents=[common], help="Run the remote node HTTP daemon")
    p_node.add_argument("--host")
    p_node.add_argument("--port", type=int)

    sub.add_parser("mcp", parents=[common], help="Run the MCP server over stdio")
    sub.add_parser("status", parents=[common], help="Inspect health, Steam status, and game state on all nodes")

    p_cap = sub.add_parser("capture", parents=[common], help="Capture screen or window from one or both nodes")
    p_cap.add_argument("--node", help="Specific node (omit to capture side-by-side from all)")
    p_cap.add_argument("--window", help="Window title substring to capture")
    p_cap.add_argument("--out", default="qa_capture.jpg")

    p_start = sub.add_parser("start", parents=[common], help="Launch game on one or all nodes")
    p_start.add_argument("--node")

    p_stop = sub.add_parser("stop", parents=[common], help="Stop game on one or all nodes")
    p_stop.add_argument("--node")

    p_build = sub.add_parser("build", parents=[common], help="Run the local project build command")
    p_build.add_argument("--cmd", dest="build_cmd")
    p_build.add_argument("--cwd")

    p_dep = sub.add_parser("deploy", parents=[common], help="Sync built executable/assets to the remote node")
    p_dep.add_argument("--node", default="remote")
    p_dep.add_argument("--source-dir")
    p_dep.add_argument("--target-dir")
    p_dep.add_argument("--prune", action="store_true")
    p_dep.add_argument("--build", action="store_true", help="Run local build before deploying")
    p_dep.add_argument("--restart", action="store_true", help="Relaunch games on both nodes after deploy")

    p_snap = sub.add_parser("snapshot", parents=[common], help="Save screenshots + logs + state from both nodes")
    p_snap.add_argument("--label", default="qa_bug")

    args = parser.parse_args(argv)

    if args.command == "init-node":
        return _cmd_init_node(args)
    if args.command == "init-controller":
        return _cmd_init_controller(args)
    if args.command == "node":
        from .node_server import main as node_main

        node_argv: list[str] = []
        if args.config:
            node_argv.extend(["--config", args.config])
        if args.host:
            node_argv.extend(["--host", args.host])
        if args.port:
            node_argv.extend(["--port", str(args.port)])
        node_main(node_argv)
        return 0
    if args.command == "mcp":
        from .mcp_server import main as mcp_main

        mcp_argv = ["--config", args.config] if args.config else []
        mcp_main(mcp_argv)
        return 0

    return asyncio.run(_run_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
