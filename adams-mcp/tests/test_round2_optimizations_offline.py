#!/usr/bin/env python3
"""优化轮的离线回归（不启动 Adams、不占 license）。

覆盖：
  get_results 清单上限 / 曲线点数预算 / summary_only
  car_model_summary 默认 summary、裁剪结构与 communicator 报告上限
  interactive job：待处理窗口且无本次求解产物 → DIALOG_PENDING（不谎报 done）
  CMD_FAILED：从 messages.log 回退取原因；无原因时 hint 指向 get_messages
  cmdcheck: 未加引号的 mdids:// → UNQUOTED_URI（引号版本仍 clean）
  adams_list_sessions：默认只回活跃紧凑字段，全量需显式开关
  envelope：handler_started_at / handler_finished_at 墙钟时间戳
  close 对“磁盘有记录但未接管”的会话 → SESSION_NOT_ATTACHED + hint

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_round2_optimizations_offline.py
"""

from __future__ import annotations

import inspect
import json
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import carsummary  # noqa: E402
import cmdcheck  # noqa: E402
import kbload  # noqa: E402
import envelope  # noqa: E402
import jobs as jobs_mod  # noqa: E402
import results as results_reader  # noqa: E402
import server  # noqa: E402
import session as session_mod  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


class FakeRunManager:
    """Minimal manager for results_reader.read / adams_get_results."""

    def __init__(self, payload: dict):
        self.payload = payload

    def run_python(self, session_id, script, timeout_s=120.0):
        return {"ok": True, "stdout": results_reader.MARKER + json.dumps(self.payload)}


def test_f001_results_budget() -> None:
    print("\n== get_results 预算 ==")
    keys = [{"key": f"k{i}", "unit": "mm", "points": 1} for i in range(300)]
    listing = {
        "ok": True, "model": "m", "analysis": "a", "available_analyses": ["a"],
        "step_count": 1, "end_time": 1.0, "results_file": "r", "has_time": True,
        "keys": keys,
    }
    mgr = FakeRunManager(listing)
    out = results_reader.read(mgr, "s1", max_keys=50)
    check("清单默认/指定上限生效", len(out["keys"]) == 50
          and out["total_keys"] == 300 and out["matched_keys"] == 300
          and out["returned_keys"] == 50 and out["keys_truncated"] is True,
          f"{len(out['keys'])}/{out.get('returned_keys')}")
    check("清单截断给 hint", "前 50 条" in (out.get("hint") or ""), out.get("hint", "")[:80])

    out = results_reader.read(mgr, "s1", key_filter="k1*", max_keys=5)
    check("key_filter 后仍受上限约束", len(out["keys"]) == 5
          and all(k["key"].startswith("k1") for k in out["keys"])
          and out["matched_keys"] > out["returned_keys"] and out["keys_truncated"] is True,
          f"{out['matched_keys']} matched -> {len(out['keys'])}")
    out = results_reader.read(mgr, "s1", key_filter="*no_such_key*", max_keys=5)
    check("无命中保留 note 且不失真计数", out["matched_keys"] == 0
          and out["total_keys"] == 300 and "无命中" in (out.get("note") or ""),
          str(out.get("note"))[:60])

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
                              max_series_points=60)
    total = sum(len(v) for v in out["series"].values())
    check("曲线点数预算生效", total <= 60 and out.get("series_truncated") is True
          and out.get("series_points_budget") == 60,
          f"total={total}")
    check("降采样不改 summary/points", out["summary"]["a"]["max"] == 499.0
          and out["points"]["a"] == 500, str(out["summary"]["a"]))
    out = results_reader.read(vmgr, "s1", keys=list("abcd"), summary_only=True)
    check("summary_only 掉 series 留 summary", "series" not in out
          and out.get("series_omitted") is True and "summary" in out
          and "a" in out["summary"], str(list(out.keys())))
    # 真实 server 工具的参数传递（绕过 mcp transport，直接调用被装饰函数）
    old = server._manager
    try:
        server._manager = FakeRunManager(listing)
        out = server.adams_get_results(session_id="sfake", max_keys=7)
        check("server 工具传递 max_keys", out.get("ok") is True
              and len(out.get("keys", [])) == 7 and out.get("keys_truncated") is True,
              f"keys={len(out.get('keys', []))}")
    finally:
        server._manager = old


