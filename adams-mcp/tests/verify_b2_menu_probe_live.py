#!/usr/bin/env python3
"""实机验证 B2 修复（会话内手动打开装配 → summary 应返回子系统清单）
+ GUI 菜单枚举途径探测（菜单映射导出器的原材料）。跑法同前。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server as server_mod

OUT = Path(__file__).resolve().parent / "_live_out"

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def main() -> int:
    manager = server_mod._get_manager()

    print("== 1. 开空 Car 会话（不带模型，模拟 agent 手动打开的路径） ==")
    opened = manager.open(module="car", mode="standard", timeout_s=240)
    sid = opened["session_id"]
    check("会话就绪", bool(opened.get("ok")), opened.get("status"))

    print("\n== 2. 会话内手动打开装配 ==")
    sent = manager.run_commands(
        sid,
        ['acar files assembly open assembly_name='
         '"mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy" '
         'variant=default open_all=no'],
        timeout_s=300,
    )
    check("整车打开成功", bool(sent.get("ok")), sent.get("code"))

    print("\n== 3. B2：summary 应返回装配路径 + 子系统清单 ==")
    summary = manager.car_model_summary(sid, include_report=False)
    check("path=assembly（修复生效）",
          summary.get("path") == "assembly", summary.get("path"))
    subs = summary.get("subsystems")
    check("subsystems 非空",
          isinstance(subs, list) and len(subs) >= 8,
          f"n={len(subs) if isinstance(subs, list) else type(subs)}")
    if isinstance(subs, list) and subs:
        print("   第一个子系统:", {k: subs[0].get(k) for k in
              ("name", "major_role", "minor_role") if k in subs[0]})

    print("\n== 4. 菜单枚举途径探测 ==")
    probe = manager.run_python(sid, r'''
out = {}
# 途径 A：evaluate_exp 读已知菜单项（上次会话验证过的途径）
try:
    v = Adams.evaluate_exp('get_value_of(".gui.main.aca_sta_mbar.file.select_dir", "commands")')
    out["A_known_menu_cmds"] = str(v)[:200]
except Exception as e:
    out["A_known_menu_cmds"] = "EXC %s" % type(e).__name__
# 途径 B：db_children 枚举 .gui.main 下的 menu 类对象
try:
    v = Adams.evaluate_exp('db_children(".gui.main", "menu")')
    out["B_menu_children"] = str(v)[:300]
except Exception as e:
    out["B_menu_children"] = "EXC %s: %s" % (type(e).__name__, str(e)[:100])
# 途径 C：db_children 枚举 .gui.main 下全部对象类型分布
try:
    v = Adams.evaluate_exp('db_children(".gui.main", "all")')
    s = str(v)
    out["C_children_all_len"] = len(s)
    out["C_children_all"] = s[:200]
except Exception as e:
    out["C_children_all"] = "EXC %s" % type(e).__name__
# 途径 D：list_info gui 落盘的正确参数（试 object 方式）
try:
    r = Adams.execute_cmd('list_info object object_name=.gui.main brief=on '
                          'write_to_terminal=on file_name="%s"' %
                          r"" + str(OUT).replace("\", "/") + "/gui_main_list.txt")
    out["D_list_info_object_rc"] = r
except Exception as e:
    out["D_list_info_object_rc"] = "EXC %s" % type(e).__name__
import json
print(json.dumps(out, ensure_ascii=False))
''')
    print("probe:", probe.get("stdout")[:1200])
    print("probe error:", probe.get("error"))

    print("\n== 5. 关闭会话 ==")
    closed = manager.close(sid, force=True)
    check("会话已关闭", bool(closed.get("ok")) or closed.get("code") == "CLOSED",
          closed.get("code"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
