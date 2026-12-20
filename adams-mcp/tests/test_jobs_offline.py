#!/usr/bin/env python3
"""作业层（jobs.py）的离线测试：假 command server，不需要 Adams、不占 license。

验的是四件事：
  1. `reply` 判据：命令回执即完成；
  2. `file` 判据：产物出现 + 内容命中 + 大小稳定；
  3. **落盘可查**：换一个 JobManager 实例（模拟 MCP 重启）仍然能查到结果；
  4. 失败/超时/取消不会被伪装成成功。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_jobs_offline.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import fake_command_server  # noqa: E402
import jobs as jobs_mod  # noqa: E402
import session as session_mod  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def main() -> int:
    server, port, _thread = fake_command_server.serve(0)
    tmp = tempfile.TemporaryDirectory()
    runs = Path(tmp.name) / "runs"
    runs.mkdir()
    workspace = runs / "sfake1"
    workspace.mkdir()

    manager = session_mod.SessionManager(runs_dir=runs, max_sessions=1)
    manager._sessions["sfake1"] = session_mod.Session(
        id="sfake1", port=port, workspace=str(workspace), mdi_bat="mdi.bat",
        module="view", model=None, launcher_pid=0, aview_pid=0, product="aview",
    )
    jobs = jobs_mod.JobManager(runs)

    try:
        print("== 1. reply 判据（命令回执即完成） ==")
        job = jobs.submit(manager, "sfake1",
                          commands=["variable set variable=dv_x integer=1"])
        # submit 会等派发回执（最多 30 秒）：命令被拒要在返回里可见。
        # fake server 往返约 2 秒，所以返回时作业可能已经 done。
        check("submit 等派发回执且带回 submit 字段",
              job["state"] in ("accepted", "running", "done") and job.get("submit"),
              f"{job['state']}/{job.get('submit')}")
        done = jobs.wait(job["id"], timeout_s=10)
        check("作业完成", done["state"] == "done" and done["code"] == "REPLY_OK", done["code"])
        check("交互作业标成 in_gui", done["in_gui"] is True)
        check("run_dir 在会话工作目录下", done["run_dir"] == str(workspace / "jobs" / job["id"]))

        print("\n== 2. 作业线程里的异常不能把作业挂在 running ==")
        # 多行命令会被 run_commands 拒绝并抛 SessionError；作业线程必须把它变成 failed
        job = jobs.submit(manager, "sfake1", commands=["line1\nline2"])
        bad = jobs.wait(job["id"], timeout_s=10)
        check("异常变成 JOB_ERROR", bad["state"] == "failed" and bad["code"] == "JOB_ERROR",
              f"{bad['state']}/{bad['code']}")

        print("\n== 3. file 判据（后台作业） ==")
        job = jobs.submit(
            manager, "sfake1", mode="background",
            commands=["variable set variable=dv_y integer=2"],
            wait_for={"glob": "*.msg", "contains": "Termination status=", "stable_ms": 200},
            timeout_s=15,
        )
        run_dir = Path(job["run_dir"])
        check("后台作业默认 in_gui=false", job["in_gui"] is False)

        def fake_solver() -> None:
            time.sleep(0.8)
            (run_dir / "case.msg").write_text("Begin\nTermination status=0\n", encoding="utf-8")

        threading.Thread(target=fake_solver, daemon=True).start()
        bg = jobs.wait(job["id"], timeout_s=15)
        check("文件出现后判定完成", bg["state"] == "done" and bg["code"] == "ARTIFACT_OK",
              f"{bg['state']}/{bg['code']}")
        check("产物被记录", any(a["name"] == "case.msg" for a in bg["artifacts"]),
              str([a["name"] for a in bg["artifacts"]]))
        check("后台作业带 note", "note" in bg)

        print("\n== 4. 超时不能伪装成成功 ==")
        # timeout_s 必须大于派发下限（10 秒，bridge 往返约 2 秒），
        # 否则派发本身就超时，走不到"等产物"这一步。
        job = jobs.submit(manager, "sfake1", mode="background",
                          commands=["variable set variable=dv_z integer=3"],
                          wait_for={"glob": "*.res", "contains": "x"}, timeout_s=14)
        late = jobs.wait(job["id"], timeout_s=20)
        check("没有产物 -> JOB_TIMEOUT", late["state"] == "failed" and late["code"] == "JOB_TIMEOUT",
              f"{late['state']}/{late['code']}")
        check("超时作业 ok=false", late["ok"] is False)

        print("\n== 5. 取消 ==")
        job = jobs.submit(manager, "sfake1", mode="background",
                          commands=["variable set variable=dv_w integer=4"],
                          wait_for={"glob": "*.msg", "contains": "never"}, timeout_s=60)
        cancelled = jobs.cancel(job["id"])
        check("状态变 cancelled", cancelled["state"] == "cancelled", cancelled["state"])
        check("取消说明了求解器杀不掉", "杀掉" in (cancelled.get("message") or ""))

        print("\n== 6. 落盘：换一个 JobManager 也能查到（模拟 MCP 重启） ==")
        fresh = jobs_mod.JobManager(runs)
        reloaded = fresh.describe(job["id"])
        check("磁盘记录可读", reloaded["id"] == job["id"] and reloaded["state"] == "cancelled")
        listed = fresh.list(session_id="sfake1")
        check("list 能列出本会话的作业", len(listed) >= 4, f"count={len(listed)}")

        job_json = json.loads((Path(bg["run_dir"]) / jobs_mod.JOB_FILE).read_text(encoding="utf-8"))
        check("job.json 字段完整",
              {"id", "state", "run_dir", "wait_for", "created_at"} <= set(job_json))

        print("\n== 7. {run_dir} 占位符 ==")
        job = jobs.submit(manager, "sfake1", commands=[
            'variable set variable=dv_p string="{run_dir}/out.txt"'])
        check("占位符被替换成真实目录（正斜杠）", "{run_dir}" not in job["commands"][0]
              and job["run_dir"].replace("\\", "/") in job["commands"][0], job["commands"][0])
        jobs.wait(job["id"], timeout_s=10)

        print("\n== 8. 求解判定字段 ==")
        job = jobs.submit(
            manager, "sfake1", mode="background",
            commands=["acar analysis suspension parallel_travel submit assembly=.mdi_front_vehicle"],
            wait_for={"glob": "*.msg", "contains": "Termination status=", "stable_ms": 200},
            timeout_s=15,
        )
        ok_run = Path(job["run_dir"])

        def solver_ok() -> None:
            time.sleep(0.8)
            (ok_run / "ok.msg").write_text("Begin\nTermination status=0\n", encoding="utf-8")

        threading.Thread(target=solver_ok, daemon=True).start()
        ok8 = jobs.wait(job["id"], timeout_s=15)
        check("成功作业 solver_state=succeeded", ok8.get("solver_state") == "succeeded",
              str(ok8.get("solver_state")))
        check("成功作业 termination_status=0", ok8.get("termination_status") == 0,
              str(ok8.get("termination_status")))
        check("成功作业 effect_verified=True", ok8.get("effect_verified") is True,
              str(ok8.get("effect_verified")))

        job = jobs.submit(
            manager, "sfake1", mode="background",
            commands=["acar analysis suspension parallel_travel submit assembly=.mdi_front_vehicle"],
            wait_for={"glob": "*.msg", "contains": "Termination status=", "stable_ms": 200},
            timeout_s=15,
        )
        bad_run = Path(job["run_dir"])

        def solver_bad() -> None:
            time.sleep(0.8)
            (bad_run / "bad.msg").write_text("Begin\nTermination status=9\n", encoding="utf-8")

        threading.Thread(target=solver_bad, daemon=True).start()
        bad8 = jobs.wait(job["id"], timeout_s=15)
        check("失败作业 state=failed/SOLVER_FAILED",
              bad8["state"] == "failed" and bad8["code"] == "SOLVER_FAILED",
              f"{bad8['state']}/{bad8['code']}")
        check("失败作业 solver_state=failed", bad8.get("solver_state") == "failed",
              str(bad8.get("solver_state")))
        check("失败作业 termination_status=9", bad8.get("termination_status") == 9,
              str(bad8.get("termination_status")))
        check("失败作业 effect_verified=False", bad8.get("effect_verified") is False,
              str(bad8.get("effect_verified")))

        print("\n== 9. 惰性收割：超期 running 的磁盘记录 list 时翻终态 ==")
        fake_dir = workspace / "jobs" / "jfake01"
        fake_dir.mkdir()
        rec = jobs_mod.asdict(jobs_mod.Job(
            id="jfake01", session_id="sfake1", mode="background", run_dir=str(fake_dir),
            state="running",
            created_at=time.time() - 22 * 3600, updated_at=time.time() - 22 * 3600,
            timeout_s=90.0,
            wait_for={"glob": "*.msg", "contains": "Termination status=", "stable_ms": 800},
            commands=["acar analysis full_vehicle impulse_steer submit assembly=.MDI_Demo_Vehicle"],
            search_dirs=[str(fake_dir), str(workspace)],
        ))
        (fake_dir / jobs_mod.JOB_FILE).write_text(
            json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        fresh2 = jobs_mod.JobManager(runs)
        listed2 = fresh2.list(session_id="sfake1")
        stale_row = next(x for x in listed2 if x["id"] == "jfake01")
        check("list 即收割 JOB_TIMEOUT",
              stale_row["state"] == "failed" and stale_row["code"] == "JOB_TIMEOUT",
              f"{stale_row['state']}/{stale_row['code']}")
        check("收割说明带会话退出的原因",
              "求解器可能已随会话关闭退出" in (stale_row.get("message") or ""),
              str(stale_row.get("message"))[:90])
        check("收割作业 solver_state=unknown", stale_row.get("solver_state") == "unknown",
              str(stale_row.get("solver_state")))

        print("\n== 10. 弹窗事件写进作业信封（记录+继续，agent 必须看得到） ==")
        job_obj = jobs_mod.Job(
            id="jdlg01", session_id="sfake1", mode="interactive",
            run_dir=str(workspace / "jobs" / "jdlg01"),
            state="running", created_at=time.time(), updated_at=time.time(),
            commands=["acar analysis suspension parallel_travel submit assembly=.mdi_front_vehicle"],
        )
        jobs._jobs["jdlg01"] = job_obj
        jobs._record_dialog_event(job_obj, {
            "dialog_windows": ["Information"],
            "auto_confirmed": [{"title": "Information", "posted": True,
                                "closed": True, "retried": False}],
            "dialog_explanation": "消息镜像：probe",
        })
        # 同一窗口的重复检测 → 去重，不刷屏
        jobs._record_dialog_event(job_obj, {"dialog_windows": ["Information"]})
        payload10 = jobs._as_dict(job_obj)
        check("事件进了信封",
              len(payload10["dialog_events"]) == 1
              and payload10["dialog_events"][0]["action"] == "auto_confirmed"
              and payload10["dialog_events"][0]["explanation"] == "消息镜像：probe",
              json.dumps(payload10["dialog_events"], ensure_ascii=False))
        # 新窗口再次出现 → 追加第二条
        jobs._record_dialog_event(job_obj, {
            "dialog_windows": ["Question"],
            "auto_confirmed": [{"title": "Question", "posted": True,
                                "closed": False, "retried": True}],
        })
        payload10b = jobs._as_dict(job_obj)
        check("新窗口追加新事件", len(payload10b["dialog_events"]) == 2,
              str(len(payload10b["dialog_events"])))
    finally:
        server.shutdown()
        tmp.cleanup()

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
