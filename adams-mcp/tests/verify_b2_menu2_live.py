#!/usr/bin/env python3
"""实机探测（第二轮）：B2 的 assembly info 输出方式 + GUI 菜单全量枚举。

产出：
  A. acar files assembly info 的输出位置与格式（B2 修复依据）
  B. 菜单树枚举结果落盘（菜单映射词表原材料）
跑法同前。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server as server_mod

OUT = Path(__file__).resolve().parent / "_live_out"


def main() -> int:
    manager = server_mod._get_manager()

    print("== 1. 开空 Car 会话 + 手动打开装配 ==")
    opened = manager.open(module="car", mode="standard", timeout_s=240)
    sid = opened["session_id"]
    print("session:", sid)
    sent = manager.run_commands(
        sid,
        ['acar files assembly open assembly_name='
         '"mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy" '
         'variant=default open_all=no'],
        timeout_s=300,
    )
    print("assembly open:", sent.get("ok"), sent.get("code"))

    print("\n== 2. B2 探测：acar files assembly info 的输出方式 ==")
    probe = manager.run_python(sid, r'''
import json
out = {}
# 途径 A：execute_cmd 执行 assembly info，输出进消息镜像？
r = Adams.execute_cmd('acar files assembly info assembly_name=.MDI_Demo_Vehicle')
out["A_rc"] = r
# 途径 B：带 write 参数的变体（常见宏参数），试试 file_name 落盘
try:
    r2 = Adams.execute_cmd('acar files assembly info assembly_name=.MDI_Demo_Vehicle '
                           'file_name="%s"' % r"" + str(OUT).replace("\", "/") + "/asm_info.txt")
    out["B_rc"] = r2
except Exception as e:
    out["B_EXC"] = "%s: %s" % (type(e).__name__, str(e)[:150])
import os
out["file_exists"] = os.path.exists(r"" + str(OUT).replace("\", "/") + "/asm_info.txt")
print(json.dumps(out, ensure_ascii=False))
''')
    print("B2 probe:", probe.get("stdout")[:500], probe.get("error"))
    msgs = manager.read_messages(sid, 0)
    tail = [m for m in msgs["messages"][-12:]]
    print("messages tail after assembly info:")
    for m in tail:
        print("   ", m["severity"], "|", m["text"][:110])

    print("\n== 3. 菜单全量枚举 ==")
    dump = manager.run_python(sid, r'''
import json
from msc.ADAMS.acar.model import get_immediate_children
from msc.ADAMS.acar.util import Adams
A = Adams
out = {"menus": []}
try:
    bars = get_immediate_children('.gui.main', 'all', '*')
    out["main_children"] = bars[:40]
    mbar = [b for b in bars if 'mbar' in b.lower()]
    out["mbar"] = mbar
    if mbar:
        menus = get_immediate_children(mbar[0], 'all', '*')
        out["menus_list"] = menus[:60]
        for menu in menus:
            node = {"path": menu, "items": []}
            try:
                items = get_immediate_children(menu, 'all', '*')
                for it in items:
                    try:
                        label = A.evaluate_exp('(%s.label)' % it)
                    except Exception:
                        label = None
                    try:
                        cmds = A.evaluate_exp('(%s.commands)' % it)
                    except Exception:
                        cmds = None
                    node["items"].append({"item": it, "label": str(label)[:120],
                                          "commands": str(cmds)[:300]})
            except Exception as e:
                node["error"] = "%s: %s" % (type(e).__name__, str(e)[:120])
            out["menus"].append(node)
except Exception as e:
    out["EXC"] = "%s: %s" % (type(e).__name__, str(e)[:300])
with open(r"" + str(OUT).replace("\", "/") + "/menu_dump.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print("menus dumped:", len(out.get("menus", [])), "items:", sum(len(m.get("items", [])) for m in out.get("menus", [])))
''')
    print("menu dump:", dump.get("stdout")[:600])
    print("menu dump error:", dump.get("error"))

    print("\n== 4. 关闭会话 ==")
    closed = manager.close(sid, force=True)
    print("closed:", closed.get("code"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
