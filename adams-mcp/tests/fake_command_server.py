#!/usr/bin/env python3
"""一个假的 Adams View Command Server，用来在没有 Adams 的情况下测 bridge.py。

严格模拟真实协议的行为：
  * 每条连接只处理一条命令，响应完立即断开
  * query 必须先发描述、等客户端回 "OK"、再发数据
  * 非法表达式回 SERVER_ERROR，之后仍要等 OK，再回 "No data from View"
  * cmd 成功回 "cmd: 0"，失败回 "cmd: 1"

用法：
    python tests/fake_command_server.py 5099     # 前台跑，Ctrl+C 停
"""

from __future__ import annotations

import socket
import socketserver
import sys
import threading
import time

# 表达式 -> (描述, 数据)
QUERY_TABLE = {
    "1+1": ("query: int : 1 : 0", "2"),
    "arr": ("query: float : 3 : 12", "(-153.441294, 388.437049, -0.05)"),
    "ids": ("query: int : 3 : 12", "(19, 20, 17)"),
    "names": (
        "query: str : 2 : 0",
        "('.suspension.ground', '.suspension.Lower_Arm')",
    ),
    "label": ("query: str : 1 : 0", "suspension"),
    "flag": ("query: str : 1 : 0", "on"),
}


class Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        sock: socket.socket = self.request
        data = sock.recv(65536)
        if not data:
            return
        text = data.decode("utf-8", errors="replace")

        if text.startswith("query "):
            self._query(sock, text[len("query ") :].strip())
            return
        if text.startswith("cmd "):
            self._cmd(sock, text[len("cmd ") :])
            return
        sock.sendall(b"UNKNOWN")

    def _cmd(self, sock: socket.socket, body: str) -> None:
        # 多行命令块也接受；含 BAD 的视为命令语法错误
        if "BAD" in body:
            sock.sendall(b"cmd: 1")
        elif body.strip() == "slow":
            time.sleep(2.0)
            sock.sendall(b"cmd: 0")
        else:
            sock.sendall(b"cmd: 0")

    def _query(self, sock: socket.socket, expr: str) -> None:
        if expr == "bad":
            sock.sendall(b"SERVER_ERROR")
            self._expect_ok(sock)
            sock.sendall(b"No data from View")
            return
        desc, payload = QUERY_TABLE.get(expr, ("query: int : 1 : 0", "42"))
        sock.sendall(desc.encode())
        if not self._expect_ok(sock):
            return
        sock.sendall(payload.encode())

    def _expect_ok(self, sock: socket.socket) -> bool:
        """必须等到客户端的 OK，否则真实服务端也会一直等。"""
        deadline = time.monotonic() + 5.0
        sock.settimeout(1.0)
        while time.monotonic() < deadline:
            try:
                ack = sock.recv(64)
            except socket.timeout:
                continue
            except OSError:
                return False
            if not ack:
                return False
            return ack.decode("utf-8", errors="replace").strip().upper() == "OK"
        return False


class FakeServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve(port: int = 0) -> tuple[FakeServer, int, threading.Thread]:
    """后台启动，返回 (server, port, thread)。port=0 表示由系统分配。"""
    server = FakeServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1], thread


if __name__ == "__main__":
    chosen = int(sys.argv[1]) if len(sys.argv) > 1 else 5099
    srv, port, _ = serve(chosen)
    print(f"fake command server listening on 127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        srv.shutdown()
