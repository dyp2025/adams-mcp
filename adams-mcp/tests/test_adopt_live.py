#!/usr/bin/env python3
"""`adopt` 的真机测试：模拟"用户自己打开 Adams + 手动启动 command server"。

这里用**全新进程**去接管一个已经在跑的会话（没有 session.json 记录），
验的是：从端口认出进程 → 握手问到产品/模型 → 能真的发命令 → close 只解绑不杀进程。

跑法（先由别的进程把 Adams 打开，端口上要有 command server）：
    .\\.venv\\Scripts\\python.exe tests\\test_adopt_live.py 5002
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import session as S  # noqa: E402


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5002
    # 用仓库外的可写目录，避免和 MCP 自己的 runs/ 混在一起
    runs = ROOT.parent / "live-test" / "adopt_runs"
    runs.mkdir(parents=True, exist_ok=True)

    mgr = S.SessionManager(runs_dir=runs, max_sessions=2)
    out: dict = {}

    adopted = mgr.adopt(port=port, handshake=True)
    out["adopt"] = {
        "ok": adopted.get("ok"),
        "adopted": adopted.get("adopted"),
        "module": adopted.get("module"),
        "product": adopted.get("product"),
        "model": adopted.get("model"),
        "pid": adopted.get("process_pid"),
        "adams_cwd": adopted.get("adams_cwd"),
        "warning": adopted.get("warning"),
    }
    sid = adopted["session_id"]

    sent = mgr.run_python(sid, "print('ADOPTED_SUM=', Adams.evaluate_exp('1+1'))")
    out["command"] = {"ok": sent.get("ok"), "stdout": (sent.get("stdout") or "").strip()}

    closed = mgr.close(sid)  # 默认：只解绑
    out["close"] = {"code": closed.get("code"), "pid": closed.get("pid")}

    print(json.dumps(out, ensure_ascii=False, indent=1))
    ok = (out["adopt"]["ok"] and out["adopt"]["module"] in ("car", "view")
          and out["command"]["ok"] and "ADOPTED_SUM= 2" in out["command"]["stdout"]
          and out["close"]["code"] == "DETACHED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
