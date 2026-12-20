#!/usr/bin/env python3
"""bridge.py 的离线测试：不需要 Adams、不需要 license。

跑法（不需要 pytest）：
    .\\.venv\\Scripts\\python.exe tests\\test_bridge_offline.py
"""

from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import bridge  # noqa: E402
from fake_command_server import serve  # noqa: E402

SERVER, PORT, _THREAD = serve(0)
HOST = "127.0.0.1"

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    try:
        fn()
        RESULTS.append((name, True, ""))
    except AssertionError as exc:
        RESULTS.append((name, False, str(exc)))
    except Exception:
        RESULTS.append((name, False, traceback.format_exc(limit=3)))


# ---------------------------------------------------------------- 测试用例
def t_probe_ready() -> None:
    out = bridge.probe(port=PORT, host=HOST)
    assert out["ok"] is True, out
    assert out["code"] == "READY", out
    assert out["value"] == 2, out


def t_wait_ready() -> None:
    out = bridge.wait_ready(port=PORT, host=HOST, timeout_s=5.0)
    assert out["ok"] is True, out


def t_cmd_success() -> None:
    out = bridge.send_cmd("variable set variable=dv_x real=33", port=PORT, host=HOST)
    assert out["ok"] is True, out
    assert out["exit_code"] == 0, out


def t_cmd_multiline() -> None:
    # 关键用例：整段多行命令块必须一次发过去并成功
    block = (
        "var set var=dv_a real=1\n"
        "var set var=dv_b real=2\n"
        "variable modify variable=dv_a real=3\n"
    )
    out = bridge.send_cmd(block, port=PORT, host=HOST)
    assert out["ok"] is True, out


def t_cmd_failure_is_data() -> None:
    # 关键用例：cmd: 1 必须映射成结构化的失败，而不是抛异常
    out = bridge.send_cmd("BAD_command", port=PORT, host=HOST)
    assert out["ok"] is False, out
    assert out["code"] == "CMD_FAILED", out
    assert out["exit_code"] == 1, out


def t_cmd_empty() -> None:
    out = bridge.send_cmd("   ", port=PORT, host=HOST)
    assert out["ok"] is False and out["code"] == "EMPTY_INPUT", out


def t_query_scalar() -> None:
    out = bridge.send_query("1+1", port=PORT, host=HOST)
    assert out["ok"] is True, out
    assert out["values"] == 2, out
    assert out["type"] == "int", out


def t_query_float_array() -> None:
    out = bridge.send_query("arr", port=PORT, host=HOST)
    assert out["ok"] is True, out
    assert out["count"] == 3, out
    assert out["values"] == (-153.441294, 388.437049, -0.05), out


def t_query_int_array() -> None:
    out = bridge.send_query("ids", port=PORT, host=HOST)
    assert out["values"] == (19, 20, 17), out


def t_query_string_array() -> None:
    out = bridge.send_query("names", port=PORT, host=HOST)
    assert out["values"] == (".suspension.ground", ".suspension.Lower_Arm"), out


def t_query_string_scalar() -> None:
    out = bridge.send_query("label", port=PORT, host=HOST)
    assert out["values"] == "suspension", out


def t_query_server_error() -> None:
    # 关键用例：SERVER_ERROR 之后仍必须发 OK，否则真实 Adams 会挂住
    out = bridge.send_query("bad", port=PORT, host=HOST)
    assert out["ok"] is False, out
    assert out["code"] == "INVALID_EXPRESSION", out


def t_python_injection() -> None:
    out = bridge.send_python("print('hello from adams')", port=PORT, host=HOST)
    assert out["ok"] is True, out
    assert out["sent"].startswith("file python read file_name ="), out
    # 临时文件必须已清理
    assert not Path(out["script"]).exists(), out["script"]


def _free_port() -> int:
    """拿一个确定没人监听的端口：绑定到 0 取号后立刻释放。"""
    import socket

    probe = socket.socket()
    try:
        probe.bind((HOST, 0))
        return probe.getsockname()[1]
    finally:
        probe.close()


def t_not_listening() -> None:
    # 注意：这台机器上连接未监听端口是"超时"而非"拒绝"（连 1 号端口也超时，
    # 疑似安全软件静默丢包），所以这里按对外契约断言，不绑定具体传输层错误码。
    out = bridge.send_cmd("anything", port=_free_port(), host=HOST, timeout_s=2.0)
    assert out["ok"] is False, out
    assert out["code"] in ("NOT_LISTENING", "TIMEOUT", "SOCKET_ERROR"), out
    assert "command server" in out["message"], out["message"]


def t_hook_abort() -> None:
    # 静默服务器（收命令但不回复）+ hook 第 2 次触发返回 True：
    # send_cmd 应提前放弃并报 DIALOG_DETECTED，远早于 timeout_s。
    import socket as _socket
    import threading
    srv = _socket.socket()
    srv.bind((HOST, 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    ready = threading.Event()

    def silent_server() -> None:
        conn, _ = srv.accept()
        ready.set()
        try:
            while True:
                if not conn.recv(4096):
                    break
        except OSError:
            pass
        finally:
            conn.close()
            srv.close()

    threading.Thread(target=silent_server, daemon=True).start()
    calls = {"n": 0}

    def hook() -> bool:
        calls["n"] += 1
        return calls["n"] >= 2

    t0 = time.monotonic()
    out = bridge.send_cmd("variable set variable=dv_x integer=1",
                          port=port, host=HOST, timeout_s=60.0,
                          hook=hook, hook_interval_s=0.3)
    elapsed = time.monotonic() - t0
    assert out["ok"] is False and out["code"] == "DIALOG_DETECTED", out
    assert out.get("aborted") is True, out
    assert elapsed < 5.0, f"hook 应提前中止，实际 {elapsed:.1f}s"
    assert calls["n"] >= 2, calls


TESTS = [
    ("probe 就绪探测", t_probe_ready),
    ("hook 提前中止", t_hook_abort),
    ("wait_ready 轮询", t_wait_ready),
    ("cmd 成功", t_cmd_success),
    ("cmd 多行命令块", t_cmd_multiline),
    ("cmd:1 失败映射为数据", t_cmd_failure_is_data),
    ("cmd 空输入", t_cmd_empty),
    ("query 标量 int", t_query_scalar),
    ("query 浮点数组", t_query_float_array),
    ("query 整数数组", t_query_int_array),
    ("query 字符串数组", t_query_string_array),
    ("query 字符串标量", t_query_string_scalar),
    ("query SERVER_ERROR 握手", t_query_server_error),
    ("python 注入 + 临时文件清理", t_python_injection),
    ("端口未监听时给可读提示", t_not_listening),
]


def main() -> int:
    for name, fn in TESTS:
        check(name, fn)
    SERVER.shutdown()

    failed = [r for r in RESULTS if not r[1]]
    for name, ok, detail in RESULTS:
        print(("PASS  " if ok else "FAIL  ") + name)
        if not ok:
            print("      " + detail.replace("\n", "\n      "))
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
