#!/usr/bin/env python3
"""regressions for command-search noise () and result-API docs ()."""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import cmdsearch  # noqa: E402
import kbload  # noqa: E402
import pysearch  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def names(query: str, limit: int = 6) -> list[str]:
    return [r["command"] for r in cmdsearch.search(query, limit=limit).get("results", [])]


def main() -> int:
    if kbload.kb_missing():
        # 本套件是知识库时代的功能回归（检索/校验/前置门禁）：
        # CI（无 Adams）无词表时整体 SKIP；本机先按 README「3.3」生成再跑。
        print("SKIP 全部（知识库未生成：knowledge/adams_cmd.json 不存在。")
        print("CI 无 Adams 属正常；本机开发先按 README「3.3 生成知识库」再跑。）")
        return 0

    print("== working-directory queries must not return generic noise ==")
    for q in ["set working directory", "change working directory", "working directory"]:
        got = names(q)
        check(f"{q!r} returns Select Directory", any("Select Directory" in n for n in got), str(got))
        forbidden = {"simulation set", "double_lane_change", "Working Grid..."}
        check(f"{q!r} no generic noise",
              not any(n in forbidden or "double_lane_change" in n.lower() for n in got), str(got))

    print("\n== broad variable query ranks the real variable set command first ==")
    got = names("variable set create variable")
    check("first is variable set", bool(got) and got[0] == "variable set", str(got[:3]))
    check("no amachinery gear noise in top 6",
          not any("amachinery gear create" in n for n in got), str(got[:6]))
    got2 = names("variable set variable_name integer_value")
    check("specific variable query still finds variable set", bool(got2) and got2[0] == "variable set",
          str(got2[:3]))

    print("\n== original good hits remain ==")
    check("CHDIR query still finds Select Directory",
          any("Select Directory" in n for n in names("CHDIR", 5)), str(names("CHDIR", 5)))
    got3 = names("acar analysis full_vehicle step_steer submit", 6)
    check("exact step_steer command remains first",
          bool(got3) and got3[0] == "acar analysis full_vehicle step_steer submit", str(got3[:3]))
    got4 = names("acar analysis full_vehicle impulse_steer submit", 8)
    check("impulse_steer notes query still finds target",
          "acar analysis full_vehicle impulse_steer submit" in got4, str(got4[:3]))
    got5 = names("xy_plots template create curve create")
    check("xy_plots partial returns the two useful commands",
          any("xy_plots template create" in n for n in got5)
          and any("xy_plots curve create" in n for n in got5), str(got5))

    print("\n== ResultComponent API hint + results card ==")
    r = pysearch.search("ResultComponent values", limit=6)
    hit = next((x for x in r.get("results", []) if x.get("qualified") == "Analysis.ResultComponent"), None)
    check("API search returns ResultComponent", hit is not None)
    check("brief explains .values not direct iteration",
          hit is not None and ".values" in (hit.get("brief") or "")
          and "float" in (hit.get("brief") or ""), str(hit.get("brief"))[:140] if hit else "")

    card = Path(r"E:\adams_skill\skills\adams-python-api\references\results-card.md")
    if card.is_file():
        text = card.read_text(encoding="utf-8")
        check("results-card documents ResultComponent.values", ".values" in text and "ResultComponent" in text)
        check("results-card documents db_children second arg", 'db_children' in text and '"all"' in text)
    else:
        print("SKIP  adams_skill not installed at expected path")

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
