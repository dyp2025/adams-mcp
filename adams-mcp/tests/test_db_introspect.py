#!/usr/bin/env python3
"""验证用 DB_ 函数做模型内省是否可行、是否安全。

要回答：
  1. db_exists("<字面路径>") 能否安全返回 1/0（不存在的对象会不会卡死会话）
  2. db_children(model, "part") 能否枚举出对象名，返回什么格式
  3. db_count / db_object_count 能否给出数量
  4. 这条路线是否比解析 list_info 文本更干净

危险顺序：把"查询不存在的对象"放最后，因为它是唯一致命操作。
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
info = mgr.open(port=PORT, timeout_s=180.0)
sid = info["session_id"]
print(f"会话 {sid}\n")

mgr.run_commands(sid, [
    "model create model_name=MCPTEST",
    "part create rigid_body name_and_position part_name=.MCPTEST.p1",
    "part create rigid_body name_and_position part_name=.MCPTEST.p2",
    "variable create variable_name=.MCPTEST.dv_a real_value=1",
    "variable create variable_name=.MCPTEST.dv_b real_value=2",
])
print("已建：1 模型 / 2 部件 / 2 变量\n")


def q(label: str, expr: str, timeout: float = 30.0) -> dict:
    out = bridge.evaluate_expression(expr, port=PORT, timeout_s=timeout)
    if out.get("ok"):
        print(f"OK    {label:38s} {out.get('type'):5s} count={out.get('count')} "
              f"values={out.get('values')!r}")
    else:
        print(f"FAIL  {label:38s} code={out.get('code')} {out.get('message','')}")
    return out


# ---- 安全区：对象都存在 ----
q("db_exists 模型（存在）", 'db_exists(".MCPTEST")')
q("db_exists 部件（存在）", 'db_exists(".MCPTEST.p1")')
q("db_children 部件", 'db_children(.MCPTEST, "part")')
q("db_children 变量", 'db_children(.MCPTEST, "variable")')
q("db_object_count 模型下全部", "db_object_count(.MCPTEST)")
q("db_type 部件", 'db_type(.MCPTEST.p1)')
q("db_count 字段", 'db_count(.MCPTEST, "part")')

alive = mgr.is_alive(sid)
print(f"\n安全区之后是否存活: {alive.get('code')}\n")

# ---- 危险区：不存在的对象 ----
print("=== 危险区（可能卡死会话）===")
q("db_exists 模型（不存在）", 'db_exists(".NO_SUCH_MODEL")', timeout=15.0)
alive2 = mgr.is_alive(sid)
print(f"不存在对象探测之后: {alive2.get('code')}")

if alive2.get("ok"):
    q("db_object_count 不存在的模型", "db_object_count(.NO_SUCH_MODEL)", timeout=15.0)
    alive3 = mgr.is_alive(sid)
    print(f"对不存在对象做 db_object_count 之后: {alive3.get('code')}")

mgr.close(sid)
