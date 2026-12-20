#!/usr/bin/env python3
"""Extract the command dictionary from Adams View help pages.
从 Adams 帮助目录抽取命令定义，生成知识库 JSON。

数据来源（📖）：`<Adams>/help/adams_view_cmd/*.html`，一页一条命令。
每页结构：命令名 / 面包屑 / 说明 / `Format:` / `Example:` / `Description:`。
注意：`Example` 在部分页面里被 HTML 拆成 `Exam ple:`，还有的**没有冒号**，
所以不能只靠标记切段——改用"命令名第二次出现"作为示例起点。

参数表的来源与标记（用户共识）：
  1. `Format` 里的参数 → `from: "format"`
  2. 只在 `Example` 里出现的参数 → `from: "example"`（`planar` 就是这么漏网的）
  3. `argument_options.json` 补枚举 → `options_source: "dictionary"`
  4. `overrides.json` 手工修正 → 最后叠加，重跑抽取不会覆盖

不猜：类型映射不上就是 `unknown`，并进失败清单让人来看。

用法：
    python tools/extract_help_commands.py --census
    python tools/extract_help_commands.py --out <path.json>
    python tools/extract_help_commands.py --show "part create rigid_body name_and_position"
"""

from __future__ import annotations

import argparse
import os
import html
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

DEFAULT_HELP = None  # 无默认：--help-dir 或 ADAMS_HOME 环境变量
DEFAULT_OPTIONS = ROOT / "vendor" / "adams_view_commands" / "argument_options.json"
DEFAULT_OVERRIDES = ROOT / "knowledge" / "overrides.json"
VERSION = "2024_1"

BREADCRUMB = re.compile(r"\b(?:Adams Basic Package|Adams Car Package)\s*>")
FORMAT_MARK = re.compile(r"For\s*mat\s*:", re.I)
DESC_MARK = re.compile(r"Descr\s*iption\s*:", re.I)
EXT_MARK = re.compile(r"Extended\s+Definition\s*:", re.I)
# 参数名：标识符后面跟 =（排除 ==、!=、>=、<=）。帮助里参数名首字母有大小写混用，
# Adams 本身大小写不敏感，所以统一小写存储。
PARAM_EQ = re.compile(r"(?<![=<>!])\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?!=)")

# ---- 值类型归一表（按 --census 的实际词汇编写，认不出就 unknown） ----
REAL_WORDS = {
    "real", "mass", "inertia", "density", "length", "angle", "time", "force",
    "duration", "ratio", "frequency", "stiffness", "damping", "real number",
    "real_number",
}
INT_WORDS = {
    "integer", "adams_id", "geom_id", "index", "count", "number", "integer_number",
}
BOOL_WORDS = {"boolean", "on_off", "true/false"}
STRING_WORDS = {"string", "comments"}
TUPLE_WORDS = {"location": 3, "orientation": 3}
EXPRESSION_WORDS = {
    "function", "function expression", "run time function", "expression",
    "run time expression",
}
# 显然是枚举、但帮助没给取值表 → 只查名字，不查值
ENUM_WORDS = {
    "line_style", "marker_type", "color_scope", "on_off_with_toggle",
    "on_off_no_opinion", "units_type_with_calc",
}
# 只允许一个值的开关（forever = true）
LITERAL_WORDS = {"true", "true_only"}
OBJECT_PREFIXES = (
    "an existing", "a new", "existing", "name of", "the name of", "an existing",
    "a new ", "new ", "ent",
)


def html_text(path: Path) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def heading_of(text: str) -> str:
    m = BREADCRUMB.search(text)
    return (text[: m.start()] if m else text[:120]).strip()


def head_regex(keywords: list[str]) -> re.Pattern[str] | None:
    if not keywords:
        return None
    return re.compile(r"\b" + r"\s+".join(re.escape(k) for k in keywords) + r"\b", re.I)


