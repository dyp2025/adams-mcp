#!/usr/bin/env python3
"""探针：Car 在"可写的 HOME"下能否真的起来、并执行 acarAS.cmd。

为什么需要它：本机 Car 的私有配置 `%USERPROFILE%\\.acar.cfg` 里
`DEFAULT_WRITE_DB private` 指向 `$HOME/private.cdb`；受限沙箱里 `%USERPROFILE%`
不可写，Car 于是**在配置初始化阶段就 ABORT**，根本走不到启动脚本。
这个探针把 HOME/USERPROFILE 指到一个临时目录（里面放一份配置副本），
从而回答真正关心的问题：

    1. Car 会执行工作目录下的 acarAS.cmd 吗？
    2. Car 的 command server 是不是同一套 TCP 5002 协议？

不改动用户的任何文件：配置是复制到临时目录后再用的。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\probe_car_home.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import bridge  # noqa: E402
import session as session_mod  # noqa: E402

MDI = session_mod.DEFAULT_MDI
PORT = 5002
PROBE_DIR = Path(os.environ.get("TEMP", ".")) / "adams-car-home-probe"


def listening_pids() -> list[int]:
    return session_mod._listening_pids(PORT)


def dump(name: str, path: Path, tail: int = 40) -> None:
    print(f"\n--- {name}: {path} ---")
    if not path.is_file():
        print("  (不存在)")
        return
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    print(f"  lines={len(lines)}")
    for ln in lines[-tail:]:
        print("  " + ln)


def main() -> int:
    home = Path(os.environ["USERPROFILE"])
    cfg = home / ".acar.cfg"
    if not cfg.is_file():
        print(f"找不到 {cfg}，无法探针")
        return 2

    if PROBE_DIR.exists():
        shutil.rmtree(PROBE_DIR, ignore_errors=True)
    PROBE_DIR.mkdir(parents=True, exist_ok=True)

    shutil.copy2(cfg, PROBE_DIR / ".acar.cfg")
    (PROBE_DIR / "acarAS.cmd").write_text("command_server start\n", encoding="ascii")
    out_file = (PROBE_DIR / "launcher.out.txt").open("w", encoding="utf-8", errors="replace")

    print(f"probe dir = {PROBE_DIR}")
    print(f"mdi.bat   = {MDI}")
    print(f"HOME      → {PROBE_DIR}（只对子进程生效）")

    env = dict(os.environ)
    env["HOME"] = str(PROBE_DIR)
    env["USERPROFILE"] = str(PROBE_DIR)

    proc = subprocess.Popen(
        ["cmd.exe", "/c", str(MDI), "acar", session_mod.modules.resolve("car").run_type, "i"],
        cwd=str(PROBE_DIR),
        env=env,
        stdout=out_file,
        stderr=subprocess.STDOUT,
        creationflags=session_mod.CREATE_NEW_CONSOLE,
    )
    print(f"launcher pid = {proc.pid}")

    started = time.monotonic()
    ready = False
    while time.monotonic() - started < 150:
        if listening_pids():
            ready = True
            break
        time.sleep(1.0)
    waited = round(time.monotonic() - started, 1)

    print(f"\n端口 {PORT} 监听: {ready}（等待 {waited} 秒）")
    if ready:
        probe = bridge.probe(PORT, timeout_s=30.0)
        print(f"bridge.probe: {probe}")

    for name in ("acar.log", "mylog.log", "launcher.out.txt"):
        dump(name, PROBE_DIR / name, tail=30)

    print("\n目录内容:", sorted(p.name for p in PROBE_DIR.iterdir()))

    # 收尾：先停服务，再杀进程树
    if ready:
        try:
            bridge.stop_server(PORT, timeout_s=15.0)
        except Exception:  # noqa: BLE001
            pass
    for pid in {proc.pid, *listening_pids()}:
        session_mod._kill_tree(pid)
    out_file.close()
    print("\n已清理进程。")
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
