#!/usr/bin/env python3
"""确认交互式会话里能不能跑 Python，以及边界在哪。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_python_live.py [port]

回答五个问题：
    1. `file python read` 能不能执行任意 .py
    2. Python 的 print 输出去哪了
    3. Python 抛异常会不会打死会话
    4. 能不能导入 adamspy（Adams 官方 Python 接口）
    5. Python 改了 Adams 状态，我们能不能读回来

顺序刻意从安全到危险：抛异常放最后，因为它可能和失败 query 一样把会话卡死。
"""

from __future__ import annotations

import json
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
results: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    results.append((name, ok, detail))


info = mgr.open(port=PORT, timeout_s=180.0)
sid = info["session_id"]
ws = Path(info["workspace"])
print(f"会话 {sid} 就绪，工作目录 {ws}\n")


def run_py(name: str, code: str) -> dict:
    script = ws / f"{name}.py"
    script.write_text(code, encoding="utf-8")
    return mgr.run_commands(sid, [f'file python read file_name = "{script}"'])


# ---------------------------------------------------------------- ① 基本执行
MARK = ws / "q1.txt"
out = run_py("q1", f'''
import sys
open(r"{MARK}", "w", encoding="utf-8").write("ok " + sys.version.split()[0])
''')
time.sleep(1)
record("① file python read 能执行 .py", out.get("ok") and MARK.exists(),
       f"code={out.get('code')} marker={MARK.read_text(encoding='utf-8') if MARK.exists() else '缺失'}")

# ---------------------------------------------------------------- ② print 去哪
out = run_py("q2", '''
print("HELLO_FROM_ADAMS_PYTHON")
''')
time.sleep(1)
log = ws / "aview.log"
log_text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
record("② print 出现在 aview.log", "HELLO_FROM_ADAMS_PYTHON" in log_text,
       f"cmd={out.get('ok')} log含标记={'HELLO_FROM_ADAMS_PYTHON' in log_text}")

# ---------------------------------------------------------------- ③ 环境自检
ENV = ws / "q3.json"
out = run_py("q3", f'''
import json, sys
data = {{"version": sys.version.split()[0], "executable": sys.executable}}
data["Adams_in_namespace"] = "Adams" in dir()
try:
    from mdi.adamspy import Adams as A
    data["import_mdi_adamspy"] = "ok:" + type(A).__name__
except Exception as exc:
    data["import_mdi_adamspy"] = "fail:" + type(exc).__name__ + ":" + str(exc)[:120]
try:
    import adamspy
    data["import_adamspy"] = "ok:" + str(getattr(adamspy, "__file__", "?"))
except Exception as exc:
    data["import_adamspy"] = "fail:" + type(exc).__name__ + ":" + str(exc)[:120]
data["sys_path_head"] = sys.path[:4]
open(r"{ENV}", "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False, indent=2))
''')
time.sleep(1)
env = json.loads(ENV.read_text(encoding="utf-8")) if ENV.exists() else {}
record("③ 拿到 Python 运行时信息", bool(env), f"cmd={out.get('ok')}")
if env:
    print(json.dumps(env, ensure_ascii=False, indent=2))

# ---------------------------------------------------------------- ④ 用 Python 改 Adams
DV = ws / "q4.txt"
model_out = mgr.run_commands(sid, ["model create model_name=MCPTEST"])
py_out = run_py("q4", f'''
import sys
try:
    from mdi.adamspy import Adams
    Adams.execute_cmd("variable create variable_name=.MCPTEST.dv_py real_value=77")
    open(r"{DV}", "w", encoding="utf-8").write("adamspy-ok")
except Exception as exc:
    open(r"{DV}", "w", encoding="utf-8").write("adamspy-fail:" + type(exc).__name__)
''')
time.sleep(1)
note = DV.read_text(encoding="utf-8") if DV.exists() else "缺失"
record("④ 通过 Adamspy 改 Adams 状态", note == "adamspy-ok", f"model={model_out.get('ok')} 结果={note}")

if note == "adamspy-ok":
    got = bridge.evaluate_expression(".MCPTEST.dv_py.real_value", port=PORT, timeout_s=30.0)
    record("④b 读回 Python 写入的值", got.get("ok") and float(got["values"]) == 77.0,
           f"values={got.get('values')!r}")

# ---------------------------------------------------------------- ⑤ 异常会不会卡死
alive_before = mgr.is_alive(sid)
boom = run_py("q5", '''
raise RuntimeError("DELIBERATE_FAILURE_FROM_TEST")
''')
time.sleep(1)
alive_after = mgr.is_alive(sid)
record("⑤ Python 抛异常后会话仍可用",
       alive_before.get("ok") and alive_after.get("ok"),
       f"cmd={boom.get('code')} before={alive_before.get('code')} after={alive_after.get('code')}")

# ---------------------------------------------------------------- 收尾
closed = mgr.close(sid)
record("收尾 close 干净", closed.get("ok") is True, closed.get("code", ""))

print("\n" + "-" * 70)
failed = [r for r in results if not r[1]]
print("全部通过" if not failed else f"失败 {len(failed)} 项: {[r[0] for r in failed]}")
sys.exit(1 if failed else 0)
