"""Unit and integration tests for Steam QA Bridge."""

from __future__ import annotations

import base64
import ctypes
import io
import socket
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from PIL import Image

from steam_qa.capture import compose_side_by_side
from steam_qa.client import DualNodeController
from steam_qa.config import (
    BuildConfig,
    ControllerConfig,
    GameProfile,
    NodeServerConfig,
    RemoteNodeTarget,
)
from steam_qa.mcp_server import create_mcp_server
from steam_qa.models import CaptureRequest, LogReadRequest
from steam_qa.node_server import create_node_app
from steam_qa.steam import SteamGameManager, _parse_vdf
from steam_qa.sync import compute_directory_manifest, run_project_build, safe_resolve_under
from steam_qa.win32_input import INPUT, resolve_vk


def test_parse_vdf_loginusers() -> None:
    sample = '''
    "users"
    {
        "76561198000000001"
        {
            "AccountName"		"dev_host"
            "PersonaName"		"HostPlayer"
            "RememberPassword"		"1"
        }
        "76561198000000002"
        {
            "AccountName"		"qa_peer"
            "PersonaName"		"PeerTester"
        }
    }
    '''
    parsed = _parse_vdf(sample)
    assert parsed["users"]["76561198000000001"]["AccountName"] == "dev_host"
    assert parsed["users"]["76561198000000002"]["PersonaName"] == "PeerTester"


def test_win32_input_struct_and_keys() -> None:
    if sys.platform == "win32":
        expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        assert ctypes.sizeof(INPUT) == expected
    assert resolve_vk("w") == ord("W")
    assert resolve_vk("enter") == 0x0D
    assert resolve_vk("f5") == 0x74


def test_compose_side_by_side() -> None:
    img1 = Image.new("RGB", (320, 180), (200, 40, 40))
    img2 = Image.new("RGB", (320, 180), (40, 80, 220))
    b1, b2 = io.BytesIO(), io.BytesIO()
    img1.save(b1, format="PNG")
    img2.save(b2, format="PNG")

    out_bytes, w, h = compose_side_by_side(
        [("LOCAL", b1.getvalue()), ("REMOTE", b2.getvalue())],
        fmt="png",
    )
    assert w == 640
    assert h == 180 + 32
    loaded = Image.open(io.BytesIO(out_bytes))
    assert loaded.size == (640, 212)


def test_safe_resolve_under_prevents_traversal(tmp_path: Path) -> None:
    base = tmp_path / "build"
    base.mkdir()
    ok_path = safe_resolve_under(base, "bin/game.exe")
    assert ok_path == (base / "bin" / "game.exe").resolve()

    with pytest.raises(ValueError):
        safe_resolve_under(base, "../secret.txt")
    with pytest.raises(ValueError):
        safe_resolve_under(base, "C:/Windows/System32/cmd.exe")


