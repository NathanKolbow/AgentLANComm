"""Fast screen and window capture using mss + Pillow (with Win32 PrintWindow fallback)."""

from __future__ import annotations

import base64
import ctypes
import io
import sys
import time
from ctypes import wintypes
import mss
from PIL import Image, ImageDraw

from .models import CaptureRequest, CaptureResult, WindowInfo
from .win32_windows import ensure_dpi_awareness, find_window, focus_window

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    PW_RENDERFULLCONTENT = 0x00000002
    DIB_RGB_COLORS = 0
    BI_RGB = 0

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]


def get_primary_resolution() -> tuple[int, int] | None:
    try:
        ensure_dpi_awareness()
        with mss.MSS() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            return int(mon["width"]), int(mon["height"])
    except Exception:
        return None


def _print_window_image(win: WindowInfo) -> Image.Image | None:
    """Capture a window offscreen using Win32 PrintWindow(PW_RENDERFULLCONTENT)."""
    if not IS_WINDOWS:
        return None
    width = win.rect.width
    height = win.rect.height
    if width <= 0 or height <= 0:
        return None

    hwnd = wintypes.HWND(win.hwnd)
    hwnd_dc = user32.GetWindowDC(hwnd)
    if not hwnd_dc:
        return None

    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    old_bmp = gdi32.SelectObject(mem_dc, bmp)
    try:
        ok = user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT)
        if not ok:
            return None

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = width
        bmi.biHeight = -height  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = BI_RGB

        buf_size = width * height * 4
        buffer = ctypes.create_string_buffer(buf_size)
        bits = gdi32.GetDIBits(mem_dc, bmp, 0, height, buffer, ctypes.byref(bmi), DIB_RGB_COLORS)
        if bits == 0:
            return None

        img = Image.frombuffer("RGBA", (width, height), buffer, "raw", "BGRA", 0, 1).convert("RGB")
        # Detect completely black frame (some exclusive fullscreen/DX12 windows reject PrintWindow)
        extrema = img.getextrema()
        if extrema == ((0, 0), (0, 0), (0, 0)):
            return None
        return img
    finally:
        gdi32.SelectObject(mem_dc, old_bmp)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


def _resize_and_encode(
    img: Image.Image,
    *,
    max_width: int,
    max_height: int,
    fmt: str,
    quality: int,
) -> tuple[bytes, int, int]:
    if max_width > 0 and max_height > 0:
        if img.width > max_width or img.height > max_height:
            img = img.copy()
            img.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    fmt_lower = fmt.lower()
    if fmt_lower == "png":
        img.save(buf, format="PNG", optimize=True)
    else:
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.save(buf, format="JPEG", quality=max(10, min(95, quality)))
    return buf.getvalue(), img.width, img.height


def capture_screen(req: CaptureRequest) -> CaptureResult:
    """Capture either a full monitor or a specific window."""
    ensure_dpi_awareness()
    ts = time.time()
    win_info: WindowInfo | None = None

    with mss.MSS() as sct:
        if req.target == "window":
            if req.focus_before_capture:
                win_info = focus_window(
                    hwnd=req.hwnd,
                    title_contains=req.title_contains,
                    process_name=req.process_name,
                    restore_if_minimized=True,
                )
                time.sleep(0.1)
            else:
                win_info = find_window(
                    hwnd=req.hwnd,
                    title_contains=req.title_contains,
                    process_name=req.process_name,
                )

            if win_info is None:
                return CaptureResult(
                    ok=False,
                    width=0,
                    height=0,
                    format=req.format,
                    image_base64="",
                    timestamp=ts,
                    message="Target window not found",
                )

            img: Image.Image | None = None
            if win_info.is_minimized and req.use_print_window_fallback:
                img = _print_window_image(win_info)

            if img is None:
                vscreen = sct.monitors[0]
                left = max(vscreen["left"], win_info.rect.left)
                top = max(vscreen["top"], win_info.rect.top)
                right = min(vscreen["left"] + vscreen["width"], win_info.rect.right)
                bottom = min(vscreen["top"] + vscreen["height"], win_info.rect.bottom)
                w = right - left
                h = bottom - top

                if w > 0 and h > 0:
                    raw = sct.grab({"left": left, "top": top, "width": w, "height": h})
                    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                elif req.use_print_window_fallback:
                    img = _print_window_image(win_info)

            if img is None:
                return CaptureResult(
                    ok=False,
                    width=0,
                    height=0,
                    format=req.format,
                    image_base64="",
                    window=win_info,
                    timestamp=ts,
                    message="Window has zero visible area and PrintWindow failed",
                )
        else:
            mon_idx = req.monitor if 0 <= req.monitor < len(sct.monitors) else 1
            raw = sct.grab(sct.monitors[mon_idx])
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    encoded, out_w, out_h = _resize_and_encode(
        img,
        max_width=req.max_width,
        max_height=req.max_height,
        fmt=req.format,
        quality=req.quality,
    )
    b64 = base64.b64encode(encoded).decode("ascii")
    return CaptureResult(
        ok=True,
        width=out_w,
        height=out_h,
        format=req.format,
        image_base64=b64,
        window=win_info,
        timestamp=ts,
        message="Captured successfully",
    )


def compose_side_by_side(
    panels: list[tuple[str, bytes]],
    *,
    fmt: str = "jpeg",
    quality: int = 82,
    header_height: int = 32,
) -> tuple[bytes, int, int]:
    """Combine multiple labeled screenshots side by side into one comparison image."""
    images: list[tuple[str, Image.Image]] = []
    for label, raw_bytes in panels:
        img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
        images.append((label, img))

    if not images:
        raise ValueError("No panels supplied for side-by-side composition")

    max_h = max(im.height for _, im in images)
    total_w = sum(im.width for _, im in images)
    canvas = Image.new("RGB", (total_w, max_h + header_height), (24, 24, 28))
    draw = ImageDraw.Draw(canvas)

    x_offset = 0
    for idx, (label, im) in enumerate(images):
        draw.rectangle([x_offset, 0, x_offset + im.width - 1, header_height - 1], fill=(38, 42, 52))
        draw.text((x_offset + 10, 9), label, fill=(240, 244, 255))
        canvas.paste(im, (x_offset, header_height))
        if idx > 0:
            draw.line([(x_offset, 0), (x_offset, max_h + header_height)], fill=(90, 98, 120), width=2)
        x_offset += im.width

    return _resize_and_encode(canvas, max_width=0, max_height=0, fmt=fmt, quality=quality)
