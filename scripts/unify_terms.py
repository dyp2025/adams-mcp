# -*- coding: utf-8 -*-
"""Unify terminology across the ZH translation tree.

- elicitation: 引导 -> 征询 (only the protocol term; generic verb "引导" kept)
- deprecated: 已废弃/废弃窗口/废弃策略/软废弃 -> 已弃用/弃用窗口/弃用策略/软弃用
- era (protocol): 时代 -> 纪元
Rules are ordered longest-first; afterwards leftover occurrences are printed for review.
"""
import os

ZH = r"e:\adams_mcp\docs\mcp-2026-07-28_zh"

ELICIT_RULES = [
    ("URL 模式引导请求", "URL 模式征询请求"),
    ("表单模式引导请求", "表单模式征询请求"),
    ("URL 模式引导", "URL 模式征询"),
    ("表单模式引导", "表单模式征询"),
    ("URL 引导请求", "URL 征询请求"),
    ("URL 引导模式", "URL 征询模式"),
    ("引导请求", "征询请求"),
    ("引导响应", "征询响应"),
    ("引导界面", "征询界面"),
    ("引导 URL", "征询 URL"),
    ("引导的模式", "征询的模式"),
    ("引导的类型", "征询的类型"),
    ("呈现引导", "呈现征询"),
    ("支持引导的客户端", "支持征询的客户端"),
    ("实现引导的服务器", "实现征询的服务器"),
    ("说明引导的潜在用途", "说明征询的潜在用途"),
    ("MCP 中的引导", "MCP 中的征询"),
    ("引导支持两种模式", "征询支持两种模式"),
    ("引导不要求服务器维护用户状态", "征询不要求服务器维护用户状态"),
    ("请求引导的 MCP 服务器", "请求征询的 MCP 服务器"),
    ("拒绝或取消引导", "拒绝或取消征询"),
    ("生成引导的用户", "生成征询的用户"),
    ("生成 URL 模式征询", "生成 URL 模式征询"),  # no-op guard, idempotent
    ("确认引导用户与会话用户一致", "确认征询用户与会话用户一致"),
    ("# 引导\n", "# 征询\n"),
]

DEPRECATED_RULES = [
    ("已废弃特性登记表", "已弃用特性登记表"),
    ("已废弃（Deprecated）", "已弃用（Deprecated）"),
    ("已废弃特性", "已弃用特性"),
    ("已废弃", "已弃用"),
    ("废弃窗口", "弃用窗口"),
    ("废弃策略", "弃用策略"),
    ("软废弃", "软弃用"),
]

ERA_RULES = [
    ("双时代", "双纪元"),
    ("时代判断", "纪元判断"),
    ("时代模型", "纪元模型"),
    ("两个时代", "两个纪元"),
    ("服务器的时代", "服务器的纪元"),
    ("服务器时代", "服务器纪元"),
    ("哪个时代", "哪个纪元"),
    ("时代含义不明", "纪元含义不明"),
    ("判断对方的时代", "判断对方的纪元"),
]


def apply_rules(text, rules):
    for old, new in rules:
        text = text.replace(old, new)
    return text


def process(rel, rules, leftover_pattern):
    fp = os.path.join(ZH, rel)
    text = open(fp, encoding="utf-8").read()
    new = apply_rules(text, rules)
    open(fp, "w", encoding="utf-8", newline="\n").write(new)
    print("== " + rel)
    for m in leftover_pattern.finditer(new):
        line = new.count("\n", 0, m.start()) + 1
        print("   LEFT", line, m.group(0)[:60])


import re

files = {
    r"specification\client\elicitation.md": (ELICIT_RULES, re.compile("引导")),
    r"specification\changelog.md": (DEPRECATED_RULES, re.compile("废弃")),
    r"specification\deprecated.md": (DEPRECATED_RULES, re.compile("废弃")),
    r"specification\architecture\index.md": (DEPRECATED_RULES, re.compile("废弃")),
    r"specification\server\utilities\logging.md": (DEPRECATED_RULES, re.compile("废弃")),
    r"README.md": (DEPRECATED_RULES, re.compile("废弃")),
    r"specification\basic\versioning.md": (ERA_RULES, re.compile("时代")),
    r"specification\basic\transports\stdio.md": (ERA_RULES, re.compile("时代")),
    r"specification\basic\transports\streamable-http.md": (ERA_RULES, re.compile("时代")),
    r"specification\basic\transports\index.md": (ERA_RULES, re.compile("时代")),
}

for rel, (rules, leftover) in files.items():
    process(rel, rules, leftover)
