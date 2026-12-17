"""Win32 SendInput keyboard and mouse automation with hardware scan codes."""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

from .models import InputAction, InputSequenceRequest, InputSequenceResult, WindowInfo
from .win32_windows import ensure_dpi_awareness, find_window, focus_window

IS_WINDOWS = sys.platform == "win32"

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

XBUTTON1 = 0x0001
XBUTTON2 = 0x0002

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

MAPVK_VK_TO_VSC = 0

EXTENDED_VKS = {
    0x21,  # PGUP
    0x22,  # PGDN
    0x23,  # END
    0x24,  # HOME
    0x25,  # LEFT
    0x26,  # UP
    0x27,  # RIGHT
    0x28,  # DOWN
    0x2D,  # INSERT
    0x2E,  # DELETE
    0x5B,  # LWIN
    0x5C,  # RWIN
    0x5D,  # APPS
    0xA3,  # RCONTROL
    0xA5,  # RMENU
    0x6F,  # DIVIDE
}

VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "bs": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "lshift": 0xA0,
    "rshift": 0xA1,
    "ctrl": 0x11,
    "control": 0x11,
    "lctrl": 0xA2,
    "rctrl": 0xA3,
    "alt": 0x12,
    "menu": 0x12,
    "lalt": 0xA4,
    "ralt": 0xA5,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    " ": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "ins": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "rwin": 0x5C,
    "num0": 0x60,
    "num1": 0x61,
    "num2": 0x62,
    "num3": 0x63,
    "num4": 0x64,
    "num5": 0x65,
    "num6": 0x66,
    "num7": 0x67,
    "num8": 0x68,
    "num9": 0x69,
    "num_mul": 0x6A,
    "num_add": 0x6B,
    "num_sub": 0x6D,
    "num_dec": 0x6E,
    "num_div": 0x6F,
    ";": 0xBA,
    "semicolon": 0xBA,
    "=": 0xBB,
    "equal": 0xBB,
    ",": 0xBC,
    "comma": 0xBC,
    "-": 0xBD,
    "minus": 0xBD,
    ".": 0xBE,
    "period": 0xBE,
    "/": 0xBF,
    "slash": 0xBF,
    "`": 0xC0,
    "grave": 0xC0,
    "tilde": 0xC0,
    "[": 0xDB,
    "\\": 0xDC,
    "]": 0xDD,
    "'": 0xDE,
}
for _i in range(1, 25):
    VK_MAP[f"f{_i}"] = 0x6F + _i
for _c in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[_c] = ord(_c.upper())
for _d in "0123456789":
    VK_MAP[_d] = ord(_d)


if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("mi", MOUSEINPUT),
            ("ki", KEYBDINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("_union",)
        _fields_ = [
            ("type", wintypes.DWORD),
            ("_union", _INPUT_UNION),
        ]

    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    user32.MapVirtualKeyW.restype = wintypes.UINT
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int


def resolve_vk(key: str) -> int:
    norm = key.strip().lower()
    if norm in VK_MAP:
        return VK_MAP[norm]
    if norm.startswith("0x"):
        return int(norm, 16)
    raise ValueError(f"Unsupported key name: {key!r}")


def _send_inputs(inputs: list[INPUT]) -> None:
    if not IS_WINDOWS or not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        err = ctypes.get_last_error()
        raise OSError(f"SendInput sent {sent}/{len(inputs)} events (WinError {err})")


def _key_input(vk: int, *, key_up: bool = False) -> INPUT:
    scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
    flags = KEYEVENTF_SCANCODE
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP
    # Keep wVk populated alongside scan code for apps reading WM_KEYDOWN or DirectInput
    return INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0),
    )


def key_down(key: str) -> None:
    if not IS_WINDOWS:
        return
    vk = resolve_vk(key)
    _send_inputs([_key_input(vk, key_up=False)])


def key_up(key: str) -> None:
    if not IS_WINDOWS:
        return
    vk = resolve_vk(key)
    _send_inputs([_key_input(vk, key_up=True)])


def key_press(key: str, duration: float = 0.05) -> None:
    if not IS_WINDOWS:
        return
    vk = resolve_vk(key)
    _send_inputs([_key_input(vk, key_up=False)])
    if duration > 0:
        time.sleep(duration)
    _send_inputs([_key_input(vk, key_up=True)])


