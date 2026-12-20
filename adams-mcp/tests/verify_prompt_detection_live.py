#!/usr/bin/env python3
"""实验：缺必填参数的宏调用，prompt 写到哪里？消息镜像 vs 命令窗口日志。

目的：确定 MACRO_PROMPT 检测的正确数据源。跑法同 verify_feedback_loop_live.py。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jobs as jobs_mod
import paths
import session as session_mod


def main() -> int:
    manager = session_mod.SessionManager(runs_dir=paths.default_runs_dir(), max_sessions=1)
    jobs = jobs_mod.JobManager(paths.default_runs_dir())

    opened = manager.open(
        module="car",
        model="mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy",
        mode="standard",
        timeout_s=240,
    )
    sid = opened["session_id"]
    msg_log = Path(opened["msg_log"])
    acar_log = session_mod._log_path(manager._get(sid))
    print("session:", sid)

    msgs0 = manager.read_messages(sid, 0)
    j1 = jobs.submit(
        manager, sid, mode="background",
        commands=['acar analysis full_vehicle impulse_steer submit assembly=.MDI_Demo_Vehicle '
                  'variant=default output_prefix="{run_dir}/imp_bad2" end_time=6.0 '
                  'number_of_steps=600 steering_input=angle start_value=0.0 '
                  'maximum_steer_value=50.0 cycle_length=0.5 initial_velocity=100.0 '
                  'velocity_units=km_hr cruise_control=yes gear_position=3 '
                  'qstatic_prephase=yes analysis_mode=background load_results=no'],
        timeout_s=90,
    )
    print("submit:", j1["state"], j1.get("submit"))
    time.sleep(20)

    done = jobs.describe(j1["id"])
    print("job after 20s:", done["state"], done["code"], (done.get("message") or "")[:150])

    print("\n---- 消息镜像全文 ----")
    msgs = manager.read_messages(sid, 0)
    print("n messages:", len(msgs["messages"]))
    for m in msgs["messages"]:
        print("  ", m["severity"], "|", m["text"][:110])

    print("\n---- 命令窗口日志（acar.log）尾部 ----")
    text = acar_log.read_text(encoding="utf-8", errors="replace") if acar_log.exists() else ""
    print("\n".join(text.splitlines()[-25:]))

    manager.close(sid, force=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
