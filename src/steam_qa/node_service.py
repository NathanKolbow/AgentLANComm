"""Core node service executing capture, input, Steam, log, and sync operations."""

from __future__ import annotations

import platform
import socket
import time
from pathlib import Path

from . import __version__
from .capture import capture_screen, get_primary_resolution
from .config import NodeServerConfig
from .models import (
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
    WindowInfo,
)
from .steam import SteamGameManager, list_matching_processes
from .sync import compute_directory_manifest, safe_resolve_under
from .win32_input import execute_input_sequence
from .win32_windows import focus_window, list_windows, move_resize_window


class NodeService:
    """Implements all QA node actions on the local machine."""

    def __init__(self, config: NodeServerConfig) -> None:
        self.config = config
        self.started_at = time.monotonic()
        self.steam = SteamGameManager(config.game, config.managed_logs_dir)

    def health(self) -> NodeHealth:
        return NodeHealth(
            ok=True,
            node_name=self.config.node_name,
            hostname=socket.gethostname(),
            platform=platform.platform(),
            version=__version__,
            uptime_seconds=round(time.monotonic() - self.started_at, 2),
            screen_resolution=get_primary_resolution(),
            game_profile=self.config.game.name,
            extra={
                "app_id": self.config.game.app_id,
                "build_dir": self.config.game.build_dir,
            },
        )

    def list_windows(
        self,
        *,
        title_contains: str | None = None,
        process_name: str | None = None,
        include_untitled: bool = False,
    ) -> list[WindowInfo]:
        return list_windows(
            include_untitled=include_untitled,
            title_contains=title_contains,
            process_name=process_name,
        )

    def focus_window(self, req: FocusWindowRequest) -> WindowInfo | None:
        return focus_window(
            hwnd=req.hwnd,
            title_contains=req.title_contains,
            process_name=req.process_name,
            restore_if_minimized=req.restore_if_minimized,
        )

    def move_resize_window(self, req: MoveResizeWindowRequest) -> WindowInfo | None:
        return move_resize_window(
            hwnd=req.hwnd,
            title_contains=req.title_contains,
            process_name=req.process_name,
            x=req.x,
            y=req.y,
            width=req.width,
            height=req.height,
        )

    def list_processes(self, names: list[str] | None = None) -> list[ProcessInfo]:
        return list_matching_processes(names)

    def capture(self, req: CaptureRequest) -> CaptureResult:
        return capture_screen(req)

    def send_input(self, req: InputSequenceRequest) -> InputSequenceResult:
        return execute_input_sequence(req)

    def steam_status(self) -> SteamStatus:
        return self.steam.get_steam_status()

    def open_steam_uri(self, uri: str) -> tuple[bool, str]:
        return self.steam.open_steam_uri(uri)

    def ensure_steam_running(self) -> tuple[bool, str]:
        return self.steam.ensure_steam_running()

    def launch_game(self, req: LaunchGameRequest) -> LaunchGameResult:
        return self.steam.launch_game(req)

    def stop_game(self, req: StopGameRequest) -> StopGameResult:
        return self.steam.stop_game(req)

    def read_logs(self, req: LogReadRequest) -> LogReadResult:
        return self.steam.read_logs(req, allow_arbitrary_paths=self.config.allow_arbitrary_paths)

    def resolve_sync_target_dir(self, requested_dir: str | None = None) -> Path:
        if not self.config.allow_remote_sync:
            raise PermissionError("Remote build sync is disabled on this node")
        if requested_dir:
            if not self.config.allow_arbitrary_paths:
                if not self.config.game.build_dir:
                    raise PermissionError("Node has no configured game.build_dir and arbitrary paths are disabled")
                allowed_base = Path(self.config.game.build_dir).resolve()
                req_resolved = Path(requested_dir).resolve()
                if req_resolved != allowed_base and allowed_base not in req_resolved.parents:
                    raise PermissionError(f"Requested target_dir {requested_dir!r} is outside configured build_dir")
                return req_resolved
            return Path(requested_dir).resolve()
        if not self.config.game.build_dir:
            raise ValueError("No target_dir provided and node game.build_dir is not configured")
        return Path(self.config.game.build_dir).resolve()

    def sync_manifest(self, req: SyncManifestRequest) -> SyncManifestResponse:
        target = self.resolve_sync_target_dir(req.target_dir)
        target.mkdir(parents=True, exist_ok=True)
        files = compute_directory_manifest(target)
        return SyncManifestResponse(
            ok=True,
            target_dir=str(target),
            files=files,
            message=f"Found {len(files)} file(s)",
        )

    def write_sync_file(self, rel_path: str, data: bytes, target_dir: str | None = None) -> Path:
        base = self.resolve_sync_target_dir(target_dir)
        base.mkdir(parents=True, exist_ok=True)
        dest = safe_resolve_under(base, rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.tmp_upload")
        tmp.write_bytes(data)
        tmp.replace(dest)
        return dest

    def delete_sync_files(self, rel_paths: list[str], target_dir: str | None = None) -> list[str]:
        base = self.resolve_sync_target_dir(target_dir)
        deleted: list[str] = []
        for rel in rel_paths:
            dest = safe_resolve_under(base, rel)
            if dest.is_file():
                dest.unlink()
                deleted.append(rel)
        return deleted