def _synthetic_summary() -> dict:
    subs = []
    for idx in range(3):
        subs.append({
            "name": f"sub{idx}", "major_role": "suspension", "minor_role": "front",
            "variant": "default", "file": "x.sub", "modified": False, "parts_count": 5,
            "element_counts": {f"e{i}": 100 - i for i in range(60)},
            "element_samples": {f"e{i}": f"obj{i}" for i in range(40)},
            "hardpoints": [{"name": f"hp{i}", "location": [0, 0, 0]} for i in range(12)],
            "parts": [{"name": f"p{i}", "mass": 1.0} for i in range(15)],
            "joints": [{"name": f"j{i}", "i_marker": "a", "j_marker": "b"} for i in range(20)],
            "communicators": {"input": [f"ci{i}" for i in range(30)],
                              "output": [f"co{i}" for i in range(30)]},
            "parameter_variables": [{"name": f"pv{i}", "value": [1.0]} for i in range(10)],
        })
    return {
        "error": None, "model_full_name": ".M", "path": "assembly", "units": {"angle": "Degree"},
        "subsystems": subs,
        "communicator_report": {
            "matched": [{"name": f"m{i}"} for i in range(120)],
            "unmatched_input": [{"name": f"u{i}"} for i in range(20)],
            "unmatched_output": [{"name": f"v{i}"} for i in range(40)],
        },
    }


def test_f002_summary() -> None:
    print("\n== car_model_summary summary-first ==")
    raw = _synthetic_summary()
    out = carsummary.summarize_payload(raw)
    s = out["subsystems"][0]
    check("detail/limits 标记", out.get("detail") == "summary"
          and out.get("summary_limits", {}).get("element_counts_top") == 15,
          str(out.get("detail")))
    check("element_counts 裁剪但保留总数", len(s["element_counts"]) == 15
          and s["element_counts_total_classes"] == 60 and s["element_counts_truncated"] is True,
          f"{len(s['element_counts'])}")
    check("各类样本/硬点/部件/约束/communicator/pv 裁剪",
          len(s["element_samples"]) == 3 and len(s["hardpoints"]) == 1
          and len(s["parts"]) == 1 and len(s["joints"]) == 1
          and len(s["communicators"]["input"]) == 3 and len(s["communicators"]["output"]) == 3
          and len(s["parameter_variables"]) == 1,
          str({k: len(v) if isinstance(v, list) else v for k, v in s.items() if k in ("hardpoints", "parts", "joints")}))
    check("裁剪前列长度可见", s.get("summary_trimmed_from", {}).get("hardpoints") == 12
          and s.get("summary_trimmed_from", {}).get("parts") == 15,
          str(s.get("summary_trimmed_from")))
    rep = out["communicator_report"]
    check("communicator_report 裁剪+计数", len(rep["matched"]) == 5
          and out["communicator_report_counts"]["matched"] == 120
          and out["communicator_report_truncated"] is True
          and len(rep["unmatched_output"]) == 5, str(out["communicator_report_counts"]))
    check("裁剪后显著更小", len(json.dumps(out)) < len(json.dumps(raw)) * 0.7,
          f"{len(json.dumps(out))} < {len(json.dumps(raw))*0.7:.0f}")
    sig = inspect.signature(session_mod.SessionManager.car_model_summary).parameters
    check("session 默认 include_report=False/detail=summary",
          sig["include_report"].default is False and sig["detail"].default == "summary",
          f"{sig['include_report'].default}/{sig['detail'].default}")
    sig2 = inspect.signature(server.adams_car_model_summary).parameters
    check("server 默认 include_report=False/detail=summary",
          sig2["include_report"].default is False and sig2["detail"].default == "summary",
          f"{sig2['include_report'].default}/{sig2['detail'].default}")


