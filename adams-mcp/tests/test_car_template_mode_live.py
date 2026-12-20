#!/usr/bin/env python3
"""真机：以 template 模式打开 Car，并打开一个模板。

这条路径的风险点：`acar interface switch template_builder` 写在启动脚本里、
位于 `command_server start` **之前**——如果切界面本身会重置界面/弹窗，
command server 可能起不来。这个测试就是来验证这一点的。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_car_template_mode_live.py
    set ADAMS_TEST_TEMPLATE=mdids://.../x.tpl
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import paths  # noqa: E402

from session import SessionManager  # noqa: E402

RUNS_DIR = os.environ.get("ADAMS_MCP_RUNS") or (paths.default_runs_dir())
TEMPLATE = os.environ.get(
    "ADAMS_TEST_TEMPLATE",
    "mdids://acar_shared/templates.tbl/_trailing_arm.tpl",
)

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def main() -> int:
    src = Path(os.environ["USERPROFILE"]) / ".acar.cfg"
    home = Path(tempfile.mkdtemp(prefix="adams-car-home-"))
    if src.is_file():
        shutil.copy2(src, home / ".acar.cfg")
    saved = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE")}
    os.environ["HOME"] = str(home)
    os.environ["USERPROFILE"] = str(home)

    manager = SessionManager(runs_dir=RUNS_DIR, max_sessions=1)
    print(f"runs_dir = {RUNS_DIR}")
    print(f"template = {TEMPLATE}")

    started = time.monotonic()
    try:
        opened = manager.open(
            module="car", mode="template", model=TEMPLATE, timeout_s=240
        )
    except Exception as exc:  # noqa: BLE001
        detail = exc.as_dict() if hasattr(exc, "as_dict") else {"message": str(exc)}
        check("打开 template 模式", False, str(detail)[:900])
        return 1
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    print(f"\n就绪耗时 {round(time.monotonic() - started, 1)} s")
    check("会话就绪", opened.get("status") == "ready", str(opened.get("status")))
    check("模式记录为 template", opened.get("mode") == "template", str(opened.get("mode")))

    ws = Path(opened.get("workspace", ""))
    script = ws / "acarAS.cmd"
    if script.is_file():
        content = script.read_text(encoding="ascii", errors="replace")
        print("   acarAS.cmd:", content.replace("\n", " | "))
        check("启动脚本里先切界面",
              content.index("switch") < content.index("command_server"), content[:120])

    model_open = opened.get("model_open") or {}
    check("模板打开成功", model_open.get("ok") is True,
          f"code={model_open.get('code')} rejected={model_open.get('rejected')} "
          f"error={model_open.get('error')}")

    sid = opened.get("session_id")
    if sid:
        try:
            sent = manager.run_commands(sid, ["variable create variable_name=mcp_tpl real_value=1"],
                                        timeout_s=120)
            check("切换后命令通道仍可用", sent.get("ok") is True, f"code={sent.get('code')}")
        finally:
            closed = manager.close(sid)
            check("关闭干净",
                  closed.get("ok") is True and not closed.get("remaining_pids"),
                  f"code={closed.get('code')} remaining={closed.get('remaining_pids')}")

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
