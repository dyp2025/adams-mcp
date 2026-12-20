#!/usr/bin/env python3
"""实机：菜单导出（三菜单栏）+ B2 修复验证。跑法同前。"""

from __future__ import annotations

import json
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

    print("== 1. 开空 Car 会话 + 手动打开装配 ==")
    opened = manager.open(module="car", mode="standard", timeout_s=240)
    sid = opened["session_id"]
    check("会话就绪", bool(opened.get("ok")), opened.get("status"))
    sent = manager.run_commands(
        sid,
        ['acar files assembly open assembly_name='
         '"mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy" '
         'variant=default open_all=no'],
        timeout_s=300,
    )
    check("整车打开成功", bool(sent.get("ok")), sent.get("code"))

    print("\n== 2. B2 验证：summary 应返回装配路径 + 子系统（assembly info 反查生效） ==")
    summary = manager.car_model_summary(sid, include_report=False)
    check("path=assembly", summary.get("path") == "assembly", summary.get("path"))
    subs = summary.get("subsystems")
    check("subsystems 非空", isinstance(subs, list) and len(subs) >= 8,
          f"n={len(subs) if isinstance(subs, list) else type(subs)}")
    if isinstance(subs, list) and subs:
        print("   首个子系统:", {k: subs[0].get(k) for k in
              ("name", "major_role", "minor_role") if k in subs[0]})

    print("\n== 3. 菜单导出（三菜单栏） ==")
    export = manager.run_python(sid, r'''
import json
from msc.ADAMS.acar.model import get_immediate_children
from msc.ADAMS.acar.util import Adams
A = Adams
out = {"menus": []}
try:
    bars = get_immediate_children('.gui.main', 'all', '*')
    mbars = [b for b in bars if b.endswith('mbar')]
    out["menubars"] = mbars
    for mbar in mbars:
        for menu in get_immediate_children(mbar, 'all', '*'):
            node = {"menu": menu, "items": []}
            try:
                for it in get_immediate_children(menu, 'all', '*'):
                    try:
                        label = A.evaluate_exp('(%s.label)' % it)
                    except Exception:
                        label = None
                    try:
                        cmds = A.evaluate_exp('(%s.commands)' % it)
                    except Exception:
                        cmds = None
                    node["items"].append({
                        "item": it,
                        "label": str(label)[:200] if label is not None else None,
                        "commands": str(cmds)[:2000] if cmds is not None else None,
                    })
            except Exception as e:
                node["error"] = "%s: %s" % (type(e).__name__, str(e)[:150])
            out["menus"].append(node)
except Exception as e:
    out["EXC"] = "%s: %s" % (type(e).__name__, str(e)[:300])
print("MENU_DUMP:" + json.dumps(out, ensure_ascii=False))
''', timeout_s=180)
    stdout = export.get("stdout", "")
    marker = stdout.find("MENU_DUMP:")
    if marker >= 0:
        data = json.loads(stdout[marker + len("MENU_DUMP:"):].strip())
        menus = data.get("menus", [])
        n_items = sum(len(m.get("items", [])) for m in menus)
        check("枚举到三个菜单栏", len(data.get("menubars", [])) >= 3,
              str(data.get("menubars")))
        check("菜单项数 >100", n_items > 100, f"n={n_items}")
        payload = {
            "version": "1",
            "menubars": data.get("menubars", []),
            "menus": menus,
            "menu_count": len(menus),
            "item_count": n_items,
        }
        out_path = Path(r"E:\adams_mcp\adams-mcp\knowledge\gui_menus.json")
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                            encoding="utf-8")
        print("   gui_menus.json written:", out_path)
        check("gui_menus.json 已生成", out_path.exists())
    else:
        check("菜单枚举输出", False, export.get("error") or stdout[:200])

    print("\n== 4. 关闭会话 ==")
    closed = manager.close(sid, force=True)
    check("会话已关闭", bool(closed.get("ok")) or closed.get("code") == "CLOSED",
          closed.get("code"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