def split_command_body(text: str, keywords: list[str]) -> tuple[str, str, str]:
    """返回 (format_body, example, tail)。

    切分点取三者中最早出现的：
      1. 命令名第二次出现（示例通常以命令名开头）
      2. `Example` / `Exam ple` 字样（有的页连冒号都没有）
      3. `&`（帮助里 `&` 只出现在示例的续行，Format 里不会有）
    这样三种坏标记都能覆盖：`Example:`、`Exam ple:`、无冒号的 `Example`。
    """
    m = FORMAT_MARK.search(text)
    if not m:
        return "", "", ""
    tail = text[m.end():]
    hr = head_regex(keywords)
    rest = tail
    if hr:
        first = hr.search(tail)
        if first:
            rest = tail[first.end():]

    cuts = []
    amp = rest.find("&")
    if amp != -1:
        cuts.append(amp)
    marker = re.search(r"\bExam\s*ple\b", rest, re.I)
    if marker:
        cuts.append(marker.start())
    if hr:
        second = hr.search(rest)
        if second:
            cuts.append(second.start())

    cut = min(cuts) if cuts else len(rest)
    fmt = rest[:cut].strip()
    example = rest[cut:].strip()
    example = re.sub(r"^Exam\s*ple\s*:?\s*", "", example, flags=re.I)
    # 示例后面常跟说明文字，切到下一个段落标记
    stop = [x.start() for x in (DESC_MARK.search(example), EXT_MARK.search(example)) if x]
    if stop:
        example = example[: min(stop)].strip()
    return fmt, example, tail


def description_of(text: str) -> str:
    m = DESC_MARK.search(text)
    if not m:
        return ""
    zone = text[m.end():]
    cuts = [x.start() for x in (EXT_MARK.search(zone), FORMAT_MARK.search(zone)) if x]
    cut = min(cuts) if cuts else len(zone)
    return zone[:cut].strip()


def split_params(blob: str) -> list[tuple[str, str]]:
    """把 `name = type  name = type …` 切成 [(name, type_raw)]，名字统一小写。"""
    matches = list(PARAM_EQ.finditer(blob))
    out: list[tuple[str, str]] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(blob)
        raw = blob[m.end():end].strip().strip(",").strip()
        out.append((m.group(1).lower(), raw))
    return out


def infer_from_value(raw: str) -> str:
    """示例里只能看到"值"，看不到类型；能确定就确定，不能就 unknown。"""
    v = raw.strip().split("&")[0].strip().rstrip(",").strip()
    if not v:
        return "unknown"
    if v.startswith('"') or v.startswith("“"):
        return "string"
    if v.startswith("("):
        return "expression"
    low = v.lower()
    if low in ("yes", "no", "on", "off", "true", "false"):
        return "bool"
    if re.fullmatch(r"-?\d+", v):
        return "integer"
    if re.fullmatch(r"-?\d*\.\d+(?:[eE][-+]?\d+)?", v):
        return "real"
    return "unknown"


def classify(raw: str, type_map: dict | None = None) -> tuple[str, list[str] | None, int | None]:
    """帮助里的类型说法 → (kind, options, arity)。认不出返回 unknown。

    `type_map` 是人工确认过的全局映射（overrides.json 的 `type_map` 段）：
    同一个说法会出现在很多命令里（例如 `velocity` 40 次），逐条 override 不现实，
    所以先查这张表，再走内置规则。
    """
    r = raw.strip().rstrip(",.;").strip()
    if not r:
        return "unknown", None, None

    if type_map:
        entry = type_map.get(r.lower())
        if entry:
            return entry.get("kind", "unknown"), entry.get("options"), entry.get("arity")

    # 内联枚举：DYNAMIC/ KINEMATIC/ STATIC/ AUTO_SELECT
    if "/" in r:
        vals = [v.strip() for v in r.split("/") if v.strip()]
        if len(vals) >= 2 and all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", v) for v in vals):
            return "enum", vals, None

    low = r.lower()
    if low in LITERAL_WORDS:
        return "literal", ["true"], None
    if low in BOOL_WORDS:
        return "bool", None, None
    if low in REAL_WORDS:
        return "real", None, None
    if low in INT_WORDS:
        return "integer", None, None
    if low.startswith("int_") or low.startswith("int "):
        return "integer", None, None
    if low in {"geom._id", "geom_id"}:
        return "integer", None, None
    if low in STRING_WORDS:
        return "string", None, None
    if low in TUPLE_WORDS:
        return "tuple", None, TUPLE_WORDS[low]
    if low in EXPRESSION_WORDS:
        return "expression", None, None
    if low in ENUM_WORDS:
        return "enum", None, None
    if low.endswith("_units") or low == "type of units":
        return "enum", None, None
    if low.startswith("string"):
        return "string", None, None
    if low in {"marker_name", "geom.txt"}:
        return "object", None, None
    if re.match(r"^(?:a|an|the)\s+", low):
        return "object", None, None
    if low.startswith(OBJECT_PREFIXES):
        return "object", None, None
    return "unknown", None, None


