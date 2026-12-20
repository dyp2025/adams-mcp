# -*- coding: utf-8 -*-
"""Capture a window image via PrintWindow.
抓取指定窗口为 PNG（用于读取 Adams 的对话框/命令导航器）。

两种方式：
  * `--method print`（默认）：用 PrintWindow 直接渲染窗口内容，**窗口被遮挡也能抓**，
    且不抢焦点。
  * `--method screen`：按窗口矩形截屏，只适合窗口在最前面的情况。

用法：
    python tools/capture_window.py --list
    python tools/capture_window.py --title "Command Navigator" --out out.png
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import sys

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

PW_RENDERFULLCONTENT = 0x00000002
SRCCOPY = 0x00CC0020
BI_RGB = 0
DIB_RGB_COLORS = 0


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


def windows() -> list[tuple[int, str, tuple[int, int, int, int]]]:
    found: list[tuple[int, str, tuple[int, int, int, int]]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        found.append((hwnd, buf.value, (rect.left, rect.top, rect.right, rect.bottom)))
        return True

    user32.EnumWindows(cb, 0)
    return found


def capture_print(hwnd: int, out: str) -> tuple[int, int]:
    """PrintWindow 渲染到内存位图，再交给 Pillow。窗口被遮挡也能抓到内容。"""
    from PIL import Image

    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0:
        raise RuntimeError(f"窗口尺寸异常：{width}x{height}")

    hdc_window = user32.GetWindowDC(hwnd)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_window)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_window, width, height)
    gdi32.SelectObject(hdc_mem, hbmp)
    user32.PrintWindow(hwnd, hdc_mem, PW_RENDERFULLCONTENT)

    info = BITMAPINFO()
    info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    info.bmiHeader.biWidth = width
    info.bmiHeader.biHeight = -height  # 自上而下
    info.bmiHeader.biPlanes = 1
    info.bmiHeader.biBitCount = 32
    info.bmiHeader.biCompression = BI_RGB

    buf = ctypes.create_string_buffer(width * height * 4)
    gdi32.GetDIBits(hdc_mem, hbmp, 0, height, buf, ctypes.byref(info), DIB_RGB_COLORS)

    img = Image.frombuffer("RGBA", (width, height), buf, "raw", "BGRA", 0, 1).convert("RGB")
    img.save(out)

    gdi32.DeleteObject(hbmp)
    gdi32.DeleteDC(hdc_mem)
    user32.ReleaseDC(hwnd, hdc_window)
    return img.size


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--title", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--method", choices=["print", "screen"], default="print")
    ap.add_argument("--front", action="store_true",
                    help="临时把窗口提到最前，截屏后恢复原焦点")
    args = ap.parse_args(argv)

    wins = windows()
    if args.list or not args.title:
        for hwnd, title, rect in wins:
            if any(k in title for k in ("Adams", "Navigator", "View", "Car")):
                parent = user32.GetParent(hwnd)
                print(f"{hwnd:>10}  parent={parent:<10} {rect}  {title!r}")
        return 0

    match = [w for w in wins if args.title.lower() in w[1].lower()]
    if not match:
        print(f"没有标题含 {args.title!r} 的可见窗口", file=sys.stderr)
        return 1
    hwnd, title, rect = match[0]
    print(f"capture {hwnd} {title!r} rect={rect} method={args.method} front={args.front}")

    if args.front:
        import time

        from PIL import ImageGrab

        previous = user32.GetForegroundWindow()
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.6)
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        img = ImageGrab.grab(
            bbox=(rect.left, rect.top, rect.right, rect.bottom), all_screens=True
        )
        img.save(args.out)
        if previous:
            user32.SetForegroundWindow(previous)
        print(f"saved {args.out} {img.size} (front)")
        return 0

    if args.method == "screen":
        from PIL import ImageGrab

        img = ImageGrab.grab(bbox=rect, all_screens=True)
        img.save(args.out)
        print(f"saved {args.out} {img.size}")
        return 0

    size = capture_print(hwnd, args.out)
    print(f"saved {args.out} {size}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
