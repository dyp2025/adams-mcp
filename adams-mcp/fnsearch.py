#!/usr/bin/env python3
"""Function search: map intent to Adams design-time functions.
函数检索：把自然语言意图映射到 Adams 设计时函数词表。

与 cmdsearch 同一套设计：只在函数名/格式/说明/参数/示例上匹配，不做语义
生成；查询必须是英文术语（中文查询返回明确提示，翻译交给调用方）。返回帮助原文的函数定义。

用法：
    python fnsearch.py "change working directory"
"""

from __future__ import annotations

import json
import re

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FN_KB = ROOT / "knowledge" / "adams_fn.json"


def search(query: str, limit: int = 5) -> dict:
    # 函数库未生成时返回空结果 + 明确提示（首次安装是正常状态，不抛异常）。
    if not FN_KB.is_file():
        return {"ok": True, "code": "KB_NOT_BUILT", "count": 0, "results": [],
                "note": ("函数库未生成（knowledge/adams_fn.json 不存在）。"
                         "先按 README「3.3 生成知识库」生成。")}
    try:
        data = json.loads(FN_KB.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"ok": True, "code": "KB_NOT_BUILT", "count": 0, "results": [],
                "note": "函数库读不了（文件损坏？）。重新生成后重试。"}
    functions: list[dict] = data.get("functions", [])

    if CJK_RE.search(query):
        return {"ok": False, "code": "ZH_QUERY_NOT_SUPPORTED",
                "message": "查询需用英文函数名/术语；中文查询请先翻译，本工具不做翻译。",
                "count": 0, "results": []}
    words = [w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", query)]
    query_lower = query.lower()

    def haystack(fn: dict) -> str:
        parts = [
            fn.get("name") or "",
            fn.get("format") or "",
            fn.get("description") or "",
            fn.get("brief") or "",
            fn.get("example") or "",
            " ".join(a.get("name", "") + " " + a.get("description", "")
                     for a in fn.get("args", [])),
        ]
        return " ".join(parts).lower()

    def score(fn: dict) -> int:
        text = haystack(fn)
        name = (fn.get("name") or "").lower()
        s = 0
        if name in query_lower:
            s += 100
        if query_lower in text:
            s += 30
        for w in words:
            if w == name:
                s += 60  # 词与函数名完全相等：意图最可能是它
            elif w in name:
                s += 20
            elif w in text:
                s += 4
        return s

    exact = [f for f in functions if (f.get("name") or "").lower() in query_lower]
    partial = [f for f in functions
               if f not in exact and score(f) > 0]
    partial.sort(key=score, reverse=True)

    picked = (exact + partial)[:limit]
    results = [
        {
            "name": f["name"],
            "format": f.get("format"),
            "category": f.get("category"),
            "brief": f.get("brief"),
            "description": (f.get("description") or "")[:300],
            "args": f.get("args") or [],
            "example": f.get("example"),
            "source": f.get("source"),
        }
        for f in picked
    ]
    payload = {
        "query": query,
        "count": len(exact),
        "matched_partial": len(partial),
        "returned": len(results),
        "results": results,
    }
    if not results:
        payload["note"] = (
            "函数词表无命中。函数层覆盖设计时表达式（数学/矩阵/字符串/数据库/"
            "运行时/系统/位置方向）；也可能是命令层或 Python API——分别用 "
            "adams_search_commands / adams_search_python_api 查。禁止凭记忆拼写。"
        )
    return payload


if __name__ == "__main__":
    q = sys.argv[1] if len(sys.argv) > 1 else "改变工作目录"
    import io
    out = search(q, limit=5)
    print(json.dumps(out, ensure_ascii=False, indent=1))
