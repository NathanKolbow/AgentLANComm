"""Shared Pydantic schemas for Steam QA Bridge."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class Rect(BaseModel):
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)


class WindowInfo(BaseModel):
    hwnd: int
    title: str
    pid: int
    process_name: str
    rect: Rect
    is_visible: bool
    is_minimized: bool
    is_foreground: bool


class ProcessInfo(BaseModel):
    pid: int
    name: str
    exe: str | None = None
    cmdline: list[str] = Field(default_factory=list)
    memory_mb: float = 0.0
    create_time: float = 0.0


class SteamAccountInfo(BaseModel):
    steam_id_32: int | None = None
    steam_id_64: str | None = None
    account_name: str | None = None
    persona_name: str | None = None


class SteamStatus(BaseModel):
    steam_running: bool
    steam_pid: int | None = None
    steam_path: str | None = None
    active_user: SteamAccountInfo | None = None
    game_running: bool = False
    game_processes: list[ProcessInfo] = Field(default_factory=list)
    game_windows: list[WindowInfo] = Field(default_factory=list)


class LaunchGameRequest(BaseModel):
    mode: Literal["steam_uri", "steam_applaunch", "executable"] = "steam_uri"
    app_id: int | None = None
    executable: str | None = None
    args: list[str] = Field(default_factory=list)
    working_dir: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    wait_for_window: str | None = None
    timeout_seconds: float = 20.0
    capture_stdio: bool = True


class LaunchGameResult(BaseModel):
    ok: bool
    mode: str
    pid: int | None = None
    log_file: str | None = None
    detected_windows: list[WindowInfo] = Field(default_factory=list)
    message: str = ""


class StopGameRequest(BaseModel):
    process_names: list[str] = Field(default_factory=list)
    window_title: str | None = None
    graceful_timeout: float = 5.0
    force: bool = True


class StopGameResult(BaseModel):
    ok: bool
    stopped_pids: list[int] = Field(default_factory=list)
    message: str = ""


class FocusWindowRequest(BaseModel):
    hwnd: int | None = None
    title_contains: str | None = None
    process_name: str | None = None
    restore_if_minimized: bool = True


class MoveResizeWindowRequest(BaseModel):
    hwnd: int | None = None
    title_contains: str | None = None
    process_name: str | None = None
    x: int
    y: int
    width: int
    height: int


class CaptureRequest(BaseModel):
    target: Literal["screen", "window"] = "screen"
    monitor: int = 1
    hwnd: int | None = None
    title_contains: str | None = None
    process_name: str | None = None
    focus_before_capture: bool = False
    max_width: int = 1600
    max_height: int = 900
    format: Literal["jpeg", "png"] = "jpeg"
    quality: int = 80
    use_print_window_fallback: bool = True


class CaptureResult(BaseModel):
    ok: bool
    width: int
    height: int
    format: str
    image_base64: str
    window: WindowInfo | None = None
    timestamp: float
    message: str = ""


class InputAction(BaseModel):
    type: Literal[
        "key_press",
        "key_down",
        "key_up",
        "key_hold",
        "hotkey",
        "type_text",
        "mouse_move",
        "mouse_move_rel",
        "mouse_click",
        "mouse_down",
        "mouse_up",
        "mouse_scroll",
        "mouse_drag",
        "sleep",
    ]
    key: str | None = None
    keys: list[str] = Field(default_factory=list)
    text: str | None = None
    duration: float = 0.08
    x: int | None = None
    y: int | None = None
    end_x: int | None = None
    end_y: int | None = None
    dx: int = 0
    dy: int = 0
    button: Literal["left", "right", "middle", "x1", "x2"] = "left"
    clicks: int = 1
    delta: int = 0
    seconds: float = 0.1
    coordinate_space: Literal["window", "screen"] = "window"


class InputSequenceRequest(BaseModel):
    actions: list[InputAction]
    focus_window: FocusWindowRequest | None = None
    delay_between_actions: float = 0.02


class InputSequenceResult(BaseModel):
    ok: bool
    executed_count: int
    focused_window: WindowInfo | None = None
    message: str = ""


class LogReadRequest(BaseModel):
    path: str | None = None
    tail_lines: int = 200
    pattern: str | None = None
    case_sensitive: bool = False


class LogFileSnapshot(BaseModel):
    path: str
    size_bytes: int
    modified_time: float
    lines: list[str]
    matched_count: int | None = None


class LogReadResult(BaseModel):
    ok: bool
    files: list[LogFileSnapshot] = Field(default_factory=list)
    message: str = ""


class FileDigest(BaseModel):
    rel_path: str
    size: int
    sha256: str


class SyncManifestRequest(BaseModel):
    target_dir: str | None = None


class SyncManifestResponse(BaseModel):
    ok: bool
    target_dir: str
    files: list[FileDigest] = Field(default_factory=list)
    message: str = ""


class BuildResult(BaseModel):
    ok: bool
    command: str
    working_dir: str
    exit_code: int
    duration_seconds: float
    log_file: str | None = None
    output_tail: list[str] = Field(default_factory=list)
    message: str = ""


class SyncResult(BaseModel):
    ok: bool
    source_dir: str
    target_node: str
    target_dir: str
    uploaded_files: list[str] = Field(default_factory=list)
    skipped_files: int = 0
    deleted_files: list[str] = Field(default_factory=list)
    bytes_transferred: int = 0
    duration_seconds: float = 0.0
    message: str = ""


class NodeHealth(BaseModel):
    ok: bool
    node_name: str
    hostname: str
    platform: str
    version: str
    uptime_seconds: float
    screen_resolution: tuple[int, int] | None = None
    game_profile: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
