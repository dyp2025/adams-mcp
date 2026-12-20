#!/usr/bin/env python3
"""通过 MCP 协议走一遍真实链路（会启动 Adams、占一份 license）。

    adams_open → adams_run_commands（建模+仿真）→ adams_get_results → adams_close

这一步同时回答台账里最后那个 ❓：结果 key 的真实命名规则。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_mcp_live.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp import Client  # noqa: E402

from server import mcp  # noqa: E402

MODEL = "MCPLIVE"
failures: list[str] = []


def _json_of(result) -> dict:
    parts = [
        getattr(item, "text", "")
        for item in (getattr(result, "content", []) or [])
        if getattr(item, "text", None)
    ]
    raw = "\n".join(parts)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"_raw": raw[:800]}


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


async def main() -> int:
    async with Client(mcp, raise_exceptions=False) as client:
        print("== 1. adams_open ==")
        opened = _json_of(await client.call_tool("adams_open", {"timeout_s": 180}))
        check("会话就绪", opened.get("ok") is True and opened.get("status") == "ready",
              f"sid={opened.get('session_id')} pid={opened.get('aview_pid')}")
        sid = opened.get("session_id")
        if not sid:
            print(json.dumps(opened, ensure_ascii=False, indent=2)[:800])
            return 1

        try:
            print("\n== 2. adams_run_commands：建模 ==")
            setup = _json_of(await client.call_tool("adams_run_commands", {
                "session_id": sid,
                "commands": [
                    f"model create model_name={MODEL}",
                    f"part create rigid_body name_and_position part_name=.{MODEL}.p1",
                    f"marker create marker=.{MODEL}.p1.cm location=0,0,0",
                    f"part modify rigid_body mass_properties part_name=.{MODEL}.p1 "
                    f"mass=1.0 center_of_mass_marker=.{MODEL}.p1.cm",
                ],
            }))
            check("建模成功", setup.get("ok") is True,
                  f"code={setup.get('code')} count={setup.get('command_count')}")

            print("\n== 3. adams_run_commands：跑仿真 ==")
            sim = _json_of(await client.call_tool("adams_run_commands", {
                "session_id": sid,
                "commands": [
                    f"simulation single_run transient model_name={MODEL} "
                    f"number_of_steps=6 end_time=0.1"
                ],
                "timeout_s": 600,
            }))
            check("仿真命令被接受", sim.get("ok") is True, f"code={sim.get('code')}")

            print("\n== 4. adams_get_results：先拿清单 ==")
            listing = _json_of(await client.call_tool("adams_get_results", {
                "session_id": sid, "model": MODEL,
            }))
            keys = listing.get("keys") or []
            check("拿到结果清单", listing.get("ok") is True and bool(keys),
                  f"analysis={listing.get('analysis')} steps={listing.get('step_count')} "
                  f"keys={len(keys)}")
            print("\n  可用结果 key：")
            for item in keys:
                print(f"    {item.get('key'):40s} unit={item.get('unit')!s:8s} "
                      f"points={item.get('points')}")

            if keys and listing.get("analysis"):
                print("\n== 5. adams_get_results：取曲线 ==")
                picks = [keys[0]["key"]]
                picks += [k["key"] for k in keys[1:3]]
                series = _json_of(await client.call_tool("adams_get_results", {
                    "session_id": sid, "model": MODEL, "analysis": listing.get("analysis"),
                    "keys": picks, "downsample": 200,
                }))
                check("取到曲线数据", series.get("ok") is True and bool(series.get("series")),
                      f"keys={series.get('keys')} missing={series.get('missing')}")
                for k, vals in (series.get("series") or {}).items():
                    summ = (series.get("summary") or {}).get(k, {})
                    print(f"    {k:36s} n={len(vals):3d} unit={series.get('units', {}).get(k)} "
                          f"min={summ.get('min')} max={summ.get('max')}")
        finally:
            print("\n== 6. adams_close ==")
            closed = _json_of(await client.call_tool("adams_close", {"session_id": sid}))
            check("会话关闭干净", closed.get("ok") is True,
                  f"code={closed.get('code')} remaining={closed.get('remaining_pids')}")

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
