#!/usr/bin/env python3
"""`adopt`（接管用户自己打开的 Adams）的离线测试：假 command server。

真机上的场景是"用户双击打开 Adams + 手动启动 command server，然后让 AI 接管"。
离线这一层能验的是**认领逻辑**：从端口找进程、复用已有记录、关闭时不动人家的进程。

不验的部分：握手（要真的 Adams 才能回答 prod_info），真机测试见 test_adopt_live.py。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_adopt_offline.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import fake_command_server  # noqa: E402
import session as session_mod  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def expect_error(fn, code: str, name: str) -> None:
    try:
        fn()
        check(name, False, "没有报错")
    except session_mod.SessionError as exc:
        check(name, exc.code == code, f"得到 {exc.code}")


def main() -> int:
    server, port, _thread = fake_command_server.serve(0)
    tmp = tempfile.TemporaryDirectory()
    runs = Path(tmp.name) / "runs"
    runs.mkdir()
    mgr = session_mod.SessionManager(runs_dir=runs, max_sessions=1)
    import os

    try:
        print("== 1. 端口没人监听 ==")
        expect_error(lambda: mgr.adopt(port=port + 1000, handshake=False),
                     "PORT_NOT_LISTENING", "没有监听时报 PORT_NOT_LISTENING")
        try:
            mgr.adopt(port=port + 1000, handshake=False)
        except session_mod.SessionError as exc:
            check("提示了怎么启动 command server", "command_server" in (exc.extra.get("hint") or ""),
                  str(exc.extra.get("hint"))[:60])

        print("\n== 2. 接管一个已经在跑、但没有记录的 Adams ==")
        adopted = mgr.adopt(port=port, handshake=False)
        check("接管成功", adopted.get("ok") is True and adopted.get("status") == "ready")
        check("标记成 adopted", adopted.get("adopted") is True)
        check("从端口认出了 pid", adopted.get("process_pid") == os.getpid(),
              f"{adopted.get('process_pid')} vs {os.getpid()}")
        check("module 未知时如实写 unknown", adopted.get("module") == "unknown")

        listed = mgr.list_sessions()
        check("会话列表里能看到", any(s["session_id"] == adopted["session_id"] for s in listed))

        print("\n== 3. 重复接管同一个端口 ==")
        again = mgr.adopt(port=port, handshake=False)
        check("复用已有会话而不是新建", again.get("reused") is True
              and again["session_id"] == adopted["session_id"], str(again.get("reused")))

        print("\n== 4. close 默认只解除认领 ==")
        closed = mgr.close(adopted["session_id"])
        check("返回 DETACHED", closed.get("code") == "DETACHED", str(closed.get("code")))
        check("说明没动进程", "没有动" in (closed.get("message") or ""))
        check("假服务端仍在监听", session_mod._listening_pids(port) == [os.getpid()])
        record = json.loads((runs / adopted["session_id"] / "session.json").read_text(encoding="utf-8"))
        check("磁盘状态是 detached", record["status"] == "detached", record["status"])
        check("内存里已移除", adopted["session_id"] not in mgr._sessions)

        print("\n== 5. detach 之后还能再接管回来 ==")
        back = mgr.adopt(port=port, handshake=False)
        check("又接回来了", back.get("status") == "ready" and back.get("adopted") is True)
        check("还是同一条会话记录", back["session_id"] == adopted["session_id"])

        print("\n== 6. recover 拒绝接管来的会话 ==")
        expect_error(lambda: mgr.recover(adopted["session_id"]), "ADOPTED_SESSION",
                     "不会去杀用户的 Adams")
    finally:
        server.shutdown()
        tmp.cleanup()

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
