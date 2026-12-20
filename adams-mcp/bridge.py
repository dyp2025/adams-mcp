#!/usr/bin/env python3
r"""TCP client for the Adams View command server (stdlib only, no MCP).
"Adams View Command Server 的 TCP 客户端（纯标准库，不含 MCP）。

对应 Adams View 的 command_server（默认 TCP 端口 5002）。协议要点：

  * 每条命令一个新连接；服务端正常回 "cmd: 0"，命令出错回 "cmd: 1"。
  * query 是四步握手：发表达式 -> 收描述 -> 发 "OK" -> 收数据。
  * 描述格式 "query: <type> : <len> : <size>"，type 属于 {str, int, float}。
  * 表达式非法时描述为 SERVER_ERROR，之后数据是 "No data from View"。
  * 会话内执行 Python：cmd file python read file_name = "<path>"
  * size 字段在文本模式下也可能非零（浮点数组按 3*4=12 报），
    所以不能用它判断是否二进制；是否二进制由 binary on/off 决定。

已验证行为（Adams 2024.1）：

  * 单次往返**恒定约 2 秒**——Adams 在 GUI 的 timer_event 里串行处理，
    这既不是网络延迟也不是计算耗时。因此"减少往返次数"比"优化单次请求"
    重要一个量级。
  * **多行命令块不能用**：`cmd` 后跟换行分隔的多条命令会被当成一整条，
    返回 cmd: 1。批处理的正确做法见 send_cmd_file()。
  * **`query` 是危险操作**：引用了无法解析的对象时，服务端只记
    "This query failed"，**不回任何响应**，监听线程被永久卡住，
    之后所有连接都被拒绝；恢复只能重启 command server 或 Adams。
  * `cmd` 语法错误是安全的：立即回 "cmd: 1"，服务继续可用。
  * Adams 2024.1 内置 Python 3.11.6。

设计原则：所有对外函数返回 dict，不抛异常（参数错误除外）。
理由在 MCP 层——失败是数据，不是异常。

命令行自测：
    python bridge.py probe 5002
    python bridge.py cmd   "variable set variable=dv_x real=33" 5002
    python bridge.py query "dv_x.real_value" 5002
    python bridge.py py    path\to\script.py 5002
"""

from __future__ import annotations

import argparse
import ast
import re
import socket
import struct
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_HOST = "localhost"
DEFAULT_PORT = 5002

CMD_RE = re.compile(r"cmd\s*:\s*(-?\d+)")
DESC_RE = re.compile(r"(query\s*:\s*[A-Za-z_]+\s*:\s*\d+\s*:\s*\d+|SERVER_ERROR)")


# --------------------------------------------------------------------------
# 底层收发
# --------------------------------------------------------------------------
def _connect(host: str, port: int, timeout_s: float) -> socket.socket:
    sock = socket.create_connection((host, port), timeout=timeout_s)
    sock.settimeout(timeout_s)
    return sock


def _recv_until(
    sock: socket.socket, pattern: re.Pattern[str], deadline: float, max_bytes: int = 65536,
    hook=None, hook_interval_s: float = 2.0,
) -> tuple[bytes, re.Match[str] | None, bool]:
    """读到 pattern 匹配到缓冲区末尾为止，或超时/连接关闭。

    用于"服务端发完就等你回话"的场景（query 的描述段）。
    匹配必须在末尾，避免半包被误判为完整。

    hook：等待期间每 hook_interval_s 调一次的无参回调；返回 True 表示
    "外层已发现阻塞证据（如模态窗口），提前放弃等待"。这让调用方在命令
    长短未知的情况下不必猜一个固定超时——短命令卡在弹窗几秒内就能发现，
    长命令没有弹窗就一直等到自然回执。
    返回第三项 aborted 表示是否由 hook 中止。
    """
    buf = b""
    last_hook = time.monotonic()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return buf, None, False
        if hook is not None and time.monotonic() - last_hook >= hook_interval_s:
            last_hook = time.monotonic()
            try:
                if hook():
                    return buf, None, True
            except Exception:  # noqa: BLE001 - 回调异常不影响等待
                pass
        # 把本次 recv 的阻塞上限收紧到 min(剩余时间, 下次 hook 检查)：
        # 截止或检查点到了立即返回，不拖完整 socket 超时周期。
        try:
            cap = min(remaining, hook_interval_s if hook is not None else 10.0)
            sock.settimeout(max(cap, 0.05))
            chunk = sock.recv(4096)
        except socket.timeout:
            if buf:
                # 有数据但没等到匹配，交给调用方判断
                match = _match_at_end(buf, pattern)
                if match:
                    return buf, match, False
            continue
        except OSError:
            return buf, _match_at_end(buf, pattern), False
        if not chunk:
            return buf, _match_at_end(buf, pattern), False
        buf += chunk
        if len(buf) > max_bytes:
            return buf, _match_at_end(buf, pattern), False
        match = _match_at_end(buf, pattern)
        if match:
            return buf, match, False


