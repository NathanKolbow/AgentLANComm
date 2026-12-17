"""FastAPI HTTP daemon for running Steam QA Bridge on the secondary machine."""

from __future__ import annotations

import argparse
import asyncio
import hmac
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile, status
from pydantic import BaseModel
import uvicorn

from .config import NodeServerConfig, load_node_config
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
from .node_service import NodeService


class SteamUriRequest(BaseModel):
    uri: str


class SyncDeleteRequest(BaseModel):
    rel_paths: list[str]
    target_dir: str | None = None


def create_node_app(config: NodeServerConfig) -> FastAPI:
    service = NodeService(config)
    app = FastAPI(title=f"Steam QA Node ({config.node_name})", version="0.1.0")

    def verify_token(authorization: str | None = Header(default=None)) -> None:
        expected = config.auth_token
        if not expected:
            return
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing Bearer token",
            )
        provided = authorization[len("Bearer "):]
        if not hmac.compare_digest(provided, expected):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid auth token",
            )

    @app.get("/health", response_model=NodeHealth, dependencies=[Depends(verify_token)])
    async def health() -> NodeHealth:
        return await asyncio.to_thread(service.health)

    @app.get("/windows", response_model=list[WindowInfo], dependencies=[Depends(verify_token)])
    async def windows(
        title_contains: str | None = None,
        process_name: str | None = None,
        include_untitled: bool = False,
    ) -> list[WindowInfo]:
        return await asyncio.to_thread(
            service.list_windows,
            title_contains=title_contains,
            process_name=process_name,
            include_untitled=include_untitled,
        )

    @app.post("/windows/focus", response_model=WindowInfo | None, dependencies=[Depends(verify_token)])
    async def focus(req: FocusWindowRequest) -> WindowInfo | None:
        return await asyncio.to_thread(service.focus_window, req)

    @app.post("/windows/move_resize", response_model=WindowInfo | None, dependencies=[Depends(verify_token)])
    async def move_resize(req: MoveResizeWindowRequest) -> WindowInfo | None:
        return await asyncio.to_thread(service.move_resize_window, req)

    @app.get("/processes", response_model=list[ProcessInfo], dependencies=[Depends(verify_token)])
    async def processes(names: str | None = None) -> list[ProcessInfo]:
        name_list = [n.strip() for n in names.split(",") if n.strip()] if names else None
        return await asyncio.to_thread(service.list_processes, name_list)

    @app.post("/capture", response_model=CaptureResult, dependencies=[Depends(verify_token)])
    async def capture(req: CaptureRequest) -> CaptureResult:
        return await asyncio.to_thread(service.capture, req)

    @app.post("/input", response_model=InputSequenceResult, dependencies=[Depends(verify_token)])
    async def send_input(req: InputSequenceRequest) -> InputSequenceResult:
        try:
            return await asyncio.to_thread(service.send_input, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/steam/status", response_model=SteamStatus, dependencies=[Depends(verify_token)])
    async def steam_status() -> SteamStatus:
        return await asyncio.to_thread(service.steam_status)

    @app.post("/steam/uri", dependencies=[Depends(verify_token)])
    async def open_steam_uri(req: SteamUriRequest) -> dict[str, object]:
        ok, message = await asyncio.to_thread(service.open_steam_uri, req.uri)
        return {"ok": ok, "message": message}

    @app.post("/steam/ensure", dependencies=[Depends(verify_token)])
    async def ensure_steam() -> dict[str, object]:
        ok, message = await asyncio.to_thread(service.ensure_steam_running)
        return {"ok": ok, "message": message}

    @app.post("/game/start", response_model=LaunchGameResult, dependencies=[Depends(verify_token)])
    async def start_game(req: LaunchGameRequest) -> LaunchGameResult:
        return await asyncio.to_thread(service.launch_game, req)

    @app.post("/game/stop", response_model=StopGameResult, dependencies=[Depends(verify_token)])
    async def stop_game(req: StopGameRequest) -> StopGameResult:
        return await asyncio.to_thread(service.stop_game, req)

    @app.post("/logs/read", response_model=LogReadResult, dependencies=[Depends(verify_token)])
    async def read_logs(req: LogReadRequest) -> LogReadResult:
        return await asyncio.to_thread(service.read_logs, req)

    @app.post("/sync/manifest", response_model=SyncManifestResponse, dependencies=[Depends(verify_token)])
    async def sync_manifest(req: SyncManifestRequest) -> SyncManifestResponse:
        try:
            return await asyncio.to_thread(service.sync_manifest, req)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/sync/upload", dependencies=[Depends(verify_token)])
    async def sync_upload(
        rel_path: str = Form(...),
        target_dir: str | None = Form(default=None),
        file: UploadFile = File(...),
    ) -> dict[str, object]:
        try:
            data = await file.read()
            dest = await asyncio.to_thread(service.write_sync_file, rel_path, data, target_dir)
            return {"ok": True, "rel_path": rel_path, "dest": str(dest), "bytes": len(data)}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"Could not write {rel_path} (is the game still running and locking it?): {exc}",
            ) from exc

    @app.post("/sync/delete", dependencies=[Depends(verify_token)])
    async def sync_delete(req: SyncDeleteRequest) -> dict[str, object]:
        try:
            deleted = await asyncio.to_thread(service.delete_sync_files, req.rel_paths, req.target_dir)
            return {"ok": True, "deleted": deleted}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the Steam QA Node daemon")
    parser.add_argument("--config", help="Path to node config JSON")
    parser.add_argument("--host", help="Override bind host")
    parser.add_argument("--port", type=int, help="Override bind port")
    args = parser.parse_args(argv)

    cfg = load_node_config(args.config)
    host = args.host or cfg.host
    port = args.port or cfg.port
    app = create_node_app(cfg)
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