def extract_page(path: Path, type_map: dict | None = None) -> dict:
    text = html_text(path)
    head = heading_of(text)
    keywords = [k for k in head.split() if k]
    fmt_body, example, _ = split_command_body(text, keywords)
    desc = description_of(text)

    params: dict[str, dict] = {}
    for name, raw in split_params(fmt_body):
        kind, options, arity = classify(raw, type_map)
        entry = {"name": name, "kind": kind, "raw": raw, "from": "format"}
        if options:
            entry["options"] = options
            entry["options_source"] = "override"
        if arity:
            entry["arity"] = arity
        params[name] = entry

    example_params = []
    for name, raw in split_params(example):
        if name in params:
            continue
        # 示例里的"类型"其实是值，不能当类型用；只按值的样子粗判
        kind = infer_from_value(raw)
        entry = {"name": name, "kind": kind, "raw": raw.split("&")[0].strip()[:40],
                 "from": "example"}
        params[name] = entry
        example_params.append(name)

    return {
        "keywords": keywords,
        "params": list(params.values()),
        "example": example or None,
        "format_raw": fmt_body or None,
        "source": {"kind": "help", "page": path.name},
        "version": VERSION,
        "has_format": bool(fmt_body),
        "_example_params": example_params,
        "_description": desc[:300] or None,
    }


def dedupe_options(values: list[str]) -> list[str]:
    """按大小写去重，保留第一次出现的写法（手册的写法优先）。"""
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        key = str(value).lower()
        if key not in seen:
            seen.add(key)
            out.append(value)
    return out


def merge_options(record: dict, options_json: dict) -> list[str]:
    """把 argument_options.json 的枚举并进来；返回被补充的参数名。"""
    key = " ".join(record["keywords"])
    opts = options_json.get(key) or {}
    touched = []
    by_name = {p["name"]: p for p in record["params"]}
    for name, values in opts.items():
        param = by_name.get(name)
        if param is None:
            continue
        if param.get("options"):
            merged = dedupe_options([*param["options"], *values])
            if merged != param["options"]:
                touched.append(name)
            param["options"] = merged
            param["options_source"] = "format+dictionary"
        else:
            param["options"] = dedupe_options(list(values))
            param["options_source"] = "dictionary"
            touched.append(name)
    return touched


def apply_overrides(records: list[dict], overrides: list[dict]) -> int:
    index = {" ".join(r["keywords"]): r for r in records}
    applied = 0
    for ov in overrides:
        key = " ".join(ov.get("keywords", []))
        rec = index.get(key)
        if rec is None:
            print(f"OVERRIDE MISS: {key}", file=sys.stderr)
            continue
        by_name = {p["name"]: p for p in rec["params"]}
        add = ov.get("add_param")
        if isinstance(add, dict):
            add = [add]
        for entry in add or []:
            if entry["name"] in by_name:
                by_name[entry["name"]].update(entry)
            else:
                rec["params"].append(dict(entry))
                by_name[entry["name"]] = rec["params"][-1]
            applied += 1
        for name in ov.get("drop_param", []) or []:
            if name in by_name:
                rec["params"] = [p for p in rec["params"] if p["name"] != name]
                by_name.pop(name, None)
                applied += 1
        for name, values in (ov.get("set_options") or {}).items():
            if name in by_name:
                by_name[name]["options"] = list(values)
                by_name[name]["options_source"] = "override"
                applied += 1
        if ov.get("note"):
            rec.setdefault("notes", []).append(ov["note"])
    return applied


def dedupe(records: list[dict]) -> list[dict]:
    """同一关键字路径被帮助写成多页时合并成一条（参数取并集）。

    实测有 28 组这种重复（`*_2.html`、`viewcmd_*.55/56` 这类分卷页），
    参数个数一致。不合并会让"最长关键字匹配"撞车。
    """
    merged: dict[str, dict] = {}
    order: list[str] = []
    for rec in records:
        key = " ".join(rec["keywords"])
        base = merged.get(key)
        if base is None:
            merged[key] = rec
            order.append(key)
            continue
        by_name = {p["name"]: p for p in base["params"]}
        for p in rec["params"]:
            if p["name"] not in by_name:
                base["params"].append(p)
                by_name[p["name"]] = p
            elif p["from"] == "format" and by_name[p["name"]]["from"] == "example":
                # 同一参数在 Format 里有定义，优先用 Format 的
                by_name[p["name"]].update(p)
        base["has_format"] = base["has_format"] or rec["has_format"]
        base["example"] = base["example"] or rec["example"]
        base["format_raw"] = base["format_raw"] or rec["format_raw"]
        pages = base["source"].setdefault("pages", [base["source"]["page"]])
        if rec["source"]["page"] not in pages:
            pages.append(rec["source"]["page"])
    return [merged[k] for k in order]


