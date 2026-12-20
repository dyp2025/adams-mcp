#!/usr/bin/env python3
r"""离线的 MCP 契约自检：不需要 Adams，不需要 license。

MCP Python SDK 2.x 可以在进程内直接连服务端对象：

    async with Client(mcp) as client:
        await client.list_tools()
        await client.call_tool(...)

检查三件事：
  1. 工具清单能被读到（模型能不能看见这些工具）
  2. 每个工具的输入 schema 合法
  3. 不需要 Adams 的工具能真的返回结果

**不会**调用 adams_open —— 那会启动 Adams、占 license、弹窗口。

跑法：
    .\venv\Scripts\python.exe tests\smoke_test.py
"""

from __future__ import annotations

import asyncio
import sys
import json
import tempfile
from pathlib import Path

from mcp import Client

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import cmdsearch
import kbload
import server as server_mod
import session as session_mod
from server import mcp

# 控制台可能是 cp1252（如 GitHub runner、西文 Windows）：输出含中文时
# print 会 UnicodeEncodeError。主动重配 stdout/stderr 为 utf-8——
# 保证任何语言环境的机器都能跑（中文 Windows 的 cp936 本来就能编码中文）。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - 流不支持 reconfigure 时保持原样
        pass

# 知识库是否已生成。CI（无 Adams）与新装环境没有词表属正常——
# 依赖词表的用例改为 SKIP 并显式说明，不判 FAIL；文本自证类校验照常跑。
KB_MISSING = kbload.kb_missing()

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
    "adams_search_functions",
    "adams_dump_macro",
    "adams_get_messages",
    "adams_car_model_summary",
    "adams_solver_status",
    "adams_detect_dialogs",
    "adams_dialog_confirm",
    "adams_dialog_autoconfirm",
    "adams_dialog_click",
    "adams_dialog_type",
    "adams_dialog_inspect",
    "adams_screenshot",
}


def _text_of(result) -> str:
    parts = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text:
            parts.append(text)
    return "\n".join(parts)


def _as_json(result) -> dict:
    raw = _text_of(result)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"_raw": raw}


