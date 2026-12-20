#!/usr/bin/env python3
"""对比三种在会话里执行命令/ Python 的方式，找出哪种能可靠判定成败。

被测的三种：

  A. `cmd file command read file_name="..."`      —— 走 cmd 通道，整批成败
  B. `cmd file python read file_name="..."`       —— 走 cmd 通道，**总是回 cmd: 0**
  C. `query EXECUTE_VIEW_COMMAND("...")`          —— 走 query 通道，返回 1/0
  D. `query RUN_PYTHON_FILE("...")`               —— 走 query 通道，返回 1/0
  E. `query RUN_PYTHON_CODE("...")`               —— 走 query 通道，返回 1/0

关注三件事：成功信号是否可信、失败后会话是否还活着、出错信息在哪。

危险顺序安排：先成功用例，再失败用例，每个失败用例后立刻探活。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import paths  # noqa: E402

import bridge  # noqa: E402
import session as S  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5002
mgr = S.SessionManager(runs_dir=paths.default_runs_dir())
rows: list[tuple[str, str, str]] = []


def show(label: str, out: dict) -> None:
    code = out.get("code", "?")
    if code == "QUERY_OK":
        detail = f"values={out.get('values')!r}"
    else:
        detail = out.get("message") or ""
    print(f"{label:52s} {code:12s} {detail}")
    rows.append((label, code, detail))


info = mgr.open(port=PORT, timeout_s=180.0)
sid, ws = info["session_id"], Path(info["workspace"])
print(f"会话 {sid}\n")

mgr.run_commands(sid, ["model create model_name=MCPTEST"])

# ---------- A: cmd 文件 ----------
ok_file = ws / "a_ok.cmd"
ok_file.write_text("variable create variable_name=.MCPTEST.dv_a real_value=1\r\n", encoding="utf-8")
show("A1 cmd file command read（正常）",
     bridge.send_command_file(str(ok_file), port=PORT, timeout_s=30.0))

bad_file = ws / "a_bad.cmd"
bad_file.write_text("bogus_command_name x=1\r\n", encoding="utf-8")
show("A2 cmd file command read（坏命令）",
     bridge.send_command_file(str(bad_file), port=PORT, timeout_s=30.0))

# ---------- C: EXECUTE_VIEW_COMMAND ----------
show("C1 query EXECUTE_VIEW_COMMAND（正常）",
     bridge.evaluate_expression(
         'EXECUTE_VIEW_COMMAND("variable create variable_name=.MCPTEST.dv_c real_value=3")',
         port=PORT, timeout_s=30.0))
time.sleep(0.3)
show("C2 query EXECUTE_VIEW_COMMAND（坏命令）",
     bridge.evaluate_expression('EXECUTE_VIEW_COMMAND("bogus_command_name x=1")',
                                port=PORT, timeout_s=30.0))
show("C3 会话是否存活", bridge.probe(PORT, timeout_s=30.0))

# ---------- D: RUN_PYTHON_FILE ----------
py_ok = ws / "d_ok.py"
py_ok.write_text('print("D_OK_MARKER")\n', encoding="utf-8")
show("D1 query RUN_PYTHON_FILE（正常）",
     bridge.evaluate_expression(f'RUN_PYTHON_FILE("{py_ok}")', port=PORT, timeout_s=30.0))

py_bad = ws / "d_bad.py"
py_bad.write_text('raise ValueError("D_BAD_MARKER")\n', encoding="utf-8")
show("D2 query RUN_PYTHON_FILE（抛异常）",
     bridge.evaluate_expression(f'RUN_PYTHON_FILE("{py_bad}")', port=PORT, timeout_s=30.0))
show("D3 会话是否存活", bridge.probe(PORT, timeout_s=30.0))

# ---------- E: RUN_PYTHON_CODE ----------
show("E1 query RUN_PYTHON_CODE（正常）",
     bridge.evaluate_expression('RUN_PYTHON_CODE("x = 1 + 1")', port=PORT, timeout_s=30.0))
show("E2 query RUN_PYTHON_CODE（抛异常）",
     bridge.evaluate_expression('RUN_PYTHON_CODE("raise ValueError(1)")',
                                port=PORT, timeout_s=30.0))
show("E3 会话是否存活", bridge.probe(PORT, timeout_s=30.0))

# ---------- 日志：Python 输出与异常落在哪 ----------
log = ws / "aview.log"
text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
print("\n=== 日志判定 ===")
print("D_OK_MARKER 出现在 aview.log:", "D_OK_MARKER" in text)
print("D_BAD_MARKER 出现在 aview.log:", "D_BAD_MARKER" in text)

mgr.close(sid)

print("\n" + "-" * 92)
for label, code, _ in rows:
    print(f"  {code:12s} {label}")