def census(records: list[dict], pages: list[Path]) -> None:
    raw_types = Counter()
    kinds = Counter()
    no_format = sum(1 for r in records if not r["has_format"])
    no_params = sum(1 for r in records if not r["params"])
    ex_only = sum(len(r["_example_params"]) for r in records)
    for r in records:
        for p in r["params"]:
            kinds[p["kind"]] += 1
            if p["from"] == "format":
                raw_types[p["raw"]] += 1

    print(f"pages              : {len(pages)}")
    print(f"has_format         : {len(records) - no_format}")
    print(f"no_format          : {no_format}")
    print(f"no_params_at_all   : {no_params}")
    print(f"params_from_example: {ex_only}")
    print(f"params_total       : {sum(len(r['params']) for r in records)}")
    print(f"kind 分布          : {dict(kinds.most_common())}")
    print("\n未归一的 raw 类型 top 25:")
    shown = 0
    for raw, n in raw_types.most_common(400):
        if classify(raw)[0] != "unknown":
            continue
        print(f"  {n:4d}  {raw[:70]}")
        shown += 1
        if shown >= 25:
            break
    print("\nformat 解析为空但有 Format 标记的页（前 10）:")
    bad = [r for r in records if r["format_raw"] and not r["params"]]
    for r in bad[:10]:
        print("  ", r["source"]["page"], "|", (r["format_raw"] or "")[:60])
    print(f"  合计 {len(bad)} 条")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--help-dir", type=Path, default=DEFAULT_HELP)
    ap.add_argument("--options", type=Path, default=DEFAULT_OPTIONS)
    ap.add_argument("--overrides", type=Path, default=DEFAULT_OVERRIDES)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--census", action="store_true")
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--show", action="append", default=[], help="按关键字打印指定命令")
    args = ap.parse_args(argv)

    if args.help_dir is None:
        home = os.environ.get("ADAMS_HOME")
        args.help_dir = Path(home) / "help" / "adams_view_cmd" if home else None
    if args.help_dir is None or not args.help_dir.is_dir():
        print("缺少 --help-dir：请指向 Adams 安装的帮助目录\n"
              "（如 <Adams 安装>\\help\\adams_view_cmd），或设置 ADAMS_HOME 环境变量。",
              file=sys.stderr)
        raise SystemExit(2)
    pages = sorted(args.help_dir.glob("*.html"))
    if not pages:
        print(f"没有找到帮助页：{args.help_dir}", file=sys.stderr)
        return 2

    options_json = json.loads(args.options.read_text(encoding="utf-8")) \
        if args.options.is_file() else {}
    raw_overrides = json.loads(args.overrides.read_text(encoding="utf-8")) \
        if args.overrides.is_file() else {}
    # 兼容两种写法：列表（只有命令级修正）或对象（type_map + commands）
    if isinstance(raw_overrides, dict):
        type_map = {k.lower(): v for k, v in (raw_overrides.get("type_map") or {}).items()}
        overrides = raw_overrides.get("commands") or []
    else:
        type_map, overrides = {}, raw_overrides

    records = []
    for page in pages:
        try:
            rec = extract_page(page, type_map)
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL {page.name}: {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        if not rec["keywords"]:
            continue
        merge_options(rec, options_json)
        records.append(rec)

    before = len(records)
    records = dedupe(records)
    if before != len(records):
        print(f"dedupe             : {before} -> {len(records)}")

    if type_map:
        print(f"type_map entries   : {len(type_map)}")
    if overrides:
        print(f"overrides applied  : {apply_overrides(records, overrides)}")

    def public(rec: dict) -> dict:
        return {k: v for k, v in rec.items() if not k.startswith("_")}

    if args.census or args.out is None:
        census(records, pages)

    if args.sample:
        print("\n=== 样例 ===")
        for r in records[: args.sample]:
            print(json.dumps(public(r), ensure_ascii=False, indent=2)[:1600])
            print("-" * 60)

    for wanted in args.show:
        key = " ".join(wanted.lower().split())
        hit = next((r for r in records if " ".join(r["keywords"]).lower() == key), None)
        print(f"\n=== --show {wanted} ===")
        print(json.dumps(public(hit), ensure_ascii=False, indent=2) if hit else "未找到")

    if args.out:
        payload = {
            "version": VERSION,
            "generated_by": "tools/extract_help_commands.py",
            "help_dir": str(args.help_dir),
            "count": len(records),
            "commands": [public(r) for r in records],
        }
        args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nwritten: {args.out} ({args.out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