def _match_at_end(buf: bytes, pattern: re.Pattern[str]) -> re.Match[str] | None:
    text = buf.decode("utf-8", errors="replace")
    match = pattern.search(text)
    if not match:
        return None
    if text[match.end() :].strip():
        # 匹配之后还有内容，说明这一包不止描述，别急着收
        return None
    return match


def _recv_rest(sock: socket.socket, deadline: float, max_bytes: int = 4 * 1024 * 1024) -> tuple[bytes, bool]:
    """读到连接关闭为止（服务端每条响应后都会断开）。返回 (数据, 是否超时)。"""
    buf = b""
    while True:
        if time.monotonic() > deadline:
            return buf, True
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            continue
        except OSError:
            return buf, False
        if not chunk:
            return buf, False
        buf += chunk
        if len(buf) >= max_bytes:
            return buf, False


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "gbk"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _fail(code: str, message: str, **extra) -> dict:
    result = {"ok": False, "code": code, "message": message}
    result.update(extra)
    return result


# --------------------------------------------------------------------------
# 对外：命令 / 查询 / Python
# --------------------------------------------------------------------------
def send_cmd(
    text: str,
    port: int = DEFAULT_PORT,
    host: str = DEFAULT_HOST,
    timeout_s: float = 60.0,
    hook=None,
    hook_interval_s: float = 2.0,
) -> dict:
    """发送一条（或多行）Adams View 命令。整段文本作为单个 payload。

    多行命令块是受支持的：VS Code 插件就是这么发送选区的。

    hook：等待回执期间每 hook_interval_s 调一次的无参回调，返回 True 表示
    外层发现阻塞证据（如模态窗口）要提前放弃——命令长短未知时不用猜固定
    超时，短命令卡在弹窗几秒内即被发现，长命令无弹窗则等到自然回执。
    """
    if not text or not text.strip():
        return _fail("EMPTY_INPUT", "命令内容为空")
    deadline = time.monotonic() + timeout_s
    payload = f"cmd {text}"
    try:
        with _connect(host, port, min(timeout_s, 10.0)) as sock:
            sock.sendall(payload.encode("utf-8"))
            raw, match, aborted = _recv_until(
                sock, CMD_RE, deadline, hook=hook, hook_interval_s=hook_interval_s)
            if aborted:
                return _fail(
                    "DIALOG_DETECTED",
                    "等待回执期间检测到模态窗口，提前放弃等待（见 dialog_windows）。",
                    raw=_decode(raw).strip(), aborted=True)
    except ConnectionRefusedError:
        return _fail(
            "NOT_LISTENING",
            f"{host}:{port} 拒绝连接。Adams View 是否已打开，且 command server 是否已启动"
            "（Tools > Command Server，或命令 command_server start）？",
        )
    except socket.timeout:
        return _fail(
            "TIMEOUT",
            f"已连上 {host}:{port} 但 {timeout_s} 秒内没有回执。"
            "该端口可能被别的程序占用，而不是 Adams 的 command server。",
        )
    except OSError as exc:
        return _fail("SOCKET_ERROR", f"{type(exc).__name__}: {exc}")

    text_out = _decode(raw).strip()
    if not match:
        return _fail("UNEXPECTED_RESPONSE", "未收到 cmd:N 回执", raw=text_out)

    value = int(match.group(1))
    if value == 0:
        return {"ok": True, "code": "CMD_OK", "exit_code": 0, "raw": text_out, "sent": text}
    return {
        "ok": False,
        "code": "CMD_FAILED",
        "message": "Adams View 报告命令执行失败（cmd: %d）" % value,
        "exit_code": value,
        "raw": text_out,
        "sent": text,
    }


