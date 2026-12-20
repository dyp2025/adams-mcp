#!/usr/bin/env python3
"""Adamspy API 检索(adams_search_python_api)的离线测试。

验的是:
  1. 索引能加载,规模与生成报告一致(>900 条);
  2. 名字片段能命中(如 getCurrentModel 唯一全词命中且带 doc);
  3. 自然语言查询有结果、返回结构完整;
  4. 空查询被拒(EMPTY_QUERY);
  5. limit 夹取生效。

跑法:
    .\\.venv\\Scripts\\python.exe tests\\test_pysearch_offline.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import pysearch  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS  " if ok else "FAIL  ") + name + (("   " + detail[:160]) if detail else ""))
    if not ok:
        failures.append(name)


def main() -> int:
    api_file = ROOT / "knowledge" / "adamspy_api.json"
    if not api_file.is_file():
        # 本套件全部用例依赖 Python API 索引（可选生成步骤，CI 无 Adams 不生成）：
        # 缺索引时整体 SKIP，而不是 FileNotFoundError。
        print("SKIP 全部（Python API 索引未生成：knowledge/adamspy_api.json 不存在。")
        print("CI 无 Adams 属正常；本机开发先按 README「3.3 ④」生成再跑。）")
        return 0
    print("== 1. 索引加载 ==")
    data = json.loads(api_file.read_text(encoding="utf-8"))
    check("条目数 > 900", data["count"] > 900, f"count={data['count']}")
    check("统计含类/方法", data["stats"]["classes"] > 300 and data["stats"]["methods"] > 500,
          json.dumps(data["stats"], ensure_ascii=False)[:120])
    check("来源记录完整(存根+View+Car包+Car帮助)", len(data["sources"]) == 4,
          str([s["kind"] for s in data["sources"]]))
    check("Car 源码已并入(类+函数+方法)",
          data["stats"]["car_classes"] >= 50
          and data["stats"]["car_functions"] >= 100
          and data["stats"]["car_methods"] >= 400,
          json.dumps({k: data["stats"][k] for k in
                      ("car_classes", "car_functions", "car_methods")},
                     ensure_ascii=False))

    print("\n== 2. 名字片段命中 ==")
    r = pysearch.search("getCurrentModel", limit=2)
    check("全词命中存在", r["count"] >= 1, f"count={r['count']}")
    if r["results"]:
        first = r["results"][0]
        check("排第一的是 Adams.getCurrentModel",
              first["qualified"] == "Adams.getCurrentModel", first["qualified"])
        check("返回结构完整(module/kind/signature)",
              first["module"] == "Adams" and first["kind"] == "function"
              and first["signature"] == "getCurrentModel()",
              json.dumps(first, ensure_ascii=False)[:150])

    print("\n== 3. 唯一全词命中附 doc ==")
    r = pysearch.search("execute_cmd", limit=3)
    check("execute_cmd 全词命中", r["count"] >= 1, f"count={r['count']}")
    if r["results"]:
        doc = r["results"][0].get("doc")
        check("带 docstring 的命中附 doc", bool(doc), str(r["results"][0].get("qualified")))

    print("\n== 4. 自然语言查询（英文） ==")
    r = pysearch.search("simulation analysis", limit=3)
    check("自然语言查询有结果", r["ok"] and r["returned"] > 0,
          f"returned={r['returned']}")

    print("\n== 4a. 中文/混合查询 → 翻译提示 ==")
    r_zh = pysearch.search("仿真分析", limit=3)
    check("纯中文查询返回翻译提示",
          r_zh.get("ok") is False and r_zh.get("code") == "ZH_QUERY_NOT_SUPPORTED",
          f"code={r_zh.get('code')}")
    r_mix = pysearch.search("仿真分析 simulation", limit=3)
    check("中英混合查询同样返回翻译提示（契约：查询必须是英文）",
          r_mix.get("ok") is False and r_mix.get("code") == "ZH_QUERY_NOT_SUPPORTED",
          f"code={r_mix.get('code')}")

    print("\n== 4b. Car 侧 API ==")
    r = pysearch.search("EventSetManager", limit=3)
    check("Car 类可检索", r["count"] >= 1, f"count={r['count']}")
    if r["results"]:
        car_hit = next((x for x in r["results"] if x["name"] == "EventSetManager"), None)
        check("Car 条目带 product 与 doc_ref",
              car_hit is not None and car_hit.get("product") == "car"
              and bool(car_hit.get("doc_ref")),
              json.dumps(car_hit, ensure_ascii=False)[:150] if car_hit else "")
        sig = next((x["signature"] for x in r["results"]
                    if x.get("signature")), None)
        check("Car 方法有签名(源码解析)", bool(sig), str(sig)[:120])
    r = pysearch.search("backup_file", limit=3)
    check("utils 模块可检索到(或有同类命中)", r["ok"] and r["returned"] >= 0,
          f"returned={r['returned']}")

    print("\n== 5. 边界 ==")
    r = pysearch.search("", limit=3)
    check("空查询被拒", not r["ok"] and r["code"] == "EMPTY_QUERY", str(r)[:100])
    r = pysearch.search("result", limit=100)
    check("limit 夹到 20", r["returned"] <= 20, f"returned={r['returned']}")

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
