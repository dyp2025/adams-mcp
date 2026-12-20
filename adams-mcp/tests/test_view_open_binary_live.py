#!/usr/bin/env python3
"""真机：验证 View 的 `model` 参数走的是 `f`（交互+文件）模式，而不是 `i` 加尾巴。

手册依据（📖 adams_configure/command_line.html + Running Adams Products）：
    i  交互模式
    f  交互 + 启动时自动执行指定文件（.cmd 或 .bin）
    b  批处理
带模型进来只有 `f` 是对的；之前把文件名直接接在 `i` 后面，属于没有依据的写法。

流程：
    1. 开一个 View，建模型 BINPROBE，`file binary write` 存成 .bin，关掉；
    2. 用 adams_open(model=<那个 .bin>) 重开，应该走 `f`；
    3. 用 Adams.Models 确认模型真的被加载（这是唯一可信的判据，cmd:0 不算）。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_view_open_binary_live.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import paths  # noqa: E402

from session import SessionManager  # noqa: E402

RUNS_DIR = os.environ.get("ADAMS_MCP_RUNS") or (paths.default_runs_dir())
MODEL = "BINPROBE"

LIST_MODELS = 'print("MODELS=" + repr(list(Adams.Models.keys())))'

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def main() -> int:
    manager = SessionManager(runs_dir=RUNS_DIR, max_sessions=1)
    print(f"runs_dir = {RUNS_DIR}")

    # ---- 1. 造一个 .bin ----------------------------------------------------
    opened = manager.open(module="view", timeout_s=240)
    if opened.get("status") != "ready":
        check("准备会话", False, str(opened)[:400])
        return 1
    sid = opened["session_id"]
    bin_path = Path(opened["workspace"]) / f"{MODEL}.bin"
    try:
        made = manager.run_commands(sid, [
            f"model create model_name={MODEL}",
            f'file binary write file_name="{bin_path}" entity_name=.{MODEL}',
        ], timeout_s=180)
        check("生成 .bin", made.get("ok") is True,
              f"code={made.get('code')} rejected={made.get('rejected')} "
              f"error={made.get('error')}")
        check(".bin 文件存在", bin_path.is_file(),
              f"{bin_path} ({bin_path.stat().st_size if bin_path.is_file() else 0} B)")
    finally:
        manager.close(sid)

    if not bin_path.is_file():
        print("没有 .bin，后续无法验证")
        return 1

    # ---- 2. 用 f 模式带模型启动 --------------------------------------------
    print(f"\n== 以 model={bin_path.name} 重开 View ==")
    started = time.monotonic()
    reopened = manager.open(module="view", model=str(bin_path), timeout_s=240)
    print(f"就绪耗时 {round(time.monotonic() - started, 1)} s")
    check("会话就绪", reopened.get("status") == "ready", str(reopened.get("status")))

    sid2 = reopened.get("session_id")
    if sid2:
        try:
            probe = manager.run_python(sid2, LIST_MODELS, timeout_s=120)
            out = (probe.get("stdout") or "").strip()
            print(f"   {out[:400]}")
            check("模型随启动加载进来了", MODEL in out, out[:200])
        finally:
            closed = manager.close(sid2)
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
