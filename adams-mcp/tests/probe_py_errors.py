#!/usr/bin/env python3
"""补充测量：Python 里的 print 和异常，究竟落到哪里。

已知：Python 抛异常时 command server 仍回 cmd: 0，协议层面看不出失败。
这里确认 traceback 是否出现在 aview.log，以及格式如何——这决定
"跑 Python" 的工具要不要在外面套一层结果捕获。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import paths  # noqa: E402

import session as S  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5002
mgr = S.SessionManager(runs_dir=paths.default_runs_dir())
info = mgr.open(port=PORT, timeout_s=180.0)
sid, ws = info["session_id"], Path(info["workspace"])
print(f"会话 {sid}\n")

log = ws / "aview.log"
before = log.stat().st_size if log.exists() else 0

script = ws / "boom.py"
script.write_text('''import sys
print("BEFORE_EXCEPTION_LINE")
sys.stdout.flush()
raise ValueError("THIS_IS_THE_DELIBERATE_ERROR")
''', encoding="utf-8")

out = mgr.run_commands(sid, [f'file python read file_name = "{script}"'])
time.sleep(1.5)
print(f"command server 回执: ok={out.get('ok')} code={out.get('code')}\n")

text = ""
if log.exists():
    with log.open("r", encoding="utf-8", errors="replace") as fh:
        fh.seek(before)
        text = fh.read()

print("=== aview.log 新增内容 ===")
print(text if text.strip() else "（无新增）")
print("=== 判定 ===")
print("print 可见:", "BEFORE_EXCEPTION_LINE" in text)
print("traceback 可见:", "THIS_IS_THE_DELIBERATE_ERROR" in text)

mgr.close(sid)
