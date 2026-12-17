"""Win32 window enumeration, focus, positioning, and graceful close helpers."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
import psutil

from .models import Rect, WindowInfo

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    SW_RESTORE = 9
    SW_SHOW = 5
    WM_CLOSE = 0x0010
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD


_dpi_initialized = False


def ensure_dpi_awareness() -> None:
    """Ensure process reads physical screen pixels instead of virtualized DPI."""
    global _dpi_initialized
    if _dpi_initialized or not IS_WINDOWS:
        return
    _dpi_initialized = True
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def _proc_name_map() -> dict[int, str]:
    mapping: dict[int, str] = {}
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            mapping[proc.info["pid"]] = proc.info.get("name") or ""
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return mapping


def list_windows(
    *,
    include_untitled: bool = False,
    only_visible: bool = True,
    title_contains: str | None = None,
    process_name: str | None = None,
) -> list[WindowInfo]:
    """List top-level windows matching optional filters."""
    if not IS_WINDOWS:
        return []
    ensure_dpi_awareness()

    fg_hwnd = user32.GetForegroundWindow()
    proc_names = _proc_name_map()
    results: list[WindowInfo] = []

    title_filter = title_contains.lower() if title_contains else None
    proc_filter = process_name.lower() if process_name else None

    def callback(hwnd: int, _lparam: int) -> bool:
        visible = bool(user32.IsWindowVisible(hwnd))
        if only_visible and not visible:
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0 and not include_untitled:
            return True

        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value

        pid_dword = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dword))
        pid = int(pid_dword.value)
        pname = proc_names.get(pid, "")

        if title_filter and title_filter not in title.lower():
            return True
        if proc_filter and proc_filter not in pname.lower():
            return True

        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        info = WindowInfo(
            hwnd=int(hwnd),
            title=title,
            pid=pid,
            process_name=pname,
            rect=Rect(left=rect.left, top=rect.top, right=rect.right, bottom=rect.bottom),
            is_visible=visible,
            is_minimized=bool(user32.IsIconic(hwnd)),
            is_foreground=(int(hwnd) == int(fg_hwnd)),
        )
        results.append(info)
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return results


def find_window(
    *,
    hwnd: int | None = None,
    title_contains: str | None = None,
    process_name: str | None = None,
) -> WindowInfo | None:
    """Find the first matching visible window."""
    if not IS_WINDOWS:
        return None
    windows = list_windows(include_untitled=(hwnd is not None), only_visible=True)
    if hwnd is not None:
        for win in windows:
            if win.hwnd == hwnd:
                return win
        return None

    t_filter = title_contains.lower() if title_contains else None
    p_filter = process_name.lower() if process_name else None

    for win in windows:
        if t_filter and t_filter not in win.title.lower():
            continue
        if p_filter and p_filter not in win.process_name.lower():
            continue
        if win.rect.width > 0 and win.rect.height > 0:
            return win

    for win in windows:
        if t_filter and t_filter not in win.title.lower():
            continue
        if p_filter and p_filter not in win.process_name.lower():
            continue
        return win
    return None


def focus_window(
    *,
    hwnd: int | None = None,
    title_contains: str | None = None,
    process_name: str | None = None,
    restore_if_minimized: bool = True,
) -> WindowInfo | None:
    """Bring a window to foreground and return its updated WindowInfo."""
    if not IS_WINDOWS:
        return None
    ensure_dpi_awareness()

    target = find_window(hwnd=hwnd, title_contains=title_contains, process_name=process_name)
    if not target:
        return None

    target_hwnd = wintypes.HWND(target.hwnd)
    if restore_if_minimized and user32.IsIconic(target_hwnd):
        user32.ShowWindow(target_hwnd, SW_RESTORE)
    else:
        user32.ShowWindow(target_hwnd, SW_SHOW)

    fg_hwnd = user32.GetForegroundWindow()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0

    attached = False
    if fg_tid and fg_tid != cur_tid:
        attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
    try:
        user32.BringWindowToTop(target_hwnd)
        user32.SetForegroundWindow(target_hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(cur_tid, fg_tid, False)

    return find_window(hwnd=target.hwnd)


def move_resize_window(
    *,
    hwnd: int | None = None,
    title_contains: str | None = None,
    process_name: str | None = None,
    x: int,
    y: int,
    width: int,
    height: int,
) -> WindowInfo | None:
    """Move and resize a window on screen."""
    if not IS_WINDOWS:
        return None
    ensure_dpi_awareness()

    target = find_window(hwnd=hwnd, title_contains=title_contains, process_name=process_name)
    if not target:
        return None

    target_hwnd = wintypes.HWND(target.hwnd)
    if user32.IsIconic(target_hwnd):
        user32.ShowWindow(target_hwnd, SW_RESTORE)

    user32.SetWindowPos(
        target_hwnd,
        None,
        int(x),
        int(y),
        int(width),
        int(height),
        SWP_NOZORDER | SWP_NOACTIVATE,
    )
    return find_window(hwnd=target.hwnd)


def close_window_gracefully(hwnd: int) -> bool:
    """Send WM_CLOSE to a window."""
    if not IS_WINDOWS:
        return False
    return bool(user32.PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0))
