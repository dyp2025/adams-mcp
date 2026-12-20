#!/usr/bin/env python3
"""实机验证：执行反馈闭环（消息镜像 + 作业状态机），需要 Adams 2024_1 + license。

复现转向角脉冲测试场景的两个关键作业（对应缺陷报告 P0-1 / P0-2）：
  1. 缺必填参数 road_data_file 的 background 作业
     —— 修复前：挂到超时 failed(JOB_TIMEOUT)，无任何错误提示；
     —— 修复后：submit 返回即带回执行失败（CMD_FAILED + 错误详情），秒级。
  2. 参数齐全的 background 作业（求解实际成功，产物落在会话工作目录）
     —— 修复前：判据只在 run_dir 找 *.msg，永远等不到，挂到 cancel；
     —— 修复后：多目录判据，done + artifacts 非空。

跑法：
    ..\\..\\AppData\\Local\\adams-mcp-venv\\Scripts\\python.exe tests\\verify_feedback_loop_live.py
"""

from __future__ import annotations

OUT = Path(__file__).resolve().parent / "_live_out"

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jobs as jobs_mod
import paths
import session as session_mod

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def main() -> int:
    manager = session_mod.SessionManager(runs_dir=paths.default_runs_dir(), max_sessions=1)
    jobs = jobs_mod.JobManager(paths.default_runs_dir())

    print("== 1. 开会话（Car + 整车），就绪后自动开启消息镜像 ==")
    opened = manager.open(
        module="car",
        model="mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy",
        mode="standard",
        timeout_s=240,
    )
    sid = opened["session_id"]
    check("会话就绪", bool(opened.get("ok")), opened.get("status"))
    check("消息镜像已自动开启", bool(opened.get("msg_log")), opened.get("msg_log"))
    print("   session:", sid)

    msgs = manager.read_messages(sid, 0)
    check("镜像里有装配进度消息", len(msgs["messages"]) > 0,
          f"n={len(msgs['messages'])}")
    for m in msgs["messages"][-4:]:
        print("   msg:", m["severity"], "|", m["text"][:90])

    print("\n== 2. 缺必填参数 road_data_file：submit 应同步带回失败 ==")
    t0 = time.time()
    j1 = jobs.submit(
        manager, sid, mode="background",
        commands=['acar analysis full_vehicle impulse_steer submit assembly=.MDI_Demo_Vehicle '
                  'variant=default output_prefix="{run_dir}/imp_bad" end_time=6.0 '
                  'number_of_steps=600 steering_input=angle start_value=0.0 '
                  'maximum_steer_value=50.0 cycle_length=0.5 initial_velocity=100.0 '
                  'velocity_units=km_hr cruise_control=yes gear_position=3 '
                  'qstatic_prephase=yes analysis_mode=background load_results=no'],
        timeout_s=120,
    )
    sync_s = round(time.time() - t0, 1)
    check("submit 返回带 submit 字段（派发回执同步可见）",
          bool(j1.get("submit")), f"{sync_s}s {j1.get('submit')}")
    done1 = jobs.wait(j1["id"], timeout_s=30)
    check("缺参作业快速失败（不再挂到超时）",
          done1["state"] == "failed" and done1["code"] != "JOB_TIMEOUT",
          f"{done1['state']}/{done1['code']}")
    msg1 = done1.get("message") or ""
    check("失败原因可见（缺 road_data_file）",
          "road_data_file" in msg1 or "road_data_file" in str(j1.get("submit", {})),
          msg1[:150])

    print("\n== 3. 参数齐全：求解成功，多目录判据应正确 done + artifacts ==")
    t0 = time.time()
    j2 = jobs.submit(
        manager, sid, mode="background",
        commands=['acar analysis full_vehicle impulse_steer submit assembly=.MDI_Demo_Vehicle '
                  'variant=default output_prefix="{run_dir}/imp_good" comment="verify loop" '
                  'end_time=6.0 number_of_steps=600 steering_input=angle start_value=0.0 '
                  'maximum_steer_value=50.0 cycle_length=0.5 '
                  'road_data_file="<acar_shared>/roads.tbl/2d_flat.rdf" '
                  'initial_velocity=100.0 velocity_units=km_hr cruise_control=yes '
                  'gear_position=3 qstatic_prephase=yes analysis_mode=background '
                  'load_results=no'],
        timeout_s=600,
    )
    check("提交被接受", bool(j2.get("submit", {}).get("ok")),
          f"{sync_s}s {j2.get('submit')}")
    done2 = jobs.wait(j2["id"], timeout_s=300)
    check("求解完成（done，不再挂到 cancel/超时）",
          done2["state"] == "done",
          f"{done2['state']}/{done2['code']}/{done2.get('message')}")
    arts = done2.get("artifacts") or []
    check("artifacts 非空（含求解产物）", len(arts) > 0, f"n={len(arts)}")
    has_msg = any(a["name"].endswith(".msg") for a in arts)
    has_res = any(a["name"].endswith(".res") for a in arts)
    check("产物含 .msg 与 .res", has_msg and has_res,
          str([a["name"] for a in arts[:8]]))

    print("\n== 4. 消息镜像增量（本次作业期间的消息） ==")
    msgs2 = manager.read_messages(sid, msgs["size"])
    check("镜像持续记录（增量非空）", len(msgs2["messages"]) > 0,
          f"n={len(msgs2['messages'])}")
    for m in msgs2["messages"][-8:]:
        print("   msg:", m["severity"], "|", m["text"][:90])

    print("\n== 5. 关闭会话 ==")
    closed = manager.close(sid, force=True)
    check("会话已关闭", bool(closed.get("ok")) or closed.get("code") == "CLOSED",
          closed.get("code"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
