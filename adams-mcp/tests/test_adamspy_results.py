#!/usr/bin/env python3
"""验证：会话内跑仿真，并用 Adamspy 直接枚举/读取结果。

这是 get_results 的最后一环。要拿到：
  * 仿真存在哪里（model.Analyses）
  * Analysis.results 的真实结构（嵌套还是扁平）
  * 结果 key 长什么样
  * 分量值的长度和单位

做法：跑一个极短的瞬态仿真，然后全在 Python 里读，结果用 JSON 打印出来。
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

print("建模型与部件…")
setup = mgr.run_commands(sid, [
    "model create model_name=SIMTEST",
    "part create rigid_body name_and_position part_name=.SIMTEST.p1",
    "marker create marker=.SIMTEST.p1.cm location=0,0,0",
    "part modify rigid_body mass_properties part_name=.SIMTEST.p1 "
    "mass=1.0 center_of_mass_marker=.SIMTEST.p1.cm",
])
print(f"  ok={setup.get('ok')} code={setup.get('code')}\n")

CODE = r'''
import json
out = {}

def flatten(node, prefix=""):
    """把 Analysis.results 递归摊平成 [(完整key, 长度, 单位)]。"""
    leaves, groups = [], []
    try:
        items = node.items()
    except Exception:
        return leaves, groups
    for key, val in items:
        full = (prefix + "." + key) if prefix else key
        if hasattr(val, "values"):
            try:
                n = len(val.values)
            except Exception:
                n = -1
            leaves.append({"key": full, "length": n, "unit": getattr(val, "unit", None)})
        else:
            groups.append(full)
            sub_leaves, sub_groups = flatten(val, full)
            leaves.extend(sub_leaves)
            groups.extend(sub_groups)
    return leaves, groups

try:
    Adams.execute_cmd(
        "simulation single_run transient model_name=SIMTEST "
        "number_of_steps=5 end_time=0.1"
    )
    out["sim_submitted"] = True
except BaseException as exc:
    out["sim_submitted"] = False
    out["sim_error"] = type(exc).__name__ + ": " + str(exc)[:300]

try:
    m = Adams.Models["SIMTEST"]
    anas = list(m.Analyses.keys())
    out["analyses"] = anas
    if anas:
        a = m.Analyses[anas[0]]
        out["step_count"] = getattr(a, "step_count", None)
        out["end_time"] = getattr(a, "end_time", None)
        out["results_file"] = getattr(a, "results_file", None)
        leaves, groups = flatten(a.results)
        out["result_groups"] = groups[:20]
        out["result_leaf_count"] = len(leaves)
        out["result_leaves_sample"] = leaves[:12]
        if leaves:
            # 取第一个叶子，验证真的能拿到数值
            for key, val in a.results.items():
                if hasattr(val, "values"):
                    out["sample_values"] = list(val.values)[:5]
                    break
            else:
                first_group = next((v for v in a.results.values() if not hasattr(v, "values")), None)
                if first_group is not None:
                    for k2, v2 in first_group.items():
                        if hasattr(v2, "values"):
                            out["sample_key"] = str(k2)
                            out["sample_values"] = list(v2.values)[:5]
                            break
except BaseException as exc:
    out["read_error"] = type(exc).__name__ + ": " + str(exc)[:300]

print("RES_JSON:" + json.dumps(out, ensure_ascii=False, default=str))
'''

res = mgr.run_python(sid, CODE, timeout_s=300.0)
print(f"run_python: ok={res.get('ok')} code={res.get('code')}")
if not res.get("ok"):
    print("error:", res.get("error"))
    print((res.get("traceback") or "")[:1500])

stdout = res.get("stdout") or ""
line = next((l for l in stdout.splitlines() if l.startswith("RES_JSON:")), None)
if line:
    print("\n" + json.dumps(json.loads(line[len("RES_JSON:"):]), ensure_ascii=False, indent=2))
else:
    print("\n没有 RES_JSON，stdout：\n" + stdout[:1500])

print(f"\n会话状态: {mgr.is_alive(sid).get('code')}")

# 如果没拿到分析，按准则先看对端日志
if line:
    data = json.loads(line[len("RES_JSON:"):])
    if not data.get("analyses"):
        log = Path(info["workspace"]) / "aview.log"
        if log.exists():
            errors = [ln for ln in log.read_text(encoding="utf-8", errors="replace").splitlines()
                      if "ERROR" in ln]
            print("aview.log 里的错误行（最后 10 条）:")
            for ln in errors[-10:]:
                print("   " + ln)

mgr.close(sid)
