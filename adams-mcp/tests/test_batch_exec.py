#!/usr/bin/env python3
"""验证"一次往返执行整个 .cmd 文件"这个批处理原语。

这是绕过"多行块不支持"的关键：把命令写进 .cmd，再用一条命令让 Adams 读它。
安全问题：cmd 失败是安全的（回 cmd: 1），所以可以逐种语法试错；
         但**失败之后不要立刻 query**，因为 query 不存在的对象会卡死服务。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import bridge  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5002

_candidates = [
    Path(r"E:\adams_mcp\live-test\batch_test.cmd"),
    HERE.parent / "live-test" / "batch_test.cmd",
    Path.cwd() / "live-test" / "batch_test.cmd",
]
CMD_FILE = next((p.resolve() for p in _candidates if p.exists()), _candidates[0])

if not CMD_FILE.exists():
    print(f"缺少测试文件: {CMD_FILE}")
    sys.exit(2)

print(f"批处理文件: {CMD_FILE}")
print(f"内容行数: {len(CMD_FILE.read_text(encoding='utf-8').splitlines())}")
print(f"内容首行: {CMD_FILE.read_text(encoding='utf-8').splitlines()[0]!r}\n")

ready = bridge.probe(PORT, timeout_s=30.0)
print(f"就绪: {ready}\n")
if not ready.get("ok"):
    sys.exit(1)

path = str(CMD_FILE)
forward = path.replace("\\", "/")
variants = [
    ('file command read file_name="batch_test.cmd"', "相对路径 + 双引号"),
    ("file command read file_name=batch_test.cmd", "相对路径 + 无引号"),
    ("file command read file_name='batch_test.cmd'", "相对路径 + 单引号"),
    (f'file command read file_name="{forward}"', "前斜杠绝对路径"),
    (f'file command read file_name="{path}"', "反斜杠绝对路径"),
]

winner = None
for command, label in variants:
    out = bridge.send_cmd(command, port=PORT, timeout_s=30.0)
    print(f"[{label}] ok={out.get('ok')} code={out.get('code')} raw={out.get('raw')!r}")
    if out.get("ok"):
        winner = (command, label)
        break
    time.sleep(0.3)

if not winner:
    print("\n所有写法都失败；不执行后续查询（避免卡死服务）。")
    sys.exit(1)

print(f"\n可用写法: {winner[1]}\n")

# 只有命令成功、对象确实被创建，才做查询验证
checks = [".MCPTEST.dv_batch1.real_value", ".MCPTEST.dv_batch10.real_value"]
for expr in checks:
    out = bridge.send_query(expr, port=PORT, timeout_s=30.0)
    print(f"query {expr:34s} -> ok={out.get('ok')} values={out.get('values')!r} code={out.get('code')}")

alive = bridge.probe(PORT, timeout_s=30.0)
print(f"\n服务存活: {alive.get('ok')}")
