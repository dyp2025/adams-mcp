#!/usr/bin/env python3
"""Extract design-time functions from the help pages.
函数库抽取：Adams 帮助 adams_view_fn → knowledge/adams_fn.json。

与 extract_help_commands.py 同一条流水线（同源 HTML 帮助），差异只在
单页结构：函数页是「说明 / Format / Argument(s) / Example」四段，
没有命令页的参数表。

解析策略（已抽查 4 类函数页验证）：
  * 页面文本剥标签后按段解析；
  * 函数名 = 面包屑最后一段（页面标题同）；
  * 参数清单来自 **Format 段括号内**（`DB_OBJ_EXISTS (Parent, Name)`），
    Arguments 文本按参数名出现位置切分——不依赖帮助页的参数排版；
  * 单参数页（"Argument X 说明"）与多参数页（"Arguments A … B …"）都覆盖。

用法：
    python tools/extract_help_functions.py --help-dir <Adams 安装>/help
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 非函数页：帮助目录里的导航/示例/分类页，没有 Format 段。
# 前缀匹配（编号导航页如 viewfn_design.2.001 也要跳过）。
# 注意 time/mode 是真函数页（TIME/MODE 运行时函数），不能进跳过表。
SKIP_PREFIXES = (
    "100_", "120_", "130_", "200_", "210_", "220_", "300_", "310_", "450_",
    "viewfn_", "examples", "gloss", "product_functions",
)
SKIP_EXACT = {"mode", "examples", "gloss"}

# 页内出现但不在面包屑/Format 里的页（如 Thumbs.db 不是 html）
PAGE_SUFFIX = ".html"


def html_text(path: Path) -> str:
    """剥标签成文本；<p>/<br>/<li>/<tr> 转成换行保留段落结构。"""
    raw = path.read_text(encoding="utf-8", errors="replace")
    raw = re.sub(r"<script.*?</script>", " ", raw, flags=re.S)
    raw = re.sub(r"<style.*?</style>", " ", raw, flags=re.S)
    raw = re.sub(r"<(p|br|li|tr|h[1-6]|div)[^>]*>", "\n", raw, flags=re.I)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = raw.replace("&nbsp;", " ").replace("&gt;", ">").replace("&lt;", "<")
    raw = raw.replace("&amp;", "&").replace("&quot;", '"')
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def extract_fn_page(path: Path) -> dict | None:
    """单页抽取：函数名 / 说明 / 格式 / 参数 / 示例。失败返回 None（进 census）。"""
    text = html_text(path)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None

    # 面包屑在首页文本开头："ABS Adams Basic Package > ... > ABS ABS Returns ..."
    # 函数名 = 面包屑最后一个 ">" 后的 token。
    # 分类前缀放宽：Design-Time 与 Run-Time Functions 都有 "Functions: X - Y" 段。
    joined = " ".join(lines)
    m = re.search(
        r"Functions:\s*[A-Z]+\s*-\s*[A-Z]+\s*>\s*([A-Za-z_][A-Za-z0-9_]*)",
        joined)
    name = m.group(1) if m else path.stem

    # Format 段。三个宽容：
    #  * 前面的 (?<![A-Za-z])——说明文本里的公式会与 Format 连写
    #    （如 "…/ 2.0Format COS(x)"，"0F" 之间没有词边界）；
    #  * 函数名允许内部空格/数字段——帮助排版会把长名断行
    #    （"DB_FULL_NAME_FROM SHORT (...)"、"SERIES 2 (...)"）；
    #  * 括号可选——常量页没有参数（"Format PI"、"Format TIME"）。
    # 两 pass：先带括号（此时函数名可断行），无括号时只取一个词
    # （否则 "Format PI Argument None" 会把 Argument/None 全吞进函数名）。
    fm = re.search(
        r"(?<![A-Za-z])Format\b\s+"
        r"([A-Za-z_][A-Za-z0-9_]*(?:\s+[A-Za-z0-9_]+)*)"
        r"\s*(\([^)]*\))",
        joined)
    if fm is None:
        fm = re.search(
            r"(?<![A-Za-z])Format\b\s+([A-Za-z_][A-Za-z0-9_]*)", joined)
    if not fm:
        return None  # 导航页/无格式页：不算函数
    fmt_name = fm.group(1).strip()
    args_part = fm.group(2) if (fm.lastindex and fm.lastindex >= 2) else None
    fmt = fmt_name + (args_part or "")
    param_list = (
        [p.strip() for p in args_part.strip("()").split(",") if p.strip()]
        if args_part else []
    )

    # 说明 = 函数名之后、Format 之前的文本。
    # 锚点要用**面包屑末尾 + 标题函数名**的连写（"…> CHDIR CHDIR Returns …"）——
    # 单名锚点会从文本开头的标题函数名开始捕获，把整段面包屑当成说明。
    desc_m = re.search(
        re.escape(name) + r"\s+" + re.escape(name) + r"\s+(.*?)(?<![A-Za-z])Format\b",
        joined)
    if desc_m is None:
        # 回退：页面只有一次函数名（无面包屑重复）。
        idx = joined.rfind(name)
        if idx >= 0:
            tail = joined[idx + len(name):]
            m2 = re.match(r"\s+(.*?)(?<![A-Za-z])Format\b", tail)
            if m2:
                description = m2.group(1).strip()
            else:
                description = ""
        else:
            description = ""
    else:
        description = desc_m.group(1).strip()

    # 参数说明段
    args: list[dict] = []
    arg_m = re.search(r"\bArguments?\s+(.*?)(?:\bExample\b|\bExamples\b|$)", joined)
    arg_blob = arg_m.group(1).strip() if arg_m else ""
    if param_list and arg_blob:
        # 按 Format 里的参数名在文本中的位置切分。
        # 同名多参（如 SERIES2 的 (Real, Real, Integer)）从上一个位置之后继续找。
        positions: list[tuple[int, str]] = []
        search_from = 0
        for p in param_list:
            idx = arg_blob.find(p, search_from)
            if idx >= 0:
                positions.append((idx, p))
                search_from = idx + len(p)
        positions.sort()
        for i, (idx, p) in enumerate(positions):
            end = positions[i + 1][0] if i + 1 < len(positions) else len(arg_blob)
            desc = arg_blob[idx + len(p):end].strip()
            args.append({"name": p, "description": desc})
    elif arg_blob:
        args.append({"name": "", "description": arg_blob})

    # 示例段
    ex_m = re.search(r"\bExamples?\s+(.*?)(?:Learn more|This site works best|$)", joined)
    example = ex_m.group(1).strip() if ex_m else ""

    return {
        "name": name,
        "format": fmt,
        "description": description,
        "args": args,
        "example": example,
        "source": f"help/adams_view_fn/{path.name}",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Adams 函数帮助抽取")
    ap.add_argument("--help-dir", required=True, help="帮助根目录（含 adams_view_fn/）")
    ap.add_argument("--out", default=str(ROOT / "knowledge" / "adams_fn.json"))
    args = ap.parse_args(argv)

    fn_dir = Path(args.help_dir) / "adams_view_fn"
    pages = sorted(fn_dir.glob("*.html"))
    pages = [p for p in pages
             if not any(p.stem.startswith(pre) for pre in SKIP_PREFIXES)
             and p.stem not in SKIP_EXACT]

    records: list[dict] = []
    failures: list[str] = []
    for page in pages:
        rec = extract_fn_page(page)
        if rec is None:
            failures.append(page.stem)
            continue
        records.append(rec)

    # 按名去重（帮助里可能有同名重复页）
    by_name: dict[str, dict] = {}
    for r in records:
        by_name.setdefault(r["name"].upper(), r)
    records = sorted(by_name.values(), key=lambda r: r["name"])

    out = Path(args.out)
    payload = {
        "version": "1",
        "count": len(records),
        "source_help": str(fn_dir),
        "functions": records,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"pages={len(pages)} records={len(records)} failed={len(failures)}")
    if failures:
        print("failed pages:", failures[:40])
    print("out:", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
