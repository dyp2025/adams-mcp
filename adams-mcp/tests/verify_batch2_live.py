#!/usr/bin/env python3
"""实机验证第二批：挂起诊断（detect_dialogs / solver_status / dump_macro）、
interactive 假完成检测、job_wait 诊断摘要、cancel 发 abort。需要 Adams + license。

跑法：
    ..\\..\\AppData\\Local\\adams-mcp-venv\\Scripts\\python.exe tests\\verify_batch2_live.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server as server_mod

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def main() -> int:
    # 用 server 模块的单例（与生产路径一致）：会话与 job 在同一 manager 内存里，
    # adams_job_wait 的诊断（detect_dialogs/solver_status）才能拿到会话。
    manager = server_mod._get_manager()
    jobs = server_mod._get_jobs()

    print("== 1. 开会话 ==")
    opened = manager.open(
        module="car",
        model="mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy",
        mode="standard",
        timeout_s=240,
    )
    sid = opened["session_id"]
    check("会话就绪", bool(opened.get("ok")), opened.get("status"))

    print("\n== 2. detect_dialogs：正常状态无模态框 ==")
    dlg = manager.detect_dialogs(sid)
    check("返回窗口清单", len(dlg.get("windows", [])) >= 1,
          str(dlg.get("windows", []))[:120])
    check("正常状态 has_modal=false", dlg.get("has_modal") is False,
          str(dlg.get("modal_suspects")))

    print("\n== 3. solver_status：进程采样 ==")
    st = manager.solver_status(sid, sample_s=4.0)
    check("会话活着且 verdict 有值", st.get("alive") and st.get("verdict") in ("idle", "busy"),
          f"{st.get('verdict')} ticks={st.get('cpu_ticks_delta')}")

    print("\n== 4. dump_macro：导出宏源码 ==")
    dm = manager.dump_macro(sid, ".ACAR.macros.mac_ana_ful_imp_sub")
    check("宏导出成功", dm.get("ok") and dm.get("size", 0) > 1000,
          f"{dm.get('file')} size={dm.get('size')}")

    print("\n== 5. interactive 缺参：假完成检测（j3f1414 场景回归） ==")
    j1 = jobs.submit(
        manager, sid, mode="interactive",
        commands=['acar analysis full_vehicle impulse_steer submit assembly=.MDI_Demo_Vehicle '
                  'variant=default output_prefix="{run_dir}/imp_iact" end_time=6.0 '
                  'number_of_steps=600 steering_input=angle start_value=0.0 '
                  'maximum_steer_value=50.0 cycle_length=0.5 initial_velocity=100.0 '
                  'velocity_units=km_hr cruise_control=yes gear_position=3 '
                  'qstatic_prephase=yes analysis_mode=interactive load_results=yes'],
        timeout_s=180,
    )
    done1 = jobs.wait(j1["id"], timeout_s=60)
    check("缺参 interactive 判 MACRO_PROMPT 失败（修复前误判 done）",
          done1["state"] == "failed" and done1["code"] == "MACRO_PROMPT",
          f"{done1['state']}/{done1['code']}/{done1.get('message')}")

    print("\n== 6. job_wait 诊断摘要（模拟挂起作业，走 server 工具层） ==")
    j2 = jobs.submit(
        manager, sid, mode="background",
        commands=['variable set variable=dv_hang integer=1'],
        wait_for={"glob": "*.never_appears", "contains": "x"}, timeout_s=300,
    )
    waited = server_mod.adams_job_wait(j2["id"], timeout_s=8)
    check("still_running 且带 diagnostics 字段",
          waited.get("still_running") is True and "diagnostics" in waited,
          str(list(waited.get("diagnostics", {}).keys())))
    d = waited.get("diagnostics") or {}
    check("诊断含 solver/dialogs/messages_tail 三类",
          all(k in d for k in ("solver", "dialogs", "messages_tail")),
          str(d.get("dialogs")))

    print("\n== 7. cancel 只标跟踪器、不发送无效 abort（走 server 工具层） ==")
    cancelled = server_mod.adams_job_cancel(j2["id"])
    check("取消成功", cancelled["state"] == "cancelled", cancelled["state"])
    check("不谎报已发 abort：明确 not_supported",
          cancelled.get("abort") == "not_supported"
          and cancelled.get("solver_may_still_run") is True,
          f"{cancelled.get('abort')} / {cancelled.get('solver_may_still_run')}")

    print("\n== 8. 关闭会话 ==")
    closed = manager.close(sid, force=True)
    check("会话已关闭", bool(closed.get("ok")) or closed.get("code") == "CLOSED",
          closed.get("code"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
