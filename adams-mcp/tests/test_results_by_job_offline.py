#!/usr/bin/env python3
"""`adams_get_results(job_id=…)` 的离线测试：结果寻址 + D4 边界。

D4 规定 `.res` 解析**不进 MCP**。所以作业寻址只回"文件在哪、用什么读"，
不返回任何数值。这个测试守的就是这条边界——哪天有人往这里塞解析，
断言会立刻炸。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_results_by_job_offline.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import jobs as jobs_mod  # noqa: E402
import server  # noqa: E402
from mcp import Client  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def make_job(runs: Path, job_id: str, state: str, with_res: bool) -> Path:
    run_dir = runs / "sfake" / "jobs" / job_id
    run_dir.mkdir(parents=True)
    artifacts = []
    for name in ("case01_static_load.res", "case01_static_load.msg"):
        if name.endswith(".res") and not with_res:
            continue
        path = run_dir / name
        path.write_bytes(b"<res/>" if name.endswith(".res") else b"Termination status=0\n")
        artifacts.append({"name": name, "bytes": path.stat().st_size,
                          "mtime": round(time.time(), 1)})
    record = {
        "id": job_id, "session_id": "sfake", "mode": "background",
        "run_dir": str(run_dir), "state": state,
        "created_at": time.time() - 30, "updated_at": time.time(),
        "timeout_s": 300.0, "wait_for": None, "commands": [],
        "artifacts": artifacts, "code": "ARTIFACT_OK", "message": None, "submit": None,
    }
    (run_dir / jobs_mod.JOB_FILE).write_text(json.dumps(record), encoding="utf-8")
    return run_dir


def as_json(result) -> dict:
    return json.loads("".join(getattr(i, "text", "") for i in result.content))


async def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        runs = Path(tmp) / "runs"
        (runs / "sfake").mkdir(parents=True)
        done = make_job(runs, "jdone01", "done", with_res=True)
        pending = make_job(runs, "jrun002", "running", with_res=False)

        # 把 server 的作业管理器指到临时目录
        server._job_manager = jobs_mod.JobManager(runs)

        async with Client(server.mcp, raise_exceptions=True) as client:
            print("== 1. 完成的作业：只回文件，不解析 ==")
            out = as_json(await client.call_tool("adams_get_results", {"job_id": "jdone01"}))
            check("ok / source=file", out.get("ok") is True and out.get("source") == "file",
                  str(out.get("source")))
            check("results_file 指向真实 .res",
                  out.get("results_file") == str(done / "case01_static_load.res"),
                  out.get("results_file"))
            check("msg_file 也给了", (out.get("msg_file") or "").endswith(".msg"))
            check("reader 指向独立库", out.get("reader") == "res_file_parser")
            check("**没有**返回任何数值（D4）",
                  not any(k in out for k in ("series", "summary", "units")),
                  str([k for k in out if k in ("series", "summary", "units")]))
            check("hint 说明了边界", "不解析" in (out.get("hint") or ""))

            print("\n== 2. 还没产出 .res 的作业 ==")
            out = as_json(await client.call_tool("adams_get_results", {"job_id": "jrun002"}))
            check("RESULTS_NOT_READY", out.get("ok") is False and out.get("code") == "RESULTS_NOT_READY",
                  out.get("code"))
            check("带 state 提示", out.get("state") == "running")

            print("\n== 3. 参数与错误路径 ==")
            out = as_json(await client.call_tool("adams_get_results", {"job_id": "nope"}))
            check("UNKNOWN_JOB", out.get("code") == "UNKNOWN_JOB", out.get("code"))

            out = as_json(await client.call_tool("adams_get_results", {}))
            check("两个都不给 -> MISSING_ARGUMENT",
                  out.get("code") == "MISSING_ARGUMENT", out.get("code"))

            out = as_json(await client.call_tool("adams_get_results", {"session_id": "nope"}))
            check("会话寻址仍是原来的错误", out.get("code") == "UNKNOWN_SESSION", out.get("code"))

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
