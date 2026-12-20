#!/usr/bin/env python3
"""`adams_get_model_info` 的真机验收：对着一个已打开的 Adams 读模型与单位制。

跑法（5002 上要有活着的 command server）：
    .\\.venv\\Scripts\\python.exe tests\\test_model_info_live.py 5002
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
    runs = ROOT.parent / "live-test" / "modelinfo_runs"
    runs.mkdir(parents=True, exist_ok=True)

    mgr = S.SessionManager(runs_dir=runs, max_sessions=2)
    adopted = mgr.adopt(port=port, handshake=True)
    sid = adopted["session_id"]

    info = mgr.model_info(sid)
    print(json.dumps({
        "model": info.get("model"),
        "adopted": info.get("adopted"),
        "product": info.get("product"),
        "units": info.get("units"),
        "part_count": info.get("part_count"),
        "parts": info.get("parts"),
        "analysis_count": info.get("analysis_count"),
    }, ensure_ascii=False, indent=1))

    mgr.close(sid)  # 只解绑，不动那个 Adams

    units = info.get("units") or {}
    ok = (info.get("ok") is True
          and bool(info.get("model"))
          and bool(units.get("length"))
          and bool(units.get("angle")))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
