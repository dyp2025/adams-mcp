#!/usr/bin/env python3
"""`adams_get_model_info` 的离线测试：解析器 + MCP 接线，不需要 Adams。

真机输出见 test_model_info_live.py。这里只验三件事：
  1. 标记行解析（脚本 stdout 里混着别的输出也能捞出来）；
  2. 单位表达式必须还在脚本里（防止有人"顺手简化"掉）；
  3. 工具与资源都接在同一个能力上，错误能变成信封。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_model_info_offline.py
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
import session as session_mod  # noqa: E402
from mcp import Client  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def as_json(result) -> dict:
    return json.loads("".join(getattr(i, "text", "") for i in result.content))


class StubManager:
    """只实现 model_info 的假会话管理器。"""

    def model_info(self, session_id, **kwargs):
        if session_id == "bad":
            raise session_mod.SessionError("UNKNOWN_SESSION", f"没有这个会话：{session_id}")
        if session_id == "broken":
            raise session_mod.SessionError("MODEL_INFO_FAILED", "脚本跑完了但没有返回模型信息")
        return {
            "ok": True, "code": "OK", "session_id": session_id,
            "model": "MODEL_1",
            "units": {"length": "Millimeter", "mass": "Kilogram", "force": "Newton",
                      "time": "Second", "angle": "Degree", "frequency": "Hertz",
                      "consistency_factor": 0},
            "parts": ["ground"], "part_count": 1,
            "analyses": [], "analysis_count": 0,
            "adopted": True, "product": "Adams View", "cwd": "C:\\Users\\x",
        }


def test_parser() -> None:
    print("== 1. 标记行解析 ==")
    payload = {"model": "M", "units": {"length": "Millimeter"}}
    stdout = "some noise\nMODEL_INFO:" + json.dumps(payload) + "\n"
    parsed = session_mod._parse_marker(stdout, session_mod.MODEL_INFO_MARKER)
    check("能从噪声里捞出 JSON", parsed == payload, str(parsed)[:60])

    check("没有标记返回 None",
          session_mod._parse_marker("no marker here", session_mod.MODEL_INFO_MARKER) is None)
    check("坏 JSON 返回 None",
          session_mod._parse_marker("MODEL_INFO:{not json", session_mod.MODEL_INFO_MARKER) is None)

    print("\n== 2. 单位表达式还在脚本里 ==")
    script = session_mod._MODEL_INFO_SCRIPT
    for expr in (".mdi.length_s[.system_defaults.length+1]",
                 ".mdi.angle_s[.system_defaults.angle+1]",
                 ".system_defaults.units_consistency_factor"):
        check(f"脚本含 {expr}", expr in script)
    check("脚本不会改模型设置（只读）", "modify" not in script and "delete" not in script)


async def test_mcp_wiring() -> None:
    print("\n== 3. 工具与资源接线 ==")
    server._manager = StubManager()

    async with Client(server.mcp, raise_exceptions=True) as client:
        out = as_json(await client.call_tool("adams_get_model_info", {"session_id": "s1"}))
        check("工具返回单位制", out.get("ok") is True
              and out["units"]["length"] == "Millimeter"
              and out["units"]["angle"] == "Degree")
        check("带回 adopted 标记", out.get("adopted") is True)

        raw = await client.read_resource("adams://sessions/s1/model")
        text = "".join(getattr(c, "text", "") for c in raw.contents)
        res = json.loads(text)
        check("资源返回同一份数据", res.get("model") == "MODEL_1"
              and res["units"]["length"] == "Millimeter")

        out = as_json(await client.call_tool("adams_get_model_info", {"session_id": "bad"}))
        check("未知会话是结构化失败",
              out.get("ok") is False and out.get("code") == "UNKNOWN_SESSION", str(out)[:80])
        check("失败也带 tool", out.get("tool") == "adams_get_model_info")

        out = as_json(await client.call_tool("adams_get_model_info", {"session_id": "broken"}))
        check("解析失败有专门 code", out.get("code") == "MODEL_INFO_FAILED", str(out.get("code")))

        raw = await client.read_resource("adams://sessions/bad/model")
        text = "".join(getattr(c, "text", "") for c in raw.contents)
        check("资源对未知会话也返回 JSON", json.loads(text).get("code") == "UNKNOWN_SESSION")


def main() -> int:
    test_parser()
    asyncio.run(test_mcp_wiring())

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
