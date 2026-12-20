#!/usr/bin/env python3
"""eventcheck 的离线测试：不需要 Adams、不占 license。

金标准：仓库内嵌的事件四件套（整车 full_vehicle 版，suffix=demo_evt 三处一致），
必须零 error；人为注入的错误逐条抓住（suffix 不一致 = error，其余多为 warning）。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_eventcheck_offline.py
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import eventcheck  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def issues_of(**parts) -> list[dict]:
    return eventcheck.validate_event(**parts)["issues"]


def codes(**parts) -> list[str]:
    return [i["code"] for i in issues_of(**parts)]


GOLDEN_MACRO = """\
!USER_ENTERED_COMMAND acar analysis full_vehicle demo_evt submit
!$assembly:t=model
!$output_prefix:t=string
!$output_suffix:t=string:d="demo_evt"
!$analysis_mode:t=list(interactive,background,files_only):d=interactive
!$error_variable:t=variable:d=.ACAR.variables.errorFlag
!$caller:t=list(event,none):d=none
!END_OF_PARAMETERS
variable set variable=$error_variable integer=0
"""

GOLDEN_CONTAINER = """\
interface container create &
   container_name = .ACAR.dboxes.dbox_ana_ful_sub.cont_demo_evt &
   location = 0.0, 337.0 & height = 200.0 & width = 400.0
variable create variable_name=.ACAR.dboxes.dbox_ana_ful_sub.cont_demo_evt.compatible_testrigs &
   string_value = "__MDI_SDI_TESTRIG,__MDI_SPMM_TESTRIG"
"""

GOLDEN_PYTHON = """\
from mdi.afc.afckernel import Class
from mdi.afc import chassis

class DemoEvent(chassis.SweptSteer):

    def register(self):
        c = Class(self)
        c.addMember("demo_param", type=float)

    def __init__(self, parent, **params):
        chassis.SweptSteer.__init__(self, parent)
        self.setDefaults()
        self.setParams(params)

    def setSIDefaults(self):
        super().setSIDefaults()
        self.demo_param(0.0)

    def instructSolver(self, G=None):
        super().instructSolver(G)

    def output_suffix(self, suffix=None):
        return "demo_evt"

    def nameShort(self):
        return self.output_suffix()
"""

GOLDEN_READIN = """\
macro read macro_name=.ACAR.macros.mac_ana_ful_demo_evt_sub &
   file_name="path/to/mac_ana_ful_demo_evt_sub.cmd" &
   user_entered_command="acar analysis full_vehicle demo_evt submit"
if cond=(DB_EXISTS(".ACAR.dboxes.dbox_ana_ful_sub.cont_demo_evt"))
    interface container del container=.ACAR.dboxes.dbox_ana_ful_sub.cont_demo_evt
end
file command read file_name="path/to/cont_demo_evt.cmd"
interface push_button create push_button_name=.gui.main.aca_sta_mbar.simulate.demo_evt &
   commands="interface dialog_box display dialog_box_name=.ACAR.dboxes.dbox_ana_ful_sub parameters='demo_evt'"
acar toolkit event register &
   macro=.ACAR.macros.mac_ana_ful_demo_evt_sub &
   python_file="path/to/demo_event.py" &
   class_name="DemoEvent"
