#!/usr/bin/env python3
"""对真实 Adams View command server 的探针验证。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_bridge_live.py [port] [--dangerous]

默认只跑**安全**用例。`--dangerous` 才跑会永久卡死服务的场景（需重启 Adams 恢复）。

已在真机（Adams 2024.1）确认的行为，和官方手册不完全一致：

  1. 单次往返约 2 秒——Adams 在 GUI 的 timer_event 里串行执行，不是毫秒级。
  2. `cmd` 语法错误 → 安全返回 "cmd: 1"，服务继续可用。
  3. `query` 引用了无法解析的对象 → 服务端日志只写 "This query failed"，
     **不回任何响应**，监听线程被永久卡住，之后所有连接都被拒绝。
     推测是 Adams 弹了模态错误对话框，阻塞了事件循环。
     => 结论：query 是危险操作，必须校验后再发；cmd 才是安全的通道。
  4. 对象引用要带前导点：`.MCPTEST.dv_x`，写成 `MCPTEST.dv_x` 会被判为无法解析。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import bridge  # noqa: E402

ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
PORT = int(ARGS[0]) if ARGS else 5002
DANGEROUS = "--dangerous" in sys.argv
NORMAL = 30.0
MODEL = "MCPTEST"
LOG: list[tuple[str, str, float]] = []


def run(name: str, fn) -> dict:
    started = time.monotonic()
    try:
        out = fn()
    except Exception as exc:  # noqa: BLE001
        out = {"ok": False, "code": "EXCEPTION", "message": f"{type(exc).__name__}: {exc}"}
    elapsed = time.monotonic() - started
    code = out.get("code", "?")
    detail = ""
    if out.get("ok") and "values" in out:
        detail = f" values={out['values']!r}"
    elif not out.get("ok"):
        detail = f" {out.get('message', '')}"
    print(f"{'PASS' if out.get('ok') else 'FAIL'}  {name:46s} {code:20s}{detail}  ({elapsed:.2f}s)")
    LOG.append((name, code, elapsed))
    return out


print(f"=== localhost:{PORT}  dangerous={DANGEROUS} ===\n")

run("1. probe (query 1+1)", lambda: bridge.probe(PORT, timeout_s=NORMAL))
run("2. cmd 建模型", lambda: bridge.send_cmd(
    f"model create model_name={MODEL}", port=PORT, timeout_s=NORMAL))
run("3. cmd 建变量（带前导点）", lambda: bridge.send_cmd(
    f"variable create variable_name=.{MODEL}.dv_x real_value=33", port=PORT, timeout_s=NORMAL))
run("4. query 变量值", lambda: bridge.send_query(
    f".{MODEL}.dv_x.real_value", port=PORT, timeout_s=NORMAL))
run("5. cmd 改值 55", lambda: bridge.send_cmd(
    f"variable modify variable_name=.{MODEL}.dv_x real_value=55", port=PORT, timeout_s=NORMAL))
run("6. query 改后值", lambda: bridge.send_query(
    f".{MODEL}.dv_x.real_value", port=PORT, timeout_s=NORMAL))
run("7. query 字符串属性", lambda: bridge.send_query(
    f".{MODEL}.dv_x.name", port=PORT, timeout_s=NORMAL))

MULTI_NL = "\n".join([
    f"variable create variable_name=.{MODEL}.dv_a real_value=1",
    f"variable create variable_name=.{MODEL}.dv_b real_value=2",
])
run("8. cmd 多行(\\n 分隔)", lambda: bridge.send_cmd(MULTI_NL, port=PORT, timeout_s=NORMAL))
run("9. 多行之后服务是否存活", lambda: bridge.probe(PORT, timeout_s=NORMAL))

MARKER = HERE.parent / "live-test" / "python_ran.txt"
MARKER.parent.mkdir(parents=True, exist_ok=True)
MARKER.unlink(missing_ok=True)
PY = f'''
import sys
with open(r"{MARKER}", "w", encoding="utf-8") as fh:
    fh.write("python-ran:" + sys.version.split()[0])
'''
run("10. python 注入", lambda: bridge.send_python(PY, port=PORT, timeout_s=NORMAL))
time.sleep(1.0)
print(f"      标记文件: {'存在 -> ' + MARKER.read_text(encoding='utf-8') if MARKER.exists() else '不存在'}")

bad = run("11. cmd 非法命令（应安全失败）", lambda: bridge.send_cmd(
    "this_is_not_an_adams_command foo=1", port=PORT, timeout_s=NORMAL))
if bad.get("raw"):
    print(f"      服务端原文: {bad['raw']!r}")
run("12. 非法命令后服务是否存活", lambda: bridge.probe(PORT, timeout_s=NORMAL))

if DANGEROUS:
    print("\n=== 危险用例：query 无法解析的对象（会永久卡死服务）===")
    run("13. query 不存在的对象", lambda: bridge.send_query(
        f".{MODEL}.dv_nonexistent.real_value", port=PORT, timeout_s=8.0))
    run("14. 卡死后是否还能连", lambda: bridge.probe(PORT, timeout_s=5.0))
else:
    print("\n（跳过危险用例；加 --dangerous 才会跑，跑完需重启 Adams）")

print("\n" + "-" * 78)
for name, code, elapsed in LOG:
    print(f"  {code:20s} {elapsed:6.2f}s  {name}")
failed = [x for x in LOG if x[1] not in ("READY", "CMD_OK", "QUERY_OK", "CMD_FAILED")]
print(f"\n非预期结果: {len(failed)} 项")
