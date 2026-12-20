#!/usr/bin/env python3
"""Export GUI menu labels and their underlying commands.
GUI 菜单导出器：会话内枚举菜单树 → knowledge/gui_menus.json。

知识层最后一个缺口（GUI 菜单映射）：菜单项不是标准命令语言命令，
命令帮助里没有——agent 查"Select Directory"必然零命中，只能现场考古
（实测：26 次调用）。本脚本一次性把"菜单项 label → 底层 commands"
导出进词表，之后检索即得。

技术（实测）：get_immediate_children 枚举菜单树；evaluate_exp('(路径.label)')
与 ('(路径.commands)') 读属性；三个菜单栏都要覆盖（mbar=View、
aca_sta_mbar=Car Standard、aca_tem_mbar=Car Template Builder）。

用法（需要一个活会话）：
    python tools/export_gui_menus.py --session-id sXXXX
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import paths
import session as session_mod

PROBE = r'''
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
'''


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="导出 GUI 菜单映射")
    ap.add_argument("--session-id", required=True)
    ap.add_argument("--out", default=str(ROOT / "knowledge" / "gui_menus.json"))
    args = ap.parse_args(argv)

    manager = session_mod.SessionManager(runs_dir=paths.default_runs_dir(),
                                         max_sessions=1)
    result = manager.run_python(args.session_id, PROBE, timeout_s=120)
    if not result.get("ok"):
        print("会话内枚举失败:", result.get("error"))
        print(result.get("stdout", "")[:500])
        return 1
    stdout = result.get("stdout", "")
    marker = stdout.find("MENU_DUMP:")
    if marker < 0:
        print("没找到枚举输出")
        return 1
    data = json.loads(stdout[marker + len("MENU_DUMP:"):].strip())
    menus = data.get("menus", [])
    n_items = sum(len(m.get("items", [])) for m in menus)
    payload = {
        "version": "1",
        "menubars": data.get("menubars", []),
        "menus": menus,
        "menu_count": len(menus),
        "item_count": n_items,
    }
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    print(f"menus={len(menus)} items={n_items} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
