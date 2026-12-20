# -*- coding: utf-8 -*-
"""从命令行驱动一个 Car 会话,执行 tools/dump_car_api_in_session.py 并收尾。

用法: .\\.venv\\Scripts\\python.exe scripts\\dump_car_api_driver.py
注意:会弹出 Car 窗口并占用一份 license,跑完自动 close。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import session as S  # noqa: E402

DUMP_SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "dump_car_api_in_session.py"
PORT = 5002


def main() -> int:
    mgr = S.SessionManager()
    if S._listening_pids(PORT):
        alive = [s for s in mgr.list_sessions() if s.get("alive")]
        print("端口被占,存活会话:", json.dumps(alive, ensure_ascii=False)[:300])
        return 2

    print("启动 Car 会话(会弹窗口、占 license)...")
    opened = mgr.open(module="car", port=PORT, timeout_s=300)
    sid = opened["session_id"]
    print(f"会话 {sid} pid={opened.get('process_pid')} workspace={opened.get('workspace')}")

    code = DUMP_SCRIPT.read_text(encoding="utf-8")
    print("会话内执行 dump 脚本...")
    res = mgr.run_python(sid, code, timeout_s=180)
    print("run_python:", json.dumps(res, ensure_ascii=False)[:400])
    ok = bool(res.get("ok") and not res.get("error"))

    print("关闭会话:", json.dumps(mgr.close(sid), ensure_ascii=False)[:200])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
