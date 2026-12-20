#!/usr/bin/env python3
"""实机验证：幻觉命令的反馈闭环（run_python 返回附消息增量）。

场景：agent 在 run_python 里用 execute_cmd 执行了不存在的命令（幻觉），
修复前 execute_cmd 静默返回 1、agent 误判成功；修复后返回的 messages
字段直接带上消息窗口的 ERROR 原文。

跑法：
    ..\\..\\AppData\\Local\\adams-mcp-venv\\Scripts\\python.exe tests\\verify_hallucination_feedback_live.py
"""

from __future__ import annotations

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

    print("== 1. 开空 Car 会话（不打开模型，快） ==")
    opened = manager.open(module="car", mode="standard", timeout_s=240)
    sid = opened["session_id"]
    check("会话就绪", bool(opened.get("ok")), opened.get("status"))

    print("\n== 2. run_python 执行幻觉命令：返回应附 ERROR 消息 ==")
    r = manager.run_python(
        sid,
        'r = Adams.execute_cmd(\'file working_directory directory="E:/dummy"\')\n'
        'print("execute_cmd rc =", r)\n',
    )
    check("run_python 正常返回", bool(r.get("ok")), r.get("code"))
    msgs = r.get("messages") or []
    check("返回带 messages 字段", bool(msgs), f"n={len(msgs)}")
    err = [m for m in msgs if m["severity"] == "error"]
    check("messages 里有 ERROR（幻觉命令被当场识破）",
          any("working_directory" in m["text"] for m in err),
          str([m["text"][:80] for m in msgs[:3]]))

    print("\n== 3. 正常命令：messages 为空或仅 info ==")
    r2 = manager.run_python(sid, 'print("hello from run_python")')
    msgs2 = r2.get("messages") or []
    check("正常执行无 error 消息",
          not any(m["severity"] == "error" for m in msgs2),
          str([m["text"][:60] for m in msgs2[:3]]))

    print("\n== 4. 关闭会话 ==")
    closed = manager.close(sid, force=True)
    check("会话已关闭", bool(closed.get("ok")) or closed.get("code") == "CLOSED",
          closed.get("code"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
