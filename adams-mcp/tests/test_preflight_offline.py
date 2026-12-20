#!/usr/bin/env python3
"""提交前语义检查（_submit_preflight）的离线测试：假 manager，不需要 Adams、不占 license。

验的是四件事（/）：
  1. 悬架分析 + 悬架 testrig 装配 → 不警告；
  2. 悬架分析 + 整车装配 → 警告装配层级不匹配；
  3. output_prefix 已有同名产物 → 警告；auto_clean=true → 自动清理旧产物；
  4. 探针失败（会话忙/无回执）→ fail-open 不警告、不阻塞提交。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_preflight_offline.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import preflight as preflight_mod  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


class FakeManager:
    """run_python 只回 stdout；异常/失败场景由 tests 自己构造。"""

    def __init__(self, event_class: str | None = None, probe_ok: bool = True):
        self._ec = event_class
        self._probe_ok = probe_ok

    def run_python(self, session_id: str, code: str, timeout_s: float = 300.0) -> dict:
        if not self._probe_ok:
            return {"ok": False, "code": "PY_FAILED", "session_id": session_id,
                    "stdout": "", "error": "boom"}
        if self._ec is None:
            return {"ok": True, "code": "PY_OK", "session_id": session_id,
                    "stdout": "PROBE_ERROR=AttributeError"}
        return {"ok": True, "code": "PY_OK", "session_id": session_id,
                "stdout": f"EVENT_CLASS={self._ec}"}


SUS_CMD = "acar analysis suspension parallel_travel submit assembly=.mdi_front_vehicle output_prefix=\"%s\""


def main() -> int:
    tmp = tempfile.TemporaryDirectory()
    base = Path(tmp.name)
    out_dir = base / "ooo"
    out_dir.mkdir()
    prefix = str(out_dir / "pt_demo").replace("\\", "/")

    try:
        print("== 1. 悬架分析 + 悬架 testrig 装配：不警告 ==")
        mgr = FakeManager(event_class="__MDI_SUSPENSION_TESTRIG")
        warns = preflight_mod.submit_preflight(mgr, "sfake", [SUS_CMD % prefix])
        check("无警告", warns == [], str(warns))

        print("\n== 2. 悬架分析 + 整车装配：警告层级不匹配 ==")
        mgr = FakeManager(event_class="MDI_Demo_Vehicle")
        warns = preflight_mod.submit_preflight(mgr, "sfake", [SUS_CMD % prefix])
        check("有层级警告", len(warns) == 1 and "装配层级不匹配" in warns[0], str(warns))
        check("警告给出首选装配", "mdi_front_vehicle" in warns[0], warns[0][:120])
        check("警告说明失败模式", "求解失败" in warns[0] and "覆盖询问" in warns[0],
              warns[0][:160])

        print("\n== 3. output_prefix 同名产物 ==")
        (out_dir / "pt_demo_parallel_travel.msg").write_text("old", encoding="utf-8")
        (out_dir / "pt_demo_parallel_travel.res").write_text("old", encoding="utf-8")
        mgr = FakeManager(event_class="__MDI_SUSPENSION_TESTRIG")
        warns = preflight_mod.submit_preflight(mgr, "sfake", [SUS_CMD % prefix])
        check("有同名产物警告", len(warns) == 1 and "同名产物" in warns[0], str(warns))
        check("警告说明覆盖询问默认 No", "无人值守" in warns[0] and "静默中止" in warns[0],
              warns[0][:160])

        warns = preflight_mod.submit_preflight(mgr, "sfake", [SUS_CMD % prefix], auto_clean=True)
        check("auto_clean 清理旧产物",
              not (out_dir / "pt_demo_parallel_travel.msg").exists()
              and not (out_dir / "pt_demo_parallel_travel.res").exists(),
              str(warns))
        # auto_clean 不删模型源文件（不在后缀白名单）
        (out_dir / "pt_demo_parallel_travel.asy").write_text("model", encoding="utf-8")
        warns = preflight_mod.submit_preflight(mgr, "sfake", [SUS_CMD % prefix], auto_clean=True)
        check("auto_clean 不删 .asy 模型文件",
              (out_dir / "pt_demo_parallel_travel.asy").exists())

        print("\n== 4. 探针失败：fail-open 不警告 ==")
        (out_dir / "pt_demo_parallel_travel.asy").unlink()  # 清掉上一步残留，只测探针
        mgr = FakeManager(probe_ok=False)
        warns = preflight_mod.submit_preflight(mgr, "sfake", [SUS_CMD % prefix])
        check("探针失败不阻塞提交", warns == [], str(warns))

        print("\n== 5. 非分析命令：不做任何检查 ==")
        mgr = FakeManager(event_class="MDI_Demo_Vehicle")
        warns = preflight_mod.submit_preflight(mgr, "sfake",
                                             ['variable set variable=dv integer=1'])
        check("普通命令无警告", warns == [], str(warns))
    finally:
        tmp.cleanup()

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
