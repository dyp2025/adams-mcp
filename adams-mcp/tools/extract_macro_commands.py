#!/usr/bin/env python3
"""Parse macro dumps into command records.
从 Adams 宏导出文件抽取 Car（acar）命令定义。

数据来源：在一个 Car 会话里执行

    list_info macro macro_name="*" file_name="<dump>" brief=off

导出的每个宏都带 `User Command:`（该宏对应的命令）和 `Commands:`（含参数定义注释）。
Car 的命令在帮助里没有记录，宏是**会话内的真实文本**——不是截图、不是二进制猜测。

抽取内容只保留结构：关键字路径 + 参数（名字、类型、枚举、默认值），
不搬宏正文（正文属于 MSC 内容，且对模型没用）。

用法：
    python tools/extract_macro_commands.py --dump <macros_all.txt> --out <acar_cmd.json>
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

BLOCK = re.compile(r"(?=^  Object Name     :)", re.M)
NAME = re.compile(r"Object Name\s+:\s+(\S+)")
USER_CMD = re.compile(r"User Command\s+:\s*(.*)")
# 参数定义限定词：T=类型、Range(GT/GE/LT/LE)、C=数量、D/U=默认、A=自动默认对象
# （事实 130：可任意组合、**任意顺序**、大小写不敏感）。
# 旧正则假定 t→c→d 顺序，遇 `t=integer:ge=3:le=8:d=3` 会丢掉默认值——
# 所以这里先整体抓限定词段，再按 token 拆。值以冒号为界（与旧行为一致）。
_PARAM_QUAL_SEG = r"(?:[A-Za-z_]+(?:=[^:\n]*)?)(?::[A-Za-z_]+(?:=[^:\n]*)?)*"
PARAM_DEF = re.compile(r"!\s*\$([A-Za-z_][\w]*):(" + _PARAM_QUAL_SEG + r")")
# 正文里的内联限定词（事实 136：定义可写在命令正文的首次出现处）。
# 值与头部不同：取括号组或非空白串，避免把行尾的 `&` 和后续文本吞进值里。
_BODY_QUAL = r"(?:[A-Za-z_]+(?:=(?:\([^)]*\)|[^:\s]+))?)"
BODY_PARAM_REF = re.compile(r"\$([A-Za-z_][\w]*):(" + _BODY_QUAL + r"(?::" + _BODY_QUAL + r")*)")
# 宏源文件头部（事实 125）：保留字大写、紧跟 !，值不带等号引号；
# 用户文件里 HELP_STRING 后带冒号，手册示例不带——两种都认。
FILE_USER_CMD = re.compile(r"^!\s*USER_ENTERED_COMMAND\s+(.+)$", re.M)
FILE_HELP = re.compile(r"^!\s*HELP_STRING\s*:?\s*(.+)$", re.M)
FILE_END_PARAMS = re.compile(r"^!\s*END_OF_PARAMETERS\s*$", re.M)

TYPE_OBJECTS = {
    "model", "body", "part", "marker", "group", "material", "color",
    "ude_instance", "flexible_body", "data_element", "variable", "assembly",
    "subsystem", "template", "request", "sensor", "force", "joint",
}


def classify(raw: str) -> tuple[str, list[str] | None, int | None]:
    """宏里的参数类型 → (kind, options, arity)。认不出就 unknown。"""
    t = raw.strip()
    low = t.lower()
    if low.startswith("list(") and t.endswith(")"):
        inner = t[t.index("(") + 1: t.rindex(")")]
        opts = [x.strip() for x in inner.split(",") if x.strip()]
        if opts:
            return "enum", opts, None
        return "enum", None, None
    if low == "real":
        return "real", None, None
    if low == "integer":
        return "integer", None, None
    if low in ("string", "file") or low.startswith("file("):
        return "string", None, None
    if low in ("location", "position", "orientation"):
        return "tuple", None, 3
    if low in TYPE_OBJECTS or low.startswith("model("):
        return "object", None, None
    return "unknown", None, None


def parse_qualifiers(segment: str) -> dict[str, str]:
    """把限定词段拆成 {小写限定词: 值}。值可为空（如自动默认 `:a`）。"""
    quals: dict[str, str] = {}
    for token in segment.split(":"):
        if not token:
            continue
        key, sep, val = token.partition("=")
        quals[key.strip().lower()] = val if sep else ""
    return quals


def param_entry(pname: str, segment: str) -> dict:
    """由限定词段构建参数记录（dump 与宏文件两条路共用）。"""
    quals = parse_qualifiers(segment)
    raw_type = quals.get("t", "")
    kind, options, arity = classify(raw_type)
    entry = {"name": pname, "kind": kind, "type_raw": raw_type}
    if options:
        entry["options"] = options
    if arity:
        entry["arity"] = arity
    # c 原样存档（事实 131：0=1+，n=n 个，n,0=n+，n,m=n~m）；不解释成结构化
    count = quals.get("c", "")
    if count:
        entry["count"] = count
    # 默认值三态（事实 132）：D=常量默认、U=上次输入值默认、A=该类型默认对象。
    # default 优先收 D；没有 D 时收 U 并标 default_kind=updated（两者都算"有默认"，
    # 即参数可缺省——事实 132：没有默认值时用户必须给值）。A 无值，不落 default。
    default = quals.get("d", "")
    kind_default = "constant" if default else ""
    if not default:
        default = quals.get("u", "")
        if default:
            kind_default = "updated"
    if default:
        entry["default"] = default
        entry["default_kind"] = kind_default
    rng = {k: quals[k] for k in ("gt", "ge", "lt", "le") if k in quals}
    if rng:
        entry["range"] = rng
    return entry


def parse_dump(text: str, only_prefix: str | None = "acar") -> list[dict]:
    """解析 list_info macro 导出的文本。

    only_prefix：只保留以该关键字开头的命令（默认 `acar`，用于单做 Car 库）；
    传 None 表示全都要（合并建库时用）。
    """
    records: dict[str, dict] = {}
    order: list[str] = []
    for block in BLOCK.split(text):
        name = NAME.search(block)
        user = USER_CMD.search(block)
        if not name or not user:
            continue
        command = user.group(1).strip()
        if not command or command.lower() in ("none", "n/a"):
            continue
        words = command.split()
        if not words:
            continue
        if only_prefix and words[0].lower() != only_prefix:
            continue
        # 关键字 = 开头那些不含 $ 的普通词；$ 开头的是宏参数
        keywords = []
        for w in words:
            if w.startswith("$") or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", w):
                break
            keywords.append(w.lower())
        if len(keywords) < 2:
            continue

        params: dict[str, dict] = {}
        for m in PARAM_DEF.finditer(block):
            pname = m.group(1).lower()
            params[pname] = param_entry(pname, m.group(2))

        key = " ".join(keywords)
        rec = records.get(key)
        if rec is None:
            rec = {
                "keywords": keywords,
                "params": [],
                "macros": [],
                "source": {"kind": "macro"},
            }
            records[key] = rec
            order.append(key)
        rec["macros"].append(name.group(1))
        existing = {p["name"] for p in rec["params"]}
        for pname, entry in params.items():
            if pname not in existing:
                rec["params"].append(entry)
                existing.add(pname)
    return [records[k] for k in order]


def parse_macro_file(text: str, origin: str = "") -> dict | None:
    """解析**用户宏源文件**（Macro Read 读入格式，事实 125~127）。

    与 parse_dump 的差异：
      * 命令路径来自 `!USER_ENTERED_COMMAND`，不是 `User Command:`；
      * 参数块以 `!END_OF_PARAMETERS` 为界，其后的正文不再扫参数；
      * 文件没有 macro…endmacro 包裹，宏名与文件名无关（事实 127），
        所以溯源只记文件名、不记宏名。

    返回用户层条目；没有 USER_ENTERED_COMMAND 时返回 None。
    """
    m = FILE_USER_CMD.search(text)
    if not m:
        return None
    command = m.group(1).strip()
    keywords = []
    for w in command.split():
        if w.startswith("$") or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", w):
            break
        keywords.append(w.lower())
    if not keywords:
        return None

    head = text
    end = FILE_END_PARAMS.search(text)
    if end:
        head = text[: end.start()]

    params: dict[str, dict] = {}
    for pm in PARAM_DEF.finditer(head):
        pname = pm.group(1).lower()
        params[pname] = param_entry(pname, pm.group(2))

    # 正文内联定义兜底（事实 136）：只扫注释头会漏掉 cylinder_mac_alternative 这类
    # "参数定义写在命令正文里"的文件。头部已定义的不覆盖（事实 133：首次出现生效）。
    for bm in BODY_PARAM_REF.finditer(text):
        pname = bm.group(1).lower()
        if pname in params:
            continue
        if ":t=" not in ":" + bm.group(2).lower():
            continue  # 没带类型限定词的引用不创建参数（类型继承语义复杂，不猜）
        params[pname] = param_entry(pname, bm.group(2))

    rec = {
        "keywords": keywords,
        "params": list(params.values()),
        "macros": [],
        "source": {"kind": "macro_file", "file": origin},
    }
    h = FILE_HELP.search(text)
    if h and h.group(1).strip():
        rec["help"] = h.group(1).strip()
    return rec


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--census", action="store_true")
    args = ap.parse_args(argv)

    text = args.dump.read_text(encoding="utf-8", errors="replace")
    records = parse_dump(text)

    kinds = Counter()
    types = Counter()
    for rec in records:
        for p in rec["params"]:
            kinds[p["kind"]] += 1
            types[p["type_raw"]] += 1

    print(f"dump bytes     : {len(text)}")
    print(f"acar commands  : {len(records)}")
    print(f"params         : {sum(kinds.values())}")
    print(f"kind 分布      : {dict(kinds.most_common())}")
    print("\n类型词汇 top 20:")
    for t, n in types.most_common(20):
        print(f"  {n:5d}  {t}")

    if args.out:
        payload = {
            "source": {
                "kind": "macro_dump",
                "note": "由 list_info macro macro_name=\"*\" brief=off 在 Car 会话中导出；"
                        "只保留结构，不含宏正文",
            },
            "count": len(records),
            "commands": records,
        }
        args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nwritten: {args.out} ({args.out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
