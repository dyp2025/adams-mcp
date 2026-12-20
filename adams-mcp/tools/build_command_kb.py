#!/usr/bin/env python3
"""Merge help-extracted commands with session macro dumps into one command dictionary.
把「帮助抽出的命令」与「会话宏导出的命令」合并成一份完整命令库。

为什么合并而不是分三份：`acar` 与 `aview` 的 cmd 本质是同一种语言，
按**来源**切文件只会让检索/校验要记住"这条该去哪查"。所以对外只有一份
`adams_cmd.json`，出处写进每条记录的 `source` / `macros` 里。

合并规则（按关键字路径去重）：
  * 只在帮助里：保留（有 example / format_raw）
  * 只在宏里：保留（有参数定义，无 example）
  * 两边都有：参数取并集；类型以更具体的那个为准；example 用帮助的

输入：
  knowledge/adams_view_cmd_2024_1.json   —— 由 tools/extract_help_commands.py 产出
  <macro dumps>                          —— 会话里 list_info macro 导出，由 tools/extract_macro_commands.py 解析

用法：
    python tools/build_command_kb.py --out knowledge/adams_cmd.json \
        --dump runs/s9eb869/macros_all.txt --dump runs/s06a057/macros_view.txt
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

from extract_macro_commands import parse_dump  # noqa: E402

DEFAULT_VIEW_KB = ROOT / "knowledge" / "adams_view_cmd_2024_1.json"

MERGE_FIELDS = ("options", "arity", "default", "from")


def merge_params(base: list[dict], extra: list[dict]) -> list[dict]:
    """按参数名合并：保留更有信息量的类型，补上缺的字段。"""
    merged = {p["name"]: dict(p) for p in base}
    for p in extra:
        cur = merged.get(p["name"])
        if cur is None:
            merged[p["name"]] = dict(p)
            continue
        if cur.get("kind") in (None, "unknown") and p.get("kind") not in (None, "unknown"):
            cur["kind"] = p["kind"]
        for field in MERGE_FIELDS:
            if not cur.get(field) and p.get(field):
                cur[field] = p[field]
        if not cur.get("raw") and p.get("type_raw"):
            cur["raw"] = p["type_raw"]
    return list(merged.values())


def merge(view_records: list[dict], macro_records: list[dict]) -> tuple[list[dict], dict]:
    out: dict[str, dict] = {}
    order: list[str] = []
    stats = {"help_only": 0, "macro_only": 0, "both": 0}

    for rec in view_records:
        key = " ".join(rec["keywords"]).lower()
        out[key] = dict(rec)
        order.append(key)
        stats["help_only"] += 1

    for rec in macro_records:
        key = " ".join(rec["keywords"]).lower()
        if key not in out:
            out[key] = dict(rec)
            order.append(key)
            stats["macro_only"] += 1
            continue
        base = out[key]
        base["params"] = merge_params(base.get("params", []), rec.get("params", []))
        base.setdefault("macros", [])
        base["macros"] = list(dict.fromkeys([*base["macros"], *rec.get("macros", [])]))
        if not base.get("example") and rec.get("example"):
            base["example"] = rec["example"]
        if base.get("source", {}).get("kind") == "help":
            base["source"] = dict(base["source"])
            base["source"]["also_from_macro"] = True
        stats["both"] += 1

    return [out[k] for k in order], stats


def apply_notes(records: list[dict], notes: dict) -> int:
    """给命令加前缀注释（如"这一族必须用在子系统上"）。

    notes 的键是关键字前缀，匹配到就挂到该命令的 `notes` 上；检索时一并返回。
    """
    applied = 0
    for rec in records:
        command = " ".join(rec["keywords"]).lower()
        for prefix, text in notes.items():
            p = prefix.strip().lower()
            if command == p or command.startswith(p + " "):
                rec.setdefault("notes", [])
                if text not in rec["notes"]:
                    rec["notes"].append(text)
                    applied += 1
    return applied


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--view-kb", type=Path, default=DEFAULT_VIEW_KB)
    ap.add_argument("--dump", type=Path, action="append", default=[],
                    help="宏导出文件，可多次指定")
    ap.add_argument("--overrides", type=Path,
                    default=ROOT / "knowledge" / "overrides.json",
                    help="手工修正（含前缀注释 notes）")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    view_records = []
    if args.view_kb.is_file():
        data = json.loads(args.view_kb.read_text(encoding="utf-8"))
        view_records = data["commands"]
    else:
        # 中间产物不在时，现场从帮助抽一遍（只读帮助，不启动 Adams）
        import tempfile

        from extract_help_commands import main as help_main

        tmp = Path(tempfile.mkstemp(suffix=".json")[1])
        print(f"未找到 {args.view_kb}，先现场抽取帮助……")
        help_main(["--out", str(tmp)])
        view_records = json.loads(tmp.read_text(encoding="utf-8"))["commands"]

    macro_records: list[dict] = []
    for dump in args.dump:
        if not dump.is_file():
            print(f"跳过不存在的 dump：{dump}", file=sys.stderr)
            continue
        text = dump.read_text(encoding="utf-8", errors="replace")
        # 合并建库时不能只取 acar：View 会话里的插件命令（vpg_tire / mdi acontrols …）
        # 同样只存在于宏里。
        macro_records.extend(parse_dump(text, only_prefix=None))

    # 宏之间也会重复（同一个命令被多个宏绑定），先按路径合一次
    macro_records, _ = merge([], macro_records)
    records, stats = merge(view_records, macro_records)

    # 前缀注释（来自 overrides.json 的 notes）：给整族命令挂提示，
    # 例如"悬架级分析必须用在子系统上"。
    notes = {}
    if args.overrides.is_file():
        raw = json.loads(args.overrides.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            notes = raw.get("notes") or {}
    noted = apply_notes(records, notes) if notes else 0

    total_params = sum(len(r.get("params", [])) for r in records)
    with_example = sum(1 for r in records if r.get("example"))
    acar = sum(1 for r in records if r["keywords"][0].lower() == "acar")

    print(f"帮助记录        : {len(view_records)}")
    print(f"宏记录（去重后）: {len(macro_records)}")
    print(f"合并结果        : {len(records)}  (帮助独有 {stats['help_only']} / 宏独有 {stats['macro_only']} / 两边都有 {stats['both']})")
    print(f"其中 acar 命令  : {acar}")
    print(f"参数总数        : {total_params}")
    print(f"带示例的记录    : {with_example}")
    if notes:
        print(f"前缀注释        : {len(notes)} 条规则，命中 {noted} 条命令")

    if args.out:
        payload = {
            "name": "adams_cmd",
            "note": "Adams 命令库：帮助（View 核心）+ 会话宏（Car 与插件）。出处见每条的 source / macros。",
            "generated_by": "tools/build_command_kb.py",
            "count": len(records),
            "stats": stats,
            "commands": records,
        }
        args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nwritten: {args.out} ({args.out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
