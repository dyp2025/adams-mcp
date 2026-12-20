#!/usr/bin/env python3
"""Command search: map natural-language intent to knowledge-base commands.
命令检索：把自然语言意图映射到知识库里的命令。

设计取舍：
  * 检索只在**关键字、参数名、示例**上匹配——不做语义理解，也不生成命令；
  * 查询必须是英文（Adams 术语）；中文查询返回明确提示，翻译是调用方的
    职责——检索不做语义理解也不做翻译，写错查询最多是“查不到”，
    不会给出错误命令；
  * 返回的是**该版本的原始写法 + 示例**，让模型自己拼。

用法：
    python cmdsearch.py "create rigid body"
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import kbload

ROOT = Path(__file__).resolve().parent
KNOWLEDGE_DIR = ROOT / "knowledge"
# 一份命令库：View 核心命令来自帮助，Car 与插件命令来自会话里导出的宏。
COMMAND_KB = KNOWLEDGE_DIR / "adams_cmd.json"
DEFAULT_KB = COMMAND_KB  # 兼容旧调用

# 中文 → 英文提示词。覆盖建模/仿真/输出里的常见名词与动词。
# 注意：这是**检索辅助**，不参与任何校验判断。


# 搜索时给不同来源的权重：命令关键字 > 参数名 > 示例
W_KEYWORD = 10
W_PARAM = 4
W_EXAMPLE = 1
W_PHRASE = 15

# Very common action words are weak retrieval anchors.  They still contribute
# to score, but must not make an unrelated command "matched" or count as the
# only evidence for a partial result.  Example: "set working directory" used
# to return `simulation set` only because of the generic word "set".
CJK_RE = re.compile(r"[\u4e00-\u9fff]")

GENERIC_QUERY_TERMS = frozenset({
    "a", "an", "the", "to", "of", "for", "with", "from", "in", "on", "by", "and", "or",
    "set", "create", "new", "make", "get", "add", "change", "modify", "update",
    "working", "current",
})


def _menu_records() -> list[dict]:
    """GUI 菜单项 → 检索记录（gui_menus.json，tools/export_gui_menus.py 产出）。

    菜单项不是命令语言命令（帮助里没有），agent 查"Select Directory"必零命中。
    记录形态：keywords=菜单 label 文本、example=底层 commands 原文、
    source 用字面标记 "gui_menu"（present 里按字符串处理）。
    """
    path = KNOWLEDGE_DIR / "gui_menus.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    records = []
    for menu in data.get("menus", []):
        for it in menu.get("items", []):
            label = (it.get("label") or "").replace("&", "")
            label = re.sub(r"::.*$", "", label).strip()
            if not label:
                continue
            records.append({
                "keywords": label,
                "params": [],
                "example": (it.get("commands") or "")[:800],
                "source": "gui_menu",
                "menu_item": it.get("item"),
            })
    return records


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    for chunk in re.split(r"[^A-Za-z0-9_]+", text.lower()):
        out.extend(p for p in chunk.split("_") if p)
    return out


class SearchIndex:
    def __init__(self, records: list[dict]):
        self.records = records
        self._index = []
        for rec in records:
            keywords = rec["keywords"]
            if isinstance(keywords, str):
                keywords = [keywords]  # 菜单记录：label 文本
            self._index.append({
                "rec": rec,
                "keyword_tokens": set(tokenize(" ".join(keywords))),
                "param_tokens": {t for p in rec["params"] for t in tokenize(p["name"])},
                "example_tokens": set(tokenize(rec.get("example") or "")),
                "phrase": " ".join(keywords).lower(),
            })

    @classmethod
    def load(cls, path: Path | str | None = None) -> "SearchIndex":
        """加载命令表 + GUI 菜单映射。path 为空时用合并后的命令库
        （原生 + 用户层叠加）+ gui_menus.json 的菜单项。"""
        if path is None:
            records = kbload.merged_commands()
            records = records + _menu_records()
        else:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            records = data["commands"]
        return cls(records)

    def search(self, query: str, limit: int = 5) -> dict:
        if CJK_RE.search(query):
            return {"ok": False, "code": "ZH_QUERY_NOT_SUPPORTED",
                    "message": "查询需用英文 Adams 术语；中文查询请先翻译成英文"
                               "（如「平行轮跳」→ parallel wheel travel），"
                               "翻译是调用方的职责，本工具不做翻译。",
                    "count": 0, "results": []}
        tokens = tokenize(query)
        tokens = [t for t in tokens if len(t) >= 2]
        # duplicate words in a natural-language query shouldn't let one weak
        # keyword count twice; judge coverage by unique tokens.
        tokens = list(dict.fromkeys(tokens))
        phrase = " ".join(tokens)
        if not tokens:
            return {"ok": False, "code": "EMPTY_QUERY",
                    "message": "查询为空", "count": 0, "results": []}

        significant = [t for t in tokens if t not in GENERIC_QUERY_TERMS]
        if not significant:                 # a one/two-word generic query
            significant = tokens
        multi_token = len(tokens) > 1
        scored = []
        for entry in self._index:
            score = 0
            for token in tokens:
                if token in entry["keyword_tokens"]:
                    score += W_KEYWORD
                elif token in entry["param_tokens"]:
                    score += W_PARAM
                elif token in entry["example_tokens"]:
                    score += W_EXAMPLE
            matched_sig = 0
            keyword_sig = 0
            for token in significant:
                if token in entry["keyword_tokens"]:
                    matched_sig += 1
                    keyword_sig += 1
                elif token in entry["param_tokens"]:
                    matched_sig += 1
                elif token in entry["example_tokens"]:
                    matched_sig += 1
            if phrase and phrase in entry["phrase"]:
                score += W_PHRASE
            # Reverse phrase match: the command path is a leading portion of
            # the query, e.g. query "variable set create variable" -> command
            # "variable set".  This keeps real commands above coincidental
            # param/example word matches.
            ep = entry["phrase"].strip()
            if ep and (" " + ep + " ") in (" " + phrase + " "):
                score += W_PHRASE
            # Multi-word queries need at least one significant hit in the
            # command KEYWORDS.  A match found only in params/examples (or only
            # on generic words like set/create) is not an actionable result.
            if not matched_sig or (multi_token and not keyword_sig):
                continue
            # All non-generic intent words have to be represented somewhere.
            complete = matched_sig == len(significant)
            coverage = matched_sig / len(significant)
            if score:
                scored.append({
                    "complete": complete,
                    "coverage": coverage,
                    "score": score,
                    "keyword_len": len(entry["rec"].get("keywords") or ""),
                    "rec": entry["rec"],
                })

        # Strong keyword coverage first; generic word collisions no longer
        # dominate the ranking.
        scored.sort(key=lambda x: (
            not x["complete"], -x["coverage"], -x["score"],
            x["keyword_len"], str(x["rec"].get("keywords", ""))
        ))
        complete = [item for item in scored if item["complete"]]
        partial = [item for item in scored if not item["complete"]]
        partial_only = not complete
        if partial_only:
            # Restrict to results anchored by a real keyword hit; return at
            # most two and explicitly mark them as non-complete matches.
            picked = partial[:2]
        else:
            picked = (complete + partial)[:limit]
        results = [self.present(item["rec"]) for item in picked]
        return {
            "ok": True,
            "count": len(complete),
            "matched_partial": len(partial),
            "returned": len(results),
            "query": query,
            "results": results,
            "partial_only": partial_only or None,
            "hint": (None if results else
                     "没有匹配到命令。换个说法，或直接给关键字（如 part create rigid_body）。"),
        }

    @staticmethod
    def present(rec: dict, max_params: int = 40) -> dict:
        params = []
        for p in rec["params"][:max_params]:
            item = {"name": p["name"], "kind": p["kind"]}
            if p.get("options"):
                item["options"] = p["options"]
            if p.get("default"):
                item["default"] = p["default"]
            if p["kind"] == "unknown":
                item["raw"] = p.get("raw") or p.get("type_raw")
            params.append(item)
        source = rec.get("source") or {}
        if isinstance(source, str):
            # 菜单记录：source 是字面标记（"gui_menu"）
            origin = source
        else:
            # View 的记录指向帮助页；Car 的记录指向导出它的宏
            origin = source.get("page") or (rec.get("macros") or [None])[0] or source.get("kind")
        keywords = rec["keywords"]
        if isinstance(keywords, str):
            keywords = [keywords]
        out = {
            "command": " ".join(keywords),
            "params": params,
            "example": (rec.get("example") or "")[:600] or None,
            "source": origin,
        }
        if rec.get("menu_item"):
            out["menu_item"] = rec["menu_item"]
            out["note"] = "GUI 菜单项（非命令语言命令）——底层实现见 example 的 commands"
        # 语义提示（如"悬架级分析只能用在子系统上"），来自 overrides.json 的 notes
        if rec.get("notes"):
            out["notes"] = rec["notes"]
        if len(rec["params"]) > max_params:
            out["params_truncated"] = True
        return out


_INDEX: SearchIndex | None = None
_INDEX_STATE: tuple[float, float] | None = None


def search(query: str, limit: int = 5) -> dict:
    """对外入口：索引只建一次（约 50 ms）；词表文件 mtime 变化才重建——
    导入新宏后不用重启客户端，下次查询即生效。"""
    global _INDEX, _INDEX_STATE
    state = kbload.kb_state()
    if _INDEX is None or state != _INDEX_STATE:
        _INDEX = SearchIndex.load()
        _INDEX_STATE = state
    return _INDEX.search(query, limit=limit)


def main(argv: list[str]) -> int:
    if not argv:
        print("用法: cmdsearch.py <查询>  [条数]")
        return 2
    limit = int(argv[1]) if len(argv) > 1 else 5
    print(json.dumps(search(argv[0], limit=limit), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
