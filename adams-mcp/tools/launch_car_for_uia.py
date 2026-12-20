# -*- coding: utf-8 -*-
"""Launch Adams Car for UI-automation probing.
临时启动一个开了 Qt 无障碍的 Adams Car，用于 UI Automation 读取命令树。

做两件事：
  1. 设 QT_ACCESSIBILITY=1，让 Qt 把控件树暴露给 Windows UI Automation；
  2. 用临时 HOME（Car 需要可写的 $HOME）和临时 runs 目录，不动用户环境。

脚本打印 session/pid 后退出，Adams 进程留着，供后续 UIA 读取；
用完按打印的 pid 清理。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from session import SessionManager  # noqa: E402


def main() -> int:
    hold = float(os.environ.get("CAR_UIA_HOLD", "0") or 0)
    os.environ["QT_ACCESSIBILITY"] = "1"

    real_home = Path(os.environ["USERPROFILE"])
    home = Path(tempfile.mkdtemp(prefix="car-uia-home-"))
    if (real_home / ".acar.cfg").is_file():
        shutil.copy2(real_home / ".acar.cfg", home / ".acar.cfg")
    os.environ["HOME"] = str(home)
    os.environ["USERPROFILE"] = str(home)

    runs = Path(tempfile.mkdtemp(prefix="car-uia-runs-"))
    manager = SessionManager(runs_dir=runs, max_sessions=1)
    opened = manager.open(module="car", timeout_s=240)
    opened["home"] = str(home)
    print(json.dumps(opened, ensure_ascii=False), flush=True)

    if hold > 0:
        # 沙箱把子进程放进作业对象：父进程一退，Adams 会被一起收掉。
        # 所以要读完再退，这段时间里进程必须活着。
        print(f"HOLDING {hold:.0f}s", flush=True)
        time.sleep(hold)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
