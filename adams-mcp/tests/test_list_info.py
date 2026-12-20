#!/usr/bin/env python3
"""实测 list_info 的输出到底能不能被捕获。

疑问：list_info 在 Adams 里是弹出 Information Window 显示信息的，
      那么在 command server 下带 file_name 参数，会不会真的写文件？

测法：同一个 list_info model，试四种参数组合，看文件是否出现、内容是什么、
      以及输出是否跑到 aview.log（命令窗口）。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_list_info.py [port]
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import paths  # noqa: E402

import session as S  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5002
mgr = S.SessionManager(runs_dir=paths.default_runs_dir())

info = mgr.open(port=PORT, timeout_s=180.0)
sid, ws = info["session_id"], Path(info["workspace"])
print(f"会话 {sid}  工作目录 {ws}\n")

# 准备一点内容
mgr.run_commands(sid, [
    "model create model_name=MCPTEST",
    "variable create variable_name=.MCPTEST.dv_a real_value=1",
])
print("已建 MCPTEST 模型与变量\n")


def try_variant(label: str, command: str, target: str) -> None:
    log = ws / "aview.log"
    before = log.stat().st_size if log.exists() else 0
    out = mgr.run_commands(sid, [command])
    import time
    time.sleep(0.8)

    path = Path(target)
    if not path.is_absolute():
        path = ws / target

    new_log = ""
    if log.exists():
        with log.open("r", encoding="utf-8", errors="replace") as fh:
            fh.seek(before)
            new_log = fh.read()

    print(f"--- {label} ---")
    print(f"    命令: {command}")
    print(f"    回执: ok={out.get('ok')} code={out.get('code')}")
    print(f"    文件存在: {path.exists()}" + (f"  大小 {path.stat().st_size}B" if path.exists() else ""))
    if path.exists() and path.stat().st_size:
        head = path.read_text(encoding="utf-8", errors="replace").splitlines()[:8]
        print("    文件前几行:")
        for line in head:
            print(f"      | {line}")
    print(f"    aview.log 新增 {len(new_log)} 字符" +
          ("（含 'MCPTEST'）" if "MCPTEST" in new_log else ""))
    print()


try_variant("A 只有 file_name（相对）",
            'list_info model file_name="li_a.txt"', "li_a.txt")

try_variant("B write_to_terminal=no + file_name",
            'list_info model write_to_terminal=no file_name="li_b.txt"', "li_b.txt")

try_variant("C 只有 write_to_terminal=yes（无文件名）",
            'list_info model write_to_terminal=yes', "li_c.txt")

try_variant("D 绝对路径",
            f'list_info model file_name="{ws / "li_d.txt"}"', "li_d.txt")

try_variant("E list_info part + file_name",
            'list_info part file_name="li_e.txt"', "li_e.txt")

print("=== 目录里产生的文件 ===")
for f in sorted(ws.glob("li_*.txt")):
    print(f"  {f.name:12s} {f.stat().st_size:6d}B")

mgr.close(sid)
