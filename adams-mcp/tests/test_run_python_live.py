#!/usr/bin/env python3
"""验证 run_python：成功、失败、以及"改了 Adams 状态能被读回"。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_run_python_live.py [port]
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import paths  # noqa: E402

import bridge  # noqa: E402
import session as S  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5002
mgr = S.SessionManager(runs_dir=paths.default_runs_dir())
results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    results.append((name, ok))


info = mgr.open(port=PORT, timeout_s=180.0)
sid = info["session_id"]
print(f"会话 {sid}\n")

# ① 正常：print + 用 Adams 改状态
good = mgr.run_python(sid, '''
print("hello from python")
print("second line")
from mdi.adamspy import Adams
Adams.execute_cmd("model create model_name=MCPTEST")
Adams.execute_cmd("variable create variable_name=.MCPTEST.dv_py real_value=42")
''')
check("① 正常执行 ok=True", good.get("ok") is True, f"code={good.get('code')}")
check("① stdout 被捕获", "hello from python" in (good.get("stdout") or ""),
      repr((good.get("stdout") or "")[:60]))

# ② Python 写的值能读回
got = bridge.evaluate_expression(".MCPTEST.dv_py.real_value", port=PORT, timeout_s=30.0)
check("② Python 改的 Adams 状态可读回", got.get("ok") and float(got["values"]) == 42.0,
      f"values={got.get('values')!r}")

# ③ 失败：抛异常必须被识别为失败（而不是 cmd: 0 就当真）
bad = mgr.run_python(sid, '''
raise ValueError("EXPECTED_FAILURE")
''')
check("③ 异常识别为失败", bad.get("ok") is False, f"code={bad.get('code')} error={bad.get('error')!r}")
check("③ 拿到 traceback", "EXPECTED_FAILURE" in (bad.get("traceback") or ""))

# ④ 失败之后会话仍然可用
alive = mgr.is_alive(sid)
check("④ 失败后会话仍可用", alive.get("ok") is True, alive.get("code", ""))

# ⑤ 再跑一次确认没有残留影响
again = mgr.run_python(sid, 'print("still alive")')
check("⑤ 可连续调用", again.get("ok") is True and "still alive" in (again.get("stdout") or ""))

closed = mgr.close(sid)
check("收尾 close 干净", closed.get("ok") is True, closed.get("code", ""))

print("\n" + "-" * 60)
failed = [n for n, ok in results if not ok]
print("全部通过" if not failed else f"失败: {failed}")
sys.exit(1 if failed else 0)
