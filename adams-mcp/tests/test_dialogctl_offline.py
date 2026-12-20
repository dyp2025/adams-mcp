#!/usr/bin/env python3
"""对话框动作（dialogctl.py）的离线测试：tkinter 真窗口 + 真实 PostMessage，不需要 Adams。

验的是三件事：
  1. post_enter 能把回车投进指定窗口并触发默认按钮（单按钮自动确认的机制核心）；
  2. post_esc 触发取消绑定；
  3. confirm_dialogs 封装：投递后窗口关闭的判定与重试路径（用假标题回调）。

跑法：
    python tests\\test_dialogctl_offline.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import dialogctl  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def pump(root, deadline: float):
    """驱动 Tk 事件循环直到 deadline，吞掉窗口已销毁的异常。"""
    import tkinter as tk
    while time.time() < deadline:
        try:
            root.update()
        except tk.TclError:
            return
        time.sleep(0.03)


def main() -> int:
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()  # 隐藏根窗口，只测对话框本身

    try:
        print("== 1. 回车触发对话框确认处理（弹窗弹出时自带焦点的场景） ==")
        dlg = tk.Toplevel(root)
        dlg.title("Question")
        state = {"ok": False, "esc": False}
        # 用对话框级 <Return> 绑定模拟"回车=确认"语义（Tk 的 default-button 机制
        # 有平台怪癖，不在这里验证；Qt 对话框的默认按钮行为留给真机测试）。
        dlg.bind("<Return>", lambda e: (state.update(ok=True), dlg.destroy()))
        tk.Label(dlg, text="probe text").pack(padx=20, pady=10)
        dlg.update()
        dlg.lift()
        dlg.focus_force()  # 模拟模态弹窗弹出时的状态：该窗口持有键盘焦点
        dlg.update()
        hwnd = dlg.winfo_id()
        posted = dialogctl.post_enter(hwnd)
        check("消息投递成功", posted is True, str(posted))
        pump(root, time.time() + 3)
        check("回车触发了确认处理", state["ok"] is True, str(state))

        print("\n== 2. Esc 触发取消绑定（焦点在对话框） ==")
        dlg2 = tk.Toplevel(root)
        dlg2.title("Warning")
        dlg2.bind("<Escape>", lambda e: (state.update(esc=True), dlg2.destroy()))
        tk.Label(dlg2, text="warning text").pack()
        dlg2.update()
        dlg2.lift()
        dlg2.focus_force()
        dlg2.update()
        hwnd2 = dlg2.winfo_id()
        posted2 = dialogctl.post_esc(hwnd2)
        check("Esc 消息投递成功", posted2 is True, str(posted2))
        pump(root, time.time() + 3)
        check("Esc 触发了取消绑定", state["esc"] is True, str(state))

        print("\n== 3. confirm_dialogs 封装（假标题回调） ==")
        # 用活窗口的 hwnd，保证消息能投递；标题回调模拟"关了/没关"两种结果。
        dlg3 = tk.Toplevel(root)
        dlg3.title("Question")
        dlg3.update()
        hwnd3 = dlg3.winfo_id()
        # 模拟：确认后窗口标题从枚举结果里消失 → closed=True
        titles = {"Question": False}
        res = dialogctl.confirm_dialogs(
            [{"hwnd": hwnd3, "title": "Question"}],
            lambda: [t for t, alive in titles.items() if alive],
            settle_s=0.2,
        )
        check("confirm_dialogs 记录动作且判定关闭",
              len(res) == 1 and res[0]["posted"] is True and res[0]["closed"] is True,
              str(res))
        # 模拟：窗口还在（确认失败场景）→ 会走一次重试
        titles2 = {"Question": True}
        res2 = dialogctl.confirm_dialogs(
            [{"hwnd": hwnd3, "title": "Question"}],
            lambda: [t for t, alive in titles2.items() if alive],
            settle_s=0.2,
        )
        check("窗口未关时走重试且记录 retried",
              res2[0]["retried"] is True and res2[0]["closed"] is False, str(res2))
        dlg3.destroy()

        print("\n== 3.5. post_close 关闭普通窗口 ==")
        dlg4 = tk.Toplevel(root)
        dlg4.title("Information")
        dlg4.update()
        hwnd4 = dlg4.winfo_id()
        posted4 = dialogctl.post_close(hwnd4)
        pump(root, time.time() + 2)
        try:
            still_alive = bool(dlg4.winfo_exists())
        except tk.TclError:
            still_alive = False
        check("WM_CLOSE 关闭了窗口", posted4 is True and not still_alive,
              f"posted={posted4} alive={still_alive}")

        print("\n== 3.7. post_click 投递 WM_LBUTTONDOWN/UP（纯 Win32 窗口验送达） ==")
        # Tk 会忽略注入的鼠标消息（实测），所以送达语义用纯 Win32 窗口验：
        # WndProc 记录收到的消息与 lParam 坐标。
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        WNDPROC = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
            wintypes.WPARAM, wintypes.LPARAM)
        received: list[tuple] = []
        user32.DefWindowProcW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t

        @WNDPROC
        def _proc(hwnd, msg, wp, lp):
            if msg in (dialogctl.WM_LBUTTONDOWN, dialogctl.WM_LBUTTONUP):
                received.append((msg, lp & 0xFFFF, (lp >> 16) & 0xFFFF))
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        hinst = ctypes.windll.kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = _proc
        wc.hInstance = hinst
        wc.lpszClassName = "ShotClickTest"
        assert user32.RegisterClassW(ctypes.byref(wc)), "RegisterClass failed"
        hwnd_win = user32.CreateWindowExW(
            0, "ShotClickTest", "ShotClickTest", 0x00CF0000,  # WS_OVERLAPPEDWINDOW
            100, 100, 300, 200, 0, 0, hinst, None)
        assert hwnd_win, "CreateWindowEx failed"
        user32.ShowWindow(wintypes.HWND(hwnd_win), 1)

        def pump_ms(ms: int) -> None:
            msg = wintypes.MSG()
            end = time.time() + ms / 1000.0
            while time.time() < end:
                while user32.PeekMessageW(ctypes.byref(msg), 0, 0, 0, 1):
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                time.sleep(0.01)

        posted_win = dialogctl.post_click(int(hwnd_win), 50, 60)
        pump_ms(300)
        check("WM_LBUTTONDOWN/UP 送达且 lParam 坐标正确",
              posted_win is True
              and (dialogctl.WM_LBUTTONDOWN, 50, 60) in received
              and (dialogctl.WM_LBUTTONUP, 50, 60) in received,
              f"posted={posted_win} received={received}")
        off_win = dialogctl.client_offset(int(hwnd_win))
        check("client_offset 读出真实边框偏移（Win32 标准窗非零）",
              off_win is not None and off_win[0] > 0 and off_win[1] > 0,
              str(off_win))
        print("\n== 3.75. post_text 投递 WM_CHAR 序列（含退格与 Unicode） ==")
        chars: list[int] = []
        keys: list[int] = []

        @WNDPROC
        def _proc2(hwnd, msg, wp, lp):
            if msg == dialogctl.WM_CHAR:
                chars.append(wp)
            elif msg == dialogctl.WM_KEYDOWN:
                keys.append(wp)
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        wc2 = WNDCLASSW()
        wc2.lpfnWndProc = _proc2
        wc2.hInstance = hinst
        wc2.lpszClassName = "ShotTypeTest"
        assert user32.RegisterClassW(ctypes.byref(wc2)), "RegisterClass failed"
        hwnd_t = user32.CreateWindowExW(
            0, "ShotTypeTest", "ShotTypeTest", 0x00CF0000,
            100, 100, 300, 200, 0, 0, hinst, None)
        assert hwnd_t, "CreateWindowEx failed"
        posted_t = dialogctl.post_text(int(hwnd_t), "Hi你A", clear_chars=2)
        pump_ms(300)
        # 注：WndProc 里 DefWindowProc 会把退格键翻译成 WM_CHAR('\\b')，
        # 所以 chars 尾部多 4 个 8——真实应用的 TranslateMessage 也如此，
        # Qt 输入框会忽略不可打印的 '\\b'（真机验证确认）。
        check("WM_CHAR 按 UTF-16 码元逐个送达（H,i,你,A 前缀）",
              chars[:4] == [ord("H"), ord("i"), ord("你"), ord("A")]
              and len(chars) == 8,
              f"chars={chars}")
        check("退格 2 次 = 2 个 WM_KEYDOWN(VK_BACK)",
              keys == [dialogctl.VK_BACK, dialogctl.VK_BACK], f"keys={keys}")
        check("返回值 = 字符消息数（2 退格 + 4 字符）", posted_t == 6,
              str(posted_t))
        user32.DestroyWindow(wintypes.HWND(hwnd_t))

        user32.DestroyWindow(wintypes.HWND(hwnd_win))

        print("\n== 3.8. client_offset 换算（窗口坐标 → 客户区坐标） ==")
        dlg6 = tk.Toplevel(root)
        dlg6.title("OffsetTest")
        tk.Label(dlg6, text="x").pack()
        dlg6.update()
        hwnd6 = dlg6.winfo_id()
        off = dialogctl.client_offset(hwnd6)
        check("偏移可读且非负",
              off is not None and off[0] >= 0 and off[1] >= 0, str(off))
        check("偏移量合理（边框+标题栏 < 100px）",
              off is not None and off[0] < 100 and off[1] < 100, str(off))
        dlg6.destroy()
        check("无效 hwnd → None", dialogctl.client_offset(0) is None)

        print("\n== 4. 日志留痕 ==")
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            dialogctl.append_log(tmp, {"action": "confirm_once", "results": res})
            dialogctl.append_log(tmp, {"action": "confirm_once", "results": res})
            path = Path(tmp) / "autoconfirm.log"
            rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
            check("日志追加且带时间戳", len(rows) == 2 and "ts" in rows[0], str(rows))
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
