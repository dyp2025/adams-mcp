# -*- coding: utf-8 -*-
"""Extract the Adamspy API index (VSCode stubs + Doxygen + Car package).
抽取 Adamspy API 索引 -> knowledge/adamspy_api.json。

两个来源:
  1. .pyi 类型存根(VSCode 扩展 savvyanalyst.msc-adams,手维护,目标 2023.1 接口):
     模块/类/函数签名 + docstring(约 22% 覆盖)
  2. Doxygen 帮助(安装目录 2024_1/adamspy/help/search/all_*.js):
     159 个类的文档页 URL(权威版本、详情入口)

用法:
    python extract_python_api.py [--pyi DIR] [--doxygen DIR] [--out FILE]
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 所有来源路径都不硬编码本机值：未显式给 --xxx 时从 ADAMS_HOME 推导，
# 推导不到就在 main 里报使用说明（见 _resolve_paths）。
ADAMS_HOME = Path(os.environ["ADAMS_HOME"]) if os.environ.get("ADAMS_HOME") else None
DEFAULT_PYI = None  # VSCode 扩展目录，机器相关，必须显式 --pyi
DEFAULT_DOXYGEN = (ADAMS_HOME / "adamspy" / "help" / "search") if ADAMS_HOME else None
DEFAULT_DOXYGEN_CAR = (ADAMS_HOME / "acar" / "python_api" / "help" / "search") if ADAMS_HOME else None
DEFAULT_CAR_PACKAGE = (ADAMS_HOME / "python" / "win64" / "Lib"
                       / "site-packages" / "msc" / "ADAMS" / "acar") if ADAMS_HOME else None
DEFAULT_CAR_DUMP = r"%LOCALAPPDATA%\adams-mcp\car_api_dump.json"
DEFAULT_OUT = str(ROOT / "knowledge" / "adamspy_api.json")

# Car 类 -> 导入模块(来自 Car python API 帮助首页与类页面的 import 语句);
# 页面没写 import 的类留空,不猜。
CAR_MODULES = {
    "Assembly": "msc.ADAMS.acar.model",
    "Database": "msc.ADAMS.acar.database",
    "Event": "msc.ADAMS.acar.event",
    "EventSet": "msc.ADAMS.acar.event",
    "ExportFMU": "msc.ADAMS.acar.fmu_export",
    "Subsystem": "msc.ADAMS.acar.model",
}


def format_args(node: ast.FunctionDef) -> str:
    """把参数表压成 'name, name=default' 形状(去掉 self/cls 与类型标注)。"""
    args = []
    for a in node.args.args:
        if a.arg in ("self", "cls"):
            continue
        s = a.arg
        if node.args.defaults:
            # 位置参数默认值在 defaults 尾部,按位置对齐
            pass
        args.append(s)
    # 简化:默认值按顺序附加到尾部参数(常见于 stub,足够检索用)
    n_def = len(node.args.defaults)
    if n_def:
        for i in range(n_def):
            idx = len(args) - n_def + i
            d = node.args.defaults[i]
            try:
                args[idx] += "=" + ast.unparse(d)
            except Exception:
                pass
    if node.args.vararg:
        args.append("*" + node.args.vararg.arg)
    for k, v in zip(node.args.kwonlyargs, node.args.kw_defaults):
        s = k.arg
        if v is not None:
            try:
                s += "=" + ast.unparse(v)
            except Exception:
                pass
        args.append(s)
    return "(" + ", ".join(args) + ")"


def parse_pyi(dirpath: Path) -> list[dict]:
    records = []
    for fp in sorted(dirpath.glob("*.pyi")):
        module = fp.stem
        tree = ast.parse(fp.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                doc = ast.get_docstring(node)
                records.append(_rec(module, node.name, "class",
                                    f"{module}.{node.name}", doc))
                for m in node.body:
                    if isinstance(m, ast.FunctionDef):
                        docm = ast.get_docstring(m)
                        records.append(_rec(
                            module, m.name, "method",
                            f"{module}.{node.name}.{m.name}", docm,
                            sig=m.name + format_args(m)))
            elif isinstance(node, ast.FunctionDef):
                doc = ast.get_docstring(node)
                records.append(_rec(
                    module, node.name, "function",
                    f"{module}.{node.name}", doc,
                    sig=node.name + format_args(node)))
    return records


def parse_car_package(root: Path) -> list[dict]:
    """解析 msc.ADAMS.acar 的 .py 源码:模块名用导入路径(doc 里就是这么 import 的)。

    规则:文件直接位于包目录(同级有 __init__.py)→ module = 包路径
    (如 event/event.py → msc.ADAMS.acar.event);否则 module = 文件点路径。
    """
    records: list[dict] = []
    skipped: list[str] = []
    for fp in sorted(root.rglob("*.py")):
        if "__pycache__" in fp.parts:
            continue
        rel = fp.relative_to(root)
        pkg_dir = fp.parent
        if (pkg_dir / "__init__.py").exists() and rel.parent != Path("."):
            module = "msc.ADAMS.acar." + ".".join(rel.parent.parts)
        else:
            module = "msc.ADAMS.acar" + (("." + ".".join(rel.parent.parts))
                                         if rel.parent != Path(".") else "")
        try:
            tree = ast.parse(fp.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            skipped.append(f"{fp.name}:{exc.lineno}")
            continue
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                doc = ast.get_docstring(node)
                records.append(_rec(module, node.name, "class",
                                    f"{module}.{node.name}", doc,
                                    product="car"))
                for m in node.body:
                    if isinstance(m, ast.FunctionDef):
                        docm = ast.get_docstring(m)
                        records.append(_rec(
                            module, m.name, "method",
                            f"{module}.{node.name}.{m.name}", docm,
                            sig=m.name + format_args(m), product="car"))
            elif isinstance(node, ast.FunctionDef):
                doc = ast.get_docstring(node)
                records.append(_rec(
                    module, node.name, "function",
                    f"{module}.{node.name}", doc,
                    sig=node.name + format_args(node), product="car"))
    if skipped:
        print(f"car package 解析跳过: {skipped}")
    return records


def _rec(module: str, name: str, kind: str, qualified: str, doc: str | None,
         sig: str | None = None, product: str | None = None) -> dict:
    brief = None
    if doc:
        first = next((ln.strip() for ln in doc.splitlines() if ln.strip()), "")
        brief = first[:140]
    rec = {
        "module": module,
        "name": name,
        "kind": kind,
        "qualified": qualified,
        "signature": sig,
        "brief": brief,
    }
    if doc:
        rec["doc"] = doc
    if product:
        rec["product"] = product
    return rec


def parse_doxygen(dirpath: Path) -> dict[str, str]:
    """类显示名 -> 文档页文件名。"""
    pages: dict[str, str] = {}
    for fp in sorted(dirpath.glob("all_*.js")):
        text = fp.read_text(encoding="utf-8")
        for m in re.finditer(
                r"\['([^']+)',\['([^']+)',\['([^']+)',\d+,'([^']*)'\]\]", text):
            display, url = m.group(2), m.group(3)
            pages[display] = Path(url).name
    return pages


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyi", default=DEFAULT_PYI)
    ap.add_argument("--doxygen", default=DEFAULT_DOXYGEN)
    ap.add_argument("--doxygen-car", default=DEFAULT_DOXYGEN_CAR)
    ap.add_argument("--car-package", default=DEFAULT_CAR_PACKAGE)
    ap.add_argument("--car-dump", default=DEFAULT_CAR_DUMP,
                    help="会话内导出结果(可选,不存在则跳过)")
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args()

    if args.pyi is None:
        print("缺少 --pyi：请给出 MSC Adams VSCode 扩展的 adamspy 目录\n"
              "（如 C:\\Users\\<you>\\.vscode\\extensions\\savvyanalyst.msc-adams-2.3.1\\resources\\adamspy）",
              file=sys.stderr)
        raise SystemExit(2)
    if args.doxygen is None or args.doxygen_car is None or args.car_package is None:
        print("缺少 Doxygen/安装目录：设置环境变量 ADAMS_HOME 指向 Adams 安装根目录，\n"
              "或用 --doxygen / --doxygen-car / --car-package 显式指定。", file=sys.stderr)
        raise SystemExit(2)
    records = parse_pyi(Path(args.pyi))
    pages = parse_doxygen(Path(args.doxygen))

    with_ref = 0
    for rec in records:
        if rec["kind"] == "class" and rec["name"] in pages:
            rec["doc_ref"] = pages[rec["name"]]
            with_ref += 1
    # Doxygen 有而 stub 没有的类(2024_1 文档里有、stub 没覆盖)
    known = {r["name"] for r in records if r["kind"] == "class"}
    for name, page in sorted(pages.items()):
        if name not in known:
            records.append({
                "module": "", "name": name, "kind": "class",
                "qualified": name, "signature": None, "brief": None,
                "doc_ref": page,
            })

    # Car Python API(msc.ADAMS.acar.*):签名/docstring 来自包内 .py 源码;
    # 类页面 URL 来自 Car 的 Doxygen 帮助。源码没有的类(仅 .pyc)再补页面条目。
    car_pages = parse_doxygen(Path(args.doxygen_car))
    car_records = parse_car_package(Path(args.car_package))
    car_source_classes = {r["name"] for r in car_records if r["kind"] == "class"}
    car_classes = 0
    for rec in car_records:
        if rec["kind"] == "class" and rec["name"] in car_pages:
            rec["doc_ref"] = car_pages[rec["name"]]
    for name, page in sorted(car_pages.items()):
        if not page.startswith("class_"):
            continue  # 跳过介绍页/工具页/命名空间等元信息条目
        if name in car_source_classes:
            continue
        module = CAR_MODULES.get(name)
        car_records.append({
            "module": module, "name": name, "kind": "class",
            "qualified": f"{module}.{name}" if module else name,
            "signature": None, "brief": None,
            "doc_ref": page, "product": "car",
        })
        car_classes += 1
    records.extend(car_records)

    # 会话内导出的 .pyc-only 模块(utils / fmu_export / adams_car_api):
    # dump 文件存在就合并,不存在则跳过(等用户真机跑一次 dump_car_api_in_session.py)。
    # 去重规则:源码已解析出签名的 Car 类/函数跳过(源码更权威);
    # dump 只补源码没有的(如 ExportFMU、leaf_info),或富化 doxygen-only 骨架。
    car_dump_path = Path(os.path.expandvars(args.car_dump))
    car_dump_records = 0
    if car_dump_path.is_file():
        dump = json.loads(car_dump_path.read_text(encoding="utf-8"))
        for mod_name, entries in dump.get("modules", {}).items():
            for name, rec in entries.items():
                kind = rec["kind"]
                if kind == "class":
                    car_classes_all = [r for r in records if r["kind"] == "class"
                                       and r["name"] == name and r.get("product") == "car"]
                    if any(r.get("signature") for r in car_classes_all):
                        continue  # 源码已有签名,跳过 dump 版本
                    if car_classes_all:
                        target = car_classes_all[0]  # doxygen-only 骨架,用 dump 富化
                        target["signature"] = rec.get("signature")
                        if rec.get("doc"):
                            target["doc"] = rec["doc"]
                            target["brief"] = rec["doc"].splitlines()[0][:140]
                    else:
                        base = {
                            "module": mod_name, "name": name, "kind": kind,
                            "qualified": f"{mod_name}.{name}",
                            "signature": rec.get("signature"),
                            "brief": (rec.get("doc") or "").splitlines()[0][:140]
                                     if rec.get("doc") else None,
                            "product": "car",
                        }
                        if rec.get("doc"):
                            base["doc"] = rec["doc"]
                        records.append(base)
                        car_dump_records += 1
                    for mname, mrec in (rec.get("methods") or {}).items():
                        records.append({
                            "module": mod_name, "name": mname, "kind": "method",
                            "qualified": f"{mod_name}.{name}.{mname}",
                            "signature": mrec.get("signature"),
                            "brief": (mrec.get("doc") or "").splitlines()[0][:140]
                                     if mrec.get("doc") else None,
                            "product": "car",
                            **({"doc": mrec["doc"]} if mrec.get("doc") else {}),
                        })
                        car_dump_records += 1
                else:
                    if any(r["name"] == name and r["kind"] == "function"
                           and r.get("product") == "car" for r in records):
                        continue  # 源码已有同名函数
                    base = {
                        "module": mod_name, "name": name, "kind": kind,
                        "qualified": f"{mod_name}.{name}",
                        "signature": rec.get("signature"),
                        "brief": (rec.get("doc") or "").splitlines()[0][:140]
                                 if rec.get("doc") else None,
                        "product": "car",
                    }
                    if rec.get("doc"):
                        base["doc"] = rec["doc"]
                    records.append(base)
                    car_dump_records += 1
        print(f"car dump 合并: {car_dump_records} 条 ({car_dump_path})")

    stats = {
        "modules": len({r["module"] for r in records if r["module"]}),
        "classes": sum(1 for r in records if r["kind"] == "class"),
        "functions": sum(1 for r in records if r["kind"] == "function"),
        "methods": sum(1 for r in records if r["kind"] == "method"),
        "with_doc": sum(1 for r in records if r.get("doc")),
        "with_doc_ref": with_ref,
        "doxygen_pages": len(pages),
        "car_classes": sum(1 for r in car_records if r["kind"] == "class"),
        "car_functions": sum(1 for r in car_records if r["kind"] == "function"),
        "car_methods": sum(1 for r in car_records if r["kind"] == "method"),
    }
    out = {
        "name": "adamspy_api",
        "note": "Adams Python 接口索引,两个产品:View 侧 Adamspy(签名/简介来自 .pyi "
                "类型存根,手维护、目标 2023.1 接口,版本差异按事实 #172 视为基本一致)"
                "与 Car 侧 msc.ADAMS.acar.*(签名/docstring 来自包内 .py 源码;仅 .pyc "
                "的模块如 utils/fmu_export 暂缺签名)。doc_ref 指向 2024_1 安装目录 "
                "Doxygen 帮助的类页面。",
        "generated_by": "tools/extract_python_api.py",
        "count": len(records),
        "stats": stats,
        "sources": [
            {"kind": "pyi_stubs", "dir": str(args.pyi),
             "note": "savvyanalyst.msc-adams VSCode 扩展 2.3.1 自带,手维护"},
            {"kind": "doxygen_help", "dir": str(args.doxygen),
             "note": "Adams 2024_1 安装目录 adamspy/help,search 索引仅含类页面"},
            {"kind": "car_package_source", "dir": str(args.car_package),
             "note": "2024_1 内嵌 Python site-packages 的 msc.ADAMS.acar .py 源码"},
            {"kind": "doxygen_help_car", "dir": str(args.doxygen_car),
             "note": "Adams 2024_1 安装目录 acar/python_api/help,search 索引仅含类页面"},
        ],
        "api": records,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"records={len(records)} stats={json.dumps(stats, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