def test_f003_interactive_dialog_pending() -> None:
    print("\n== interactive 假成功 ==")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        runs = base / "runs"
        ws = runs / "s1"
        ws.mkdir(parents=True)
        jm = jobs_mod.JobManager(runs)

        class Stub:
            def run_commands(self, session_id, commands, timeout_s=600):
                return {"ok": True, "code": "CMD_OK", "rejected": None, "error": None}

            def run_python(self, session_id, code, timeout_s=300):
                return {"ok": True, "code": "PY_OK"}

        class StubWithCwd(Stub):
            def __init__(self, cwd):
                self.cwd = cwd

            def model_info(self, session_id, timeout_s=60.0):
                return {"ok": True, "cwd": str(self.cwd)}

        seq = [0]

        def make(pending, result_file, *, solver=False, cwd_artifact=False):
            time.sleep(0.25)  # keep this job's artifacts distinguishable from prior ones
            now = time.time()
            seq[0] += 1
            jid = f"jtest{seq[0]}"
            job_dir = runs / "s1" / "jobs" / jid
            job_dir.mkdir(parents=True, exist_ok=True)
            if result_file:
                (job_dir / "case.msg").write_text("Termination status=0\n", encoding="utf-8")
            stub = Stub()
            if cwd_artifact:
                cwd_dir = base / f"cwd_{jid}"
                cwd_dir.mkdir()
                (cwd_dir / "case_out.msg").write_text("Termination status=0\n", encoding="utf-8")
                stub = StubWithCwd(cwd_dir)
            commands = (["acar analysis full_vehicle impulse_steer submit"] if solver else ["dummy"])
            job = jobs_mod.Job(
                id=jid, session_id="s1", mode="interactive", run_dir=str(job_dir),
                state="accepted", created_at=now, updated_at=now, timeout_s=60.0,
                code="ACCEPTED", commands=commands, submit_pending_dialog=pending,
                search_dirs=[str(job_dir), str(ws)],
                msg_log=str(ws / "messages.log"), msg_offset_start=0,
            )
            jm._jobs[jid] = job
            jm._run(stub, job, None)
            return jm._as_dict(job)

        out = make(["Information"], False)
        check("有窗口+无求解产物 → failed/DIALOG_PENDING",
              out["state"] == "failed" and out["code"] == "DIALOG_PENDING"
              and out["ok"] is False, f"{out['state']}/{out['code']}")
        check("原因说明窗口且不含糊", "Information" in (out.get("message") or "")
              and "未确认成功" in (out.get("message") or ""), (out.get("message") or "")[:80])
        check("无产物标记 false", out.get("result_artifacts_present") is False,
              str(out.get("result_artifacts")))
        out = make(["Information"], True, solver=True)
        check("有窗口但有本次求解产物仍可 done", out["state"] == "done"
              and out["code"] == "REPLY_OK" and out["ok"] is True
              and out.get("result_artifacts_present") is True,
              f"{out['state']}/{out['code']} arts={out.get('result_artifacts')}")
        out = make(None, False)
        check("普通 interactive（无窗口）仍可 REPLY_OK", out["state"] == "done"
              and out["code"] == "REPLY_OK" and out["result_artifacts_present"] is False,
              f"{out['state']}/{out['code']}")
        out = make(None, False, solver=True)
        check("求解类 interactive 回执后无产物 → NO_RESULT_ARTIFACTS（即使无窗口）",
              out["state"] == "failed" and out["code"] == "NO_RESULT_ARTIFACTS"
              and out["ok"] is False,
              f"{out['state']}/{out['code']}")
        out = make(["Information"], False, solver=True, cwd_artifact=True)
        check("产物在 Adams 当前 cwd（chdir 后）也算成功，不误报 DIALOG_PENDING",
              out["state"] == "done" and out["code"] == "REPLY_OK"
              and out.get("result_artifacts_present") is True
              and any("case_out.msg" in s for s in out.get("result_artifacts", [])),
              f"{out['state']}/{out['code']} arts={out.get('result_artifacts')}")


