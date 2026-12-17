"""Project build runner and SHA-256 delta build sync helpers."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import subprocess
import time
from pathlib import Path

from .models import BuildResult, FileDigest


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def is_excluded(rel_posix: str, exclude_globs: list[str] | None) -> bool:
    if not exclude_globs:
        return False
    name = rel_posix.rsplit("/", 1)[-1]
    for pattern in exclude_globs:
        if fnmatch.fnmatch(rel_posix, pattern) or fnmatch.fnmatch(name, pattern):
            return True
    return False


def compute_directory_manifest(
    root_dir: Path,
    exclude_globs: list[str] | None = None,
) -> list[FileDigest]:
    """Compute sorted relative file manifest with sizes and SHA-256 digests."""
    if not root_dir.exists() or not root_dir.is_dir():
        return []
    digests: list[FileDigest] = []
    for item in sorted(root_dir.rglob("*")):
        if not item.is_file():
            continue
        rel_posix = item.relative_to(root_dir).as_posix()
        if is_excluded(rel_posix, exclude_globs):
            continue
        stat = item.stat()
        digests.append(
            FileDigest(
                rel_path=rel_posix,
                size=stat.st_size,
                sha256=sha256_file(item),
            )
        )
    return digests


def safe_resolve_under(base_dir: Path, rel_path: str) -> Path:
    """Safely resolve a relative path inside base_dir, rejecting traversal."""
    cleaned = rel_path.replace("\\", "/").lstrip("/")
    if not cleaned or ":" in cleaned.split("/")[0]:
        raise ValueError(f"Invalid relative path: {rel_path!r}")
    base_resolved = base_dir.resolve()
    candidate = (base_resolved / cleaned).resolve()
    if candidate == base_resolved or base_resolved not in candidate.parents:
        raise ValueError(f"Path escapes target directory: {rel_path!r}")
    return candidate


def run_project_build(
    *,
    command: str,
    working_dir: str,
    timeout_seconds: float = 1800.0,
    env_overrides: dict[str, str] | None = None,
    logs_dir: Path | None = None,
    tail_lines: int = 120,
) -> BuildResult:
    """Run a build command locally and capture stdout/stderr to a log file."""
    cwd = Path(working_dir)
    if not cwd.exists():
        return BuildResult(
            ok=False,
            command=command,
            working_dir=working_dir,
            exit_code=-1,
            duration_seconds=0.0,
            message=f"Build working_dir does not exist: {working_dir}",
        )

    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)

    log_file_path: Path | None = None
    if logs_dir is not None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        log_file_path = logs_dir / f"build_{ts}.log"

    started = time.perf_counter()
    output_lines: list[str] = []
    exit_code = -1

    try:
        proc = subprocess.Popen(
            command,
            cwd=str(cwd),
            env=env,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.stdout is not None
        log_fh = open(log_file_path, "w", encoding="utf-8", errors="replace") if log_file_path else None
        try:
            deadline = time.monotonic() + max(1.0, timeout_seconds)
            while True:
                line = proc.stdout.readline()
                if line:
                    stripped = line.rstrip("\r\n")
                    output_lines.append(stripped)
                    if log_fh:
                        log_fh.write(line)
                        log_fh.flush()
                elif proc.poll() is not None:
                    break
                if time.monotonic() > deadline:
                    proc.kill()
                    exit_code = -9
                    duration = round(time.perf_counter() - started, 2)
                    return BuildResult(
                        ok=False,
                        command=command,
                        working_dir=str(cwd),
                        exit_code=exit_code,
                        duration_seconds=duration,
                        log_file=str(log_file_path) if log_file_path else None,
                        output_tail=output_lines[-tail_lines:],
                        message=f"Build timed out after {timeout_seconds}s",
                    )
            exit_code = proc.returncode
        finally:
            if log_fh:
                log_fh.close()
    except Exception as exc:
        duration = round(time.perf_counter() - started, 2)
        return BuildResult(
            ok=False,
            command=command,
            working_dir=str(cwd),
            exit_code=-1,
            duration_seconds=duration,
            log_file=str(log_file_path) if log_file_path else None,
            output_tail=output_lines[-tail_lines:],
            message=f"Build failed to execute: {exc}",
        )

    duration = round(time.perf_counter() - started, 2)
    ok = exit_code == 0
    return BuildResult(
        ok=ok,
        command=command,
        working_dir=str(cwd),
        exit_code=exit_code,
        duration_seconds=duration,
        log_file=str(log_file_path) if log_file_path else None,
        output_tail=output_lines[-tail_lines:],
        message="Build succeeded" if ok else f"Build failed with exit code {exit_code}",
    )
