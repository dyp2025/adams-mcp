#!/usr/bin/env python3
"""探针：Adamspy 能给我们什么，尤其是"安全的表达式求值"。

要回答：
  1. Adams.evaluate_exp() 求值失败时是抛异常（可捕获）还是会卡死会话
  2. Adams.Models 能否枚举模型
  3. Adams.Analyses 是否存在、能否枚举仿真
  4. Analysis.results 的结构（拿结果 key 的正路）

输出统一用 print(json) —— 会被 run_python 的壳捕获进 stdout。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import paths  # noqa: E402

import session as S  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5002
mgr = S.SessionManager(runs_dir=paths.default_runs_dir())
info = mgr.open(port=PORT, timeout_s=180.0)
sid = info["session_id"]
print(f"会话 {sid}\n")

PROBE = r'''
import json, traceback

out = {}

def safe(label, fn):
    try:
        out[label] = {"ok": True, "value": fn()}
    except BaseException as exc:
        out[label] = {"ok": False, "error": type(exc).__name__ + ": " + str(exc)[:200]}

# 1 安全的表达式求值？
safe("eval_arith", lambda: Adams.evaluate_exp("1+1"))
safe("eval_bad_object", lambda: Adams.evaluate_exp(".NO_SUCH_OBJ.mass"))

# 2 模型枚举
safe("models", lambda: list(Adams.Models.keys()))
safe("current_model", lambda: Adams.getCurrentModel().name)

# 3 Analyses 管理器在不在
out["has_Analyses"] = hasattr(Adams, "Analyses")
if out["has_Analyses"]:
    safe("analyses", lambda: list(Adams.Analyses.keys()))

# 4 建一个模型，看看 Analyses 是否挂在 model 上
try:
    Adams.execute_cmd("model create model_name=PROBEMODEL")
    m = Adams.Models["PROBEMODEL"]
    out["model_ok"] = True
    for attr in ("Analyses", "Analysis", "Results", "results"):
        out["model_has_" + attr] = hasattr(m, attr)
except BaseException as exc:
    out["model_ok"] = False
    out["model_error"] = type(exc).__name__ + ": " + str(exc)[:200]

print("PROBE_JSON:" + json.dumps(out, ensure_ascii=False))
'''

res = mgr.run_python(sid, PROBE, timeout_s=120.0)
print(f"run_python: ok={res.get('ok')} code={res.get('code')}")
if not res.get("ok"):
    print("error:", res.get("error"))
    print((res.get("traceback") or "")[:1200])

stdout = res.get("stdout") or ""
line = next((l for l in stdout.splitlines() if l.startswith("PROBE_JSON:")), None)
print()
if line:
    data = json.loads(line[len("PROBE_JSON:"):])
    print(json.dumps(data, ensure_ascii=False, indent=2))
else:
    print("没有拿到 PROBE_JSON，stdout 原文：")
    print(stdout[:1500])

alive = mgr.is_alive(sid)
print(f"\n求值失败之后会话状态: {alive.get('code')}")

# 会话还活着才能继续验证"能否靠 Python 安全求值"
if alive.get("ok"):
    again = mgr.run_python(sid, 'print("STILL_OK:" + str(Adams.evaluate_exp("2+2")))')
    print("再跑一次 Python:", (again.get("stdout") or "").strip())

mgr.close(sid)
