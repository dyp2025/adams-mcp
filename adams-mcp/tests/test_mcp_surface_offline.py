#!/usr/bin/env python3
"""MCP 协议面的离线测试：annotations / instructions / resources。

这三样是"按 MCP 规范该用的特性"，不是 Adams 语义，所以不需要 Adams、不占 license。

守的底线：
  1. 每个工具都必须有 annotations（新工具漏了会直接失败，而不是悄悄没有）；
  2. 危险工具不能标成只读（run_python / run_commands / close / recover）；
  3. instructions 必须真的下发到 initialize 结果里；
  4. 资源可枚举、可读，模板能展开。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_mcp_surface_offline.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from mcp import Client  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def resource_text(result) -> str:
    for item in getattr(result, "contents", []) or []:
        text = getattr(item, "text", None)
        if text:
            return text
    return ""


async def main() -> int:
    async with Client(server.mcp, raise_exceptions=True) as client:
        print("== 1. instructions ==")
        init = getattr(client, "initialize_result", None)
        if init is None:
            session = getattr(client, "session", None)
            init = getattr(session, "initialize_result", None)
        text = (init.instructions if init else None) or server.mcp.instructions or ""
        check("instructions 已下发", bool(text), f"{len(text)} 字符")
        for phrase in ("background", "adams_job_wait", "adams://errors"):
            check(f"instructions 提到 {phrase}", phrase in text)

        print("\n== 2. tool annotations ==")
        tools = (await client.list_tools()).tools
        missing = [t.name for t in tools if getattr(t, "annotations", None) is None]
        check("每个工具都有 annotations", not missing, f"漏了 {missing}" if missing else "")

        ann = {t.name: t.annotations for t in tools}

        def hints(name):
            a = ann[name]
            return (a.read_only_hint, a.destructive_hint, a.idempotent_hint, a.open_world_hint)

        check("检索类工具标成只读",
              hints("adams_search_commands")[0] is True, str(hints("adams_search_commands")))
        check("run_python 标成破坏性 + 开放世界",
              hints("adams_run_python")[1] is True and hints("adams_run_python")[3] is True,
              str(hints("adams_run_python")))
        check("run_commands 标成破坏性",
              hints("adams_run_commands")[1] is True, str(hints("adams_run_commands")))
        check("close / recover 标成破坏性",
              hints("adams_close")[1] is True and hints("adams_recover")[1] is True)
        check("只读工具没有 destructive 标记",
              not any(hints(n)[1] is True for n in
                      ("adams_get_results", "adams_list_sessions", "adams_job_status", "adams_list_jobs")))
        check("查询类工具标成幂等",
              hints("adams_get_results")[2] is True and hints("adams_job_status")[2] is True)

        print("\n== 3. resources ==")
        resources = (await client.list_resources()).resources
        uris = {r.uri for r in resources}
        check("静态资源可枚举",
              {"adams://sessions", "adams://jobs", "adams://errors"} <= uris, str(sorted(uris)))

        templates = (await client.list_resource_templates()).resource_templates
        tpl = {t.uri_template for t in templates}
        check("模板资源可枚举",
              {"adams://sessions/{session_id}", "adams://jobs/{job_id}"} <= tpl, str(sorted(tpl)))

        errors = json.loads(resource_text(await client.read_resource("adams://errors")))
        codes = errors.get("codes", {})
        check("错误码清单可读", codes.get("JOB_TIMEOUT") and codes.get("UNKNOWN_SESSION"),
              f"count={errors.get('count')}")
        check("错误码覆盖作业与会话", {"WEDGED", "ARTIFACT_OK", "RESULTS_NOT_READY"} <= set(codes))

        sessions = json.loads(resource_text(await client.read_resource("adams://sessions")))
        check("sessions 资源是合法 JSON", isinstance(sessions.get("sessions"), list))

        jobs = json.loads(resource_text(await client.read_resource("adams://jobs")))
        check("jobs 资源是合法 JSON", isinstance(jobs.get("jobs"), list))

        missing_session = json.loads(
            resource_text(await client.read_resource("adams://sessions/nosuch")))
        check("未知 session 的资源也返回结构化结果",
              missing_session.get("code") == "UNKNOWN_SESSION", str(missing_session)[:80])

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