def test_f004_cmd_failed_diagnostics() -> None:
    print("\n== CMD_FAILED 诊断回退 ==")
    with tempfile.TemporaryDirectory() as tmp:
        runs = Path(tmp) / "runs"
        ws = runs / "s1"
        ws.mkdir(parents=True)
        mgr = session_mod.SessionManager(runs_dir=runs)
        msg = ws / "messages.log"
        msg.write_text("! ERROR: old noise from previous command\n", encoding="utf-8")
        sess = session_mod.Session(
            id="s1", port=5999, workspace=str(ws), mdi_bat="x", module="view",
            model=None, launcher_pid=0, aview_pid=0, product="aview",
            status="ready", msg_log=str(msg),
        )
        mgr._sessions["s1"] = sess
        old_send = session_mod.bridge.send_command_file
        old_inline = session_mod.bridge.send_cmd

        def failing_send(path, port, timeout_s, hook=None, hook_interval_s=2.0):
            with msg.open("a", encoding="utf-8") as fh:
                fh.write("\n! ERROR:  -----\n! ERROR:  Invalid character at line 12\n"
                         "! ERROR:  >> road_data_file=mdids://x\n! ERROR:  -----\n")
            return {"ok": False, "code": "CMD_FAILED"}

        def failing_inline(text, port, host="localhost", timeout_s=60, hook=None,
                           hook_interval_s=2.0):
            return failing_send(None, port, timeout_s)

        try:
            session_mod.bridge.send_command_file = failing_send
            session_mod.bridge.send_cmd = failing_inline
            # 单条走 inline；两条走 .cmd 文件，两条路径都应回填日志原因。
            out = mgr.run_commands("s1", ["road_data_file=mdids://x"])
            check("messages.log 回退拿到 error", out["ok"] is False
                  and "Invalid character" in (out.get("error") or "")
                  and out.get("errors") and "old noise" not in (out.get("error") or ""),
                  str(out.get("error"))[:60])
            check("从 >> 行提取 rejected",
                  "road_data_file" in (out.get("rejected") or ""), str(out.get("rejected")))
            norm = envelope.normalize(out, tool="adams_run_commands", started_at=0.0)
            check("信封 message 是真原因不是 CMD_FAILED", "Invalid character" in (norm.get("message") or ""),
                  str(norm.get("message"))[:60])
            out_multi = mgr.run_commands(
                "s1", ["road_data_file=mdids://x", "variable set variable=x integer_value=1"])
            check("多条仍走 .cmd 文件并回填原因",
                  out_multi.get("transport") == "cmd_file"
                  and "Invalid character" in (out_multi.get("error") or ""),
                  str(out_multi.get("transport")))

            session_mod.bridge.send_command_file = lambda *a, **k: {"ok": False, "code": "CMD_FAILED"}
            session_mod.bridge.send_cmd = lambda *a, **k: {"ok": False, "code": "CMD_FAILED"}
            out2 = mgr.run_commands("s1", ["something"])
            check("两日志都无原因 → hint 给 get_messages+offset",
                  out2.get("rejected") is None and out2.get("error") is None
                  and "adams_get_messages" in (out2.get("hint") or "")
                  and "since_offset=" in (out2.get("hint") or ""),
                  out2.get("hint", "")[:100])
        finally:
            session_mod.bridge.send_command_file = old_send
            session_mod.bridge.send_cmd = old_inline


def test_f005_uri_quoting() -> None:
    print("\n== cmdcheck 未加引号 URI ==")
    script = "\n".join([
        "acar analysis full_vehicle impulse_steer submit &",
        " assembly=.MDI_Demo_Vehicle &",
        " variant=default &",
        " output_prefix=pulse_steer_imp &",
        " output_suffix=imp &",
        " end_time=4.0 &",
        " number_of_steps=2000 &",
        " steering_input=angle &",
        " start_value=0.0 &",
        " maximum_steer_value=45 &",
        " cycle_length=0.4 &",
        " road_data_file=mdids://acar_shared/roads.tbl/2d_flat.rdf &",
        " initial_velocity=100 &",
        " velocity_units=km_hr &",
        " cruise_control=no &",
        " gear_position=3 &",
        " qstatic_prephase=yes &",
        " analysis_mode=interactive &",
        " load_results=yes &",
        " log_file=yes",
    ])
    res = cmdcheck.validate_text(script)
    got = [i for i in res.get("issues", []) if i.get("code") == "UNQUOTED_URI"]
    check("未加引号 mdids:// → UNQUOTED_URI error", res.get("ok") is False
          and res.get("clean") is False and len(got) == 1 and got[0]["severity"] == "error",
          str([(i.get("code"), i.get("severity")) for i in res.get("issues", [])]))
    check("参数名与带引号建议", got and got[0].get("message", "").find("road_data_file") >= 0
          and '"mdids://' in (got[0].get("suggestion") or ""), str(got[0].get("suggestion"))[:60] if got else "")
    quoted = script.replace("road_data_file=mdids://", "road_data_file=\"mdids://").replace("2d_flat.rdf &", "2d_flat.rdf\" &")
    res2 = cmdcheck.validate_text(quoted)
    check("加双引号后恢复 clean", res2.get("ok") is True and res2.get("clean") is True,
          f"errors={res2.get('errors')} warnings={res2.get('warnings')}")