async def main() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
        if not ok:
            failures.append(name)

    def check_kb(name: str, ok: bool, detail: object = "") -> None:
        """依赖词表的用例：知识库未生成时 SKIP（CI/新装环境正常），不判 FAIL。"""
        if KB_MISSING:
            print(f"SKIP  {name}  （知识库未生成——先按 README「3.3 生成知识库」）")
            return
        if callable(detail):  # 惰性求值：缺库时结果可能为空，detail 表达式不该提前崩
            detail = detail()
        check(name, ok, detail)

    async with Client(mcp, raise_exceptions=True) as client:
        tools = await client.list_tools()
        names = {t.name for t in tools.tools}
        check("工具清单可读", bool(names), f"{len(names)} 个")
        check("工具集合与预期一致", names == EXPECTED,
              f"多出 {names - EXPECTED}，缺少 {EXPECTED - names}")

        print("\n== 工具清单 ==")
        for tool in sorted(tools.tools, key=lambda t: t.name):
            first = ((tool.description or "").strip().splitlines() or [""])[0]
            schema = getattr(tool, "input_schema", None) or {}
            props = list((schema.get("properties") or {}).keys())
            print(f"  {tool.name:26s} 参数={props}")
            print(f"  {'':26s} {first}")
            if not props and schema.get("required"):
                check(f"{tool.name} schema", False, "有 required 但没有 properties")

        print("\n== list_adams_installations ==")
        out = _as_json(await client.call_tool("list_adams_installations", {}))
        if out.get("count", 0) == 0:
            print("SKIP  能扫到 Adams 安装  （本机没有 Adams——CI 等环境正常）")
            check("无 Adams 时返回结构化空结果",
                  out.get("ok") is True
                  and isinstance(out.get("installations"), list),
                  str(out)[:200])
        else:
            check("能扫到 Adams 安装", out.get("count", 0) > 0, f"count={out.get('count')}")
            print(f"  默认版本: {(out.get('default') or {}).get('version')}")

        print("\n== adams_open 版本解析（不启动 Adams） ==")
        try:
            server_mod._resolve_mdi(None, "nope_xyz")
            check("未知版本被拒绝", False, "没有抛异常")
        except server_mod.SessionError as exc:
            check("未知版本被拒绝（VERSION_NOT_FOUND + 可用清单）",
                  exc.code == "VERSION_NOT_FOUND"
                  and isinstance(exc.extra.get("available"), list),
                  str(exc.extra))
        out = _as_json(await client.call_tool("adams_open", {"version": "nope_xyz"}))
        check("adams_open 走 MCP 路径同样拒绝、不启动进程",
              out.get("ok") is False and out.get("code") == "VERSION_NOT_FOUND",
              str(out)[:150])

        print("\n== read_solver_message ==")
        with tempfile.NamedTemporaryFile(
            "w", suffix=".msg", delete=False, encoding="utf-8"
        ) as fh:
            fh.write("Adams Solver message file\n")
            fh.write("WARNING: redundant constraint detected\n")
            fh.write("ERROR: simulation failed to converge\n")
            msg_path = fh.name
        try:
            out = _as_json(await client.call_tool("read_solver_message", {"msg_file": msg_path}))
            check("能读 .msg 并识别错误", any("simulation failed" in e for e in out.get("errors", [])),
                  str(out.get("errors")))
            check("能识别警告", any("redundant" in w for w in out.get("warnings", [])),
                  str(out.get("warnings")))
        finally:
            Path(msg_path).unlink(missing_ok=True)

        print("\n== adams_search_commands ==")
        if KB_MISSING:
            out = _as_json(await client.call_tool("adams_search_commands", {"query": "rigid body"}))
            check("缺词表时明确提示生成知识库（不抛异常）",
                  "生成知识库" in (out.get("note") or ""), str(out)[:200])
        out = _as_json(await client.call_tool("adams_search_commands", {"query": "rigid body"}))
        commands = [r["command"] for r in out.get("results", [])]
        check_kb("英文查询能命中刚体命令",
                 any("rigid_body" in c for c in commands), str(commands[:3]))
        check_kb("返回里带参数与示例",
                 bool(out.get("results")) and bool(out["results"][0].get("params")),
                 lambda: str(out.get("results", [{}])[0].get("params", []))[:80])

        out = _as_json(await client.call_tool("adams_search_commands", {"query": "创建刚体"}))
        check("中文查询得到明确翻译提示（不做翻译）",
              out.get("ok") is False and out.get("code") == "ZH_QUERY_NOT_SUPPORTED",
              f"code={out.get('code')}")


        out = _as_json(await client.call_tool("adams_search_commands", {"query": "acar assembly open"}))
        cmds = [r["command"] for r in out.get("results", [])]
        check_kb("Car 命令可检索（来自宏导出）",
                 any(c.startswith("acar ") for c in cmds), str(cmds[:3]))

        print("\n== adams_validate_commands ==")
        out = _as_json(await client.call_tool(
            "adams_validate_commands",
            {"script": "marker create marker_name=m1 location=1,2,3\n"},
        ))
        check_kb("合法脚本零 issue", out.get("clean") is True, str(out)[:150])
        if KB_MISSING:
            check("缺词表时校验置顶 KB_NOT_BUILT warning（文本自证照查）",
                  any(i.get("code") == "KB_NOT_BUILT" for i in out.get("issues", [])),
                  str([i.get("code") for i in out.get("issues", [])]))

        car_script = (
            'acar files assembly open assembly_name="mdids://acar_shared/assemblies.tbl/'
            'MDI_Demo_Vehicle.asy" variant=default open_all=no\n'
        )
        out = _as_json(await client.call_tool(
            "adams_validate_commands", {"script": car_script}))
        check_kb("Car 命令不再被误判", out.get("clean") is True, str(out)[:200])

        out = _as_json(await client.call_tool(
            "adams_validate_commands",
            {"script": "part create rigid_body name_and_positon part_name=p1\n"},
        ))
        check_kb("拼错的命令被判 error",
                 out.get("ok") is False
                 and any(i["code"] == "UNKNOWN_COMMAND" for i in out.get("issues", [])),
                 str([i["code"] for i in out.get("issues", [])]))

        out = _as_json(await client.call_tool(
            "adams_validate_commands",
            {"script": "part modify rigid_body mass_properties part_name=.M.p1 cm=.M.p1.m1\n"},
        ))
        check_kb("未知参数只是 warning（不阻断执行）",
                 out.get("ok") is True and out.get("warnings") == 1,
                 f"ok={out.get('ok')} warnings={out.get('warnings')}")

        print("\n== adams_validate_macro ==")
        good_macro = (
            "!USER_ENTERED_COMMAND my demo create\n"
            "!HELP_STRING: 演示。\n"
            "!$mode:t=list(fast,full):c=1:d=fast\n"
            "!END_OF_PARAMETERS\n"
            "var set var=$_self.x int=1\n"
        )
        out = _as_json(await client.call_tool("adams_validate_macro", {"macro": good_macro}))
        check("合法宏文件零 issue", out.get("clean") is True, str(out)[:200])

        clash_macro = (
            "!USER_ENTERED_COMMAND marker create\n"
            "!$x:t=real:d=1\n"
            "!END_OF_PARAMETERS\n"
        )
        out = _as_json(await client.call_tool("adams_validate_macro", {"macro": clash_macro}))
        check_kb("与原生命令同路径被判 error（事实 122）",
                 out.get("ok") is False
                 and any(i["code"] == "NATIVE_COMMAND_CLASH" for i in out.get("issues", [])),
                 str([i["code"] for i in out.get("issues", [])]))

        no_default = (
            "!USER_ENTERED_COMMAND my demo two\n"
            "!$name:t=string:c=1\n"
            "!END_OF_PARAMETERS\n"
        )
        out = _as_json(await client.call_tool("adams_validate_macro", {"macro": no_default}))
        check("无默认值的参数给必填 warning（事实 132）",
              out.get("ok") is True
              and any(i["code"] == "REQUIRED_PARAM" for i in out.get("issues", [])),
              str([i["code"] for i in out.get("issues", [])]))

        print("\n== adams_validate_event ==")
        good_macro = (
            "!USER_ENTERED_COMMAND acar analysis full_vehicle demo_evt submit\n"
            "!$assembly:t=model\n"
            "!$output_suffix:t=string:d=\"demo_evt\"\n"
            "!$analysis_mode:t=list(interactive,background,files_only):d=interactive\n"
            "!$error_variable:t=variable:d=.ACAR.variables.errorFlag\n"
            "!$caller:t=list(event,none):d=none\n"
            "!END_OF_PARAMETERS\n"
            "variable set variable=$error_variable integer=0\n"
        )
        out = _as_json(await client.call_tool(
            "adams_validate_event", {"macro": good_macro}))
        check("事件宏零 error（缺省的必填提示只给 warning）",
              out.get("ok") is True, str(out)[:150])

        bad_macro = (
            "!USER_ENTERED_COMMAND acar analysis suspension demo_evt submit\n"
            "!$assembly:t=model\n!$output_suffix:t=string:d=\"demo_evt\"\n"
            "!$analysis_mode:t=list(interactive,background,files_only):d=interactive\n"
            "!$error_variable:t=variable:d=.ACAR.variables.errorFlag\n"
            "!$caller:t=list(event,none):d=none\n"
            "!END_OF_PARAMETERS\n"
            "acar files loadcase create loadcase=5\n"
        )
        out = _as_json(await client.call_tool(
            "adams_validate_event", {"macro": bad_macro}))
        check("loadcase create 无 set_inputs 被 warning 拦下（#155）",
              any(i["code"] == "LOADCASE_WITHOUT_SET_INPUTS"
                  for i in out.get("issues", [])),
              str([i["code"] for i in out.get("issues", [])]))

        out = _as_json(await client.call_tool("adams_validate_event", {}))
        check("四件全空 → INVALID_ARGUMENT",
              out.get("ok") is False and out.get("code") == "INVALID_ARGUMENT",
              str(out)[:120])

        print("\n== adams_list_sessions（只读磁盘，不启动 Adams） ==")
        out = _as_json(await client.call_tool("adams_list_sessions", {}))
        check("能列出会话记录", out.get("ok") is True and isinstance(out.get("sessions"), list),
              f"count={out.get('count')}")
        stale = [s for s in out.get("sessions", []) if not s.get("alive")]
        check("残留会话被标成 alive=false", all(s.get("session_id") for s in stale),
              f"stale={len(stale)}")

        print("\n== adams_run_commands pre_validate（离线拦截，不碰会话/端口） ==")
        with tempfile.TemporaryDirectory(prefix="smoke_fake_") as tmp_ws:
            server_mod._get_manager()._sessions["s_fake"] = session_mod.Session(
                id="s_fake", port=5999, workspace=tmp_ws, mdi_bat="x", module="view",
                model=None, launcher_pid=0, status="ready",
            )
            out = _as_json(await client.call_tool("adams_run_commands", {
                "session_id": "s_fake",
                "commands": ["marker create marker_name=m1 location=(1,2,3"],
            }))
            check("error 级脚本被 pre_validate 拒绝（VALIDATION_REJECTED）",
                  out.get("ok") is False and out.get("code") == "VALIDATION_REJECTED"
                  and any(i["code"] == "UNBALANCED_PAREN"
                          for i in out.get("validation", {}).get("issues", [])),
                  str(out)[:220])
            out = _as_json(await client.call_tool("adams_run_commands", {
                "session_id": "s_fake",
                "commands": ["marker create marker_name=m1 location=(1,2,3"],
                "pre_validate": False,
            }))
            check("pre_validate=False 放行到执行层（不再是 VALIDATION_REJECTED）",
                  out.get("code") != "VALIDATION_REJECTED", str(out)[:150])
            server_mod._get_manager()._sessions.pop("s_fake", None)

        print("\n== 错误路径（不该启动 Adams） ==")
        out = _as_json(await client.call_tool("adams_get_results", {"session_id": "nope"}))
        check("未知会话返回结构化错误", out.get("ok") is False and out.get("code") == "UNKNOWN_SESSION",
              str(out)[:120])

        out = _as_json(await client.call_tool("adams_attach", {"session_id": "nope"}))
        check("attach 不存在的会话是结构化失败",
              out.get("ok") is False and out.get("code") == "UNKNOWN_SESSION", str(out)[:120])

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