"""


def main() -> int:
    print("== 1. 金标准四件套 ==")
    res = eventcheck.validate_event(
        macro=GOLDEN_MACRO, container=GOLDEN_CONTAINER,
        python=GOLDEN_PYTHON, readin=GOLDEN_READIN,
    )
    check("四件套零 error", res["ok"] is True,
          f"errors={res['errors']} warnings={res['warnings']} "
          f"{[(i['part'], i['code']) for i in res['issues']]}")
    check("金标准无事件级误报（SUFFIX/BASE/LOADCASE 类都不出现）",
          not any(i["code"] in ("SUFFIX_MISMATCH", "BASE_CLASS_MISMATCH",
                                "LOADCASE_WITHOUT_SET_INPUTS", "UNKNOWN_LOADCASE",
                                "MISSING_CALLER_PARAM")
                  for i in res["issues"]),
          str([i["code"] for i in res["issues"]]))

    print("\n== 2. suffix 一致性（error，硬约定 #152） ==")
    bad_py = GOLDEN_PYTHON.replace('return "demo_evt"', 'return "other_sfx"')
    got = issues_of(macro=GOLDEN_MACRO, python=bad_py)
    check("output_suffix 与宏不一致 → SUFFIX_MISMATCH error",
          any(i["code"] == "SUFFIX_MISMATCH" and i["severity"] == "error" for i in got),
          str([(i["code"], i["severity"]) for i in got]))
    bad_ri = GOLDEN_READIN.replace("parameters='demo_evt'", "parameters='other_sfx'")
    got = issues_of(macro=GOLDEN_MACRO, readin=bad_ri)
    check("菜单 parameters 不一致 → SUFFIX_MISMATCH error",
          any(i["code"] == "SUFFIX_MISMATCH" for i in got),
          str([i["code"] for i in got]))
    bad_co = GOLDEN_CONTAINER.replace("cont_demo_evt", "cont_wrong")
    got = issues_of(macro=GOLDEN_MACRO, container=bad_co)
    check("容器名 cont_wrong 不一致 → SUFFIX_MISMATCH error",
          any(i["code"] == "SUFFIX_MISMATCH" for i in got),
          str([i["code"] for i in got]))

    print("\n== 3. 最深坑：loadcase create 无 set_inputs（#155） ==")
    sus_macro = GOLDEN_MACRO.replace(
        "acar analysis full_vehicle demo_evt submit",
        "acar analysis suspension demo_evt submit"
    ) + "acar files loadcase create loadcase=5\n"
    got = issues_of(macro=sus_macro)
    check("有 create 无 set_inputs → LOADCASE_WITHOUT_SET_INPUTS warning",
          any(i["code"] == "LOADCASE_WITHOUT_SET_INPUTS" for i in got),
          str([i["code"] for i in got]))
    sus_macro_fixed = sus_macro + (
        "acar analysis suspension static_load set_inputs assembly=$assembly\n")
    got = issues_of(macro=sus_macro_fixed)
    check("加上 set_inputs 后不再报", not any(
        i["code"] == "LOADCASE_WITHOUT_SET_INPUTS" for i in got),
        str([i["code"] for i in got]))

    print("\n== 4. loadcase 类型号（#154） ==")
    got = issues_of(macro=sus_macro.replace("loadcase=5", "loadcase=9"))
    check("未知类型号 → UNKNOWN_LOADCASE warning",
          any(i["code"] == "UNKNOWN_LOADCASE" for i in got),
          str([i["code"] for i in got]))

    print("\n== 5. 宏必备参数（#153） ==")
    no_caller = GOLDEN_MACRO.replace("!$caller:t=list(event,none):d=none\n", "")
    got = issues_of(macro=no_caller)
    check("缺 $caller → MISSING_CALLER_PARAM warning",
          any(i["code"] == "MISSING_CALLER_PARAM" for i in got),
          str([i["code"] for i in got]))

    print("\n== 6. 基类错配（#150） ==")
    bad_base = GOLDEN_PYTHON.replace(
        "class DemoEvent(chassis.SweptSteer):",
        "class DemoEvent(chassis_event.SDIEvent):")
    got = issues_of(macro=sus_macro, python=bad_base)
    check("悬架事件继承 SDIEvent → BASE_CLASS_MISMATCH warning",
          any(i["code"] == "BASE_CLASS_MISMATCH" for i in got),
          str([(i["code"], i["message"][:40]) for i in got]))

    print("\n== 7. Python 契约方法（#151） ==")
    no_instruct = GOLDEN_PYTHON.replace(
        "    def instructSolver(self, G=None):\n        super().instructSolver(G)\n", "")
    got = issues_of(python=no_instruct)
    check("缺 instructSolver → MISSING_METHOD warning",
          any(i["code"] == "MISSING_METHOD" and "instructSolver" in i["message"] for i in got),
          str([i["code"] for i in got]))

    print("\n== 8. readin 注册链（#148） ==")
    no_reg = GOLDEN_READIN.replace("acar toolkit event register", "acar toolkit event xxx")
    got = issues_of(readin=no_reg)
    check("缺 register → READIN_MISSING_REGISTER warning",
          any(i["code"] == "READIN_MISSING_REGISTER" for i in got),
          str([i["code"] for i in got]))
    no_guard = GOLDEN_READIN.replace(
        "if cond=(DB_EXISTS(\".ACAR.dboxes.dbox_ana_ful_sub.cont_demo_evt\"))\n"
        "    interface container del container=.ACAR.dboxes.dbox_ana_ful_sub.cont_demo_evt\n"
        "end\n", "")
    got = issues_of(readin=no_guard)
    check("容器 read 无 DB_EXISTS 守卫 → READIN_NO_DELETE_GUARD warning",
          any(i["code"] == "READIN_NO_DELETE_GUARD" for i in got),
          str([i["code"] for i in got]))

    print("\n== 9. 容器（#159） ==")
    no_testrigs = GOLDEN_CONTAINER.replace(
        "variable create variable_name=.ACAR.dboxes.dbox_ana_ful_sub.cont_demo_evt.compatible_testrigs &\n"
        "   string_value = \"__MDI_SDI_TESTRIG,__MDI_SPMM_TESTRIG\"\n", "")
    got = issues_of(container=no_testrigs)
    check("缺 compatible_testrigs → NO_COMPATIBLE_TESTRIGS warning",
          any(i["code"] == "NO_COMPATIBLE_TESTRIGS" for i in got),
          str([i["code"] for i in got]))

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        raise SystemExit(2)