def hotkey(keys: list[str], duration: float = 0.05) -> None:
    if not IS_WINDOWS or not keys:
        return
    vks = [resolve_vk(k) for k in keys]
    for vk in vks:
        _send_inputs([_key_input(vk, key_up=False)])
        time.sleep(0.01)
    if duration > 0:
        time.sleep(duration)
    for vk in reversed(vks):
        _send_inputs([_key_input(vk, key_up=True)])
        time.sleep(0.01)


def type_text(text: str, interval: float = 0.01) -> None:
    if not IS_WINDOWS or not text:
        return
    for ch in text:
        if ch == "\n":
            key_press("enter", duration=0.02)
        elif ch == "\t":
            key_press("tab", duration=0.02)
        else:
            code = ord(ch)
            down = INPUT(
                type=INPUT_KEYBOARD,
                ki=KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0),
            )
            up = INPUT(
                type=INPUT_KEYBOARD,
                ki=KEYBDINPUT(
                    wVk=0,
                    wScan=code,
                    dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                    time=0,
                    dwExtraInfo=0,
                ),
            )
            _send_inputs([down, up])
        if interval > 0:
            time.sleep(interval)


def _abs_mouse_coords(x: int, y: int) -> tuple[int, int]:
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    vh = max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    nx = int(((x - vx) * 65535) / max(1, vw - 1))
    ny = int(((y - vy) * 65535) / max(1, vh - 1))
    nx = max(0, min(65535, nx))
    ny = max(0, min(65535, ny))
    return nx, ny


def _resolve_xy(
    x: int,
    y: int,
    space: str,
    window: WindowInfo | None,
) -> tuple[int, int]:
    if space == "window" and window is not None:
        return window.rect.left + x, window.rect.top + y
    return x, y


def mouse_move_abs(x: int, y: int) -> None:
    if not IS_WINDOWS:
        return
    ensure_dpi_awareness()
    nx, ny = _abs_mouse_coords(x, y)
    _send_inputs(
        [
            INPUT(
                type=INPUT_MOUSE,
                mi=MOUSEINPUT(
                    dx=nx,
                    dy=ny,
                    mouseData=0,
                    dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                    time=0,
                    dwExtraInfo=0,
                ),
            )
        ]
    )


def mouse_move_rel(dx: int, dy: int) -> None:
    if not IS_WINDOWS:
        return
    _send_inputs(
        [
            INPUT(
                type=INPUT_MOUSE,
                mi=MOUSEINPUT(
                    dx=int(dx),
                    dy=int(dy),
                    mouseData=0,
                    dwFlags=MOUSEEVENTF_MOVE,
                    time=0,
                    dwExtraInfo=0,
                ),
            )
        ]
    )


def _button_flags(button: str) -> tuple[int, int, int]:
    mapping = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0),
        "x1": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON1),
        "x2": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON2),
    }
    return mapping[button]


def mouse_button(button: str, *, down: bool) -> None:
    if not IS_WINDOWS:
        return
    down_flag, up_flag, data = _button_flags(button)
    _send_inputs(
        [
            INPUT(
                type=INPUT_MOUSE,
                mi=MOUSEINPUT(
                    dx=0,
                    dy=0,
                    mouseData=data,
                    dwFlags=down_flag if down else up_flag,
                    time=0,
                    dwExtraInfo=0,
                ),
            )
        ]
    )


def mouse_click(button: str = "left", clicks: int = 1, hold: float = 0.03) -> None:
    if not IS_WINDOWS:
        return
    for idx in range(max(1, clicks)):
        mouse_button(button, down=True)
        if hold > 0:
            time.sleep(hold)
        mouse_button(button, down=False)
        if idx + 1 < clicks:
            time.sleep(0.06)


def mouse_scroll(delta: int) -> None:
    if not IS_WINDOWS:
        return
    _send_inputs(
        [
            INPUT(
                type=INPUT_MOUSE,
                mi=MOUSEINPUT(
                    dx=0,
                    dy=0,
                    mouseData=int(delta) * 120,
                    dwFlags=MOUSEEVENTF_WHEEL,
                    time=0,
                    dwExtraInfo=0,
                ),
            )
        ]
    )


