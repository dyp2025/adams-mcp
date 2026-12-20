#!/usr/bin/env python3
"""修复的离线回归（不启动 Adams、不占 license）。

覆盖：
  wait_for 作业在 submit 时把 Adams 当前 cwd 加入 search_dirs；wait/describe
        能发现 cwd 下的新 .msg；旧 .msg 不误判；cancel 已 done 作业保持 done
  adams_job_cancel 只标跟踪器，不发 simulation single_run abort，不谎报 abort:sent
  impulse_steer submit 的检索 notes 带 torque 的模型力矩单位提示
  postprocess 文档含 xy_plots 真实路径与 DBAccess 0=不存在约定
  summary_only 的 series_returned_points=0 / series_points_available / truncated=false

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_round4_r008_offline.py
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

import cmdcheck  # noqa: E402
import kbload  # noqa: E402
import cmdsearch  # noqa: E402
import jobs as jobs_mod  # noqa: E402
import results as results_reader  # noqa: E402
import server  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


class FakeJobManager:
    """JobManager needs only describe/model_info/run_commands/detect_dialogs."""

    def __init__(self, workspace: Path, cwd: Path):
        self.workspace = workspace
        self.cwd = cwd
        self.model_info_calls = 0
        self.run_calls: list[list[str]] = []
        self.ran = threading.Event()

    def describe(self, session_id: str) -> dict:
        return {"session_id": session_id, "workspace": str(self.workspace), "status": "ready"}

    def model_info(self, session_id: str, timeout_s: float = 60.0) -> dict:
        self.model_info_calls += 1
        return {"ok": True, "model": "M", "cwd": str(self.cwd)}

    def run_commands(self, session_id: str, commands: list[str], timeout_s: float = 600.0) -> dict:
        self.run_calls.append(list(commands))
        self.ran.set()
        return {"ok": True, "code": "CMD_OK", "rejected": None, "error": None}

    def detect_dialogs(self, session_id: str) -> dict:
        return {"ok": True, "has_modal": False, "has_dialogs": False, "modal_suspects": []}


def test_f017_cwd_wait_and_cancel() -> None:
    print("\n== wait_for 作业发现 CHDIR 后 cwd 的产物；cancel 不覆盖 done ==")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        runs = base / "runs"
        ws = runs / "s1"
        ws.mkdir(parents=True)
        project = base / "project"
        project.mkdir()
        mgr = FakeJobManager(ws, project)
        jm = jobs_mod.JobManager(runs)

        created = threading.Event()

        def make_new_msg() -> None:
            created.wait(2.0)
            time.sleep(0.25)
            (project / "case_new.msg").write_text("Begin\nTermination status=0\n", encoding="utf-8")

        thread = threading.Thread(target=make_new_msg, daemon=True)
        thread.start()
        # FakeJobManager.run_commands 是即时返回的：它一被调用就放行写文件线程。
        orig_run = mgr.run_commands

        def run_and_signal(session_id, commands, timeout_s=600.0):
            out = orig_run(session_id, commands, timeout_s)
            created.set()
            return out

        mgr.run_commands = run_and_signal
        t0 = time.monotonic()
        job = jm.submit(
            mgr, "s1", mode="interactive",
            commands=["acar analysis full_vehicle impulse_steer submit"],
            wait_for={"glob": "*.msg", "contains": "Termination status=", "stable_ms": 100},
            timeout_s=8.0,
        )
        checks = [str(d).lower() for d in job.get("search_dirs", [])]
        check("submit 探测 cwd 一次并加入 search_dirs",
              mgr.model_info_calls == 1
              and any(Path(d).resolve() == project.resolve() for d in job.get("search_dirs", [])),
              f"calls={mgr.model_info_calls} dirs={job.get('search_dirs')}")
        done = jm.wait(job["id"], timeout_s=6.0)
        elapsed = time.monotonic() - t0
        check("wait_for 作业自动发现 cwd 新 .msg → done/ARTIFACT_OK",
              done["state"] == "done" and done["code"] == "ARTIFACT_OK"
              and done.get("result_artifacts_present") is True
              and any("case_new.msg" in s for s in done.get("result_artifacts", []))
              and any(project.name == Path(x).name for x in done.get("search_dirs", [])),
              f"{done['state']}/{done['code']} in {elapsed:.2f}s arts={done.get('result_artifacts')}")
        check("只探测一次 cwd（wait 不重复 model_info）", mgr.model_info_calls == 1,
              str(mgr.model_info_calls))
        check("wait 时长显著小于 timeout（实际是文件出现即 done）", elapsed < 4.0, f"{elapsed:.2f}s")
        after = jm.describe(job["id"])
        check("describe 也能看到同一 cwd 产物的 done", after["state"] == "done", after["state"])
        after_cancel = jm.cancel(job["id"])
        check("cancel 已 done 的作业不会改成 cancelled",
              after_cancel["state"] == "done" and after_cancel["code"] == "ARTIFACT_OK",
              f"{after_cancel['state']}/{after_cancel['code']}")
        thread.join(timeout=2.0)

        # 同一 cwd 里上一轮的成功 .msg 不能被下一轮当作本次产物（mtime 新鲜度）。
        time.sleep(0.25)
        job2 = jm.submit(
            mgr, "s1", mode="interactive", commands=["acar analysis full_vehicle impulse_steer submit"],
            wait_for={"glob": "*.msg", "contains": "Termination status=", "stable_ms": 100},
            timeout_s=6.0,
        )
        # wait 的 timeout 下限是 1s：返回仍 running 即说明旧 .msg 没让它立刻 done。
        pending = jm.wait(job2["id"], timeout_s=1.0)
        check("旧 .msg 不被当成本次新产物（不会立即假 done）",
              pending.get("still_running") is True and pending["state"] in ("accepted", "running"),
              f"{pending['state']} still={pending.get('still_running')}")
        cancelled = jm.cancel(job2["id"])
        check("确实在跑的 job 仍可 cancelled（跟踪器标记）", cancelled["state"] == "cancelled",
              cancelled["state"])


def test_f018_cancel_server_contract() -> None:
    print("\n== adams_job_cancel 只标 tracker，不发无效 abort ==")
    old_jobs = server._job_manager
    old_manager = server._manager

    class FakeJobs:
        def cancel(self, job_id):
            return {"id": job_id, "session_id": "s1", "state": "cancelled",
                    "code": "CANCELLED", "ok": False, "abort": "sent"}

    class ExplodingManager:
        def __getattr__(self, name):
            raise AssertionError(f"cancel must not touch session manager: {name}")

    try:
        server._job_manager = FakeJobs()
        server._manager = ExplodingManager()
        out = server.adams_job_cancel("jtest")
        check("state cancelled 且 abort 不再标 sent",
              out.get("state") == "cancelled" and out.get("abort") == "not_supported",
              f"{out.get('abort')} state={out.get('state')}")
        check("明确 solver_may_still_run:true 与说明",
              out.get("solver_may_still_run") is True
              and "不能停止" in (out.get("hint") or ""),
              str(out.get("hint"))[:100])
        check("cancel 完全不触碰 session manager / 不发命令",
              out.get("abort") == "not_supported")
    finally:
        server._job_manager = old_jobs
        server._manager = old_manager

    invalid = cmdcheck.validate_text("simulation single_run abort")
    check("离线确认 simulation single_run abort 是 UNKNOWN_COMMAND",
          invalid.get("ok") is False
          and any(i.get("code") == "UNKNOWN_COMMAND" for i in invalid.get("issues", [])),
          str([i.get("code") for i in invalid.get("issues", [])]))


def test_f019_torque_notes() -> None:
    print("\n== impulse_steer 检索 notes 带力矩单位 ==")
    res = cmdsearch.search("acar analysis full_vehicle impulse_steer submit", limit=8)
    target = next((r for r in res.get("results", [])
                   if r.get("command") == "acar analysis full_vehicle impulse_steer submit"), None)
    notes = " ".join(target.get("notes", [])) if target else ""
    check("search 结果含 impulse_steer submit", target is not None)
    check("notes 说明 torque 用模型力矩单位 N·mm",
          "N·mm" in notes and "10000" in notes and "angle" in notes, notes[:180])
    check("原有整车级 notes 仍在", target is not None and any("整车级" in n for n in target.get("notes", [])),
          str(target.get("notes", []))[:120])


def test_f020_postprocess_docs() -> None:
    print("\n== postprocess 文档含真实路径 / 句柄约定 ==")
    post = Path(r"E:\adams_skill\skills\adams_full_vehicle_simulation\references\postprocessing\xy-plots.md")
    if not post.is_file():
        print("SKIP  E:/adams_skill 不存在（非本机布局）")
        return
    text = post.read_text(encoding="utf-8")
    check("真实 page/plot 路径已写入",
          ".gui.ppt_main.sash1.sash2.gfx.page_swa" in text and ".plot_swa.curve_1" in text
          and ".gui.xy_plots" in text, "paths present")
    check("DBAccess 返回 int / 0=不存在约定已写入",
          "find_by_full_name" in text and "0=不存在" in text and "db_exists" in text)
    py = Path(r"E:\adams_skill\skills\adams-python-api\SKILL.md")
    if py.is_file():
        check("adams-python-api 也写 DBAccess 句柄语义",
              "DBAccess.find_by_full_name" in py.read_text(encoding="utf-8"))


def test_f021_summary_only_metadata() -> None:
    print("\n== summary_only 元数据自洽 ==")

    class FakeRunManager:
        def __init__(self, payload):
            self.payload = payload

        def run_python(self, session_id, script, timeout_s=120.0):
            return {"ok": True, "stdout": results_reader.MARKER + json.dumps(self.payload)}

    values = {
        "ok": True, "model": "m", "analysis": "a", "available_analyses": ["a"],
        "step_count": 500, "end_time": 1.0, "results_file": "r", "has_time": True,
        "keys": ["a", "b", "c", "d"], "units": {"a": "mm"},
        "series": {k: [float(i) for i in range(500)] for k in "abcd"},
        "summary": {k: {"min": 0.0, "max": 499.0, "mean": 1.0, "rms": 2.0} for k in "abcd"},
        "missing": [], "points": {k: 500 for k in "abcd"},
    }
    vmgr = FakeRunManager(values)
    out = results_reader.read(vmgr, "s1", keys=list("abcd"), downsample=503,
                              summary_only=True)
    check("summary_only 无 series、有 summary、series_omitted:true",
          "series" not in out and out.get("series_omitted") is True
          and "summary" in out and out.get("summary_only") is True,
          str(list(out.keys())))
    check("summary_only 返回点数 0、available 有值（非 returned）",
          out.get("series_returned_points") == 0
          and out.get("series_points_available", 0) > 0,
          f"returned={out.get('series_returned_points')} available={out.get('series_points_available')}")
    check("summary_only 不沿用降采样 truncated:true", out.get("truncated") is False,
          str(out.get("truncated")))
    out2 = results_reader.read(vmgr, "s1", keys=list("abcd"), downsample=503,
                               max_series_points=60)
    total = sum(len(v) for v in out2.get("series", {}).values())
    check("非 summary 预算路径仍正确",
          "series" in out2 and out2.get("series_truncated") is True
          and total <= 60 and total == out2.get("series_returned_points"),
          f"total={total} returned={out2.get('series_returned_points')}")


def main() -> int:
    if kbload.kb_missing():
        # 本套件是知识库时代的功能回归（检索/校验/前置门禁）：
        # CI（无 Adams）无词表时整体 SKIP；本机先按 README「3.3」生成再跑。
        print("SKIP 全部（知识库未生成：knowledge/adams_cmd.json 不存在。")
        print("CI 无 Adams 属正常；本机开发先按 README「3.3 生成知识库」再跑。）")
        return 0

    test_f017_cwd_wait_and_cancel()
    test_f018_cancel_server_contract()
    test_f019_torque_notes()
    test_f020_postprocess_docs()
    test_f021_summary_only_metadata()
    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
