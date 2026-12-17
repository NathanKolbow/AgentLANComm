"""Steam inspection, game lifecycle management, and log inspection."""

from __future__ import annotations

import glob
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import IO, Any
import psutil

from .config import GameProfile
from .models import (
    LaunchGameRequest,
    LaunchGameResult,
    LogFileSnapshot,
    LogReadRequest,
    LogReadResult,
    ProcessInfo,
    SteamAccountInfo,
    SteamStatus,
    StopGameRequest,
    StopGameResult,
    WindowInfo,
)
from .win32_windows import close_window_gracefully, list_windows

IS_WINDOWS = sys.platform == "win32"


def _read_registry_steam_info() -> tuple[str | None, int | None, int | None]:
    """Return (steam_exe_or_path, active_user_id32, active_pid) from HKCU."""
    if not IS_WINDOWS:
        return None, None, None
    import winreg

    steam_path: str | None = None
    active_user: int | None = None
    active_pid: int | None = None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            for val_name in ("SteamExe", "SteamPath"):
                try:
                    val, _ = winreg.QueryValueEx(key, val_name)
                    if val:
                        steam_path = str(val)
                        break
                except OSError:
                    continue
    except OSError:
        pass

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess") as key:
            try:
                val, _ = winreg.QueryValueEx(key, "ActiveUser")
                if isinstance(val, int) and val > 0:
                    active_user = val
            except OSError:
                pass
            try:
                val, _ = winreg.QueryValueEx(key, "pid")
                if isinstance(val, int) and val > 0:
                    active_pid = val
            except OSError:
                pass
    except OSError:
        pass

    return steam_path, active_user, active_pid


def _parse_vdf(text: str) -> dict[str, Any]:
    """Minimal Valve KeyValues (VDF) parser sufficient for loginusers.vdf."""
    tokens = re.findall(r'"([^"\\]*(?:\\.[^"\\]*)*)"|\{|\}', text)
    stack: list[dict[str, Any]] = [{}]
    pending_key: str | None = None

    # Tokenize keeping braces distinct
    pos = 0
    length = len(text)
    parsed_tokens: list[str] = []
    while pos < length:
        ch = text[pos]
        if ch.isspace():
            pos += 1
            continue
        if ch == "/" and pos + 1 < length and text[pos + 1] == "/":
            nl = text.find("\n", pos)
            pos = length if nl == -1 else nl + 1
            continue
        if ch in ("{", "}"):
            parsed_tokens.append(ch)
            pos += 1
            continue
        if ch == '"':
            end = pos + 1
            buf: list[str] = []
            while end < length:
                c = text[end]
                if c == "\\" and end + 1 < length:
                    buf.append(text[end + 1])
                    end += 2
                    continue
                if c == '"':
                    break
                buf.append(c)
                end += 1
            parsed_tokens.append("".join(buf))
            pos = end + 1
            continue
        # Unquoted token
        end = pos
        while end < length and not text[end].isspace() and text[end] not in ("{", "}"):
            end += 1
        parsed_tokens.append(text[pos:end])
        pos = end

    root: dict[str, Any] = {}
    stack = [root]
    key_stack: list[str] = []
    pending_key = None

    for tok in parsed_tokens:
        if tok == "{":
            new_dict: dict[str, Any] = {}
            if pending_key is not None:
                stack[-1][pending_key] = new_dict
                key_stack.append(pending_key)
                pending_key = None
            stack.append(new_dict)
        elif tok == "}":
            if len(stack) > 1:
                stack.pop()
            if key_stack:
                key_stack.pop()
            pending_key = None
        else:
            if pending_key is None:
                pending_key = tok
            else:
                stack[-1][pending_key] = tok
                pending_key = None

    return root


def _find_steam_install_dir(steam_path_hint: str | None) -> Path | None:
    if steam_path_hint:
        p = Path(steam_path_hint)
        if p.is_file():
            return p.parent
        if p.is_dir():
            return p
    for candidate in (
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Steam",
    ):
        if (candidate / "steam.exe").exists():
            return candidate
    return None


def _lookup_active_steam_account(steam_dir: Path | None, active_user_32: int | None) -> SteamAccountInfo | None:
    if not active_user_32:
        return None
    steam_id_64 = str(active_user_32 + 76561197960265728)
    account_name: str | None = None
    persona_name: str | None = None

    if steam_dir:
        vdf_path = steam_dir / "config" / "loginusers.vdf"
        if vdf_path.exists():
            try:
                data = _parse_vdf(vdf_path.read_text(encoding="utf-8", errors="replace"))
                users = data.get("users") or data.get("Users") or {}
                if isinstance(users, dict):
                    entry = users.get(steam_id_64)
                    if isinstance(entry, dict):
                        account_name = entry.get("AccountName")
                        persona_name = entry.get("PersonaName")
            except Exception:
                pass

    return SteamAccountInfo(
        steam_id_32=active_user_32,
        steam_id_64=steam_id_64,
        account_name=account_name,
        persona_name=persona_name,
    )


