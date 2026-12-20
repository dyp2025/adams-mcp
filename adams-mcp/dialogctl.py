"""Dialog actions at the keyboard-message level (pure user32, no COM).
对话框动作（键盘消息级）：纯 user32 API，无 COM、无第三方依赖。

设计决定：
  * 只向**指定窗口**投递按键消息（PostMessage），不动真实鼠标/光标、
    不依赖全局焦点——用户同时在其它应用操作时互不干扰；
  * 消息发给已消失的窗口只会落空，**不可能误点到别的东西**；
  * 单按钮自动确认 = 向模态对话框发回车（激活默认按钮，Qt 对话框标准行为）。

能力边界：
  * 回车=默认按钮、Esc=取消/关闭；多按钮弹窗的**非默认选项**键盘选不中，
    由坐标点击（dialog_click）或控件导出（dialog_inspect）补充；
  * 若窗口不在前台，投递的消息由目标窗口自身的事件循环处理——Qt 对
    PostMessage 的 WM_KEYDOWN 会分发给窗口内焦点控件，通常有效；
    不生效时 confirm_dialogs 会做一次"还原+置前"重试（有界）。
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
SW_RESTORE = 9

DEFAULT_SETTLE_S = 1.2


def post_key(hwnd: int, vk: int) -> bool:
    """向窗口投递一次按键（按下+抬起）。返回是否投递成功（消息入队）。"""
    if not hwnd:
        return False
    down = user32.PostMessageW(wintypes.HWND(hwnd), WM_KEYDOWN, vk, 0)
    up = user32.PostMessageW(wintypes.HWND(hwnd), WM_KEYUP, vk, 0)
    return bool(down) and bool(up)


def post_enter(hwnd: int) -> bool:
    return post_key(hwnd, VK_RETURN)


def post_esc(hwnd: int) -> bool:
    return post_key(hwnd, VK_ESCAPE)


WM_CLOSE = 0x0010


def post_close(hwnd: int) -> bool:
    """向窗口投递关闭消息（等价于点标题栏 X / 关闭按钮）。

    用于清理顺带弹出的普通窗口（如读模型时弹出的 Information）——它不是
    确认动作，只是"这个窗口不需要了，关掉"。投递给已消失窗口只会落空。
    """
    if not hwnd:
        return False
    return bool(user32.PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0))


WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001


class WINDOWINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcWindow", wintypes.RECT),
        ("rcClient", wintypes.RECT),
        ("dwStyle", wintypes.DWORD),
        ("dwExStyle", wintypes.DWORD),
        ("dwWindowStatus", wintypes.DWORD),
        ("cxWindowBorders", wintypes.UINT),
        ("cyWindowBorders", wintypes.UINT),
        ("atomWindowType", wintypes.WORD),
        ("wCreatorVersion", wintypes.WORD),
    ]


def client_offset(hwnd: int) -> tuple[int, int] | None:
    """窗口坐标（含标题栏/边框，即截图像素坐标）→ 客户区坐标的偏移。

    截图（PrintWindow/GetWindowRect）的原点在窗口左上角（含非客户区），
    而 WM_LBUTTONDOWN 的坐标是客户区坐标——用 GetWindowInfo 的 rcClient
    与 rcWindow 差值换算。窗口无效时返回 None。
    """
    if not hwnd:
        return None
    info = WINDOWINFO()
    info.cbSize = ctypes.sizeof(WINDOWINFO)
    if not user32.GetWindowInfo(wintypes.HWND(hwnd), ctypes.byref(info)):
        return None
    return (info.rcClient.left - info.rcWindow.left,
            info.rcClient.top - info.rcWindow.top)


def post_click(hwnd: int, client_x: int, client_y: int) -> bool:
    """向窗口投递一次左键点击（按下+抬起），坐标为客户区坐标。

    与 post_key 同路线：消息级投递、不动真实鼠标、不依赖全局焦点——
    目标窗口的事件循环把鼠标消息按坐标命中子控件（Qt 对顶级窗口收到的
    WM_LBUTTONDOWN 会做命中测试）。窗口已消失时消息只会落空。
    """
    if not hwnd:
        return False
    lparam = (int(client_y) << 16) | (int(client_x) & 0xFFFF)
    down = user32.PostMessageW(wintypes.HWND(hwnd), WM_LBUTTONDOWN,
                               MK_LBUTTON, lparam)
    up = user32.PostMessageW(wintypes.HWND(hwnd), WM_LBUTTONUP, 0, lparam)
    return bool(down) and bool(up)


WM_CHAR = 0x0102
VK_BACK = 0x08


def focus_window(hwnd: int) -> bool:
    """尽力把键盘焦点交给目标窗口（跨进程，经典三步）。

    WM_CHAR/WM_KEYDOWN 由拥有 Win32 键盘焦点的窗口路由给内部焦点控件——
    非模态/脚本弹出的窗口没有焦点时，投递的文本会被别处吞掉（无焦点窗口的输入控件收不到 WM_CHAR）。三步：还原显示 → 置前（前台锁可能
    拒绝，尽力而为）→ AttachThreadInput + SetFocus（跨进程 SetFocus 的
    标准做法）。任何一步失败都不抛异常，返回是否执行了 SetFocus。
    """
    if not hwnd:
        return False
    try:
        user32.ShowWindow(wintypes.HWND(hwnd), SW_RESTORE)
        user32.SetForegroundWindow(wintypes.HWND(hwnd))
        our_tid = kernel32.GetCurrentThreadId()
        target_tid = user32.GetWindowThreadProcessId(
            wintypes.HWND(hwnd), None)
        attached = bool(user32.AttachThreadInput(
            wintypes.DWORD(our_tid), wintypes.DWORD(target_tid), True))
        try:
            focused = bool(user32.SetFocus(wintypes.HWND(hwnd)))
        finally:
            if attached:
                user32.AttachThreadInput(
                    wintypes.DWORD(our_tid), wintypes.DWORD(target_tid), False)
        return focused
    except OSError:
        return False


def _utf16_units(text: str):
    """字符串 → UTF-16 代码单元序列（WM_CHAR 的 wParam 是 16 位）。

    BMP 字符一个单元；增补平面（罕见 CJK 扩展区）拆成代理对。
    """
    for ch in text:
        cp = ord(ch)
        if cp < 0x10000:
            yield cp
        else:
            cp -= 0x10000
            yield 0xD800 + (cp >> 10)
            yield 0xDC00 + (cp & 0x3FF)


def post_text(hwnd: int, text: str, clear_chars: int = 0) -> int:
    """向窗口投递文本输入：可选先退格清空，再逐字符发 WM_CHAR。

    前提：目标窗口内的输入控件已持有键盘焦点（用 post_click 点一下输入框，
    或模态弹窗弹出时焦点本来就在框上）。WM_CHAR 由 Qt 事件循环按焦点
    控件插入文本，不需要修饰键状态（符号/大小写按字符值直接送达）——
    这是消息级输入，与 post_key/post_click 同路线：不动真实键盘。
    返回成功投递的字符消息数。
    """
    if not hwnd:
        return 0
    posted = 0
    for _ in range(max(0, int(clear_chars))):
        if user32.PostMessageW(wintypes.HWND(hwnd), WM_KEYDOWN, VK_BACK, 0):
            posted += 1
        user32.PostMessageW(wintypes.HWND(hwnd), WM_KEYUP, VK_BACK, 0)
    for unit in _utf16_units(text or ""):
        if user32.PostMessageW(wintypes.HWND(hwnd), WM_CHAR, unit, 0):
            posted += 1
    return posted


# 参数类型收紧：不设 argtypes 时句柄/坐标按 c_int 转换，64 位句柄会截断
# 实测：不设 argtypes 时 DefWindowProcW 回调会抛异常、窗口框架不建立。
user32.GetWindowInfo.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWINFO)]
user32.GetWindowInfo.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.SetFocus.argtypes = [wintypes.HWND]


def confirm_dialogs(details: list[dict], current_titles, settle_s: float = DEFAULT_SETTLE_S) -> list[dict]:
    """对每个候选对话框发回车确认；逐窗记录结果（投递与否、窗口是否关闭）。

    details: detect_dialogs 的 dialog_details（含 hwnd/title）。
    current_titles: 无参回调，重新枚举当前可见窗口标题，用于判断窗口是否已关闭。
    """
    results: list[dict] = []
    for d in details or []:
        hwnd = d.get("hwnd")
        title = d.get("title") or ""
        rec = {"title": title, "hwnd": hwnd, "action": "enter",
               "posted": False, "closed": False, "retried": False}
        rec["posted"] = post_enter(hwnd)
        if rec["posted"]:
            time.sleep(settle_s)
            rec["closed"] = title not in (current_titles() or [])
            if not rec["closed"]:
                # 一次有界重试：还原并置前（仅当窗口还在），再发一次回车。
                rec["retried"] = True
                user32.ShowWindow(wintypes.HWND(hwnd), SW_RESTORE)
                user32.SetForegroundWindow(wintypes.HWND(hwnd))
                post_enter(hwnd)
                time.sleep(settle_s)
                rec["closed"] = title not in (current_titles() or [])
        results.append(rec)
    return results


def append_log(workspace: str, entry: dict, keep: int = 50) -> list[dict]:
    """把自动确认动作追加到 <workspace>/autoconfirm.log（JSON 行），返回最近 keep 条。"""
    import json
    from pathlib import Path
    path = Path(workspace) / "autoconfirm.log"
    rows: list[dict] = []
    try:
        if path.exists():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass
    rows.append({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry})
    try:
        path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows[-keep:]) + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass
    return rows[-keep:]
