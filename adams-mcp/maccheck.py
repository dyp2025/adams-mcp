#!/usr/bin/env python3
"""Offline validator for Adams macro files (no Adams, no license).
Adams 宏文件校验器（离线，不需要 Adams、不占 license）。

校验对象：Macro Read 读入格式的宏文件：

    !USER_ENTERED_COMMAND <命令路径>
    !$name:t=type[:c=...][:d=...][:u=...][:a][:gt=...]...   ! 参数定义（头部注释）
    !END_OF_PARAMETERS
    正文（参数定义也可内联在正文首次出现处）

判级原则（沿用 cmdcheck）：

    能从文本/词典自身证明的 → error
    依赖知识、可能随版本变化的 → warning

error 级：
  * 没有 !USER_ENTERED_COMMAND
  * 命令路径与原生命令完全相同（Adams 拒绝读入同名宏）
  * 参数定义行无法解析（命名规则违反）
warning 级：
  * 未知限定词（不在 t/gt/ge/lt/le/c/d/u/a）
  * t= 缺失、类型认不出（不猜）
  * 范围限定词用在非数值类型上（仅数值型合法）
  * count 格式不合法（0/n/n,0/n,m）
  * 无任何默认值 → 执行时必填提示
  * 命令路径与用户层已有条目同路径（导入会覆盖）
  * 命令路径是原生命令的扩展（合法，仅提示）

用法：
    python maccheck.py <macro.cmd>
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import kbload  # noqa: E402
from extract_macro_commands import (  # noqa: E402
    BODY_PARAM_REF,
    FILE_USER_CMD,
    PARAM_DEF,
    classify,
    parse_qualifiers,
)

# 限定词全集（事实 130）。大小写不敏感，解析时已转小写。
KNOWN_QUALS = {"t", "gt", "ge", "lt", "le", "c", "d", "u", "a"}
# count 合法形式（事实 131）：0 | n | n,0 | n,m
COUNT_RE = re.compile(r"^(0|\d+|\d+,0|\d+,\d+)$")
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
NUMERIC_KINDS = {"real", "integer"}


@dataclass
class Issue:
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


def _native_paths() -> set[str]:
    try:
        data = json.loads(kbload.DEFAULT_KB.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    return {" ".join(r.get("keywords", [])).lower() for r in data.get("commands", [])}


def _user_paths() -> set[str]:
    user = kbload.load_user()
    return {
        " ".join(c.get("keywords", [])).lower() for c in (user.get("commands") or [])
    }


class MacroChecker:
    def __init__(
        self, native_paths: set[str] | None = None, user_paths: set[str] | None = None
    ) -> None:
        self.native = native_paths if native_paths is not None else _native_paths()
        self.user = user_paths if user_paths is not None else _user_paths()
        self.issues: list[Issue] = []

    def add(self, line, severity, code, message, suggestion=None, statement=None) -> None:
        self.issues.append(Issue(line, severity, code, message, suggestion, statement))

    # ------------------------------------------------------------------
    def check_text(self, text: str) -> list[Issue]:
        self.issues = []

        m = FILE_USER_CMD.search(text)
        if not m:
            self.add(1, "error", "NO_USER_COMMAND",
                     "没有 !USER_ENTERED_COMMAND：这不是一个 Macro Read 格式的宏文件"
                     "（事实 125，保留字必须大写、紧跟 !）")
            return self.issues
        command = m.group(1).strip()
        keywords = []
        for w in command.split():
            if not IDENT_RE.match(w):
                self.add(_line_of(text, m.start()), "error", "BAD_KEYWORD",
                         f"命令路径里的词不合法：{w!r}（命名规则，事实 129）",
                         statement=command[:120])
                return self.issues
            keywords.append(w.lower())
        path = " ".join(keywords)
        path_line = _line_of(text, m.start())

        if path in self.native:
            self.add(path_line, "error", "NATIVE_COMMAND_CLASH",
                     f"命令路径与原生命令完全相同：{path}。"
                     "Adams 拒绝读入同名宏（事实 122）；换一个命令名，"
                     "或在原生命令上扩展新关键字（事实 128）",
                     statement=command[:120])
        elif path in self.user:
            self.add(path_line, "warning", "USER_COMMAND_DUPLICATE",
                     f"用户层已注册过这条命令：{path}；导入会覆盖旧条目",
                     statement=command[:120])
        else:
            for np in self.native:
                if path.startswith(np + " "):
                    self.add(path_line, "warning", "EXTENDS_NATIVE",
                             f"命令路径扩展了原生命令 `{np}`"
                             "（事实 128：允许在任意层级加新关键字）",
                             statement=command[:120])
                    break

        # 参数定义：头部（END_OF_PARAMETERS 之前）按顺序收集；
        # 事实 133：首次出现决定特性 → 同名后出现的定义不再判。
        head_end = text.find("!END_OF_PARAMETERS")
        header = text if head_end < 0 else text[:head_end]

        # 无法解析的 !$ 定义行 → error（事实 129 命名规则）
        for bad in re.finditer(r"^[ \t]*!\s*\$[^\n]*$", header, re.M):
            if not PARAM_DEF.search(bad.group(0)):
                self.add(_line_of(text, bad.start()), "error", "BAD_PARAM_DEF",
                         f"参数定义行无法解析：{bad.group(0).strip()[:80]}"
                         "（格式：!$name:t=type[:限定词…]，事实 129/130）",
                         statement=bad.group(0).strip()[:120])

        seen: set[str] = set()
        header_names: set[str] = set()
        for pm in PARAM_DEF.finditer(header):
            header_names.add(pm.group(1).lower())
            self._check_def(text, pm.start(), pm.group(1), pm.group(2), seen)

        # 正文内联定义（事实 136）：只判头部没定义过的参数
        for bm in BODY_PARAM_REF.finditer(text):
            pname = bm.group(1).lower()
            if pname in seen:
                continue
            if ":t=" not in ":" + bm.group(2).lower():
                continue
            self._check_def(text, bm.start(), bm.group(1), bm.group(2), seen)

        # 惯例提醒：只有"头部有定义"才提示 END_OF_PARAMETERS——
        # 纯内联风格（KB8014517 alternative 版）头部没有定义块，不需要该标记。
        # 事实 139（👤确认）：缺标记时 Adams 接受并继续扫描全文——标记只是可读性
        # 约定，不是读入的硬要求，所以这里保持 warning 且消息如实说明。
        if header_names and head_end < 0:
            self.add(path_line, "warning", "NO_END_OF_PARAMETERS",
                     "头部有参数定义但缺少 !END_OF_PARAMETERS 标记"
                     "（不影响读入：Adams 会继续扫描整个文档，事实 139；"
                     "标记仅为可读性约定，官方示例都有它）",
                     statement=command[:120])
        if not seen:
            self.add(path_line, "warning", "NO_PARAMS",
                     "没有发现任何参数定义（头部与正文都没有带 t= 的定义）",
                     statement=command[:120])
        return self.issues

    def _check_def(self, text: str, pos: int, name: str, segment: str,
                   seen: set[str]) -> None:
        """检查一处参数定义（类型与范围限定词）。同名只判第一次出现。"""
        line = _line_of(text, pos)
        pname = name.lower()
        if pname in seen:
            return
        seen.add(pname)
        quals = parse_qualifiers(segment)
        unknown = sorted(set(quals) - KNOWN_QUALS)
        if unknown:
            self.add(line, "warning", "UNKNOWN_QUALIFIER",
                     f"参数 {pname} 有不认识的限定词：{unknown}"
                     "（限定词全集见事实 130：t/gt/ge/lt/le/c/d/u/a）",
                     statement=f"${pname}:{segment}"[:120])
        if "t" not in quals:
            self.add(line, "warning", "NO_TYPE",
                     f"参数 {pname} 没有 t= 类型限定词（将按事实 133 的继承规则处理，"
                     "建议显式声明）",
                     statement=f"${pname}:{segment}"[:120])
            return
        kind, _opts, _arity = classify(quals["t"])
        if kind == "unknown":
            self.add(line, "warning", "UNKNOWN_TYPE",
                     f"参数 {pname} 的类型 {quals['t']!r} 认不出"
                     "（不猜；确属合法类型时忽略本提示）",
                     statement=f"${pname}:{segment}"[:120])
        if any(k in quals for k in ("gt", "ge", "lt", "le")) and kind not in NUMERIC_KINDS:
            self.add(line, "warning", "RANGE_ON_NONNUMERIC",
                     f"参数 {pname} 类型 {kind} 不是数值型，范围限定词"
                     "（gt/ge/lt/le）只适用于数值类型（事实 130）",
                     statement=f"${pname}:{segment}"[:120])
        count = quals.get("c")
        if count is not None and not COUNT_RE.match(count.strip()):
            self.add(line, "warning", "BAD_COUNT",
                     f"参数 {pname} 的 C={count!r} 格式不合法"
                     "（0=n个或更多；n=n个；n,0=n或更多；n,m=n到m，事实 131）",
                     statement=f"${pname}:{segment}"[:120])
        if not any(k in quals for k in ("d", "u", "a")):
            self.add(line, "warning", "REQUIRED_PARAM",
                     f"参数 {pname} 没有默认值（D/U/A）——执行时用户必须提供"
                     "（事实 132）",
                     statement=f"${pname}:{segment}"[:120])


def validate_macro(text: str, native_paths=None, user_paths=None) -> dict:
    issues = MacroChecker(native_paths, user_paths).check_text(text)
    errors = [i for i in issues if i.severity == "error"]
    return {
        "ok": not errors,
        "clean": not issues,
        "errors": len(errors),
        "warnings": len(issues) - len(errors),
        "issues": [i.as_dict() for i in issues],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="校验 Adams 宏文件（Macro Read 格式）")
    ap.add_argument("file", type=Path)
    args = ap.parse_args(argv)
    text = args.file.read_text(encoding="utf-8", errors="replace")
    result = validate_macro(text)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