def send_query(
    expr: str,
    port: int = DEFAULT_PORT,
    host: str = DEFAULT_HOST,
    timeout_s: float = 30.0,
    binary: bool = False,
) -> dict:
    """对 Adams View 表达式求值。

    binary=True 要求服务端已执行过 "binary on"；默认按文本模式解析。
    """
    if not expr or not expr.strip():
        return _fail("EMPTY_INPUT", "表达式为空")
    deadline = time.monotonic() + timeout_s
    try:
        with _connect(host, port, min(timeout_s, 10.0)) as sock:
            sock.sendall(f"query {expr}".encode("utf-8"))
            raw_desc, match, _aborted = _recv_until(sock, DESC_RE, deadline)
            desc = _decode(raw_desc).strip()

            if not match:
                return _fail("UNEXPECTED_RESPONSE", "未收到查询描述", raw=desc)

            if desc.startswith("SERVER_ERROR"):
                sock.sendall(b"OK")
                tail, _ = _recv_rest(sock, deadline)
                return _fail(
                    "INVALID_EXPRESSION",
                    "Adams View 无法求值该表达式",
                    expression=expr,
                    raw=desc,
                    data=_decode(tail).strip(),
                )

            kind, count, size = _parse_description(desc)
            sock.sendall(b"OK")

            if binary:
                raw = _recv_exact(sock, size, deadline)
                return {
                    "ok": True,
                    "code": "QUERY_OK",
                    "type": kind,
                    "count": count,
                    "values": _unpack_binary(raw, kind, count),
                    "expression": expr,
                }

            raw_data, timed_out = _recv_rest(sock, deadline)
    except ConnectionRefusedError:
        return _fail(
            "NOT_LISTENING",
            f"{host}:{port} 拒绝连接。Adams View 是否已打开，且 command server 是否已启动？",
        )
    except socket.timeout:
        return _fail("TIMEOUT", f"等待查询结果超过 {timeout_s} 秒")
    except OSError as exc:
        return _fail("SOCKET_ERROR", f"{type(exc).__name__}: {exc}")

    if timed_out:
        return _fail("TIMEOUT", "接收查询数据超时", raw=_decode(raw_data))

    data_text = _decode(raw_data).strip()
    if data_text.startswith("No data from View"):
        return _fail(
            "NO_DATA",
            "服务端未返回数据（通常是表达式无值或名称不存在）",
            expression=expr,
            raw=data_text,
        )
    return {
        "ok": True,
        "code": "QUERY_OK",
        "type": kind,
        "count": count,
        "values": _parse_data(data_text, kind, count),
        "expression": expr,
    }


def _recv_exact(sock: socket.socket, size: int, deadline: float) -> bytes:
    buf = b""
    while len(buf) < size:
        if time.monotonic() > deadline:
            break
        try:
            chunk = sock.recv(size - len(buf))
        except (socket.timeout, OSError):
            break
        if not chunk:
            break
        buf += chunk
    return buf


def _parse_description(desc: str) -> tuple[str, int, int]:
    parts = [p for p in desc.replace(":", " ").split() if p]
    # 形如 ["query", "float", "3", "12"]
    kind = parts[1] if len(parts) > 1 else "str"
    count = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
    size = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
    return kind, count, size


def _parse_data(text: str, kind: str, count: int) -> object:
    """文本模式解析。数组形如 (a, b, c) 或 ('a', 'b')，标量是裸值。

    优先按 Python 字面量解析（Adams 的格式恰好合法），失败再手工切分。
    """
    text = text.strip()
    if not text:
        return None
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        pass
    if count > 1:
        inner = text.strip("()")
        items = [item.strip().strip("'\"") for item in inner.split(",")]
        return [_coerce(item, kind) for item in items]
    return _coerce(text.strip("'\""), kind)


def _coerce(value: str, kind: str) -> object:
    value = value.strip().strip("'\"")
    try:
        if kind == "int":
            return int(float(value))
        if kind == "float":
            return float(value)
    except ValueError:
        return value
    low = value.lower()
    if low in ("on", "yes"):
        return True
    if low in ("off", "no"):
        return False
    return value


def _unpack_binary(raw: bytes, kind: str, count: int) -> list:
    fmt = "%d%s" % (count, "i" if kind == "int" else "f")
    try:
        return list(struct.unpack(fmt, raw[: struct.calcsize(fmt)]))
    except struct.error:
        return []


# --------------------------------------------------------------------------
# 批处理：一次往返执行整个 .cmd
# --------------------------------------------------------------------------
def send_cmd_file(
    file_name: str,
    port: int = DEFAULT_PORT,
    host: str = DEFAULT_HOST,
    timeout_s: float = 600.0,
    hook=None,
    hook_interval_s: float = 2.0,
) -> dict:
    """用一条命令让 Adams 读取并执行一个 .cmd 文件。

    这是本项目最重要的性能原语：单次往返恒为约 2 秒，所以把 N 条命令写进
    一个 .cmd 再执行，比发 N 次命令快 N 倍。

    参数 file_name 可以是绝对路径，也可以是相对 Adams 工作目录的文件名；
    **但没有引号的路径会解析失败**，所以这里统一加双引号。

    失败语义：Adams 对 .cmd 是**中间出错继续执行**——
    回执 cmd: N 只反映文件执行到终点的状态：错误在最后一条 → cmd: 1；
    错误在中间、后续命令成功 → 仍然 cmd: 0。批内错误只留在 messages.log，
    由上层 session.run_commands 按批次文件名归属核对，本函数不判断批内成败。
    """
    if not str(file_name).strip():
        return _fail("EMPTY_INPUT", "文件名不能为空")
    command = 'file command read file_name="%s"' % str(file_name)
    result = send_cmd(command, port=port, host=host, timeout_s=timeout_s)
    result["cmd_file"] = str(file_name)
    return result


