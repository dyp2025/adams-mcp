#!/usr/bin/env python3
"""信封（envelope.py）的离线测试：不需要 Adams、不占 license。

三条硬标准：
  1. 任何形状的返回值（老 dict、异常、非 dict）都能归一成同一个信封；
  2. **只增不删**——工具原有的字段一个都不能丢（compat）；
  3. 经过 MCP 的真实调用路径（list_tools / call_tool）仍然拿得到参数 schema，
     说明装饰器没有把签名吃掉。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_envelope_offline.py
"""

from __future__ import annotations

import asyncio
import inspect
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import envelope  # noqa: E402
from mcp import Client  # noqa: E402
from server import mcp  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def norm(raw, tool="t") -> dict:
    return envelope.normalize(raw, tool=tool, started_at=0.0)


def test_normalize() -> None:
    print("== 1. normalize：老形状全部兼容 ==")

    bridge_fail = {"ok": False, "code": "CMD_FAILED",
                   "message": "命令执行失败", "exit_code": 1, "rejected": "part x"}
    out = norm(bridge_fail, "adams_run_commands")
    check("bridge 失败保留原字段", out["exit_code"] == 1 and out["rejected"] == "part x")
    check("补齐 tool / duration_ms",
          out["tool"] == "adams_run_commands" and isinstance(out["duration_ms"], int))

    session_err = {"ok": False, "code": "UNKNOWN_SESSION", "message": "没有这个会话：s1"}
    out = norm(session_err, "adams_get_results")
    check("SessionError 原样保留", out["code"] == "UNKNOWN_SESSION" and out["message"].startswith("没有这个会话"))

    results_ok = {"ok": True, "model": "m", "analysis": "a", "keys": ["TIME"], "series": {"TIME": [1, 2]}}
    out = norm(results_ok, "adams_get_results")
    check("结果返回不丢字段", out["series"] == {"TIME": [1, 2]} and out["code"] == "OK")

    out = norm({"value": 42}, "x")
    check("无 ok 字段按成功处理", out["ok"] is True and out["value"] == 42)

    out = norm("纯字符串", "x")
    check("非 dict 包一层不炸", out["ok"] is True and out["value"] == "纯字符串")

    out = norm({"ok": False}, "x")
    check("失败但无 message 时补一句", isinstance(out.get("message"), str) and out["message"])

    out = norm({"ok": False, "errors": ["ERROR: boom"]}, "x")
    check("从 errors 里捞 message", out["message"] == "ERROR: boom")


def test_stdout_cap() -> None:
    print("\n== 2. stdout 封顶 ==")
    big = "x" * (envelope.MAX_STDOUT_BYTES + 5000)
    out = norm({"ok": True, "stdout": big}, "adams_run_python")
    check("超长 stdout 被截断", len(out["stdout"]) <= envelope.MAX_STDOUT_BYTES + 100,
          f"len={len(out['stdout'])}")
    check("截断有标记", out["stdout_truncated"] is True and out["stdout_bytes"] == len(big))

    small = {"ok": True, "stdout": "hello"}
    out = norm(small, "adams_run_python")
    check("短 stdout 原样", out["stdout"] == "hello" and out["stdout_truncated"] is False)


def test_decorator() -> None:
    print("\n== 3. 装饰器：异常不外泄 + 签名保留 ==")

    @envelope.wrap("demo_tool")
    def demo(a: int, b: str = "x") -> dict:
        """demo doc"""
        if a < 0:
            raise ValueError("negative")
        return {"ok": True, "sum": a}

    out = demo(1)
    check("正常路径套信封", out["ok"] is True and out["tool"] == "demo_tool")

    out = demo(-1)
    check("异常变成 INTERNAL_ERROR", out["ok"] is False and out["code"] == "INTERNAL_ERROR")
    check("异常信息带类型", "ValueError" in out["message"])

    sig = inspect.signature(demo)
    check("签名未被 *args/**kwargs 吃掉",
          list(sig.parameters) == ["a", "b"], str(sig))


async def test_over_mcp() -> None:
    print("\n== 4. 经过 MCP 真实调用路径 ==")
    async with Client(mcp, raise_exceptions=True) as client:
        tools = await client.list_tools()
        names = {t.name for t in tools.tools}
        check("工具名没有被改掉",
              "adams_run_commands" in names and "adams_get_messages" in names
              and "adams_detect_dialogs" in names and "adams_solver_status" in names
              and "adams_dump_macro" in names and "adams_search_functions" in names
              and len(names) == 34,
              str(sorted(names)))

        schema = next(t for t in tools.tools if t.name == "adams_run_commands").input_schema
        props = list((schema.get("properties") or {}).keys())
        check("input schema 仍有参数",
              props == ["session_id", "commands", "timeout_s", "pre_validate"], str(props))
        check("required 正确", "session_id" in (schema.get("required") or []),
              str(schema.get("required")))

        raw = await client.call_tool("adams_search_commands", {"query": "rigid body"})
        payload = json.loads("".join(getattr(i, "text", "") for i in raw.content))
        check("工具返回带信封字段",
              payload.get("ok") is True and payload.get("tool") == "adams_search_commands"
              and "duration_ms" in payload)
        check("原有字段仍在", "results" in payload and "count" in payload)

        raw = await client.call_tool("adams_get_results", {"session_id": "nope"})
        payload = json.loads("".join(getattr(i, "text", "") for i in raw.content))
        check("未知会话仍是结构化失败",
              payload.get("ok") is False and payload.get("code") == "UNKNOWN_SESSION")
        check("失败也带 tool", payload.get("tool") == "adams_get_results")

        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "nope.msg")
            raw = await client.call_tool("read_solver_message", {"msg_file": missing})
            payload = json.loads("".join(getattr(i, "text", "") for i in raw.content))
            check("找不到 .msg 现在是 ok=False",
                  payload.get("ok") is False and payload.get("code") == "FILE_NOT_FOUND")


def main() -> int:
    test_normalize()
    test_stdout_cap()
    test_decorator()
    asyncio.run(test_over_mcp())

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
