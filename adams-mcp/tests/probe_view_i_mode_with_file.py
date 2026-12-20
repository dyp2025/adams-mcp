#!/usr/bin/env python3
"""对照探针：把模型文件接在 `i`（交互模式）后面，到底会不会被加载？

背景：原实现是 `mdi.bat aview ru-standard i <model>`，但手册（📖 command_line.html）
说带文件启动要用 `f`。改之前先确认旧写法是真的无效，还是只是"不规范但能用"——
不然改动的价值说不清。

判据不用 cmd:0（它只说"命令被执行"），而是直接问 Adams 模型在不在：
    list_info model model_name=.BINPROBE file_name="probe.txt"
模型没加载时这条会 cmd:1；加载了才会写出报告文件。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\probe_view_i_mode_with_file.py <某个 .bin>
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import bridge  # noqa: E402
import session as session_mod  # noqa: E402

MODEL = "BINPROBE"


def main(argv: list[str]) -> int:
    if not argv:
        print("用法: probe_view_i_mode_with_file.py <model.bin>")
        return 2
    bin_path = Path(argv[0])
    if not bin_path.is_file():
        print(f"找不到 {bin_path}")
        return 2

    ws = Path(tempfile.mkdtemp(prefix="view-i-mode-"))
    (ws / "aviewAS.cmd").write_text("command_server start\n", encoding="ascii")

    args = session_mod.launch_argv(
        session_mod.DEFAULT_MDI, "view", model=str(bin_path), action="i"
    )
    print("命令行:", args)
    proc = subprocess.Popen(
        args, cwd=str(ws),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=session_mod.CREATE_NEW_CONSOLE,
    )

    listening, waited = session_mod._wait_listening(5002, 180.0)
    print(f"端口监听: {listening}（{waited} s）")
    if not listening:
        for pid in {proc.pid, *session_mod._listening_pids(5002)}:
            session_mod._kill_tree(pid)
        return 1

    try:
        cmd_file = ws / "probe.cmd"
        cmd_file.write_text(
            f'list_info model model_name=.{MODEL} file_name="probe.txt"\n',
            encoding="ascii",
        )
        sent = bridge.send_command_file(str(cmd_file), port=5002, timeout_s=120)
        print(f"list_info 结果: ok={sent.get('ok')} code={sent.get('code')}")

        time.sleep(1.0)
        report = ws / "probe.txt"
        print(f"probe.txt 存在: {report.is_file()}")
        if report.is_file():
            print("报告前 20 行:")
            for line in report.read_text(encoding="utf-8", errors="replace").splitlines()[:20]:
                print("  " + line)

        log = ws / "aview.log"
        if log.is_file():
            print("aview.log 尾部:")
            for line in log.read_text(encoding="utf-8", errors="replace").splitlines()[-12:]:
                print("  " + line)

        print()
        print("结论:", "i 模式也加载了模型" if report.is_file() else "i 模式没有加载模型")
    finally:
        for pid in {proc.pid, *session_mod._listening_pids(5002)}:
            session_mod._kill_tree(pid)
        print("已清理")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
