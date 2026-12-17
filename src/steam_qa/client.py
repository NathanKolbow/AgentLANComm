"""Unified dual-node async controller for local + remote Steam QA nodes."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from pathlib import Path
from typing import Any
import httpx

from .capture import compose_side_by_side
from .config import ControllerConfig, GameProfile, NodeServerConfig, RemoteNodeTarget
from .models import (
    BuildResult,
    CaptureRequest,
    CaptureResult,
    FocusWindowRequest,
    InputSequenceRequest,
    InputSequenceResult,
    LaunchGameRequest,
    LaunchGameResult,
    LogReadRequest,
    LogReadResult,
    MoveResizeWindowRequest,
    NodeHealth,
    ProcessInfo,
    SteamStatus,
    StopGameRequest,
    StopGameResult,
    SyncManifestRequest,
    SyncManifestResponse,
    SyncResult,
    WindowInfo,
)
from .node_service import NodeService
from .sync import compute_directory_manifest, run_project_build


class DualNodeController:
    """Controls local and remote Steam QA nodes through one uniform async API."""

    def __init__(self, config: ControllerConfig) -> None:
        self.config = config
        self._local_services: dict[str, NodeService] = {}
        self._http_clients: dict[str, httpx.AsyncClient] = {}

        for name, target in config.nodes.items():
            if target.mode == "local":
                game = target.game_override or config.default_game
                node_cfg = NodeServerConfig(
                    node_name=name,
                    allow_arbitrary_paths=True,
                    game=game,
                )
                self._local_services[name] = NodeService(node_cfg)

    async def close(self) -> None:
        for client in self._http_clients.values():
            await client.aclose()
        self._http_clients.clear()

    def node_names(self) -> list[str]:
        return list(self.config.nodes.keys())

    def _get_target(self, node: str) -> RemoteNodeTarget:
        if node not in self.config.nodes:
            available = ", ".join(self.config.nodes.keys()) or "(none)"
            raise KeyError(f"Unknown node {node!r}. Configured nodes: {available}")
        return self.config.nodes[node]

    def _get_http(self, node: str) -> httpx.AsyncClient:
        target = self._get_target(node)
        if not target.url:
            raise ValueError(f"HTTP node {node!r} is missing 'url'")
        if node not in self._http_clients:
            headers: dict[str, str] = {}
            if target.auth_token:
                headers["Authorization"] = f"Bearer {target.auth_token}"
            self._http_clients[node] = httpx.AsyncClient(
                base_url=target.url.rstrip("/"),
                headers=headers,
                timeout=httpx.Timeout(target.timeout_seconds, connect=10.0),
            )
        return self._http_clients[node]

    def _game_for(self, node: str) -> GameProfile:
        target = self._get_target(node)
        return target.game_override or self.config.default_game

    async def health(self, node: str) -> NodeHealth:
        if node in self._local_services:
            return await asyncio.to_thread(self._local_services[node].health)
        resp = await self._get_http(node).get("/health")
        resp.raise_for_status()
        return NodeHealth.model_validate(resp.json())

    async def list_windows(
        self,
        node: str,
        *,
        title_contains: str | None = None,
        process_name: str | None = None,
        include_untitled: bool = False,
    ) -> list[WindowInfo]:
        if node in self._local_services:
            return await asyncio.to_thread(
                self._local_services[node].list_windows,
                title_contains=title_contains,
                process_name=process_name,
                include_untitled=include_untitled,
            )
        params: dict[str, Any] = {"include_untitled": include_untitled}
        if title_contains:
            params["title_contains"] = title_contains
        if process_name:
            params["process_name"] = process_name
        resp = await self._get_http(node).get("/windows", params=params)
        resp.raise_for_status()
        return [WindowInfo.model_validate(w) for w in resp.json()]

    async def focus_window(self, node: str, req: FocusWindowRequest) -> WindowInfo | None:
        if node in self._local_services:
            return await asyncio.to_thread(self._local_services[node].focus_window, req)
        resp = await self._get_http(node).post("/windows/focus", json=req.model_dump())
        resp.raise_for_status()
        data = resp.json()
        return WindowInfo.model_validate(data) if data else None

    async def move_resize_window(self, node: str, req: MoveResizeWindowRequest) -> WindowInfo | None:
        if node in self._local_services:
            return await asyncio.to_thread(self._local_services[node].move_resize_window, req)
        resp = await self._get_http(node).post("/windows/move_resize", json=req.model_dump())
        resp.raise_for_status()
        data = resp.json()
        return WindowInfo.model_validate(data) if data else None

    async def list_processes(self, node: str, names: list[str] | None = None) -> list[ProcessInfo]:
        if node in self._local_services:
            return await asyncio.to_thread(self._local_services[node].list_processes, names)
        params = {"names": ",".join(names)} if names else {}
        resp = await self._get_http(node).get("/processes", params=params)
        resp.raise_for_status()
        return [ProcessInfo.model_validate(p) for p in resp.json()]

    async def capture(self, node: str, req: CaptureRequest) -> CaptureResult:
        if node in self._local_services:
            return await asyncio.to_thread(self._local_services[node].capture, req)
        resp = await self._get_http(node).post("/capture", json=req.model_dump())
        resp.raise_for_status()
        return CaptureResult.model_validate(resp.json())

    async def capture_many(
        self,
        nodes: list[str] | None = None,
        req: CaptureRequest | None = None,
        *,
        compose: bool = True,
    ) -> tuple[dict[str, CaptureResult], tuple[bytes, int, int] | None]:
        target_nodes = nodes or self.node_names()
        base_req = req or CaptureRequest()
        tasks = [self.capture(n, base_req) for n in target_nodes]
        results_list = await asyncio.gather(*tasks, return_exceptions=True)

        results: dict[str, CaptureResult] = {}
        panels: list[tuple[str, bytes]] = []
        for n, res in zip(target_nodes, results_list):
            if isinstance(res, Exception):
                results[n] = CaptureResult(
                    ok=False,
                    width=0,
                    height=0,
                    format=base_req.format,
                    image_base64="",
                    timestamp=time.time(),
                    message=f"Capture error: {res}",
                )
            else:
                results[n] = res
                if res.ok and res.image_base64:
                    panels.append((f"{n.upper()}", base64.b64decode(res.image_base64)))

        composite = None
        if compose and len(panels) >= 2:
            composite = await asyncio.to_thread(
                compose_side_by_side,
                panels,
                fmt=base_req.format,
                quality=base_req.quality,
            )
        return results, composite

    async def send_input(self, node: str, req: InputSequenceRequest) -> InputSequenceResult:
        if node in self._local_services:
            return await asyncio.to_thread(self._local_services[node].send_input, req)
        resp = await self._get_http(node).post("/input", json=req.model_dump())
        resp.raise_for_status()
        return InputSequenceResult.model_validate(resp.json())

    async def steam_status(self, node: str) -> SteamStatus:
        if node in self._local_services:
            return await asyncio.to_thread(self._local_services[node].steam_status)
        resp = await self._get_http(node).get("/steam/status")
        resp.raise_for_status()
        return SteamStatus.model_validate(resp.json())

    async def open_steam_uri(self, node: str, uri: str) -> dict[str, Any]:
        if node in self._local_services:
            ok, msg = await asyncio.to_thread(self._local_services[node].open_steam_uri, uri)
            return {"ok": ok, "message": msg}
        resp = await self._get_http(node).post("/steam/uri", json={"uri": uri})
        resp.raise_for_status()
        return resp.json()

    async def start_game(self, node: str, req: LaunchGameRequest | None = None) -> LaunchGameResult:
        game = self._game_for(node)
        eff_req = req or LaunchGameRequest(
            mode=game.launch_mode,  # type: ignore[arg-type]
            app_id=game.app_id,
            executable=game.executable,
            args=list(game.default_args),
            working_dir=game.working_dir,
            wait_for_window=game.window_title_contains,
        )
        if node in self._local_services:
            return await asyncio.to_thread(self._local_services[node].launch_game, eff_req)
        resp = await self._get_http(node).post("/game/start", json=eff_req.model_dump())
        resp.raise_for_status()
        return LaunchGameResult.model_validate(resp.json())

    async def stop_game(self, node: str, req: StopGameRequest | None = None) -> StopGameResult:
        game = self._game_for(node)
        eff_req = req or StopGameRequest(
            process_names=list(game.process_names),
            window_title=game.window_title_contains,
        )
        if node in self._local_services:
            return await asyncio.to_thread(self._local_services[node].stop_game, eff_req)
        resp = await self._get_http(node).post("/game/stop", json=eff_req.model_dump())
        resp.raise_for_status()
        return StopGameResult.model_validate(resp.json())

    async def read_logs(self, node: str, req: LogReadRequest | None = None) -> LogReadResult:
        eff_req = req or LogReadRequest()
        if node in self._local_services:
            return await asyncio.to_thread(self._local_services[node].read_logs, eff_req)
        resp = await self._get_http(node).post("/logs/read", json=eff_req.model_dump())
        resp.raise_for_status()
        return LogReadResult.model_validate(resp.json())

    async def build_project(
        self,
        *,
        command: str | None = None,
        working_dir: str | None = None,
        timeout_seconds: float | None = None,
        stop_local_game_first: bool = True,
    ) -> BuildResult:
        """Build the multiplayer game project on the main computer."""
        cmd = command or self.config.build.command
        cwd = working_dir or self.config.build.working_dir
        if not cmd:
            return BuildResult(
                ok=False,
                command="",
                working_dir=cwd or "",
                exit_code=-1,
                duration_seconds=0.0,
                message="No build.command configured in controller config and none provided",
            )
        if not cwd:
            return BuildResult(
                ok=False,
                command=cmd,
                working_dir="",
                exit_code=-1,
                duration_seconds=0.0,
                message="No build.working_dir configured in controller config and none provided",
            )

        if stop_local_game_first and "local" in self.config.nodes:
            await self.stop_game("local")

        logs_dir = Path(self.config.qa_artifacts_dir) / "build_logs"
        return await asyncio.to_thread(
            run_project_build,
            command=cmd,
            working_dir=cwd,
            timeout_seconds=timeout_seconds or self.config.build.timeout_seconds,
            env_overrides=self.config.build.env,
            logs_dir=logs_dir,
        )

    async def _remote_manifest(self, node: str, target_dir: str | None) -> SyncManifestResponse:
        if node in self._local_services:
            return await asyncio.to_thread(
                self._local_services[node].sync_manifest,
                SyncManifestRequest(target_dir=target_dir),
            )
        resp = await self._get_http(node).post(
            "/sync/manifest",
            json=SyncManifestRequest(target_dir=target_dir).model_dump(),
        )
        resp.raise_for_status()
        return SyncManifestResponse.model_validate(resp.json())

    async def deploy_build(
        self,
        target_node: str,
        *,
        source_dir: str | None = None,
        target_dir: str | None = None,
        prune: bool = False,
        stop_game_first: bool = True,
    ) -> SyncResult:
        """Delta-sync built game executable and assets to a target node by SHA-256."""
        src_str = source_dir or self.config.build.output_dir or self.config.default_game.build_dir
        if not src_str:
            return SyncResult(
                ok=False,
                source_dir="",
                target_node=target_node,
                target_dir=target_dir or "",
                message="No source_dir, build.output_dir, or default_game.build_dir configured",
            )
        src_path = Path(src_str).resolve()
        if not src_path.is_dir():
            return SyncResult(
                ok=False,
                source_dir=str(src_path),
                target_node=target_node,
                target_dir=target_dir or "",
                message=f"Source build directory does not exist: {src_path}",
            )

        started = time.perf_counter()
        if stop_game_first:
            await self.stop_game(target_node)

        local_files = await asyncio.to_thread(
            compute_directory_manifest,
            src_path,
            self.config.build.exclude_globs,
        )
        remote_manifest = await self._remote_manifest(target_node, target_dir)
        remote_map = {f.rel_path: f for f in remote_manifest.files}
        local_map = {f.rel_path: f for f in local_files}

        to_upload = [
            f for f in local_files
            if f.rel_path not in remote_map
            or remote_map[f.rel_path].sha256 != f.sha256
            or remote_map[f.rel_path].size != f.size
        ]
        skipped = len(local_files) - len(to_upload)

        uploaded: list[str] = []
        bytes_sent = 0
        for digest in to_upload:
            file_path = src_path / digest.rel_path
            raw = await asyncio.to_thread(file_path.read_bytes)
            if target_node in self._local_services:
                await asyncio.to_thread(
                    self._local_services[target_node].write_sync_file,
                    digest.rel_path,
                    raw,
                    remote_manifest.target_dir,
                )
            else:
                client = self._get_http(target_node)
                resp = await client.post(
                    "/sync/upload",
                    data={"rel_path": digest.rel_path, "target_dir": remote_manifest.target_dir},
                    files={"file": (file_path.name, raw, "application/octet-stream")},
                )
                resp.raise_for_status()
            uploaded.append(digest.rel_path)
            bytes_sent += len(raw)

        deleted: list[str] = []
        if prune:
            stale = [rel for rel in remote_map if rel not in local_map]
            if stale:
                if target_node in self._local_services:
                    deleted = await asyncio.to_thread(
                        self._local_services[target_node].delete_sync_files,
                        stale,
                        remote_manifest.target_dir,
                    )
                else:
                    resp = await self._get_http(target_node).post(
                        "/sync/delete",
                        json={"rel_paths": stale, "target_dir": remote_manifest.target_dir},
                    )
                    resp.raise_for_status()
                    deleted = resp.json().get("deleted", [])

        duration = round(time.perf_counter() - started, 2)
        return SyncResult(
            ok=True,
            source_dir=str(src_path),
            target_node=target_node,
            target_dir=remote_manifest.target_dir,
            uploaded_files=uploaded,
            skipped_files=skipped,
            deleted_files=deleted,
            bytes_transferred=bytes_sent,
            duration_seconds=duration,
            message=(
                f"Synced {len(uploaded)} file(s) ({bytes_sent} bytes), "
                f"skipped {skipped} unchanged, deleted {len(deleted)} in {duration}s"
            ),
        )

    async def build_and_deploy(
        self,
        target_node: str,
        *,
        command: str | None = None,
        working_dir: str | None = None,
        source_dir: str | None = None,
        target_dir: str | None = None,
        prune: bool = False,
        restart_after: bool = False,
        nodes_to_restart: list[str] | None = None,
    ) -> dict[str, Any]:
        """Stop games -> build locally -> deploy updated files to remote -> optionally relaunch."""
        build_res = await self.build_project(
            command=command,
            working_dir=working_dir,
            stop_local_game_first=True,
        )
        if not build_res.ok:
            return {
                "ok": False,
                "stage": "build",
                "build": build_res.model_dump(),
                "deploy": None,
                "restarted": None,
            }

        sync_res = await self.deploy_build(
            target_node,
            source_dir=source_dir,
            target_dir=target_dir,
            prune=prune,
            stop_game_first=True,
        )
        restarted: dict[str, Any] | None = None
        if sync_res.ok and restart_after:
            targets = nodes_to_restart or self.node_names()
            launch_results = await asyncio.gather(
                *(self.start_game(n) for n in targets),
                return_exceptions=True,
            )
            restarted = {
                n: (str(r) if isinstance(r, Exception) else r.model_dump())
                for n, r in zip(targets, launch_results)
            }

        return {
            "ok": sync_res.ok,
            "stage": "complete" if sync_res.ok else "deploy",
            "build": build_res.model_dump(),
            "deploy": sync_res.model_dump(),
            "restarted": restarted,
        }

    async def save_qa_snapshot(self, label: str = "qa_snapshot", nodes: list[str] | None = None) -> dict[str, Any]:
        """Save screenshots, Steam status, windows, and log tails from all nodes to disk."""
        target_nodes = nodes or self.node_names()
        ts = time.strftime("%Y%m%d_%H%M%S")
        safe_label = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in label)
        out_dir = Path(self.config.qa_artifacts_dir) / f"{ts}_{safe_label}"
        out_dir.mkdir(parents=True, exist_ok=True)

        captures, composite = await self.capture_many(
            target_nodes,
            CaptureRequest(target="screen", format="png", max_width=1920, max_height=1080),
            compose=True,
        )
        saved_files: list[str] = []
        for n, cap in captures.items():
            if cap.ok and cap.image_base64:
                img_path = out_dir / f"{n}_screen.png"
                img_path.write_bytes(base64.b64decode(cap.image_base64))
                saved_files.append(str(img_path))

        if composite is not None:
            comp_bytes, _, _ = composite
            comp_path = out_dir / "combined_side_by_side.png"
            comp_path.write_bytes(comp_bytes)
            saved_files.append(str(comp_path))

        summary: dict[str, Any] = {"nodes": {}}
        for n in target_nodes:
            node_info: dict[str, Any] = {}
            try:
                node_info["steam_status"] = (await self.steam_status(n)).model_dump()
            except Exception as exc:
                node_info["steam_status_error"] = str(exc)
            try:
                node_info["windows"] = [w.model_dump() for w in await self.list_windows(n)]
            except Exception as exc:
                node_info["windows_error"] = str(exc)
            try:
                node_info["logs"] = (await self.read_logs(n, LogReadRequest(tail_lines=400))).model_dump()
            except Exception as exc:
                node_info["logs_error"] = str(exc)
            summary["nodes"][n] = node_info

        summary_path = out_dir / "report.json"
        summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        saved_files.append(str(summary_path))
        return {"ok": True, "artifact_dir": str(out_dir), "files": saved_files}
