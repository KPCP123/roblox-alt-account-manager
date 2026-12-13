# roblox_alt_manager/icons.py
from __future__ import annotations

import base64
import ctypes
import struct
import zlib
from ctypes import wintypes
from pathlib import Path

_BI_RGB = 0
_DIB_RGB_COLORS = 0

_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)


class _IconInfo(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


class _Bitmap(ctypes.Structure):
    _fields_ = [
        ("bmType", wintypes.LONG),
        ("bmWidth", wintypes.LONG),
        ("bmHeight", wintypes.LONG),
        ("bmWidthBytes", wintypes.LONG),
        ("bmPlanes", wintypes.WORD),
        ("bmBitsPixel", wintypes.WORD),
        ("bmBits", ctypes.c_void_p),
    ]


class _BitmapInfoHeader(ctypes.Structure):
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


_shell32.ExtractIconExW.argtypes = [
    wintypes.LPCWSTR,
    ctypes.c_int,
    ctypes.POINTER(wintypes.HICON),
    ctypes.POINTER(wintypes.HICON),
    wintypes.UINT,
]
_shell32.ExtractIconExW.restype = wintypes.UINT

_user32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.POINTER(_IconInfo)]
_user32.GetIconInfo.restype = wintypes.BOOL

_user32.DestroyIcon.argtypes = [wintypes.HICON]
_user32.DestroyIcon.restype = wintypes.BOOL

_user32.GetDC.argtypes = [wintypes.HWND]
_user32.GetDC.restype = wintypes.HDC

_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.ReleaseDC.restype = ctypes.c_int

_gdi32.GetObjectW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p]
_gdi32.GetObjectW.restype = ctypes.c_int

_gdi32.GetDIBits.argtypes = [
    wintypes.HDC,
    wintypes.HBITMAP,
    wintypes.UINT,
    wintypes.UINT,
    ctypes.c_void_p,
    ctypes.POINTER(_BitmapInfoHeader),
    wintypes.UINT,
]
_gdi32.GetDIBits.restype = ctypes.c_int

_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteObject.restype = wintypes.BOOL


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def encode_rgba_png(width: int, height: int, rgba: bytes) -> bytes:
    if width <= 0 or height <= 0:
        raise ValueError("PNG dimensions must be positive")
    expected = width * height * 4
    if len(rgba) != expected:
        raise ValueError(f"Expected {expected} RGBA bytes, got {len(rgba)}")
    stride = width * 4
    raw_rows = b"".join(b"\x00" + rgba[y * stride : (y + 1) * stride] for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw_rows, level=6))
        + _png_chunk(b"IEND", b"")
    )


