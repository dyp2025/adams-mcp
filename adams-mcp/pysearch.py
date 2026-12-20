# -*- coding: utf-8 -*-
"""Adamspy API search (behind adams_search_python_api).
Adamspy API 检索(adams_search_python_api 的背后)。

索引数据:knowledge/adamspy_api.json(tools/extract_python_api.py 生成)。
检索逻辑与 cmdsearch 同构:分词打分、全词命中优先、轻量返回;
查询恰好唯一命中的条目时,附带完整 docstring。
"""
from __future__ import annotations

import json
import re

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
API_FILE = HERE / "knowledge" / "adamspy_api.json"

W_NAME = 8
W_MODULE = 3
W_BRIEF = 1
W_PHRASE = 6

SPLIT_RE = re.compile(r"[a-z0-9]+|[A-Z][a-z0-9]*")


def tokenize(text: str) -> list[str]:
    """'Adams.getCurrentModel' -> ['adams','get','current','model']"""
    tokens: list[str] = []
    for part in re.split(r"[._\s]+", text):
        tokens.extend(t.lower() for t in SPLIT_RE.findall(part))
    return tokens


class SearchIndex:
    def __init__(self, records: list[dict]):
        self.records = records
        self._index = []
        for rec in records:
            name_tokens = set(tokenize(rec["name"]))
            self._index.append({
                "rec": rec,
                "name_tokens": name_tokens,
                "module_tokens": set(tokenize(rec["module"] or "")),
                "brief_tokens": set(tokenize(rec.get("brief") or "")),
                "phrase": rec["qualified"].lower(),
            })

    @classmethod
    def load(cls) -> "SearchIndex":
        data = json.loads(API_FILE.read_text(encoding="utf-8"))
        return cls(data["api"])

    def search(self, query: str, limit: int = 5) -> dict:
        if CJK_RE.search(query):
            return {"ok": False, "code": "ZH_QUERY_NOT_SUPPORTED",
                    "message": "查询需用英文 API 名/术语；中文查询请先翻译，"
                               "本工具不做翻译。", "count": 0, "results": []}
        tokens = [t for t in tokenize(query) if len(t) >= 2]
        if not tokens:
            return {"ok": False, "code": "EMPTY_QUERY",
                    "message": "查询为空", "count": 0, "results": []}
        scored = []
        for entry in self._index:
            score = 0
            hits = 0
            for token in tokens:
                if token in entry["name_tokens"]:
                    score += W_NAME
                    hits += 1
                elif token in entry["module_tokens"]:
                    score += W_MODULE
                    hits += 1
                elif token in entry["brief_tokens"]:
                    score += W_BRIEF
                    hits += 1
            if score and all(t in entry["phrase"] for t in tokens):
                score += W_PHRASE
            if score:
                scored.append((hits == len(tokens), score, entry["rec"]))

        scored.sort(key=lambda x: (not x[0], -x[1], len(x[2]["qualified"])))
        complete = [s for s in scored if s[0]]
        partial = [s for s in scored if not s[0]]
        picked = (complete + partial)[:limit]
        # 有全词命中时,给排第一的那条附完整 docstring(≤2000 字符)
        results = [self.present(r[2], with_doc=(i == 0 and bool(complete)))
                   for i, r in enumerate(picked)]
        return {
            "ok": True,
            "count": len(complete),
            "matched_partial": len(partial),
            "returned": len(results),
            "query": query,
            "results": results,
            "hint": None if results else
                    "没有匹配到 API。换个说法,或直接给类/函数名片段"
                    "(如 results get_result)。",
        }

    @staticmethod
    def present(rec: dict, with_doc: bool = False) -> dict:
        out = {
            "name": rec["name"],
            "qualified": rec["qualified"],
            "module": rec["module"] or None,
            "kind": rec["kind"],
            "signature": rec.get("signature"),
            "brief": rec.get("brief"),
            "doc_ref": rec.get("doc_ref"),
        }
        if rec.get("product"):
            out["product"] = rec["product"]
        if with_doc and rec.get("doc"):
            out["doc"] = rec["doc"][:2000]
        return out


_INDEX: SearchIndex | None = None
_INDEX_MTIME: float | None = None


def search(query: str, limit: int = 5) -> dict:
    """对外入口:索引只建一次;词表文件变化才重建。limit 夹到 [1, 20]。"""
    global _INDEX, _INDEX_MTIME
    # Python API 索引未生成时返回空结果 + 明确提示（该库为可选步骤）。
    if not API_FILE.is_file():
        return {"ok": True, "code": "KB_NOT_BUILT", "count": 0, "results": [],
                "note": ("Python API 索引未生成（knowledge/adamspy_api.json 不存在）。"
                         "可选步骤：设 ADAMS_HOME 后运行 tools/extract_python_api.py。")}
    mtime = API_FILE.stat().st_mtime
    if _INDEX is None or mtime != _INDEX_MTIME:
        _INDEX = SearchIndex.load()
        _INDEX_MTIME = mtime
    return _INDEX.search(query, limit=min(max(limit, 1), 20))


def main(argv: list[str]) -> int:
    if not argv:
        print("用法: pysearch.py <查询>  [条数]")
        return 2
    limit = int(argv[1]) if len(argv) > 1 else 5
    print(json.dumps(search(argv[0], limit=limit), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