def list_matching_processes(names: list[str] | None = None) -> list[ProcessInfo]:
    """List running processes, optionally filtered by substring/exact name."""
    filters = [n.lower() for n in names if n] if names else None
    results: list[ProcessInfo] = []
    for proc in psutil.process_iter(["pid", "name", "exe", "cmdline", "memory_info", "create_time"]):
        try:
            pname = proc.info.get("name") or ""
            if filters and not any(f == pname.lower() or f in pname.lower() for f in filters):
                continue
            mem = proc.info.get("memory_info")
            mem_mb = round((mem.rss / (1024 * 1024)), 2) if mem else 0.0
            results.append(
                ProcessInfo(
                    pid=proc.info["pid"],
                    name=pname,
                    exe=proc.info.get("exe"),
                    cmdline=list(proc.info.get("cmdline") or []),
                    memory_mb=mem_mb,
                    create_time=float(proc.info.get("create_time") or 0.0),
                )
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return results


class SteamGameManager:
    """Manages Steam status, game launch/stop, and log reading on one machine."""

    def __init__(self, game: GameProfile, managed_logs_dir: str) -> None:
        self.game = game
        self.managed_logs_dir = Path(managed_logs_dir)
        self.managed_logs_dir.mkdir(parents=True, exist_ok=True)
        self._managed_pids: set[int] = set()
        self._last_stdio_log: Path | None = None
        self._open_handles: list[IO[bytes]] = []

    def _effective_process_names(self, explicit: list[str] | None = None) -> list[str]:
        names: list[str] = []
        if explicit:
            names.extend(explicit)
        if self.game.process_names:
            names.extend(self.game.process_names)
        if self.game.executable:
            names.append(Path(self.game.executable).name)
        # Deduplicate preserving order
        seen: set[str] = set()
        out: list[str] = []
        for n in names:
            nl = n.lower()
            if nl and nl not in seen:
                seen.add(nl)
                out.append(n)
        return out

    def get_steam_status(self) -> SteamStatus:
        steam_hint, active_user_32, active_pid = _read_registry_steam_info()
        steam_dir = _find_steam_install_dir(steam_hint)
        steam_exe = str(steam_dir / "steam.exe") if steam_dir and (steam_dir / "steam.exe").exists() else steam_hint

        steam_procs = list_matching_processes(["steam.exe"])
        steam_running = bool(steam_procs)
        steam_pid = steam_procs[0].pid if steam_procs else active_pid

        account = _lookup_active_steam_account(steam_dir, active_user_32)

        proc_names = self._effective_process_names()
        game_procs: list[ProcessInfo] = []
        if proc_names:
            game_procs = list_matching_processes(proc_names)

        # Also check managed PIDs if still alive
        known_pids = {p.pid for p in game_procs}
        for pid in list(self._managed_pids):
            if pid in known_pids:
                continue
            if psutil.pid_exists(pid):
                try:
                    p = psutil.Process(pid)
                    mem = p.memory_info()
                    game_procs.append(
                        ProcessInfo(
                            pid=pid,
                            name=p.name(),
                            exe=p.exe(),
                            cmdline=p.cmdline(),
                            memory_mb=round(mem.rss / (1024 * 1024), 2),
                            create_time=p.create_time(),
                        )
                    )
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    self._managed_pids.discard(pid)
            else:
                self._managed_pids.discard(pid)

        game_windows: list[WindowInfo] = []
        if self.game.window_title_contains:
            game_windows.extend(list_windows(title_contains=self.game.window_title_contains))
        if not game_windows and game_procs:
            proc_pids = {p.pid for p in game_procs}
            for win in list_windows():
                if win.pid in proc_pids:
                    game_windows.append(win)

        return SteamStatus(
            steam_running=steam_running,
            steam_pid=steam_pid,
            steam_path=steam_exe,
            active_user=account,
            game_running=bool(game_procs or game_windows),
            game_processes=game_procs,
            game_windows=game_windows,
        )

    def open_steam_uri(self, uri: str) -> tuple[bool, str]:
        if not uri.startswith("steam://"):
            return False, "URI must start with steam://"
        if IS_WINDOWS:
            os.startfile(uri)  # type: ignore[attr-defined]
            return True, f"Opened {uri}"
        return False, "Steam URI launching is only supported on Windows"

    def ensure_steam_running(self, wait_seconds: float = 15.0) -> tuple[bool, str]:
        status = self.get_steam_status()
        if status.steam_running:
            return True, f"Steam already running (PID {status.steam_pid})"
        if not status.steam_path or not Path(status.steam_path).exists():
            return False, "Could not locate steam.exe"
        subprocess.Popen([status.steam_path, "-silent"], creationflags=0x00000008)
        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            if list_matching_processes(["steam.exe"]):
                return True, "Started Steam"
            time.sleep(0.5)
        return False, "Timed out waiting for steam.exe to start"

    def launch_game(self, req: LaunchGameRequest) -> LaunchGameResult:
        mode = req.mode or self.game.launch_mode
        app_id = req.app_id if req.app_id is not None else self.game.app_id
        args = req.args if req.args else list(self.game.default_args)
        executable = req.executable or self.game.executable
        working_dir = req.working_dir or self.game.working_dir

        pid: int | None = None
        log_file_str: str | None = None

        if mode == "steam_uri":
            if not app_id:
                return LaunchGameResult(ok=False, mode=mode, message="app_id is required for steam_uri mode")
            ok_steam, msg = self.ensure_steam_running()
            if not ok_steam:
                return LaunchGameResult(ok=False, mode=mode, message=msg)
            uri = f"steam://rungameid/{app_id}"
            if args:
                encoded_args = " ".join(shlex.quote(a) for a in args)
                uri = f"{uri}//{encoded_args}/"
            self.open_steam_uri(uri)

        elif mode == "steam_applaunch":
            if not app_id:
                return LaunchGameResult(ok=False, mode=mode, message="app_id is required for steam_applaunch mode")
            status = self.get_steam_status()
            if not status.steam_path:
                return LaunchGameResult(ok=False, mode=mode, message="Could not locate steam.exe")
            cmd = [status.steam_path, "-applaunch", str(app_id), *args]
            proc = subprocess.Popen(cmd)
            pid = proc.pid

        elif mode == "executable":
            if not executable:
                return LaunchGameResult(ok=False, mode=mode, message="executable is required for executable mode")
            exe_path = Path(executable)
            if not exe_path.exists():
                return LaunchGameResult(ok=False, mode=mode, message=f"Executable not found: {exe_path}")
            cwd = working_dir or str(exe_path.parent)
            env = os.environ.copy()
            if app_id:
                env.setdefault("SteamAppId", str(app_id))
                env.setdefault("SteamGameId", str(app_id))
            env.update(req.env)

            stdout_target: Any = subprocess.DEVNULL
            stderr_target: Any = subprocess.DEVNULL
            if req.capture_stdio:
                ts_label = time.strftime("%Y%m%d_%H%M%S")
                log_path = self.managed_logs_dir / f"game_stdio_{ts_label}.log"
                fh = open(log_path, "wb")
                self._open_handles.append(fh)
                self._last_stdio_log = log_path
                log_file_str = str(log_path)
                stdout_target = fh
                stderr_target = subprocess.STDOUT

            proc = subprocess.Popen(
                [str(exe_path), *args],
                cwd=cwd,
                env=env,
                stdout=stdout_target,
                stderr=stderr_target,
            )
            pid = proc.pid
            self._managed_pids.add(pid)
        else:
            return LaunchGameResult(ok=False, mode=mode, message=f"Unsupported launch mode: {mode}")

        # Wait briefly for game window / process discovery
        wait_title = req.wait_for_window or self.game.window_title_contains
        proc_names = self._effective_process_names([Path(executable).name] if executable else None)
        detected_windows: list[WindowInfo] = []
        deadline = time.time() + max(1.0, req.timeout_seconds)

        while time.time() < deadline:
            if wait_title:
                detected_windows = list_windows(title_contains=wait_title)
            if not detected_windows and proc_names:
                for pname in proc_names:
                    detected_windows.extend(list_windows(process_name=pname))
            if detected_windows:
                break
            time.sleep(0.5)

        if pid is None and detected_windows:
            pid = detected_windows[0].pid
            self._managed_pids.add(pid)

        return LaunchGameResult(
            ok=True,
            mode=mode,
            pid=pid,
            log_file=log_file_str,
            detected_windows=detected_windows,
            message="Game launched" if detected_windows else "Launch triggered (window not yet visible)",
        )

    def stop_game(self, req: StopGameRequest) -> StopGameResult:
        names = self._effective_process_names(req.process_names)
        target_pids: set[int] = set(self._managed_pids)
        for proc_info in list_matching_processes(names) if names else []:
            target_pids.add(proc_info.pid)

        if req.window_title or self.game.window_title_contains:
            title_q = req.window_title or self.game.window_title_contains
            for win in list_windows(title_contains=title_q):
                target_pids.add(win.pid)

        # Keep only currently live PIDs
        live_pids = {pid for pid in target_pids if psutil.pid_exists(pid)}
        if not live_pids:
            return StopGameResult(ok=True, stopped_pids=[], message="No matching game processes running")

        # 1. Try graceful WM_CLOSE on any matching windows
        for win in list_windows(include_untitled=True):
            if win.pid in live_pids:
                close_window_gracefully(win.hwnd)

        deadline = time.time() + max(0.0, req.graceful_timeout)
        while time.time() < deadline:
            still_alive = {pid for pid in live_pids if psutil.pid_exists(pid)}
            if not still_alive:
                for pid in live_pids:
                    self._managed_pids.discard(pid)
                return StopGameResult(
                    ok=True,
                    stopped_pids=sorted(live_pids),
                    message=f"Gracefully stopped {len(live_pids)} process(es)",
                )
            time.sleep(0.25)

        still_alive = {pid for pid in live_pids if psutil.pid_exists(pid)}
        if still_alive and req.force:
            for pid in list(still_alive):
                try:
                    parent = psutil.Process(pid)
                    children = parent.children(recursive=True)
                    for child in children:
                        try:
                            child.kill()
                        except psutil.NoSuchProcess:
                            pass
                    parent.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

        for pid in live_pids:
            if not psutil.pid_exists(pid):
                self._managed_pids.discard(pid)

        remaining = [pid for pid in live_pids if psutil.pid_exists(pid)]
        stopped = sorted(live_pids - set(remaining))
        return StopGameResult(
            ok=len(remaining) == 0,
            stopped_pids=stopped,
            message=(
                f"Stopped {len(stopped)} process(es)"
                if not remaining
                else f"Stopped {len(stopped)}, remaining alive: {remaining}"
            ),
        )

    def read_logs(self, req: LogReadRequest, *, allow_arbitrary_paths: bool = False) -> LogReadResult:
        candidate_paths: list[Path] = []
        if req.path:
            expanded = os.path.expandvars(os.path.expanduser(req.path))
            matched = [Path(p) for p in glob.glob(expanded, recursive=True)]
            if not matched and Path(expanded).exists():
                matched = [Path(expanded)]
            if not allow_arbitrary_paths:
                allowed_roots = [self.managed_logs_dir.resolve()]
                for lp in self.game.log_paths:
                    lp_exp = os.path.expandvars(os.path.expanduser(lp))
                    for mp in glob.glob(lp_exp, recursive=True):
                        allowed_roots.append(Path(mp).resolve())
                    allowed_roots.append(Path(lp_exp).resolve().parent)
                matched = [
                    m for m in matched
                    if any(
                        m.resolve() == root or root in m.resolve().parents
                        for root in allowed_roots
                    )
                ]
            candidate_paths.extend(matched)
        else:
            for lp in self.game.log_paths:
                expanded = os.path.expandvars(os.path.expanduser(lp))
                matches = sorted(
                    (Path(p) for p in glob.glob(expanded, recursive=True) if Path(p).is_file()),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                candidate_paths.extend(matches[:3])
            if self._last_stdio_log and self._last_stdio_log.exists():
                candidate_paths.append(self._last_stdio_log)
            else:
                stdio_logs = sorted(
                    self.managed_logs_dir.glob("game_stdio_*.log"),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                if stdio_logs:
                    candidate_paths.append(stdio_logs[0])

        # Deduplicate preserving order
        seen: set[Path] = set()
        unique_paths: list[Path] = []
        for p in candidate_paths:
            rp = p.resolve()
            if rp.is_file() and rp not in seen:
                seen.add(rp)
                unique_paths.append(rp)

        if not unique_paths:
            return LogReadResult(ok=True, files=[], message="No matching log files found")

        regex = None
        if req.pattern:
            flags = 0 if req.case_sensitive else re.IGNORECASE
            regex = re.compile(req.pattern, flags)

        snapshots: list[LogFileSnapshot] = []
        for path in unique_paths:
            stat = path.stat()
            text = path.read_text(encoding="utf-8", errors="replace")
            all_lines = text.splitlines()
            if regex is not None:
                matched_lines = [
                    f"{idx + 1}: {line}"
                    for idx, line in enumerate(all_lines)
                    if regex.search(line)
                ]
                matched_count = len(matched_lines)
                lines = matched_lines[-max(1, req.tail_lines):]
            else:
                matched_count = None
                lines = all_lines[-max(1, req.tail_lines):]
            snapshots.append(
                LogFileSnapshot(
                    path=str(path),
                    size_bytes=stat.st_size,
                    modified_time=stat.st_mtime,
                    lines=lines,
                    matched_count=matched_count,
                )
            )

        return LogReadResult(ok=True, files=snapshots, message=f"Read {len(snapshots)} log file(s)")