# shortcut: Nearest-neighbor icon scaling via stdlib PNG encoder instead of Pillow Lanczos resampling, upgrade if launcher icons look aliased at high DPI.
def _resize_rgba(src_w: int, src_h: int, rgba: bytearray, dst_size: int) -> bytes:
    if src_w == dst_size and src_h == dst_size:
        return bytes(rgba)
    out = bytearray(dst_size * dst_size * 4)
    for dy in range(dst_size):
        sy = min(src_h - 1, (dy * src_h) // dst_size)
        for dx in range(dst_size):
            sx = min(src_w - 1, (dx * src_w) // dst_size)
            si = (sy * src_w + sx) * 4
            di = (dy * dst_size + dx) * 4
            out[di : di + 4] = rgba[si : si + 4]
    return bytes(out)


def _read_bitmap_bgra(hdc: wintypes.HDC, hbm: wintypes.HBITMAP, w: int, h: int) -> bytearray | None:
    bmi = _BitmapInfoHeader()
    bmi.biSize = ctypes.sizeof(_BitmapInfoHeader)
    bmi.biWidth = w
    bmi.biHeight = -h  # negative height requests top-down DIB
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = _BI_RGB
    buf = (ctypes.c_ubyte * (w * h * 4))()
    rows = _gdi32.GetDIBits(hdc, hbm, 0, h, ctypes.byref(buf), ctypes.byref(bmi), _DIB_RGB_COLORS)
    if rows == 0:
        return None
    return bytearray(buf)


def extract_exe_icon_png(exe_path: Path | str, size: int = 16) -> bytes | None:
    path = Path(exe_path)
    if not path.is_file():
        return None

    small = wintypes.HICON()
    large = wintypes.HICON()
    count = _shell32.ExtractIconExW(str(path), 0, ctypes.byref(large), ctypes.byref(small), 1)
    if count == 0 or (not small.value and not large.value):
        return None

    chosen = small if small.value else large
    other = large if chosen is small else small
    if other.value:
        _user32.DestroyIcon(other)

    info = _IconInfo()
    hdc = wintypes.HDC()
    try:
        if not _user32.GetIconInfo(chosen, ctypes.byref(info)):
            return None

        target_bm = info.hbmColor if info.hbmColor else info.hbmMask
        if not target_bm:
            return None

        bm = _Bitmap()
        if _gdi32.GetObjectW(target_bm, ctypes.sizeof(_Bitmap), ctypes.byref(bm)) == 0:
            return None
        w, h = int(bm.bmWidth), int(bm.bmHeight)
        if not info.hbmColor and h >= 2 * w:
            h //= 2
        if w <= 0 or h <= 0:
            return None

        hdc = _user32.GetDC(None)
        if not hdc:
            return None

        if info.hbmColor:
            bgra = _read_bitmap_bgra(hdc, info.hbmColor, w, h)
            if bgra is None:
                return None
            rgba = bytearray(len(bgra))
            has_alpha = False
            for i in range(0, len(bgra), 4):
                b, g, r, a = bgra[i], bgra[i + 1], bgra[i + 2], bgra[i + 3]
                rgba[i], rgba[i + 1], rgba[i + 2], rgba[i + 3] = r, g, b, a
                if a:
                    has_alpha = True
            if not has_alpha and info.hbmMask:
                mask = _read_bitmap_bgra(hdc, info.hbmMask, w, h)
                if mask is not None:
                    for i in range(0, len(rgba), 4):
                        rgba[i + 3] = 0 if mask[i] > 127 else 255
                else:
                    for i in range(3, len(rgba), 4):
                        rgba[i] = 255
        else:
            mask = _read_bitmap_bgra(hdc, info.hbmMask, w, h)
            if mask is None:
                return None
            rgba = bytearray(w * h * 4)
            for i in range(0, len(rgba), 4):
                opaque = mask[i] == 0
                rgba[i : i + 4] = bytes((220, 220, 224, 255 if opaque else 0))

        scaled = _resize_rgba(w, h, rgba, size)
        return encode_rgba_png(size, size, scaled)
    except Exception:
        return None
    finally:
        if hdc:
            _user32.ReleaseDC(None, hdc)
        if info.hbmColor:
            _gdi32.DeleteObject(info.hbmColor)
        if info.hbmMask:
            _gdi32.DeleteObject(info.hbmMask)
        if chosen and chosen.value:
            _user32.DestroyIcon(chosen)


def make_fallback_icon_png(kind: str = "launcher", size: int = 16) -> bytes:
    grid = bytearray(16 * 16 * 4)

    def _px(x: int, y: int, r: int, g: int, b: int, a: int = 255) -> None:
        if 0 <= x < 16 and 0 <= y < 16:
            idx = (y * 16 + x) * 4
            grid[idx : idx + 4] = bytes((r, g, b, a))

    if kind == "user":
        # Monochrome dark circle + light user silhouette
        for y in range(16):
            for x in range(16):
                dx, dy = x - 7.5, y - 7.5
                if dx * dx + dy * dy <= 52:
                    _px(x, y, 42, 42, 48, 255)
        for y in range(4, 8):
            for x in range(6, 10):
                if (x - 7.5) ** 2 + (y - 5.5) ** 2 <= 3.5:
                    _px(x, y, 210, 210, 218, 255)
        for y in range(9, 13):
            for x in range(4, 12):
                if (x - 7.5) ** 2 / 14.0 + (y - 12.0) ** 2 / 10.0 <= 1.0:
                    _px(x, y, 185, 185, 194, 255)
    else:
        # Monochrome rounded square + tilted play square glyph
        for y in range(1, 15):
            for x in range(1, 15):
                if (x in (1, 14) and y in (1, 14)):
                    continue
                _px(x, y, 42, 42, 48, 255)
        for y in range(5, 11):
            for x in range(5, 11):
                _px(x, y, 224, 224, 232, 255)
        for y in range(7, 9):
            for x in range(7, 9):
                _px(x, y, 28, 28, 32, 255)

    scaled = _resize_rgba(16, 16, grid, size)
    return encode_rgba_png(size, size, scaled)


def png_to_data_uri(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")
