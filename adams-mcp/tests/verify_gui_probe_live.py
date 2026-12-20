#!/usr/bin/env python3
"""实机实验：一次会话内完成三件事。

1. 注入响应性实验：interactive 缺参弹框后，依次尝试
   WM_CLOSE / ESC(PostMessage+SendKeys) / 网格点击，验证自绘控件
   对注入的响应性（之前 Enter/5 点点击失败的补充实验）；
2. B2 探测：Assembly.open 的对账行为（car_model_summary 修复依据）；
3. GUI 菜单映射导出：枚举 .gui 菜单树，导出一份"菜单项→commands"清单
   （知识层最后一个缺口：GUI 菜单映射的原材料）。

跑法：
    ..\\..\\AppData\\Local\\adams-mcp-venv\\Scripts\\python.exe tests\\verify_gui_probe_live.py
"""

from __future__ import annotations

import ctypes
import json
import sys
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server as server_mod

OUT_DIR = Path(__file__).resolve().parent / "_live_out"

user32 = ctypes.windll.user32


def window_titles(pid: int) -> list[dict]:
    out: list[dict] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value != pid:
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        out.append({"hwnd": hwnd, "title": buf.value,
                    "rect": [r.left, r.top, r.right, r.bottom]})
        return True

    user32.EnumWindows(_enum, 0)
    return out


def find_info(pid: int) -> dict | None:
    for w in window_titles(pid):
        if w["title"] == "Information":
            return w
    return None


def main() -> int:
    manager = server_mod._get_manager()
    jobs = server_mod._get_jobs()

    print("== 1. 开会话 + 整车 ==")
    opened = manager.open(
        module="car",
        model="mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy",
        mode="standard",
        timeout_s=300,
    )
    sid = opened["session_id"]
    pid = opened["process_pid"]
    print("session:", sid, "pid:", pid)

    print("\n== 2. interactive 缺参提交，触发弹框 ==")
    job = jobs.submit(
        manager, sid, mode="interactive",
        commands=['acar analysis full_vehicle impulse_steer submit assembly=.MDI_Demo_Vehicle '
                  'variant=default output_prefix="{run_dir}/imp_probe" end_time=6.0 '
                  'number_of_steps=600 steering_input=angle start_value=0.0 '
                  'maximum_steer_value=50.0 cycle_length=0.5 initial_velocity=100.0 '
                  'velocity_units=km_hr cruise_control=yes gear_position=3 '
                  'qstatic_prephase=yes analysis_mode=interactive load_results=yes'],
        timeout_s=180,
    )
    print("submit:", job["state"], job.get("code"),
          "pending_dialog:", job.get("submit_pending_dialog"))
    time.sleep(3)

    info = find_info(pid)
    print("Information window after submit:", info)

    if info:
        L, T, R, B = info["rect"]
        W, H = R - L, B - T
        cx = L + W // 2

        attempts = [
            ("WM_CLOSE", lambda: user32.PostMessageW(info["hwnd"], 0x0010, 0, 0)),
            ("ESC post", lambda: (user32.PostMessageW(info["hwnd"], 0x0100, 0x1B, 0),
                                  user32.PostMessageW(info["hwnd"], 0x0101, 0x1B, 0))),
            ("ESC sendkeys", lambda: _sendkeys("{ESC}")),
            ("grid clicks (bottom 12 pts)", None),
        ]
        for name, fn in attempts:
            if fn is None:
                # 网格点击：框底部 1/5 区域扫 3x4=12 个点
                for row in range(3):
                    for col in range(4):
                        x = L + W * (1 + 2 * col) // 8
                        y = B - H // 10 + row * H // 20
                        user32.SetCursorPos(x, y)
                        time.sleep(0.1)
                        user32.mouse_event(0x0002, 0, 0, 0, None)
                        user32.mouse_event(0x0004, 0, 0, 0, None)
                        time.sleep(0.15)
            else:
                user32.SetForegroundWindow(info["hwnd"])
                fn()
            time.sleep(1.0)
            still = find_info(pid)
            print(f"{name}: dialog {'STILL THERE' if still else 'GONE'}")
            if still is None:
                break
    else:
        print("NO Information window appeared (macro may have terminated without GUI prompt)")

    print("\n== 3. B2 探测：Assembly.open 对账 ==")
    probe = manager.run_python(sid, r'''
from msc.ADAMS.acar.model import Assembly
m = Adams.getCurrentModel()
print("current model full_name:", m.full_name)
print("model attrs:", [a for a in dir(m) if "assembly" in a.lower() or "subsystem" in a.lower() or "event" in a.lower()][:20])
try:
    a = Assembly.open("mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy")
    print("Assembly.open(mdids) ->", a, "full_name:", getattr(a, "full_name", None))
except Exception as e:
    print("Assembly.open(mdids) EXC:", type(e).__name__, str(e)[:200])
try:
    from msc.ADAMS.acar.model import Assembly
    import msc.ADAMS.acar.model as modelmod
    print("modelmod attrs:", [n for n in dir(modelmod) if "ssembl" in n or "urrent" in n])
except Exception as e:
    print("modelmod EXC:", type(e).__name__, str(e)[:100])
''')
    print("probe stdout:", probe.get("stdout")[:800])
    print("probe error:", probe.get("error"))

    print("\n== 4. GUI 菜单映射导出（枚举 .gui.main 菜单树） ==")
    dump = manager.run_python(sid, r'''
import json
out = []
try:
    root = Adams.getObject(".gui.main")
    print("root:", root)
except Exception as e:
    print("root EXC:", type(e).__name__, str(e)[:200])
try:
    # 菜单对象在 .gui.main 下的 mbar 子层级，遍历方式用命令语言枚举
    Adams.execute_cmd('list_info gui type=window brief=on write_to_terminal=on file_name="%s"' % r"" + str(OUT_DIR).replace("\", "/") + "/gui_windows.txt")
    print("gui_windows dumped")
except Exception as e:
    print("list_info EXC:", type(e).__name__, str(e)[:200])
''')
    print("dump stdout:", dump.get("stdout")[:400])

    print("\n== 5. 关闭会话 ==")
    closed = manager.close(sid, force=True)
    print("closed:", closed.get("code"))
    return 0


def _sendkeys(keys: str) -> None:
    import subprocess
    subprocess.run([
        "powershell", "-NoProfile", "-Command",
        f"$ws = New-Object -ComObject WScript.Shell; $ws.SendKeys('{keys}')",
    ], capture_output=True, timeout=15)


if __name__ == "__main__":
    sys.exit(main())
