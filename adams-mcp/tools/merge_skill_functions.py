#!/usr/bin/env python3
"""Merge skill-function descriptions into the function dictionary.
把 adams-fn-* skill 的分类与中文说明合并进函数词表（方案 B）。

skill 侧：9 个分类 SKILL.md，函数以规整表格呈现
（| CHDIR | CHDIR(path) | 更改当前工作目录 |），总索引有分类导航。
词表侧：extract_help_functions.py 从帮助 HTML 抽取（410 条）。

合并规则：
  * 按函数名（大写）匹配；
  * skill 命中的写入 `category`（功能分类）与 `brief`（中文一行说明）；
  * 词表里没有的函数（skill 独有，如 Car 专属）**追加**进词表，
    source 标 skill 路径（provenance 弱于帮助原文，检索不校验所以可接受）；
  * 匹配不上 skill 的函数 category 留 null。

用法：
    python tools/merge_skill_functions.py --skill-dir E:/adams_skill/skills
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 分类目录名 → 分类键
CATEGORY_MAP = {
    "adams-fn-math": "math",
    "adams-fn-modeling": "modeling",
    "adams-fn-matrix": "matrix",
    "adams-fn-string": "string",
    "adams-fn-database": "database",
    "adams-fn-runtime": "runtime",
    "adams-fn-system": "system",
    "adams-fn-location": "location",
    "adams-fn-car": "car",
}

# skill 表格行：| `CHDIR` | `CHDIR(path)` | 更改当前工作目录 |
TABLE_ROW = re.compile(r"^\|\s*`?([A-Za-z_][A-Za-z0-9_]*)`?\s*\|\s*`?[^|]*`?\s*\|\s*(.+?)\s*\|")


def parse_skill(path: Path) -> list[dict]:
    """从单个分类 SKILL.md 提取 (函数名, 中文说明) 列表。"""
    out: list[dict] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        m = TABLE_ROW.match(line.strip())
        if not m:
            continue
        name, brief = m.group(1), m.group(2).strip()
        # 过滤表头与分隔行
        if name.lower() in ("函数", "fn") or brief.startswith("---"):
            continue
        out.append({"name": name.upper(), "brief": brief})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="合并 skill 函数说明进词表")
    ap.add_argument("--skill-dir", required=True, help="skills 根目录（含 adams-fn-*/）")
    ap.add_argument("--kb", default=str(ROOT / "knowledge" / "adams_fn.json"))
    ap.add_argument("--out", default=str(ROOT / "knowledge" / "adams_fn.json"))
    args = ap.parse_args(argv)

    kb = json.loads(Path(args.kb).read_text(encoding="utf-8"))
    functions: list[dict] = kb["functions"]
    by_name: dict[str, dict] = {f["name"].upper(): f for f in functions}

    matched = 0
    appended = 0
    for cat_dir, cat_key in CATEGORY_MAP.items():
        skill_path = Path(args.skill_dir) / cat_dir / "SKILL.md"
        if not skill_path.is_file():
            print(f"skip missing skill: {skill_path}")
            continue
        entries = parse_skill(skill_path)
        for entry in entries:
            rec = by_name.get(entry["name"])
            if rec is None:
                by_name[entry["name"]] = {
                    "name": entry["name"],
                    "format": None,
                    "description": "",
                    "args": [],
                    "example": None,
                    "category": cat_key,
                    "brief": entry["brief"],
                    "source": f"skill:{cat_dir}/SKILL.md",
                }
                appended += 1
                continue
            rec["category"] = cat_key
            rec["brief"] = entry["brief"]
            matched += 1

    functions = sorted(by_name.values(), key=lambda r: r["name"])
    payload = {
        "version": "2",
        "count": len(functions),
        "source_help": kb.get("source_help"),
        "skill_merged": True,
        "functions": functions,
    }
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    categorized = sum(1 for f in functions if f.get("category"))
    print(f"total={len(functions)} skill_matched={matched} appended={appended} "
          f"categorized={categorized}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
