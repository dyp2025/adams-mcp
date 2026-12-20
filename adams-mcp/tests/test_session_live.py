#!/usr/bin/env python3
"""真机会话测试：连续开关 N 次，确认无残留进程、无端口占用。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_session_live.py [cycles] [port]

验收（对应 session.py 的第 1 步）：
    1. 每次 open 都能探到就绪；
    2. 每次 close 之后 5002 无监听、aview 进程已消失；
    3. 中途能成功执行一批命令；
    4. 故意写错一条时，能报出被拒的那一行。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import paths  # noqa: E402

import session as S  # noqa: E402

CYCLES = int(sys.argv[1]) if len(sys.argv) > 1 else 3
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 5002

mgr = S.SessionManager(runs_dir=paths.default_runs_dir())
failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        failures.append(name)


def port_free(port: int) -> bool:
    return not S._listening_pids(port)


print(f"=== 会话测试：{CYCLES} 轮，端口 {PORT} ===\n")
for i in range(1, CYCLES + 1):
    print(f"--- 第 {i} 轮 ---")
    t0 = time.monotonic()
    info = mgr.open(port=PORT, timeout_s=180.0)
    dt = time.monotonic() - t0
    check(f"[{i}] open 就绪", info.get("ok") and info.get("status") == "ready",
          f"pid={info.get('aview_pid')} 用时 {dt:.1f}s")

    alive = mgr.is_alive(info["session_id"])
    check(f"[{i}] 探活", alive.get("ok") is True, alive.get("code", ""))

    if i == 2:
        good = mgr.run_commands(info["session_id"], [
            "model create model_name=MCPTEST",
            "variable create variable_name=.MCPTEST.dv_x real_value=33",
        ])
        check("[2] 正常批次", good.get("ok") is True,
              f"code={good.get('code')} count={good.get('command_count')}")

        bad = mgr.run_commands(info["session_id"], [
            "variable create variable_name=.MCPTEST.dv_ok real_value=1",
            "this_is_not_a_valid_adams_command x=1",
        ])
        check("[2] 坏批次返回失败", bad.get("ok") is False, f"code={bad.get('code')}")
        check("[2] 能定位被拒的那一行", bool(bad.get("rejected")),
              f"rejected={bad.get('rejected')!r} error={bad.get('error')!r}")

        still = mgr.is_alive(info["session_id"])
        check("[2] 坏批次后会话仍可用", still.get("ok") is True, still.get("code", ""))

    t1 = time.monotonic()
    closed = mgr.close(info["session_id"])
    dc = time.monotonic() - t1
    check(f"[{i}] close 干净", closed.get("ok") is True and port_free(PORT),
          f"code={closed.get('code')} 用时 {dc:.1f}s remaining={closed.get('remaining_pids')}")
    print()

print("=== 收尾检查 ===")
check("端口无监听", port_free(PORT))
leftovers = S._run_quiet(["tasklist", "/FI", "IMAGENAME eq aview.exe", "/FO", "CSV", "/NH"])
check("没有 aview 残留", "aview.exe" not in leftovers.lower(), leftovers.strip()[:120])

print("\n" + ("全部通过" if not failures else f"失败 {len(failures)} 项: {failures}"))
sys.exit(1 if failures else 0)