def test_run_project_build_and_log(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    logs = tmp_path / "logs"

    res_ok = run_project_build(
        command=f'"{sys.executable}" -c "print(\'build ok line 1\'); print(\'build done\')"',
        working_dir=str(proj),
        logs_dir=logs,
    )
    assert res_ok.ok is True
    assert res_ok.exit_code == 0
    assert res_ok.log_file and Path(res_ok.log_file).exists()
    assert "build done" in res_ok.output_tail

    res_fail = run_project_build(
        command=f'"{sys.executable}" -c "import sys; print(\'compiler error\'); sys.exit(2)"',
        working_dir=str(proj),
        logs_dir=logs,
    )
    assert res_fail.ok is False
    assert res_fail.exit_code == 2
    assert "compiler error" in res_fail.output_tail


def test_log_tail_and_search(tmp_path: Path) -> None:
    log_dir = tmp_path / "Saved" / "Logs"
    log_dir.mkdir(parents=True)
    log_file = log_dir / "MyGame.log"
    log_file.write_text(
        "Init Steamworks\nLobby created: 10977524100001\nWARN: Packet loss spike\nERROR: Desync detected\n",
        encoding="utf-8",
    )
    mgr = SteamGameManager(
        GameProfile(name="MyGame", log_paths=[str(log_dir / "*.log")]),
        str(tmp_path / "managed"),
    )
    all_res = mgr.read_logs(LogReadRequest(tail_lines=10))
    assert all_res.ok and len(all_res.files) == 1
    assert len(all_res.files[0].lines) == 4

    err_res = mgr.read_logs(LogReadRequest(pattern="ERROR|Lobby"))
    assert err_res.files[0].matched_count == 2


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.asyncio
async def test_end_to_end_remote_daemon_build_and_delta_sync(tmp_path: Path) -> None:
    remote_build_dir = tmp_path / "remote_game"
    remote_build_dir.mkdir()
    (remote_build_dir / "stale_old.txt").write_text("old", encoding="utf-8")

    local_proj_dir = tmp_path / "local_proj"
    local_build_dir = local_proj_dir / "dist"
    local_build_dir.mkdir(parents=True)
    (local_build_dir / "unchanged.pak").write_bytes(b"ASSET_DATA_12345")
    (remote_build_dir / "unchanged.pak").write_bytes(b"ASSET_DATA_12345")

    token = "test-secret-token-123"
    port = _free_port()
    node_cfg = NodeServerConfig(
        node_name="remote",
        host="127.0.0.1",
        port=port,
        auth_token=token,
        managed_logs_dir=str(tmp_path / "remote_logs"),
        game=GameProfile(
            name="TestCoopGame",
            build_dir=str(remote_build_dir),
            log_paths=[str(tmp_path / "remote_logs" / "*.log")],
        ),
    )
    app = create_node_app(node_cfg)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # Wait until server listens
    base_url = f"http://127.0.0.1:{port}"
    async with httpx.AsyncClient() as probe:
        for _ in range(40):
            try:
                r = await probe.get(f"{base_url}/health")
                if r.status_code == 401:
                    break
            except Exception:
                time.sleep(0.1)
        else:
            pytest.fail("Node server failed to start")

        # Verify auth enforcement
        unauth = await probe.get(f"{base_url}/health")
        assert unauth.status_code == 401
        bad = await probe.get(f"{base_url}/health", headers={"Authorization": "Bearer wrong"})
        assert bad.status_code == 403

    build_script = (
        f'"{sys.executable}" -c "from pathlib import Path; '
        f"Path(r'{local_build_dir / 'MyGame.exe'}').write_bytes(b'MZ_FAKE_EXE_V2')\""
    )
    ctrl_cfg = ControllerConfig(
        default_game=GameProfile(name="TestCoopGame", build_dir=str(local_build_dir)),
        build=BuildConfig(
            command=build_script,
            working_dir=str(local_proj_dir),
            output_dir=str(local_build_dir),
        ),
        qa_artifacts_dir=str(tmp_path / "artifacts"),
        nodes={
            "local": RemoteNodeTarget(name="local", mode="local"),
            "remote": RemoteNodeTarget(
                name="remote",
                mode="http",
                url=base_url,
                auth_token=token,
            ),
        },
    )
    ctrl = DualNodeController(ctrl_cfg)
    try:
        health = await ctrl.health("remote")
        assert health.ok and health.node_name == "remote"

        result = await ctrl.build_and_deploy("remote", prune=True, restart_after=False)
        assert result["ok"] is True
        assert result["build"]["exit_code"] == 0
        assert result["deploy"]["uploaded_files"] == ["MyGame.exe"]
        assert result["deploy"]["skipped_files"] == 1
        assert result["deploy"]["deleted_files"] == ["stale_old.txt"]
        assert (remote_build_dir / "MyGame.exe").read_bytes() == b"MZ_FAKE_EXE_V2"
        assert not (remote_build_dir / "stale_old.txt").exists()

        # Verify screen capture works on both local and remote
        captures, composite = await ctrl.capture_many(
            ["local", "remote"],
            CaptureRequest(target="screen", max_width=640, max_height=360, format="jpeg"),
            compose=True,
        )
        assert captures["local"].ok and captures["remote"].ok
        assert composite is not None
        comp_bytes, cw, ch = composite
        assert cw > 0 and ch > 0 and len(comp_bytes) > 100

        # Verify snapshot saves artifacts
        snap = await ctrl.save_qa_snapshot(label="ci_check")
        assert snap["ok"] is True
        assert Path(snap["artifact_dir"]).is_dir()
        assert len(snap["files"]) >= 4
    finally:
        await ctrl.close()
        server.should_exit = True
        thread.join(timeout=5)


def test_mcp_server_registers_all_tools(tmp_path: Path) -> None:
    cfg_path = tmp_path / "controller.json"
    cfg_path.write_text('{"nodes": {"local": {"name": "local", "mode": "local"}}}', encoding="utf-8")
    mcp = create_mcp_server(str(cfg_path))
    tool_names = {t.name for t in mcp._tool_manager.list_tools()}
    expected = {
        "list_nodes",
        "capture_screen",
        "capture_both",
        "list_windows",
        "focus_window",
        "move_resize_window",
        "steam_status",
        "open_steam_uri",
        "start_game",
        "stop_game",
        "restart_both_games",
        "send_input",
        "click_window",
        "hold_key",
        "type_text",
        "read_logs",
        "build_game",
        "deploy_build",
        "build_and_deploy",
        "save_qa_snapshot",
    }
    assert expected.issubset(tool_names)
