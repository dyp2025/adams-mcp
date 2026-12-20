#!/usr/bin/env python3
"""Offline validator for Adams Car custom events (no Adams, no license).
Adams Car 自定义事件校验器（离线，不需要 Adams、不占 license）。

校验对象：事件四件套——
宏 mac_ana_*_<suffix>_sub.cmd、容器 cont_<suffix>.cmd、Python 类、注册脚本 readin.cmd。

判级原则（沿用 cmdcheck/maccheck）：

    能从文本/约定自身证明的 → error
    依赖模式/知识、可能被继承/变体合法化的 → warning

error 级：
  * suffix 不一致（output_suffix() / parameters='suffix' / cont_<suffix> 三者是硬约定）
  * 宏部分没有 !USER_ENTERED_COMMAND（复用 maccheck 的 NO_USER_COMMAND）
warning 级：
  * 宏缺 $caller:t=list(event,none)（event 模式不可用）
  * **有 loadcase create 但无 static_load set_inputs（载荷静默为零——最深的坑）**
  * loadcase 类型号不在已知表（1/2/5/6）
  * 基类与产品错配（SDIEvent↔悬架 / ExerciserEvent↔整车）
  * Python 类缺契约方法（可能继承自基类）
  * readin 四步注册链缺步 / 容器 read 无 DB_EXISTS 守卫
  * 容器缺 compatible_testrigs（装配体下拉过滤）

用法：
    python eventcheck.py --macro m.cmd --container c.cmd --python e.py --readin r.cmd
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import maccheck  # noqa: E402

# 事件宏命令路径：acar analysis <产品> <suffix> submit（#152）
MACRO_CMD_RE = re.compile(
    r"USER_ENTERED_COMMAND\s+acar\s+analysis\s+(full_vehicle|suspension)\s+(\S+)\s+submit", re.I
)
OUTPUT_SUFFIX_RE = re.compile(
    r"def\s+output_suffix\s*\([^)]*\):\s*(?:#[^\n]*\n|\"[^\"]*\"[^\n]*\n|'[^']*'[^\n]*\n)*\s*return\s+[\"']([^\"']+)[\"']"
)
PARAMETERS_RE = re.compile(r"parameters\s*=\s*[\"']([^\"']+)[\"']")
CONT_NAME_RE = re.compile(r"container_name\s*=\s*([.\w]+)")
CLASS_RE = re.compile(r"class\s+(\w+)\s*\(([^)]+)\)")
METHOD_RE = re.compile(r"def\s+(\w+)\s*\(")
LOADCASE_RE = re.compile(r"loadcase\s*=\s*(\d+)", re.I)
SET_INPUTS_RE = re.compile(r"static_load\s+set_inputs", re.I)
LOADCASE_CREATE_RE = re.compile(r"loadcase\s+create", re.I)
CALLER_RE = re.compile(r"\$caller\s*:\s*t\s*=\s*list\s*\(\s*event\s*,\s*none\s*\)", re.I)
TESTRIGS_RE = re.compile(r"compatible_testrigs", re.I)
REGISTER_RE = re.compile(r"acar\s+toolkit\s+event\s+register", re.I)
MACRO_READ_RE = re.compile(r"macro\s+read", re.I)
FILE_READ_RE = re.compile(r"file\s+command\s+read", re.I)
PUSH_BUTTON_RE = re.compile(r"push_button\s+create", re.I)
DB_EXISTS_GUARD_RE = re.compile(r"DB_EXISTS\s*\(", re.I)

# loadcase 类型号 → 含义（#154）
LOADCASE_TYPES = {
    "1": "Parallel Travel",
    "2": "Opposite Travel",
    "5": "Static Load",
    "6": "Roll Motion",
}
# 基类家族（#150）：整车族 vs 悬架族（按结尾匹配，注意 "steer" 会误伤
# SweptSteer——用完整类名后缀）
FV_BASES = ("sdievent", "fullvehicleevent")
SUS_BASES = ("exerciserevent", "frontexerciserevent", "rearexerciserevent",
             "steerexerciserevent")
# 契约方法（#151）
CONTRACT_METHODS = ("register", "setSIDefaults", "instructSolver", "output_suffix", "nameShort")


@dataclass
class Issue:
    part: str  # macro | container | python | readin
    line: int
    severity: str  # error | warning
    code: str
    message: str
    suggestion: str | None = None
    statement: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


class EventChecker:
    def __init__(self) -> None:
        self.issues: list[Issue] = []
        self.product: str | None = None  # 从宏命令路径解析的产品（full_vehicle | suspension）

    def add(self, part, line, severity, code, message, suggestion=None, statement=None) -> None:
        self.issues.append(Issue(part, line, severity, code, message, suggestion, statement))

    # ------------------------------------------------------------------
    def check(
        self,
        macro: str | None = None,
        container: str | None = None,
        python: str | None = None,
        readin: str | None = None,
    ) -> list[Issue]:
        self.issues = []
        suffix: str | None = None

        if macro:
            suffix = self._check_macro(macro)
        if container:
            self._check_container(container, suffix)
        if python:
            py_suffix = self._check_python(python)
            if suffix and py_suffix and py_suffix != suffix:
                self.add("python", 1, "error", "SUFFIX_MISMATCH",
                         f"output_suffix() 返回 {py_suffix!r}，与宏命令路径的 {suffix!r} 不一致"
                         "（#152：suffix 三处必须一致）",
                         statement=f"output_suffix → {py_suffix!r}")
        if readin:
            self._check_readin(readin, suffix)
        return self.issues

    # ------------------------------------------------------------------
    def _check_macro(self, text: str) -> str | None:
        # 1) 宏基础校验（参数定义块、限定词、命令名冲突等）——整体复用 maccheck
        for i in maccheck.validate_macro(text).get("issues", []):
            self.add("macro", i["line"], i["severity"], i["code"],
                     "[宏] " + i["message"], i.get("suggestion"), i.get("statement"))

        m = MACRO_CMD_RE.search(text)
        if not m:
            self.add("macro", 1, "warning", "NOT_EVENT_COMMAND",
                     "USER_ENTERED_COMMAND 不符合事件宏约定：应为 "
                     "`acar analysis <full_vehicle|suspension> <suffix> submit`（#152）")
            return None
        product, suffix = m.group(1).lower(), m.group(2).lower()
        self.product = product

        if not CALLER_RE.search(text):
            self.add("macro", 1, "warning", "MISSING_CALLER_PARAM",
                     "事件宏缺 `$caller:t=list(event,none):d=none`——event 模式下无法被事件框架调用"
                     "（#153）",
                     suggestion="!$caller:t=list(event,none):d=none")
        if not re.search(r"\$error_variable\s*:\s*t\s*=\s*variable", text):
            self.add("macro", 1, "warning", "MISSING_ERROR_VARIABLE",
                     "事件宏缺 `$error_variable` 参数（#153，默认 .ACAR.variables.errorFlag）")

        # 3) loadcase / set_inputs（#155：最深的坑）
        has_create = bool(LOADCASE_CREATE_RE.search(text))
        has_set_inputs = bool(SET_INPUTS_RE.search(text))
        if has_create and not has_set_inputs:
            self.add("macro", 1, "warning", "LOADCASE_WITHOUT_SET_INPUTS",
                     "有 `loadcase create` 但没有 `static_load set_inputs`——"
                     "gen_load() 从 testrig actuator 读值，载荷可能**静默为零**（#155）",
                     suggestion="在 loadcase create 之前调用 "
                                "acar analysis suspension static_load set_inputs 写入全部力参数")
        for lm in LOADCASE_RE.finditer(text):
            num = lm.group(1)
            if num not in LOADCASE_TYPES:
                self.add("macro", _line_of(text, lm.start()), "warning", "UNKNOWN_LOADCASE",
                         f"loadcase={num} 不在已知类型表（1/2/5/6）——"
                         "参数名与通道映射未知，对照标准宏确认",
                         statement=text[max(0, lm.start() - 30):lm.end() + 30])
        return suffix

    # ------------------------------------------------------------------
    def _check_container(self, text: str, suffix: str | None) -> None:
        m = CONT_NAME_RE.search(text)
        if m:
            name = m.group(1).lower()
            last = name.rsplit(".", 1)[-1]
            if not last.startswith("cont_"):
                self.add("container", 1, "warning", "CONTAINER_NAME",
                         f"容器名 {m.group(1)!r} 不以 cont_ 开头（#152）")
            elif suffix and last[5:] != suffix:
                self.add("container", _line_of(text, m.start()), "error", "SUFFIX_MISMATCH",
                         f"容器名 cont_{last[5:]} 与事件 suffix {suffix!r} 不一致（#152）",
                         statement=m.group(0))
        else:
            self.add("container", 1, "warning", "NO_CONTAINER_NAME",
                     "没有找到 container_name（可能是非容器文件）")
        if not TESTRIGS_RE.search(text):
            self.add("container", 1, "warning", "NO_COMPATIBLE_TESTRIGS",
                     "容器缺 compatible_testrigs 变量——装配体下拉可能过滤掉目标模型（#159）",
                     suggestion="string_value=\"__MDI_SUSPENSION_TESTRIG,__MDI_TASA_TESTRIG\"")

    # ------------------------------------------------------------------
    def _check_python(self, text: str) -> str | None:
        cm = CLASS_RE.search(text)
        base = ""
        if cm:
            base = cm.group(2).lower()
            # 基类家族与产品错配（#150：悬架继承整车基类 → 属性污染）。
            # 基类名常带模块路径（chassis_event.SDIEvent），按结尾匹配。
            if self.product == "suspension" and any(base.endswith(b) for b in FV_BASES):
                self.add("python", _line_of(text, cm.start()), "warning", "BASE_CLASS_MISMATCH",
                         f"悬架事件（{self.product}）继承了整车基类 {cm.group(2)!r}——"
                         "会带 cruise_control/end_time 等整车属性传入悬架宏（#150）",
                         suggestion="改为 FrontExerciserEvent / RearExerciserEvent / "
                                    "SteerExerciserEvent")
            elif self.product == "full_vehicle" and any(base.endswith(b) for b in SUS_BASES):
                self.add("python", _line_of(text, cm.start()), "warning", "BASE_CLASS_MISMATCH",
                         f"整车事件（{self.product}）继承了悬架基类 {cm.group(2)!r}（#150）",
                         suggestion="整车事件应继承 FullVehicleEvent/SDIEvent 族")
        methods = set(METHOD_RE.findall(text))
        for name in CONTRACT_METHODS:
            if name not in methods:
                self.add("python", 1, "warning", "MISSING_METHOD",
                         f"Python 事件类没有定义 {name}()（可能继承自基类——"
                         "确认基类提供了实现，尤其是 instructSolver，#151）",
                         suggestion=f"def {name}(self, ...): ...")
        sm = OUTPUT_SUFFIX_RE.search(text)
        if sm:
            return sm.group(1)
        # 退而求其次：找任意 return "xxx" 出现在 output_suffix 函数内
        om = re.search(r"def\s+output_suffix[\s\S]{0,400}?return\s+[\"']([^\"']+)[\"']", text)
        if om:
            return om.group(1)
        self.add("python", 1, "warning", "NO_OUTPUT_SUFFIX",
                 "没有解析到 output_suffix() 的返回值（#152：它决定容器匹配）")
        return None

    # ------------------------------------------------------------------
    def _check_readin(self, text: str, suffix: str | None) -> None:
        for label, rx, code, msg in (
            ("macro read", MACRO_READ_RE, "READIN_MISSING_MACRO_READ",
             "注册链缺 macro read（#148 四步链第 1 步）"),
            ("容器 file command read", FILE_READ_RE, "READIN_MISSING_CONTAINER_READ",
             "注册链缺容器 file command read（#148 第 2 步）"),
            ("菜单 push_button", PUSH_BUTTON_RE, "READIN_MISSING_MENU",
             "注册链缺菜单 push_button create（#148 第 3 步）"),
            ("acar toolkit event register", REGISTER_RE, "READIN_MISSING_REGISTER",
             "注册链缺 acar toolkit event register（#148 第 4 步）"),
        ):
            if not rx.search(text):
                self.add("readin", 1, "warning", code, msg)

        if FILE_READ_RE.search(text) and not DB_EXISTS_GUARD_RE.search(text):
            self.add("readin", 1, "warning", "READIN_NO_DELETE_GUARD",
                     "读容器前没有 DB_EXISTS 删除守卫——重复 readin 时容器已存在会失败（#148）",
                     suggestion="if cond=(DB_EXISTS(\"...cont_<suffix>\"))\n"
                                "    interface container del ...\nend")

        pm = PARAMETERS_RE.search(text)
        if pm and suffix and pm.group(1).lower() != suffix:
            self.add("readin", _line_of(text, pm.start()), "error", "SUFFIX_MISMATCH",
                     f"菜单 parameters={pm.group(1)!r} 与事件 suffix {suffix!r} 不一致（#152）",
                     statement=pm.group(0))


def validate_event(macro=None, container=None, python=None, readin=None) -> dict:
    issues = EventChecker().check(macro, container, python, readin)
    errors = [i for i in issues if i.severity == "error"]
    return {
        "ok": not errors,
        "clean": not issues,
        "errors": len(errors),
        "warnings": len(issues) - len(errors),
        "issues": [i.as_dict() for i in issues],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="校验 Adams Car 自定义事件四件套")
    ap.add_argument("--macro", type=Path)
    ap.add_argument("--container", type=Path)
    ap.add_argument("--python", type=Path)
    ap.add_argument("--readin", type=Path)
    args = ap.parse_args(argv)
    parts = {}
    for key, path in (("macro", args.macro), ("container", args.container),
                      ("python", args.python), ("readin", args.readin)):
        if path:
            parts[key] = path.read_text(encoding="utf-8", errors="replace")
    result = validate_event(**parts)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
