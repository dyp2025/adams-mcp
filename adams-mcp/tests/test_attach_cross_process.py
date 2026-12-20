#!/usr/bin/env python3
"""跨进程 attach 实测：模拟"MCP 进程重启后，把还活着的 Adams 接回来"。

这个脚本**故意**不用 MCP 的 SessionManager 实例，而是新起一个进程、新建一个
SessionManager，只靠 runs/<id>/session.json 认领会话。

关于 workspace 的搬迁：本机的 DSH 沙箱允许读 runs/，但不允许**子进程**往里写
（`run_commands` 要落一个 .cmd）。所以这里把记录复制到临时目录、只改
`workspace` 字段，id / port / pid 全部保持原样——要验证的正是这三样。

跑法（会话必须已经由别的进程打开）：
    .\\.venv\\Scripts\\python.exe tests\\test_attach_cross_process.py s2e508c
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import session as S  # noqa: E402


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: test_attach_cross_process.py <session_id>")
        return 2
    sid = sys.argv[1]

    source = ROOT / "runs" / sid / S.SESSION_FILE
    if not source.is_file():
        print(json.dumps({"ok": False, "code": "NO_RECORD", "path": str(source)}))
        return 1

    record = json.loads(source.read_text(encoding="utf-8"))
    workdir = Path(tempfile.mkdtemp(prefix="attach_")) / "runs"
    (workdir / sid).mkdir(parents=True)
    record["workspace"] = str(workdir / sid)
    (workdir / sid / S.SESSION_FILE).write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    mgr = S.SessionManager(runs_dir=workdir, max_sessions=1)
    out: dict = {}
    out["alive_before_attach"] = [e["session_id"] for e in mgr.list_sessions() if e.get("alive")]

    attached = mgr.attach(sid, probe=True)
    out["attach"] = {"ok": attached.get("ok"), "status": attached.get("status"),
                     "module": attached.get("module"), "port": attached.get("port")}

    sent = mgr.run_commands(sid, [
        "variable create variable_name=dv_attach_probe integer_value=7",
    ])
    out["command"] = {"ok": sent.get("ok"), "code": sent.get("code")}

    got = mgr.run_python(sid, "print('ATTACH_PROBE=', Adams.evaluate_exp('dv_attach_probe.real_value'))")
    out["python"] = {"ok": got.get("ok"), "stdout": (got.get("stdout") or "").strip()}

    print(json.dumps(out, ensure_ascii=False))
    return 0 if all([out["attach"]["ok"], out["command"]["ok"], out["python"]["ok"]]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
