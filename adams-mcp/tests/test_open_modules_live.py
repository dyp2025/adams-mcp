#!/usr/bin/env python3
"""真机：依次打开 View 和 Car，确认两者都能起来并应答 command server。

会占 license、弹出窗口，每个模块约 10~60 秒。验的三条假设都来自手册：

  * 产品代号 `acar` / `aview`
    —— menu.exe 内嵌用法表 + 官方快捷方式 `mdi.bat acar ru-st i`；
  * 启动脚本按产品命名：`acarAS.cmd` / `aviewAS.cmd`
    —— help「Executing Commands at Startup」；
  * Car 的 command server 与 View 是同一套 TCP 协议
    —— help「Adams Command Server」：View (or Adams Car) component。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_open_modules_live.py
    .\\.venv\\Scripts\\python.exe tests\\test_open_modules_live.py car    # 只跑 Car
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

import modules  # noqa: E402
from session import SessionManager  # noqa: E402

# 会话工作区默认在 runs/；受限沙箱里那里可能不可写，可用 ADAMS_MCP_RUNS 指到可写目录。
RUNS_DIR = os.environ.get("ADAMS_MCP_RUNS") or (paths.default_runs_dir())

# 用 evaluate_exp 问产品自己是谁；失败不影响"会话是否可用"的判定。
PROBE_PRODUCT = (
    "try:\n"
    '    print("PRODUCT=" + str(Adams.evaluate_exp(\'prod_info("product")\')))\n'
    "except BaseException as exc:\n"
    '    print("PRODUCT_ERR=" + type(exc).__name__ + ": " + str(exc)[:200])\n'
)

# 一条不依赖模型的命令，用来确认命令通道真的通。
PROBE_COMMAND = "variable create variable_name=mcp_probe_{key} real_value=1"

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def temp_home_for_car() -> Path:
    """给 Car 一个可写的 HOME。

    Car 的私有配置 `$HOME/.acar.cfg` 里 `DEFAULT_WRITE_DB private` 指向
    `$HOME/private.cdb`，启动时必须能写；否则它在配置初始化阶段就 ABORT，
    连启动脚本都执行不到（本机 acar.log 实测）。
    受限沙箱里 %USERPROFILE% 不可写，所以复制一份配置到临时目录，只对子进程生效，
    不动用户的任何文件。
    """
    src = Path(os.environ["USERPROFILE"]) / ".acar.cfg"
    dst = Path(tempfile.mkdtemp(prefix="adams-car-home-"))
    if src.is_file():
        shutil.copy2(src, dst / ".acar.cfg")
    return dst


def run_one(manager: SessionManager, module_key: str) -> None:
    mod = modules.resolve(module_key)
    print(f"\n== {mod.label}（module={mod.key}, product={mod.product}）==")

    saved = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE")}
    if mod.key == "car":
        home = temp_home_for_car()
        os.environ["HOME"] = str(home)
        os.environ["USERPROFILE"] = str(home)
        print(f"   （Car 的 HOME 临时指向 {home}：沙箱不能写 %USERPROFILE%，Car 需要可写的 $HOME）")

    started = time.monotonic()
    try:
        opened = manager.open(module=mod.key, timeout_s=240)
    except Exception as exc:  # noqa: BLE001
        detail = exc.as_dict() if hasattr(exc, "as_dict") else {"message": str(exc)}
        check(f"{mod.key} 打开", False, str(detail)[:800])
        return
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    elapsed = round(time.monotonic() - started, 1)
    check(f"{mod.key} 就绪", opened.get("status") == "ready",
          f"sid={opened.get('session_id')} pid={opened.get('process_pid')} {elapsed}s")
    check("返回值里的 module 正确", opened.get("module") == mod.key, str(opened.get("module")))
    check("返回值里的 product 正确", opened.get("product") == mod.product,
          str(opened.get("product")))
    check("产品名可读", opened.get("product_label") == mod.label,
          str(opened.get("product_label")))
    check("启动脚本已落地", (Path(opened["workspace"]) / mod.startup[0]).is_file(),
          mod.startup[0])

    sid = opened.get("session_id")
    if not sid:
        return

    try:
        print("   -- 问产品自己是谁 --")
        probe = manager.run_python(sid, PROBE_PRODUCT, timeout_s=120)
        out = (probe.get("stdout") or "").strip()
        print(f"   stdout: {out[:300]}")
        if "PRODUCT=" in out:
            reported = out.split("PRODUCT=", 1)[1].splitlines()[0].strip()
            check(f"{mod.key} 产品自报身份", mod.label.lower().replace("adams ", "") in reported.lower(),
                  f"prod_info(product)={reported!r}")
        else:
            print(f"   （产品身份没拿到，不影响可用性判定：{probe.get('error')}）")

        print("   -- 跑一条不依赖模型的命令 --")
        sent = manager.run_commands(sid, [PROBE_COMMAND.format(key=mod.key)], timeout_s=120)
        check(f"{mod.key} 能执行命令", sent.get("ok") is True,
              f"code={sent.get('code')} rejected={sent.get('rejected')}")
    finally:
        closed = manager.close(sid)
        check(f"{mod.key} 关闭干净",
              closed.get("ok") is True and not closed.get("remaining_pids"),
              f"code={closed.get('code')} remaining={closed.get('remaining_pids')}")
        ws = Path(opened["workspace"])
        files = sorted(
            (p.name, p.stat().st_size) for p in ws.iterdir() if p.is_file()
        )
        print(f"   工作目录产物：{files}")


def main(argv: list[str]) -> int:
    wanted = [a for a in argv if not a.startswith("-")] or list(modules.MODULES)
    for name in wanted:
        try:
            modules.resolve(name)
        except modules.UnknownModule as exc:
            print(f"跳过：{exc}")
            continue

    manager = SessionManager(runs_dir=RUNS_DIR, max_sessions=1)
    print(f"runs_dir = {RUNS_DIR}")
    for name in wanted:
        run_one(manager, name)

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
