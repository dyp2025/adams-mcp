#!/usr/bin/env python3
"""实机验证 B2：car_model_summary 契约——模型打开前/后的返回差异。

问题报告：整车装配会话"只回 element_counts、parts=2、path=template"。
怀疑是调用时机（模型载入前调用），而不是 MCP 缺陷。跑法同前。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server as server_mod

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def main() -> int:
    manager = server_mod._get_manager()

    print("== 1. 开 Car 会话（先不打开模型） ==")
    opened = manager.open(module="car", mode="standard", timeout_s=240)
    sid = opened["session_id"]
    check("会话就绪", bool(opened.get("ok")), opened.get("status"))

    print("\n== 2. 模型打开前调 summary（复现问题报告） ==")
    before = manager.car_model_summary(sid, include_report=False)
    print("before keys:", json.dumps(
        {k: (v if not isinstance(v, (list, dict)) else f"<{type(v).__name__} n={len(v)}>")
         for k, v in before.items() if k in
         ("ok", "code", "path", "subsystems", "element_counts", "parts", "hint")},
        ensure_ascii=False))
    check("打开前调用有明确提示或可用信息",
          before.get("ok") is True, before.get("code"))

    print("\n== 3. 打开整车后再调 ==")
    sent = manager.run_commands(
        sid,
        ['acar files assembly open assembly_name='
         '"mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy" '
         'variant=default open_all=no'],
        timeout_s=300,
    )
    check("整车打开成功", bool(sent.get("ok")), sent.get("code"))
    after = manager.car_model_summary(sid, include_report=False)
    subs = after.get("subsystems")
    print("after subsystems:", subs if isinstance(subs, list) else type(subs))
    check("打开后返回子系统清单",
          isinstance(subs, list) and len(subs) >= 8,
          f"n={len(subs) if isinstance(subs, list) else '?'}")
    check("path 是装配路径",
          "assembly" in str(after.get("path", "")).lower()
          or "template" not in str(after.get("path", "")).lower(),
          str(after.get("path"))[:80])

    print("\n== 4. 关闭会话 ==")
    closed = manager.close(sid, force=True)
    check("会话已关闭", bool(closed.get("ok")) or closed.get("code") == "CLOSED",
          closed.get("code"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
