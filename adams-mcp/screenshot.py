#!/usr/bin/env python3
"""Screenshot toolkit (stdlib only): PrintWindow capture, PNG encoder, artifact validation.
截图工具链（纯 stdlib，无第三方依赖、无 COM）。

两条路线：

1. **引擎渲染**：Adams 的 `hardcopy view_name/window_name/page_name=...
   language=png|jpg|bmp image_width_height=1,1` 走 Adams 自己的渲染管线
   出图（不依赖窗口前台/遮挡）。实测参考：主视图 829×578 PNG ~1s、
   整窗 1024×738、绘图页 837×401（PostProcessor 需已打开，用 page_name）。
   陷阱：未显示的视图会回退成 PDF 冒充 .png；未打开的绘图页产 0 字节
   空文件——**产物必须校验 magic bytes**。

2. **窗口抓取**：`PrintWindow(hwnd, PW_RENDERFULLCONTENT=2)` 抓指定窗口
   （含对话框），DWM 合成渲染、遮挡无关。Information 弹窗实测
   219×127，文本与按钮清晰可见。QWidget 自绘窗口对 PrintWindow 响应良好。

本模块不做任何会话决策，只提供像素/文件级原语；会话编排在 session.py。
"""

from __future__ import annotations

import ctypes
import struct
import zlib
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

PW_RENDERFULLCONTENT = 2

# 各格式的 magic bytes（用于产物校验，防止 PDF/空文件冒充）
MAGIC: dict[str, bytes] = {
    "png": b"\x89PNG\r\n\x1a\n",
    "jpg": b"\xff\xd8",
    "bmp": b"BM",
}

MIME: dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "bmp": "image/bmp",
}


# --------------------------------------------------------------------------
# 窗口抓取（PrintWindow 路线）
# --------------------------------------------------------------------------
def capture_window(hwnd: int) -> tuple[int, int, bytes] | None:
    """抓取窗口内容，返回 (宽, 高, BGRA 像素)。失败返回 None。

    PrintWindow 走 DWM 合成渲染，窗口被遮挡/不在前台也能抓到（与
    BitBlt 屏幕抓拍不同）。Qt 自绘窗口（Adams 主窗/对话框）响应良好。
    """
    if not hwnd:
        return None
    rect = wintypes.RECT()
    if not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        return None
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None

    hwnd_dc = user32.GetWindowDC(wintypes.HWND(hwnd))
    if not hwnd_dc:
        return None
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, w, h)
    if not mem_dc or not bmp:
        if hwnd_dc:
            user32.ReleaseDC(wintypes.HWND(hwnd), hwnd_dc)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        return None
    gdi32.SelectObject(mem_dc, bmp)
    ok = bool(user32.PrintWindow(wintypes.HWND(hwnd), mem_dc, PW_RENDERFULLCONTENT))
    if not ok:
        # 个别窗口不响应 DWM 标志，退回不带标志的 WM_PRINT 路径
        ok = bool(user32.PrintWindow(wintypes.HWND(hwnd), mem_dc, 0))
    # BITMAPINFOHEADER：负高度 = 自顶向下
    bmi = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    got = gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, bmi, 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(wintypes.HWND(hwnd), hwnd_dc)
    if not ok or got != h:
        return None
    return w, h, buf.raw


# --------------------------------------------------------------------------
# 最小 PNG 编码器（BGRA 像素 → PNG 字节，无 PIL 依赖）
# --------------------------------------------------------------------------
def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def to_png(bgra: bytes, width: int, height: int) -> bytes:
    """BGRA 原始像素 → PNG 字节（颜色类型 6=RGBA，行过滤 0=None）。"""
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        row = bgra[y * stride:(y + 1) * stride]
        raw.append(0)  # filter type: None
        for x in range(width):
            b, g, r, a = row[x * 4:x * 4 + 4]
            raw += bytes((r, g, b, a))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
            + _png_chunk(b"IEND", b""))


# --------------------------------------------------------------------------
# 产物校验（回执成功 ≠ 产物可用）
# --------------------------------------------------------------------------
def validate_artifact(path: Path, fmt: str) -> tuple[bool, str]:
    """校验截图产物：存在、非空、magic bytes 匹配。返回 (ok, reason)。"""
    if not path.exists():
        return False, "产物文件不存在（Adams 可能静默未产出）"
    size = path.stat().st_size
    if size == 0:
        return False, "产物是 0 字节空文件（目标未显示或不在可渲染状态）"
    try:
        with path.open("rb") as fh:
            head = fh.read(8)
    except OSError as exc:
        return False, f"产物读取失败：{exc}"
    if not head.startswith(MAGIC.get(fmt, b"")):
        real = head[:4]
        return False, (
            f"产物不是有效的 {fmt.upper()}（magic={real!r}）——目标视图可能"
            "未显示，Adams 回退到了打印/PDF 路径")
    return True, ""


def image_dimensions(data: bytes, fmt: str) -> tuple[int, int] | None:
    """从图像字节里读宽高。PNG/BMP 读头部；JPEG 扫 SOF 段。"""
    try:
        if fmt == "png":
            if len(data) < 24 or data[:8] != MAGIC["png"]:
                return None
            w, h = struct.unpack(">II", data[16:24])
            return w, h
        if fmt == "bmp":
            if len(data) < 26 or data[:2] != MAGIC["bmp"]:
                return None
            w, h = struct.unpack("<ii", data[18:26])
            return abs(w), abs(h)
        if fmt == "jpg":
            if len(data) < 4 or data[:2] != MAGIC["jpg"]:
                return None
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    hgt, wid = struct.unpack(">HH", data[i + 5:i + 9])
                    return wid, hgt
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
                i += 2 + seg_len
            return None
    except (struct.error, IndexError):
        return None
    return None
