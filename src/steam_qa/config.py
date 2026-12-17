"""Configuration loading and saving for Steam QA Bridge."""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from pydantic import BaseModel, Field


class BuildConfig(BaseModel):
    """Describes how the main computer builds the game project."""

    command: str | None = None
    working_dir: str | None = None
    output_dir: str | None = None
    timeout_seconds: float = 1800.0
    env: dict[str, str] = Field(default_factory=dict)
    exclude_globs: list[str] = Field(
        default_factory=lambda: ["*.pdb", "*.obj", "*.tmp", "*.log", "__pycache__/*"]
    )


class GameProfile(BaseModel):
    """Describes the multiplayer game under test on a machine."""

    name: str = "MySteamGame"
    app_id: int | None = None
    executable: str | None = None
    launch_mode: str = "steam_uri"
    default_args: list[str] = Field(default_factory=list)
    working_dir: str | None = None
    process_names: list[str] = Field(default_factory=list)
    window_title_contains: str | None = None
    log_paths: list[str] = Field(default_factory=list)
    build_dir: str | None = None


class NodeServerConfig(BaseModel):
    """Configuration for a Steam QA node daemon."""

    node_name: str = "remote"
    host: str = "0.0.0.0"
    port: int = 7777
    auth_token: str = Field(default_factory=lambda: secrets.token_urlsafe(32))
    allow_remote_sync: bool = True
    allow_arbitrary_paths: bool = False
    managed_logs_dir: str = str(Path.home() / ".steam-qa" / "logs")
    game: GameProfile = Field(default_factory=GameProfile)


class RemoteNodeTarget(BaseModel):
    """Controller-side pointer to a local or remote QA node."""

    name: str
    mode: str = "http"  # "local" (in-process) or "http" (remote daemon)
    url: str | None = None
    auth_token: str | None = None
    timeout_seconds: float = 30.0
    game_override: GameProfile | None = None


class ControllerConfig(BaseModel):
    """Configuration for the unified dual-node controller and MCP server."""

    default_game: GameProfile = Field(default_factory=GameProfile)
    build: BuildConfig = Field(default_factory=BuildConfig)
    qa_artifacts_dir: str = str(Path.home() / ".steam-qa" / "artifacts")
    nodes: dict[str, RemoteNodeTarget] = Field(default_factory=dict)


def default_config_dir() -> Path:
    env_dir = os.environ.get("STEAM_QA_HOME")
    if env_dir:
        return Path(env_dir)
    return Path.home() / ".steam-qa"


def resolve_controller_config_path(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit)
    if env_path := os.environ.get("STEAM_QA_CONTROLLER_CONFIG"):
        return Path(env_path)
    cwd_candidate = Path.cwd() / "steam-qa.controller.json"
    if cwd_candidate.exists():
        return cwd_candidate
    return default_config_dir() / "controller.json"


def resolve_node_config_path(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit)
    if env_path := os.environ.get("STEAM_QA_NODE_CONFIG"):
        return Path(env_path)
    cwd_candidate = Path.cwd() / "steam-qa.node.json"
    if cwd_candidate.exists():
        return cwd_candidate
    return default_config_dir() / "node.json"


def load_controller_config(path: str | Path | None = None) -> ControllerConfig:
    resolved = resolve_controller_config_path(str(path) if path else None)
    if not resolved.exists():
        return ControllerConfig(
            nodes={
                "local": RemoteNodeTarget(name="local", mode="local"),
            }
        )
    data = json.loads(resolved.read_text(encoding="utf-8"))
    return ControllerConfig.model_validate(data)


def save_controller_config(config: ControllerConfig, path: str | Path | None = None) -> Path:
    resolved = resolve_controller_config_path(str(path) if path else None)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(config.model_dump_json(indent=2), encoding="utf-8")
    return resolved


def load_node_config(path: str | Path | None = None) -> NodeServerConfig:
    resolved = resolve_node_config_path(str(path) if path else None)
    if not resolved.exists():
        return NodeServerConfig()
    data = json.loads(resolved.read_text(encoding="utf-8"))
    return NodeServerConfig.model_validate(data)


def save_node_config(config: NodeServerConfig, path: str | Path | None = None) -> Path:
    resolved = resolve_node_config_path(str(path) if path else None)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(config.model_dump_json(indent=2), encoding="utf-8")
    return resolved
