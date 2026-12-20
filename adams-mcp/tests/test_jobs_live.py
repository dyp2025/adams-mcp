#!/usr/bin/env python3
"""作业层的真机验收：对活着的 Car 会话提交一个 background 作业，看它能不能被判定完成。

为什么要搬 workspace：本机 DSH 沙箱允许读 runs/，但不允许**子进程**往里写
（run_commands 要落一个 .cmd）。所以把会话记录复制到临时目录、只改 workspace，
id / port / pid 保持原样——attach 的语义没变。

跑法（会话必须已经打开）：
    .\\.venv\\Scripts\\python.exe tests\\test_jobs_live.py sf4b484
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import jobs as jobs_mod  # noqa: E402
import session as S  # noqa: E402

COMMAND = (
    "acar analysis suspension static_load submit "
    "assembly=.mdi_front_vehicle "
    'output_prefix="{run_dir}/case01" output_suffix="static_load" '
    "nsteps=1 vertical_input=wheel_vertical_force vertical_setup=wheel_center_height "
    "verti_for_lwr_l=7110.075 verti_for_upr_l=7110.075 "
    "verti_for_lwr_r=7110.075 verti_for_upr_r=7110.075 "
    "analysis_mode=background"
)


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: test_jobs_live.py <session_id>")
        return 2
    sid = sys.argv[1]

    source = ROOT / "runs" / sid / S.SESSION_FILE
    if not source.is_file():
        print(json.dumps({"ok": False, "code": "NO_RECORD", "path": str(source)}))
        return 1

    record = json.loads(source.read_text(encoding="utf-8"))
    # 必须落在 Adams 能读、子进程能写的位置：仓库根的 live-test/（已实测两者都通）。
    # 放 %TEMP% 时 Adams 打不开 .cmd，会报 "no file" 并把命令挂住。
    workdir = ROOT.parent / "live-test" / "jobs_ws" / sid / "runs"
    (workdir / sid).mkdir(parents=True, exist_ok=True)
    record["workspace"] = str(workdir / sid)
    (workdir / sid / S.SESSION_FILE).write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    mgr = S.SessionManager(runs_dir=workdir, max_sessions=1)
    mgr.attach(sid, probe=True)
    jobs = jobs_mod.JobManager(workdir)

    t0 = time.time()
    job = jobs.submit(mgr, sid, commands=[COMMAND], mode="background", timeout_s=300)
    print(f"submit 返回 {time.time() - t0:.2f}s  state={job['state']}")

    result = jobs.wait(job["id"], timeout_s=120)
    print(json.dumps({
        "state": result["state"],
        "code": result["code"],
        "elapsed_s": result["elapsed_s"],
        "in_gui": result["in_gui"],
        "artifacts": [a["name"] for a in result["artifacts"]],
    }, ensure_ascii=False, indent=1))

    ok = result["state"] == "done" and any(a["name"].endswith(".res") for a in result["artifacts"])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
