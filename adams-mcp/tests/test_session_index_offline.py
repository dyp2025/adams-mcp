#!/usr/bin/env python3
"""会话磁盘索引 / attach 的离线测试：不需要 Adams、不占 license。

背景：session.json 是会话的"身份证"。MCP 进程重启后，只有靠它才能把
还活着的 Adams 接回来——否则用户会看到"进程在、license 占着、但工具说没这个会话"。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_session_index_offline.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import session as session_mod  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def make_record(runs: Path, sid: str, pid: int, port: int = 5999) -> Path:
    ws = runs / sid
    ws.mkdir(parents=True, exist_ok=True)
    record = {
        "id": sid, "port": port, "workspace": str(ws),
        "mdi_bat": os.environ.get("ADAMS_MDI") or r"C:\\Adams\\2024_1\\common\\mdi.bat",
        "module": "car", "model": "mdids://x.asy",
        "launcher_pid": pid, "aview_pid": pid, "product": "acar",
        "mode": "standard", "model_command": None, "model_open": None,
        "started_at": time.time() - 600, "status": "ready",
    }
    (ws / "session.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return ws


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        runs = Path(tmp) / "runs"
        runs.mkdir()

        # 1) 磁盘上有一个"进程早就不在"的会话
        make_record(runs, "sdead01", pid=999_999)
        # 2) 一条坏记录，应该被安静跳过
        bad = runs / "sbadbad"
        bad.mkdir()
        (bad / "session.json").write_text("{not json", encoding="utf-8")

        mgr = session_mod.SessionManager(runs_dir=runs, max_sessions=1)

        print("== 1. list_sessions 读磁盘 ==")
        entries = mgr.list_sessions()
        ids = [e["session_id"] for e in entries]
        check("扫到了磁盘上的会话", ids == ["sdead01"], str(ids))
        check("死进程被标成 alive=false", entries[0]["alive"] is False)
        check("坏记录没有炸掉扫描", "sbadbad" not in ids)
        check("描述字段完整",
              {"session_id", "port", "module", "workspace", "age_s"} <= set(entries[0]))

        print("\n== 2. attach 的三种失败 ==")
        try:
            mgr.attach("sdead01")
            check("死会话应当报错", False)
        except session_mod.SessionError as exc:
            check("死会话 -> SESSION_GONE", exc.code == "SESSION_GONE", exc.code)
            check("带上了 pid 与 workspace", bool(exc.extra.get("pid")) and bool(exc.extra.get("workspace")))

        try:
            mgr.attach("nope")
            check("不存在的会话应当报错", False)
        except session_mod.SessionError as exc:
            check("不存在的会话 -> UNKNOWN_SESSION", exc.code == "UNKNOWN_SESSION", exc.code)

        # 一次失败**不能**把记录写死成 closed：探活可能被环境干扰，
        # 写死之后用户再也接不回来。第二次应该还是 SESSION_GONE。
        try:
            mgr.attach("sdead01")
            check("第二次 attach 仍应失败", False)
        except session_mod.SessionError as exc:
            check("失败不污染记录（仍是 SESSION_GONE）", exc.code == "SESSION_GONE", exc.code)
        record = json.loads((runs / "sdead01" / "session.json").read_text(encoding="utf-8"))
        check("磁盘上的 status 没被改成 closed", record["status"] == "ready", record["status"])

        print("\n== 3. 内存 + 磁盘合并 ==")
        live = session_mod.Session(
            id="smem01", port=5998, workspace=str(runs / "smem01"),
            mdi_bat="mdi.bat", module="view", model=None,
            launcher_pid=0, aview_pid=0, product="aview",
        )
        mgr._sessions["smem01"] = live
        merged = {e["session_id"] for e in mgr.list_sessions()}
        check("内存会话也在列表里", merged == {"sdead01", "smem01"}, str(sorted(merged)))

        print("\n== 4. 会话锁 ==")
        lock = mgr._lock_for("smem01")
        check("同一会话拿到同一把锁", lock is mgr._lock_for("smem01"))
        with lock:
            check("RLock 可重入（run_python 内部会再调 run_commands）", lock.acquire(blocking=False))
            lock.release()

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