def test_f006_list_sessions() -> None:
    print("\n== adams_list_sessions 默认紧凑 ==")

    class FakeSessions:
        def list_sessions(self):
            return [
                {"session_id": "closed1", "status": "closed", "alive": False, "module": "car",
                 "port": 5002, "workspace": "C:/old", "age_s": 100, "msg_log": "x"},
                {"session_id": "ready1", "status": "ready", "alive": False, "module": "car",
                 "product": "acar", "model": "M", "port": 5003, "workspace": "C:/ws",
                 "age_s": 1, "msg_log": "y", "aview_pid": 123},
            ]

    old = server._manager
    try:
        server._manager = FakeSessions()
        out = server.adams_list_sessions()
        check("默认过滤 closed + 计数", out.get("ok") is True and out.get("count") == 1
              and out.get("total_count") == 2 and out.get("active_count") == 1
              and out.get("closed_count") == 1
              and [s["session_id"] for s in out["sessions"]] == ["ready1"],
              f"{out.get('count')}/{out.get('total_count')}")
        s0 = out["sessions"][0]
        check("compact 字段不含 workspace/port/pid/msg_log",
              "workspace" not in s0 and "port" not in s0 and "aview_pid" not in s0
              and "session_id" in s0 and "status" in s0 and "alive" in s0,
              str(sorted(s0.keys())))
        full = server.adams_list_sessions(include_closed=True, detail="full")
        check("include_closed+full 可取全量旧字段", full.get("count") == 2
              and "workspace" in full["sessions"][0] and "port" in full["sessions"][0],
              str(full.get("count")))
        bad = server.adams_list_sessions(detail="bogus")
        check("非法 detail → INVALID_ARGUMENT", bad.get("ok") is False
              and bad.get("code") == "INVALID_ARGUMENT", str(bad.get("code")))
    finally:
        server._manager = old


def test_f007_timestamps() -> None:
    print("\n== handler 时间戳 ==")

    @envelope.wrap("round2_demo")
    def demo():
        return {"ok": True, "x": 1}

    out = demo()
    check("handler_started_at/finished_at 存在", out.get("handler_started_at")
          and out.get("handler_finished_at") and "duration_ms" in out,
          f"{out.get('handler_started_at')} / {out.get('handler_finished_at')}")
    try:
        from datetime import datetime
        a = datetime.fromisoformat(out["handler_started_at"])
        b = datetime.fromisoformat(out["handler_finished_at"])
        check("时间戳可解析且顺序正确", a <= b, f"{a} <= {b}")
    except Exception as exc:  # noqa: BLE001
        check("时间戳可解析且顺序正确", False, repr(exc))
    out2 = envelope.normalize({"ok": True}, tool="legacy", started_at=0.0)
    check("normalize 旧调用兼容（可不传 wall clock）",
          "handler_started_at" not in out2 and out2.get("duration_ms", 0) >= 0)


def test_f008_close_not_attached() -> None:
    print("\n== close 未接管会话提示 ==")
    with tempfile.TemporaryDirectory() as tmp:
        runs = Path(tmp) / "runs"
        d = runs / "sdisk"
        d.mkdir(parents=True)
        sess = session_mod.Session(
            id="sdisk", port=5999, workspace=tmp, mdi_bat="x", module="view",
            model=None, launcher_pid=0, aview_pid=0, status="ready",
        )
        (d / "session.json").write_text(json.dumps(asdict(sess)), encoding="utf-8")
        mgr = session_mod.SessionManager(runs_dir=runs)
        try:
            mgr.close("sdisk")
            check("未接管 close 应报 SESSION_NOT_ATTACHED", False, "no error raised")
        except session_mod.SessionError as exc:
            info = exc.as_dict()
            check("未接管 close → SESSION_NOT_ATTACHED", info.get("code") == "SESSION_NOT_ATTACHED",
                  str(info.get("code")))
            check("hint 给出 attach 路径", "adams_attach" in (info.get("hint") or "")
                  and "sdisk" in (info.get("hint") or ""), str(info.get("hint"))[:100])
        try:
            mgr.close("no_such")
            check("真不存在仍是 UNKNOWN_SESSION", False, "no error raised")
        except session_mod.SessionError as exc:
            check("真不存在仍是 UNKNOWN_SESSION", exc.code == "UNKNOWN_SESSION", exc.code)


def main() -> int:
    if kbload.kb_missing():
        # 本套件是知识库时代的功能回归（检索/校验/前置门禁）：
        # CI（无 Adams）无词表时整体 SKIP；本机先按 README「3.3」生成再跑。
        print("SKIP 全部（知识库未生成：knowledge/adams_cmd.json 不存在。")
        print("CI 无 Adams 属正常；本机开发先按 README「3.3 生成知识库」再跑。）")
        return 0

    test_f001_results_budget()
    test_f002_summary()
    test_f003_interactive_dialog_pending()
    test_f004_cmd_failed_diagnostics()
    test_f005_uri_quoting()
    test_f006_list_sessions()
    test_f007_timestamps()
    test_f008_close_not_attached()
    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
