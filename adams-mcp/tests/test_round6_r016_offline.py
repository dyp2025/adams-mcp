#!/usr/bin/env python3
"""regressions: interactive jobs must not call failed solver runs done.

No Adams/licence needed.  A tiny fake manager writes fresh solver artifacts
the same way Adams 2024_1 did in the step-steer retest.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import jobs as jobs_mod  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


class FakeManager:
    """Only the two managers methods JobManager calls for these tests."""

    def __init__(self, files: dict[str, str]):
        self.files = files
        self.workspace: Path | None = None
        self.session_id = "sfake"

    def bind(self, workspace: Path) -> None:
        self.workspace = workspace

    def describe(self, session_id: str) -> dict:
        assert self.workspace is not None
        return {"session_id": session_id, "workspace": str(self.workspace)}

    def run_commands(self, session_id: str, commands: list[str], timeout_s: float = 60.0) -> dict:
        assert self.workspace is not None
        for name, text in self.files.items():
            p = self.workspace / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return {"ok": True, "code": "CMD_OK", "rejected": None, "error": None}

    def run_python(self, session_id: str, code: str, timeout_s: float = 60.0) -> dict:
        raise AssertionError("not used in interactive command tests")

    def model_info(self, session_id: str, timeout_s: float = 30.0) -> dict:
        assert self.workspace is not None
        return {"ok": True, "cwd": str(self.workspace)}


def run_case(runs: Path, name: str, files: dict[str, str], *,
             pending: list[str] | None = None,
             commands: list[str] | None = None) -> dict:
    workspace = runs / name
    workspace.mkdir(parents=True)
    mgr = FakeManager(files)
    mgr.bind(workspace)
    jm = jobs_mod.JobManager(runs)
    cmds = commands or [
        "acar analysis full_vehicle step_steer submit assembly=.MDI_Demo_Vehicle "
        'road_data_file="mdids://acar_shared/roads.tbl/2d_flat.rdf"'
    ]
    submitted = jm.submit(mgr, "sfake", commands=cmds, mode="interactive", started=False)
    job = jm.get(submitted["id"])
    job.submit_pending_dialog = pending
    jm._run(mgr, job, None)
    return jm.describe(job.id)


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        runs = Path(td) / "runs"
        runs.mkdir()

        print("== failed solver artifacts + pending Error must not be done ==")
        bad_msg = (
            "Begin Simulation\n"
            "The equation with the largest error was model.testrig.sse_diff1 Comp = 0 Error = 427.847372\n"
            "Static Solution failed to converge\n"
            "Simulation failed\n"
            "Termination status=-995\n"
        )
        failed = run_case(
            runs, "failed_with_error_dialog",
            {"step_steer_step.msg": bad_msg,
             "step_steer_step.res": "failed-run partial result",
             "step_steer_step.adm": "adm",
             "step_steer_step.sdl": "sdl"},
            pending=["Error"],
        )
        check("state=failed", failed["state"] == "failed", f"{failed['state']}/{failed['code']}")
        check("top-level ok=false", failed["ok"] is False, str(failed["ok"]))
        check("code=SOLVER_FAILED", failed["code"] == "SOLVER_FAILED", failed["code"])
        check("message retains -995", "Termination status=-995" in (failed.get("message") or ""),
              str(failed.get("message"))[:180])
        check("failure artifacts retained (not treated as success)",
              failed["result_artifacts_present"] is True and ".msg" in " ".join(failed["result_artifacts"]),
              str(failed["result_artifacts"]))
        check("pending Error remains visible", failed.get("submit_pending_dialog") == ["Error"],
              str(failed.get("submit_pending_dialog")))

        print("\n== failed solver without dialog still fails ==")
        failed2 = run_case(runs, "failed_no_dialog", {"case.msg": bad_msg})
        check("nonzero termination => failed", failed2["state"] == "failed"
              and failed2["code"] == "SOLVER_FAILED", f"{failed2['state']}/{failed2['code']}")

        print("\n== success with explicit Termination status=0 remains done ==")
        good_msg = "Begin Simulation\nTermination status=0\nFinished\n"
        good = run_case(runs, "success", {"case.msg": good_msg})
        check("success => done/REPLY_OK", good["state"] == "done"
              and good["code"] == "REPLY_OK" and good["ok"] is True,
              f"{good['state']}/{good['code']}")
        good_info = run_case(runs, "success_with_information_dialog",
                             {"case.msg": good_msg}, pending=["Information"])
        check("benign pending + Termination status=0 => done/REPLY_OK",
              good_info["state"] == "done" and good_info["code"] == "REPLY_OK",
              f"{good_info['state']}/{good_info['code']}")

        print("\n== pending Error + fresh artifact but no Termination status=0 => not done ==")
        pending_unknown = run_case(
            runs, "pending_unconfirmed",
            {"case.msg": "Begin Simulation\n(no termination verdict yet)\n",
             "case.res": "partial"},
            pending=["Error"],
        )
        check("pending with unconfirmed solver => failed/DIALOG_PENDING",
              pending_unknown["state"] == "failed" and pending_unknown["code"] == "DIALOG_PENDING",
              f"{pending_unknown['state']}/{pending_unknown['code']}")

        print("\n== failure text without numeric termination is still failure ==")
        failed_text = run_case(
            runs, "failed_text_only",
            {"case.msg": "Begin\nSimulation failed\n"},
        )
        check("failure marker => failed/SOLVER_FAILED", failed_text["state"] == "failed"
              and failed_text["code"] == "SOLVER_FAILED",
              f"{failed_text['state']}/{failed_text['code']}")

        print("\n== plain interactive non-solver command stays REPLY_OK ==")
        plain = run_case(
            runs, "plain_command",
            {"unrelated.txt": "hello"},
            commands=["variable set variable=dv_x integer_value=1"],
        )
        check("plain command done/REPLY_OK", plain["state"] == "done"
              and plain["code"] == "REPLY_OK", f"{plain['state']}/{plain['code']}")

        print("\n== stale failed .msg from a previous run must not poison a later job ==")
        workspace = runs / "stale_previous"
        workspace.mkdir()
        stale = workspace / "old.msg"
        stale.write_text(bad_msg, encoding="utf-8")
        old = time.time() - 120
        import os
        os.utime(stale, (old, old))
        mgr = FakeManager({"new.msg": good_msg})
        mgr.bind(workspace)
        jm = jobs_mod.JobManager(runs)
        sub = jm.submit(mgr, "sfake", commands=["acar analysis full_vehicle step_steer submit"],
                        mode="interactive", started=False)
        jb = jm.get(sub["id"])
        jm._run(mgr, jb, None)
        later = jm.describe(jb.id)
        check("stale old .msg ignored; fresh new.msg status0 => done",
              later["state"] == "done" and later["code"] == "REPLY_OK",
              f"{later['state']}/{later['code']}")

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