# --------------------------------------------------------------------------
# 会话内执行 Python
# --------------------------------------------------------------------------
def send_python(
    code: str,
    port: int = DEFAULT_PORT,
    host: str = DEFAULT_HOST,
    timeout_s: float = 300.0,
) -> dict:
    """把 Python 代码写进临时文件，用 `file python read` 让 Adams 执行。

    这是往活动会话里注入 Python 的标准做法：不用重启 Adams，
    也不用改 PYTHONSTARTUP。注意 Adams 要求脚本为 UTF-8 编码。
    """
    if not code or not code.strip():
        return _fail("EMPTY_INPUT", "Python 代码为空")

    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".py", delete=False, encoding="utf-8", newline="\n"
    )
    try:
        handle.write(code)
        handle.close()
        command = 'file python read file_name = "%s"' % handle.name
        result = send_cmd(command, port=port, host=host, timeout_s=timeout_s)
    finally:
        try:
            Path(handle.name).unlink(missing_ok=True)
        except OSError:
            pass

    result["script"] = handle.name
    return result


# --------------------------------------------------------------------------
# 就绪探测
# --------------------------------------------------------------------------
def probe(port: int = DEFAULT_PORT, host: str = DEFAULT_HOST, timeout_s: float = 20.0) -> dict:
    """探测服务端是否可用。用 query 1+1 做端到端验证，比只看端口更强。

    **超时必须明显大于 2 秒**（Adams 的事件循环节拍约 2.06 秒）。
    客户端如果先超时断开，服务端的监听线程可能随之死掉（已复现）。
    这是后果最重的错误之一，所以默认值给到 20 秒。
    """
    result = send_query("1+1", port=port, host=host, timeout_s=timeout_s)
    if result.get("ok"):
        return {"ok": True, "code": "READY", "port": port, "value": result.get("values")}
    return {"ok": False, "code": result.get("code", "NOT_READY"), "port": port,
            "message": result.get("message", "")}


def wait_ready(
    port: int = DEFAULT_PORT,
    host: str = DEFAULT_HOST,
    timeout_s: float = 90.0,
    interval_s: float = 1.0,
) -> dict:
    """轮询直到服务端应答。启动画 GUI 的 Adams 后必须等这个，否则第一条命令会打在空端口上。"""
    started = time.monotonic()
    attempts = 0
    last = ""
    while time.monotonic() - started < timeout_s:
        attempts += 1
        result = probe(port=port, host=host, timeout_s=20.0)
        if result.get("ok"):
            return {
                "ok": True,
                "code": "READY",
                "port": port,
                "attempts": attempts,
                "waited_s": round(time.monotonic() - started, 1),
            }
        last = result.get("code", "")
        time.sleep(interval_s)
    return {
        "ok": False,
        "code": "NOT_READY",
        "port": port,
        "attempts": attempts,
        "waited_s": round(time.monotonic() - started, 1),
        "message": f"{timeout_s} 秒内服务端未就绪（最后一次：{last}）",
    }


def stop_server(port: int = DEFAULT_PORT, host: str = DEFAULT_HOST, timeout_s: float = 15.0) -> dict:
    """关闭 command server（不会关掉 Adams View 本身）。"""
    return send_cmd("command_server stop", port=port, host=host, timeout_s=timeout_s)


# --------------------------------------------------------------------------
# 命令行入口
# --------------------------------------------------------------------------
def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Adams View Command Server 客户端")
    parser.add_argument("action", choices=["probe", "cmd", "query", "py", "wait", "stop"])
    parser.add_argument("value", nargs="?", help="命令文本 / 表达式 / .py 文件路径")
    parser.add_argument("port", nargs="?", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)

    if args.action == "probe":
        out = probe(args.port)
    elif args.action == "wait":
        out = wait_ready(args.port)
    elif args.action == "stop":
        out = stop_server(args.port)
    elif args.action == "cmd":
        out = send_cmd(args.value or "", port=args.port)
    elif args.action == "query":
        out = send_query(args.value or "", port=args.port)
    else:
        code = Path(args.value).read_text(encoding="utf-8")
        out = send_python(code, port=args.port)

    import json

    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0 if out.get("ok") else 1


# --------------------------------------------------------------------------
# 对外别名：与 docs/tool-naming.md 里的内部函数命名保持一致
# --------------------------------------------------------------------------
send_command = send_cmd
send_command_file = send_cmd_file
evaluate_expression = send_query


if __name__ == "__main__":
    sys.exit(_main())
