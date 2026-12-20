#!/usr/bin/env python3
"""真机：打开 Car，并在就绪后按 `acar files assembly open …` 打开一个装配。

验的是 adams_open(module="car", model=…) 的完整路径：
    启动 Car → command server 就绪 → 执行 acar 命令 → 装配真的进了会话

会占 license、弹窗口，约 30~60 秒。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_car_open_assembly_live.py
    set ADAMS_TEST_ASSEMBLY=mdids://.../your.asy
    .\\.venv\\Scripts\\python.exe tests\\test_car_open_assembly_live.py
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
ASSEMBLY = os.environ.get(
    "ADAMS_TEST_ASSEMBLY",
    "mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy",
)

LIST_MODELS = 'print("MODELS=" + repr(list(Adams.Models.keys())))'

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
    print(f"runs_dir      = {RUNS_DIR}")
    print(f"assembly      = {ASSEMBLY}")

    started = time.monotonic()
    try:
        opened = manager.open(module="car", model=ASSEMBLY, timeout_s=240)
    except Exception as exc:  # noqa: BLE001
        detail = exc.as_dict() if hasattr(exc, "as_dict") else {"message": str(exc)}
        check("打开 Car", False, str(detail)[:800])
        return 1
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    print(f"\n就绪耗时 {round(time.monotonic() - started, 1)} s")
    check("会话就绪", opened.get("status") == "ready", str(opened.get("status")))
    check("模型的命令已生成", bool(opened.get("model_command")),
          str(opened.get("model_command")))

    model_open = opened.get("model_open") or {}
    check("装配打开成功", model_open.get("ok") is True,
          f"code={model_open.get('code')} rejected={model_open.get('rejected')} "
          f"error={model_open.get('error')}")

    sid = opened.get("session_id")
    if sid:
        try:
            probe = manager.run_python(sid, LIST_MODELS, timeout_s=120)
            out = (probe.get("stdout") or "").strip()
            print(f"   {out[:400]}")
            models = out.split("MODELS=", 1)[1] if "MODELS=" in out else ""
            check("会话里真的有模型", bool(models.strip()) and models.strip() != "[]",
                  models[:200])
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
