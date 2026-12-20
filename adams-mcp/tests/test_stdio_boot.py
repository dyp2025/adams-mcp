#!/usr/bin/env python3
"""模拟 DSH 的启动方式：以 stdio 子进程拉起 server.py，走完整 MCP 握手。

目的：在让用户重启 DSH 之前，先确认"重启后不会起不来"。
和 DSH 用的是同一条路径：stdio_client + ClientSession.initialize + tools/list。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_stdio_boot.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent.parent
PYTHON = HERE / ".venv" / "Scripts" / "python.exe"
SERVER = HERE / "server.py"

EXPECTED = {
    "list_adams_installations",
    "adams_open",
    "adams_run_commands",
    "adams_run_python",
    "adams_get_results",
    "adams_get_model_info",
    "adams_close",
    "adams_list_sessions",
    "adams_attach",
    "adams_adopt",
    "adams_recover",
    "adams_submit",
    "adams_job_status",
    "adams_job_wait",
    "adams_job_cancel",
    "adams_list_jobs",
    "read_solver_message",
    "adams_search_commands",
    "adams_search_python_api",
    "adams_validate_commands",
    "adams_validate_macro",
    "adams_validate_event",
    "adams_car_model_summary",
}


async def main() -> int:
    params = StdioServerParameters(
        command=str(PYTHON),
        args=[str(SERVER)],
        cwd=str(HERE),
        env={"ADAMS_MDI": os.environ.get("ADAMS_MDI") or r"C:\\Adams\\2024_1\\common\\mdi.bat"},
    )
    print(f"command : {params.command}")
    print(f"args    : {params.args}")
    print(f"cwd     : {params.cwd}\n")

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            info = init.server_info
            print(f"握手成功：{info.name} {info.version}")
            print(f"协议版本：{init.protocol_version}\n")

            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            print(f"工具 {len(names)} 个：")
            for t in sorted(tools.tools, key=lambda x: x.name):
                print(f"  {t.name}")

            print()
            if names != EXPECTED:
                print(f"FAIL  工具集合不符，多出 {names - EXPECTED}，缺少 {EXPECTED - names}")
                return 1
            print("PASS  stdio 启动正常，工具集合正确")

            result = await session.call_tool("list_adams_installations", {})
            payload = "".join(
                getattr(c, "text", "") for c in (getattr(result, "content", []) or [])
            )
            ok = '"count"' in payload
            print(f"{'PASS' if ok else 'FAIL'}  通过 stdio 调用工具成功")
            return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