def execute_input_sequence(req: InputSequenceRequest) -> InputSequenceResult:
    """Focus optional target window and execute an ordered list of input actions."""
    ensure_dpi_awareness()
    target_win: WindowInfo | None = None
    if req.focus_window is not None:
        fw = req.focus_window
        target_win = focus_window(
            hwnd=fw.hwnd,
            title_contains=fw.title_contains,
            process_name=fw.process_name,
            restore_if_minimized=fw.restore_if_minimized,
        )
        if target_win is None:
            return InputSequenceResult(
                ok=False,
                executed_count=0,
                message="Target focus window was not found",
            )
        time.sleep(0.05)

    executed = 0
    for action in req.actions:
        _run_single_action(action, target_win)
        executed += 1
        if req.delay_between_actions > 0 and executed < len(req.actions):
            time.sleep(req.delay_between_actions)

    return InputSequenceResult(
        ok=True,
        executed_count=executed,
        focused_window=target_win,
        message=f"Executed {executed} input action(s)",
    )


def _run_single_action(action: InputAction, target_win: WindowInfo | None) -> None:
    kind = action.type
    if kind == "sleep":
        time.sleep(max(0.0, action.seconds))
        return
    if kind == "key_down":
        if not action.key:
            raise ValueError("key_down requires 'key'")
        key_down(action.key)
        return
    if kind == "key_up":
        if not action.key:
            raise ValueError("key_up requires 'key'")
        key_up(action.key)
        return
    if kind in ("key_press", "key_hold"):
        if not action.key:
            raise ValueError(f"{kind} requires 'key'")
        key_press(action.key, duration=max(0.0, action.duration))
        return
    if kind == "hotkey":
        if not action.keys:
            raise ValueError("hotkey requires 'keys'")
        hotkey(action.keys, duration=max(0.0, action.duration))
        return
    if kind == "type_text":
        if action.text is None:
            raise ValueError("type_text requires 'text'")
        type_text(action.text, interval=max(0.0, action.duration) if action.duration < 0.1 else 0.01)
        return
    if kind == "mouse_move":
        if action.x is None or action.y is None:
            raise ValueError("mouse_move requires 'x' and 'y'")
        ax, ay = _resolve_xy(action.x, action.y, action.coordinate_space, target_win)
        mouse_move_abs(ax, ay)
        return
    if kind == "mouse_move_rel":
        mouse_move_rel(action.dx, action.dy)
        return
    if kind == "mouse_click":
        if action.x is not None and action.y is not None:
            ax, ay = _resolve_xy(action.x, action.y, action.coordinate_space, target_win)
            mouse_move_abs(ax, ay)
            time.sleep(0.02)
        mouse_click(button=action.button, clicks=action.clicks)
        return
    if kind == "mouse_down":
        if action.x is not None and action.y is not None:
            ax, ay = _resolve_xy(action.x, action.y, action.coordinate_space, target_win)
            mouse_move_abs(ax, ay)
            time.sleep(0.02)
        mouse_button(action.button, down=True)
        return
    if kind == "mouse_up":
        if action.x is not None and action.y is not None:
            ax, ay = _resolve_xy(action.x, action.y, action.coordinate_space, target_win)
            mouse_move_abs(ax, ay)
            time.sleep(0.02)
        mouse_button(action.button, down=False)
        return
    if kind == "mouse_scroll":
        mouse_scroll(action.delta)
        return
    if kind == "mouse_drag":
        if None in (action.x, action.y, action.end_x, action.end_y):
            raise ValueError("mouse_drag requires x, y, end_x, end_y")
        sx, sy = _resolve_xy(action.x, action.y, action.coordinate_space, target_win)  # type: ignore[arg-type]
        ex, ey = _resolve_xy(action.end_x, action.end_y, action.coordinate_space, target_win)  # type: ignore[arg-type]
        mouse_move_abs(sx, sy)
        time.sleep(0.02)
        mouse_button(action.button, down=True)
        steps = max(5, int(max(0.05, action.duration) / 0.015))
        for i in range(1, steps + 1):
            t = i / steps
            mouse_move_abs(int(sx + (ex - sx) * t), int(sy + (ey - sy) * t))
            time.sleep(max(0.005, action.duration / steps))
        mouse_button(action.button, down=False)
        return

    raise ValueError(f"Unknown input action type: {kind}")
