#!/usr/bin/env python3
"""Offline validator for Adams View command scripts (no Adams needed).
Adams View 命令脚本的校验器（离线，不需要 Adams）。

判级原则：

    能从文本自身证明的  → error
    依赖词表/知识的     → warning

因为命令词表来自帮助，而帮助**已知不完整**（`planar` 只在示例里出现），
所以"不在词表里"不能当成"不存在"。误报会让模型去改正确的代码，代价更大。

语法依据（均出自 Adams 2024.1 帮助与教程）：
  * 结构 `{keywords} {parameters=values}`            —— adams_view_cmd/overview.01.2.html
  * `!` 注释、行末 `&` 续行、大小写不敏感、双引号字符串、`\\` 转义
  * 缩写只在命令窗口可用；**宏和命令文件要写全称**
  * 块结构 IF/ELSEIF/ELSE/END、FOR/END、WHILE/END、CONTINUE
  * 任何参数值都可以是表达式 `(...)`（`location=(eval(ip)),0,0`）——这类值只查括号配平

用法：
    python cmdcheck.py <script.cmd>
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import kbload

ROOT = Path(__file__).resolve().parent
KNOWLEDGE_DIR = ROOT / "knowledge"
# 一份命令库：View 核心命令来自帮助，Car 与插件命令来自会话里导出的宏。
COMMAND_KB = KNOWLEDGE_DIR / "adams_cmd.json"
DEFAULT_KB = COMMAND_KB  # 兼容旧调用

# 块命令：来自帮助的 if/for/while/end/continue 页面 + 教程。
# 它们不参与"命令表匹配"，由块检查单独处理。
BLOCK_OPENERS = {"if", "for", "while"}
BLOCK_CLOSERS = {"end"}
BLOCK_BRANCHES = {"elseif", "else"}
BLOCK_SIMPLE = {"continue", "break", "return"}
BLOCK_KEYWORDS = BLOCK_OPENERS | BLOCK_CLOSERS | BLOCK_BRANCHES | BLOCK_SIMPLE

BOOL_LITERALS = {"yes", "no", "on", "off", "true", "false"}

IDENT_CHARS = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# 参数名里不影响缩写的虚词（center_of_mass_marker → c m m）
STOPWORDS = {"of", "the", "a", "an", "for", "to", "in", "on", "and", "or", "by"}


def is_subsequence(needle: str, haystack: str) -> bool:
    it = iter(haystack)
    return all(ch in it for ch in needle)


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


@dataclass
class Knowledge:
    by_path: dict[str, dict] = field(default_factory=dict)
    max_words: int = 0

    @classmethod
    def from_records(cls, records: list[dict]) -> "Knowledge":
        kb = cls()
        for rec in records:
            key = " ".join(rec["keywords"]).lower()
            kb.by_path.setdefault(key, rec)
            kb.max_words = max(kb.max_words, len(rec["keywords"]))
        return kb

    @classmethod
    def load(cls, path: Path | str | None = None) -> "Knowledge":
        """加载命令表。path 为空时用合并后的命令库（原生 + 用户层叠加）。"""
        if path is None:
            return cls.from_records(kbload.merged_commands())
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_records(data["commands"])

    def match(self, words: list[str]) -> tuple[dict | None, int]:
        """最长关键字前缀匹配。返回 (记录, 用掉的关键字数)。"""
        for n in range(min(len(words), self.max_words), 0, -1):
            rec = self.by_path.get(" ".join(w.lower() for w in words[:n]))
            if rec:
                return rec, n
        return None, 0


# --------------------------------------------------------------------------
# 词法：注释、续行、字符串、括号
# --------------------------------------------------------------------------
def strip_comment(line: str) -> str:
    """去掉行内 `!` 注释；字符串里的 `!` 不算。"""
    out: list[str] = []
    in_string = False
    escaped = False
    for ch in line:
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_string:
            out.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_string = not in_string
            out.append(ch)
            continue
        if ch == "!" and not in_string:
            break
        out.append(ch)
    return "".join(out)


def split_statements(text: str) -> tuple[list[tuple[int, str]], int | None]:
    """按 `&` 续行合并成逻辑语句。

    返回 ([(起始行号, 语句文本)], 悬空续行所在行号或 None)。
    """
    statements: list[tuple[int, str]] = []
    buf: list[str] = []
    start: int | None = None
    for lineno, raw in enumerate(text.splitlines(), 1):
        code = strip_comment(raw).rstrip()
        if not code.strip():
            continue
        if start is None:
            start = lineno
        if code.endswith("&"):
            buf.append(code[:-1].strip())
            continue
        buf.append(code.strip())
        statements.append((start, " ".join(p for p in buf if p)))
        buf, start = [], None
    dangling = start if buf else None
    if buf and start is not None:
        statements.append((start, " ".join(p for p in buf if p)))
    return statements, dangling


def scan_balance(stmt: str) -> tuple[int, bool, bool]:
    """返回 (括号净深度, 是否停在字符串内, 括号是否出现过负深度)。"""
    depth = 0
    in_string = False
    escaped = False
    negative = False
    for ch in stmt:
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_string:
            escaped = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                negative = True
                depth = 0
    return depth, in_string, negative


def skip_string(s: str, i: int) -> int:
    """s[i] 是开引号，返回闭引号之后的位置；未闭合则返回 len(s)。"""
    i += 1
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            i += 2
            continue
        if s[i] == '"':
            return i + 1
        i += 1
    return len(s)


def skip_paren(s: str, i: int) -> int:
    """s[i] 是左括号，返回配对右括号之后的位置；未闭合返回 -1。"""
    depth = 0
    while i < len(s):
        ch = s[i]
        if ch == '"':
            i = skip_string(s, i)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


def find_param_positions(stmt: str) -> list[tuple[int, int, int]]:
    """找出所有顶层 `name=` 的位置，返回 [(名字起点, 名字终点, 等号位置)]。"""
    out: list[tuple[int, int, int]] = []
    i = 0
    n = len(stmt)
    while i < n:
        ch = stmt[i]
        if ch == '"':
            end = skip_string(stmt, i)
            if end >= n and not stmt.endswith('"'):
                break
            i = end
            continue
        if ch == "(":
            end = skip_paren(stmt, i)
            if end < 0:
                break
            i = end
            continue
        if ch.isalpha() or ch == "_":
            m = IDENT_CHARS.match(stmt, i)
            if not m:
                i += 1
                continue
            j = m.end()
            k = j
            while k < n and stmt[k].isspace():
                k += 1
            if k < n and stmt[k] == "=" and (k + 1 >= n or stmt[k + 1] != "=") \
                    and (i == 0 or stmt[i - 1] not in "=<>!"):
                out.append((i, j, k))
                i = k + 1
                continue
            i = j
            continue
        i += 1
    return out


def resolve_option(value: str, options: list[str]) -> tuple[str | None, str]:
    """把取值解析成允许值。允许"唯一缩写"（规则：缩写必须唯一）。

    返回 (解析结果 或 None, 状态)：状态 ∈ {exact, abbreviation, ambiguous, unknown}。
    """
    low = value.strip().lower()
    lowered = [o.lower() for o in options]
    if low in lowered:
        return options[lowered.index(low)], "exact"
    hits = [o for o in options if o.lower().startswith(low)]
    # 同一取值的不同大小写（手册 DYNAMIC / 词典 dynamic）视为同一个
    uniq: dict[str, str] = {}
    for h in hits:
        uniq.setdefault(h.lower(), h)
    if len(uniq) == 1:
        return next(iter(uniq.values())), "abbreviation"
    if len(uniq) > 1:
        return None, "ambiguous"
    return None, "unknown"


def candidates_of(options: list[str], value: str) -> list[str]:
    low = value.strip().lower()
    return [o for o in options if o.lower().startswith(low)]


def split_top_level_commas(raw: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    in_string = False
    escaped = False
    cur: list[str] = []
    for ch in raw:
        if escaped:
            cur.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_string:
            cur.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_string = not in_string
            cur.append(ch)
            continue
        if not in_string:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                parts.append("".join(cur).strip())
                cur = []
                continue
        cur.append(ch)
    parts.append("".join(cur).strip())
    return [p for p in parts if p]


# --------------------------------------------------------------------------
# 校验
# --------------------------------------------------------------------------
class Checker:
    def __init__(self, knowledge: Knowledge):
        self.kb = knowledge
        self.issues: list[Issue] = []

    # -- 工具 --------------------------------------------------------------
    def add(self, line: int, severity: str, code: str, message: str,
            suggestion: str | None = None, statement: str | None = None) -> None:
        self.issues.append(Issue(line, severity, code, message, suggestion, statement))

    def best_match(self, word: str, pool: list[str], cutoff: float = 0.7) -> str | None:
        hits = difflib.get_close_matches(word, pool, n=1, cutoff=cutoff)
        return hits[0] if hits else None

    def suggest_param(self, name: str, pool: list[str]) -> str | None:
        """参数名建议：前缀 > 首字母缩写 > 子序列 > 编辑距离。

        帮助里参数名是下划线组合（`center_of_mass_marker`），用户常写成 `cm`。
        直接取首字母会得到 `comm`（中间有 `of`），所以先过滤虚词再取首字母，
        并补一条子序列匹配。
        """
        best: str | None = None
        best_score = 0.0
        for cand in pool:
            low = cand.lower()
            if low.startswith(name):
                score = 3.0
            else:
                words = [p for p in low.split("_") if p and p not in STOPWORDS]
                initials = "".join(p[0] for p in words)
                if initials.startswith(name):
                    score = 2.5
                elif is_subsequence(name, low):
                    score = 1.5
                else:
                    score = difflib.SequenceMatcher(None, name, low).ratio()
            if score > best_score:
                best, best_score = cand, score
        return best if best_score >= 1.4 else None

    # -- 主流程 ------------------------------------------------------------
    def check_text(self, text: str) -> list[Issue]:
        self.issues = []
        stack: list[tuple[str, int]] = []
        # 行中 `&`：Adams 的续行符必须是行尾字符（其后只允许空白/注释）。
        # 这能从文本自身证明，按判定原则直接判 error（实测：
        # 校验 clean 但 Adams 运行时拒绝）。
        for lineno, raw in enumerate(text.splitlines(), 1):
            code = strip_comment(raw).rstrip()
            in_string = False
            escaped = False
            for i, ch in enumerate(code):
                if escaped:
                    escaped = False
                    continue
                if ch == "\\" and in_string:
                    escaped = True
                    continue
                if ch == '"':
                    in_string = not in_string
                    continue
                if ch == "&" and not in_string and code[i + 1:].strip():
                    self.add(lineno, "error", "CONTINUATION_MIDLINE",
                             "续行符 `&` 必须是行尾字符，其后的内容会被 Adams 拒绝",
                             statement=raw.strip()[:120])
                    break
        statements, dangling = split_statements(text)
        for lineno, stmt in statements:
            self.check_statement(lineno, stmt, stack)
        if dangling is not None:
            self.add(dangling, "error", "DANGLING_CONTINUATION",
                     "脚本以 `&` 结尾，续行后面没有内容（脚本可能被截断）")
        for opener, line in stack:
            self.add(line, "error", "UNCLOSED_BLOCK",
                     f"`{opener}` 没有对应的 `end`", statement=opener)
        return self.issues

    def check_statement(self, lineno: int, stmt: str, stack: list[tuple[str, int]]) -> None:
        depth, in_string, negative = scan_balance(stmt)
        if in_string:
            self.add(lineno, "error", "UNTERMINATED_STRING", "字符串没有闭合",
                     statement=stmt[:120])
            return
        if depth or negative:
            self.add(lineno, "error", "UNBALANCED_PAREN", "括号不配平",
                     statement=stmt[:120])
            return
        if stmt.lstrip().startswith("="):
            self.add(lineno, "error", "NO_KEYWORD", "这条语句没有关键字",
                     statement=stmt[:80])
            return

        positions = find_param_positions(stmt)
        first = positions[0][0] if positions else len(stmt)
        keyword_text = stmt[:first].strip()
        words = keyword_text.split()

        if not words:
            self.add(lineno, "error", "NO_KEYWORD", "这条语句没有关键字",
                     statement=stmt[:80])
            return

        head = words[0].lower()
        if head in BLOCK_KEYWORDS:
            self.check_block(lineno, head, stmt, positions, stack)
            return

        self.check_command(lineno, stmt, words, positions)

    # -- 块 ----------------------------------------------------------------
    def check_block(self, lineno: int, head: str, stmt: str,
                    positions: list[tuple[int, int, int]], stack: list[tuple[str, int]]) -> None:
        if head in BLOCK_OPENERS:
            stack.append((head, lineno))
        elif head in BLOCK_CLOSERS:
            if not stack:
                self.add(lineno, "error", "STRAY_END", "`end` 没有对应的 if/for/while",
                         statement=stmt[:80])
            else:
                stack.pop()
        elif head in BLOCK_BRANCHES:
            if not stack or stack[-1][0] != "if":
                self.add(lineno, "error", "STRAY_BRANCH",
                         f"`{head}` 只能出现在 if 块里", statement=stmt[:80])

    # -- 命令 --------------------------------------------------------------
    def check_command(self, lineno: int, stmt: str, words: list[str],
                      positions: list[tuple[int, int, int]]) -> None:
        rec, used = self.kb.match(words)
        if rec is None:
            self.report_unknown_command(lineno, stmt, words)
            return
        if used < len(words):
            # 关键字多出来：先看看是不是整条命令拼错了（比如 name_and_positon）
            full = " ".join(w.lower() for w in words)
            cand = difflib.get_close_matches(full, list(self.kb.by_path), n=1, cutoff=0.75)
            if cand:
                self.add(lineno, "error", "UNKNOWN_COMMAND",
                         f"没有这条命令：`{full}`", suggestion=cand[0],
                         statement=stmt[:120])
                return
            self.add(lineno, "error", "UNEXPECTED_KEYWORD",
                     f"命令 `{' '.join(words[:used])}` 后面不该再有关键字 "
                     f"`{' '.join(words[used:])}`",
                     statement=stmt[:120])

        # 参数
        params = [(positions[i][0], positions[i][1], positions[i][2]) for i in range(len(positions))]
        names = {" ".join(w.lower() for w in words[:used])}
        known = {p["name"]: p for p in rec["params"]}
        seen: set[str] = set()
        for idx, (name_start, name_end, eq) in enumerate(params):
            name = stmt[name_start:name_end].lower()
            val_end = params[idx + 1][0] if idx + 1 < len(params) else len(stmt)
            value = stmt[eq + 1:val_end].strip().rstrip("&").strip()
            # 下一参数前的分隔逗号不属于值：`param="str", next=x` 的值是
            # `"str",`——尾逗号会让引号闭合检查误报 UNTERMINATED_STRING。
            if value.endswith(","):
                value = value[:-1].strip()
            if not value:
                self.add(lineno, "error", "EMPTY_VALUE", f"参数 `{name}` 没有值",
                         statement=stmt[:120])
            if name in seen:
                self.add(lineno, "error", "DUPLICATE_PARAM", f"参数 `{name}` 重复出现",
                         statement=stmt[:120])
            seen.add(name)
            spec = known.get(name)
            if spec is None:
                hint = self.suggest_param(name, list(known))
                self.add(lineno, "warning", "UNKNOWN_PARAM",
                         f"本版本（{rec.get('version', '?')}）未登记参数 `{name}`，"
                         "可能是其它版本的参数；也可能是帮助没写全",
                         suggestion=hint, statement=stmt[:120])
                continue
            if value:
                self.check_value(lineno, stmt, name, spec, value)
                self.check_car_model_open_name(
                    lineno, stmt, " ".join(w.lower() for w in words[:used]), name, value)

    # Car 打开模型的两条命令：文件名参数必须是 URI / .asy 路径，裸模型名不是有效输入。
    # 依据：实测（Adams 2024_1）裸名 MDI_Demo_Vehicle 被解析成
    # ./MDI_Demo_Vehicle → "The assembly file was not found"；正确写法是
    # assembly_name="mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy"。
    _CAR_OPEN_MODEL_PARAMS = {
        "acar files assembly open": "assembly_name",
        "acar files template open": "template_name",
    }

    def check_car_model_open_name(
        self, lineno: int, stmt: str, command: str, name: str, value: str
    ) -> None:
        """拦下 Car open 的裸模型名（明确可修的用户输入错误，error 级）。"""
        wanted = self._CAR_OPEN_MODEL_PARAMS.get(command)
        if not wanted or name.lower() != wanted:
            return
        inner = value.strip()
        if inner.startswith('"') and inner.endswith('"') and len(inner) >= 2:
            inner = inner[1:-1]
        low = inner.lower()
        if (
            not inner or inner.startswith(("(", "eval("))
            or "://" in inner or "/" in inner or "\\" in inner
            or low.endswith((".asy", ".tpl"))
        ):
            return
        suffix = ".tpl" if "template" in command else ".asy"
        example = f'mdids://acar_shared/{"templates" if suffix == ".tpl" else "assemblies"}.tbl/{inner}{suffix}'
        self.add(
            lineno, "error", "BARE_MODEL_NAME",
            f"`{command}` 的 `{name}` 是裸模型名 `{inner}`；Adams 会把它解析成 "
            f"./{inner} 并报 The assembly file was not found。要写 mdids://…{suffix} URI 或真实 {suffix} 路径",
            suggestion=f'{name}="{example}"',
            statement=stmt[:120],
        )

    def report_unknown_command(self, lineno: int, stmt: str, words: list[str]) -> None:
        paths = list(self.kb.by_path)
        # 先看是不是"前缀唯一匹配"的缩写
        expansions = self.expand_abbreviations(words)
        if len(expansions) == 1:
            self.add(lineno, "warning", "ABBREVIATED",
                     "命令用了缩写；命令文件/宏里应写全称"
                     f"（{expansions[0]}）", suggestion=expansions[0], statement=stmt[:120])
            return
        if len(expansions) > 1:
            shown = " / ".join(expansions[:3])
            tail = f" 等 {len(expansions)} 条" if len(expansions) > 3 else ""
            self.add(lineno, "warning", "AMBIGUOUS_ABBREVIATION",
                     f"这组缩写同时匹配 {len(expansions)} 条命令（{shown}{tail}）；"
                     "缩写必须唯一，命令文件/宏里请写全称",
                     statement=stmt[:120])
            return
        candidates = difflib.get_close_matches(" ".join(words), paths, n=1, cutoff=0.6)
        last = words[-1].lower()
        near = self.best_match(last, [p.split()[-1] for p in paths], cutoff=0.8)
        if candidates or near:
            suggestion = candidates[0] if candidates else None
            self.add(lineno, "error", "UNKNOWN_COMMAND",
                     f"没有这条命令：`{' '.join(words)}`", suggestion=suggestion,
                     statement=stmt[:120])
        else:
            self.add(lineno, "warning", "UNKNOWN_COMMAND",
                     f"命令表里没有 `{' '.join(words)}`（可能是 Car/自定义命令，或帮助未收录）",
                     statement=stmt[:120])

    def expand_abbreviations(self, words: list[str]) -> list[str]:
        """找出所有能被这组词逐词前缀展开的命令路径。

        "唯一"是**全局**唯一：多条路径都能匹配时，
        不随便挑第一条——那等于把猜测写进建议。调用方按 0 / 1 / 多 分支。
        """
        if not words:
            return []
        current = [w.lower() for w in words]
        matches: list[str] = []
        for path in list(self.kb.by_path):
            parts = path.split()
            if len(parts) < len(current):
                continue
            ok = True
            for got, full in zip(current, parts):
                if got == full:
                    continue
                if full.startswith(got) and got != full:
                    continue
                ok = False
                break
            if ok and any(g != f for g, f in zip(current, parts)):
                matches.append(path)
        return matches

    @staticmethod
    def _option_severity(spec: dict) -> str:
        """取值域的置信度决定级别。

        手册原文（format*）和 override 都算权威 → error；
        只有扩展词典（dictionary）可能与本版本不一致 → warning。
        """
        source = str(spec.get("options_source", ""))
        return "error" if (source.startswith("format") or source == "override") else "warning"

    def check_value(self, lineno: int, stmt: str, name: str, spec: dict, value: str) -> None:
        kind = spec.get("kind")
        if value.startswith("("):
            return  # 表达式，语法上无法判断类型
        if value.startswith('"'):
            if not value.endswith('"') or len(value) < 2:
                self.add(lineno, "error", "UNTERMINATED_STRING",
                         f"参数 `{name}` 的字符串没有闭合", statement=stmt[:120])
            return

        # Adams 的 CMD 解析器不接受未加引号的 URI（例如 mdids://...）：
        # 实测 road_data_file=mdids://... 会在 Adams 侧报 Invalid character。
        # cmdcheck 必须在这里给出 error，否则“校验通过”会诱使 agent 直接提交。
        if "://" in value:
            self.add(lineno, "error", "UNQUOTED_URI",
                     f"参数 `{name}` 的值包含 `://`，必须用双引号包起来",
                     suggestion='"' + value.replace('"', '\\"') + '"',
                     statement=stmt[:120])
            return

        if kind in ("enum", "literal", "bool"):
            options = spec.get("options")
            low = value.lower()
            if kind == "bool":
                # `boolean` 是 yes/no，`On_Off` 是 on/off——两者不是同一值域（台账 20）。
                # 有 options 就按 options 校验（含唯一缩写），没有就只做宽松检查。
                if options:
                    resolved, how = resolve_option(value, options)
                    if resolved is None:
                        self.add(lineno, self._option_severity(spec), "BAD_BOOL",
                                 f"参数 `{name}` 的取值 `{value}` 不在 {'/'.join(options)} 内",
                                 suggestion=self.best_match(value, options),
                                 statement=stmt[:120])
                elif low not in BOOL_LITERALS:
                    self.add(lineno, "warning", "SUSPICIOUS_BOOL",
                             f"参数 `{name}` 是布尔型，通常写 yes/no 或 on/off，当前是 `{value}`",
                             statement=stmt[:120])
                return
            if options:
                resolved, how = resolve_option(value, options)
                if resolved is None:
                    if how == "ambiguous":
                        self.add(lineno, "warning", "AMBIGUOUS_OPTION",
                                 f"参数 `{name}` 的取值 `{value}` 可缩写为多个值："
                                 f"{'/'.join(candidates_of(options, value))}",
                                 statement=stmt[:120])
                    else:
                        self.add(lineno, self._option_severity(spec), "BAD_OPTION",
                                 f"参数 `{name}` 的取值 `{value}` 不在允许范围 "
                                 f"{'/'.join(options)} 内",
                                 suggestion=self.best_match(value, options),
                                 statement=stmt[:120])
            return

        if kind == "tuple":
            arity = spec.get("arity")
            parts = split_top_level_commas(value)
            if arity and len(parts) != arity:
                self.add(lineno, "warning", "TUPLE_ARITY",
                         f"参数 `{name}` 需要 {arity} 个分量，当前 {len(parts)} 个",
                         statement=stmt[:120])
            return


# 全局词表缓存：与 cmdsearch 的 _INDEX 一致——4.2 MB 的 JSON 只加载一次，
# 词表文件 mtime 变化才重建（用户层更新后不用重启）。validate_text 是高频
# 路径（adams_run_commands 的 pre_validate 每次都会调它）。
_KB: Knowledge | None = None
_KB_STATE: tuple[float, float] | None = None


def validate_text(text: str, knowledge: Knowledge | None = None) -> dict:
    global _KB, _KB_STATE
    if knowledge is not None:
        kb = knowledge
    else:
        state = kbload.kb_state()
        if _KB is None or state != _KB_STATE:
            _KB = Knowledge.load()
            _KB_STATE = state
        kb = _KB
    issues = Checker(kb).check_text(text)
    if knowledge is None and kbload.kb_missing():
        # 词表缺失时：文本自证错误（括号/块）照常查，词表依赖无法核对——
        # 用一条置顶 warning 明确告知，而不是静默降级或抛 FileNotFoundError。
        issues.insert(0, Issue(
            line=0, severity="warning", code="KB_NOT_BUILT",
            message=(
                "命令知识库未生成（knowledge/adams_cmd.json 不存在）——"
                "只查了文本结构（括号/块），命令拼写与参数未核对。"
                "先按 README「3.3 生成知识库」生成。"
            ),
        ))
    errors = [i for i in issues if i.severity == "error"]
    return {
        "ok": not errors,
        "clean": not issues,
        "errors": len(errors),
        "warnings": len(issues) - len(errors),
        "issues": [i.as_dict() for i in issues],
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="校验 Adams View 命令脚本")
    ap.add_argument("file", type=Path)
    args = ap.parse_args(argv)
    text = args.file.read_text(encoding="utf-8", errors="replace")
    result = validate_text(text)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
