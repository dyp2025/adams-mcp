# -*- coding: utf-8 -*-
"""Fix cross-file anchors in the ZH translation tree.

For every relative link with an #anchor, if the anchor no longer resolves
against the ZH target file's headings, map it via the EN source tree
(heading order is preserved 1:1 between EN and ZH) and rewrite the anchor
to the ZH heading's slug.
"""
import os
import re

EN = r"e:\adams_mcp\docs\mcp-2026-07-28"
ZH = r"e:\adams_mcp\docs\mcp-2026-07-28_zh"


def slugify(text):
    # strip inline md markers first (keep underscores: part of identifiers like _meta)
    t = re.sub(r"[`*]", "", text).strip()
    t = t.lower()
    t = re.sub(r"[^\w\u4e00-\u9fff\-\s]", "", t, flags=re.UNICODE)
    t = re.sub(r"\s+", "-", t)
    t = re.sub(r"-+", "-", t)
    return t.strip("-")


# fallback: stale ZH slugs from terminology renames -> new slugs (ordered, longest first)
FALLBACK_RULES = [
    ("url-模式引导请求", "url-模式征询请求"),
    ("表单模式引导请求", "表单模式征询请求"),
    ("url-模式引导", "url-模式征询"),
    ("表单模式引导", "表单模式征询"),
    ("引导请求", "征询请求"),
    ("引导响应", "征询响应"),
    ("引导", "征询"),
    ("已废弃特性登记表", "已弃用特性登记表"),
    ("已废弃特性", "已弃用特性"),
    ("已废弃", "已弃用"),
    ("双时代", "双纪元"),
    ("时代判断", "纪元判断"),
    ("时代模型", "纪元模型"),
    ("两个时代", "两个纪元"),
    ("服务器的时代", "服务器的纪元"),
    ("服务器时代", "服务器纪元"),
    ("时代", "纪元"),
]


def transform_slug(a):
    for old, new in FALLBACK_RULES:
        a = a.replace(old, new)
    return a


def headings(path):
    out = []
    for line in open(path, encoding="utf-8"):
        m = re.match(r"^(#{1,6})\s+(.*?)\s*$", line)
        if m:
            out.append(slugify(m.group(2)))
    return out


# slug -> first index, per file (both trees; positions must align)
en_head = {}
zh_head = {}
for root, _, files in os.walk(ZH):
    for f in files:
        if not f.endswith(".md"):
            continue
        rel = os.path.relpath(os.path.join(root, f), ZH).replace("\\", "/")
        en_path = os.path.join(EN, rel)
        if not os.path.exists(en_path):
            continue
        en_head[rel] = headings(en_path)
        zh_head[rel] = headings(os.path.join(root, f))

link_re = re.compile(r"(\[[^\]]*\]\()([^)\s]+?)(#[^)\s]*)?(\))")

fixed = 0
unresolved = []
checked = 0
for root, _, files in os.walk(ZH):
    for f in files:
        if not f.endswith(".md"):
            continue
        fp = os.path.join(root, f)
        rel = os.path.relpath(fp, ZH).replace("\\", "/")
        text = open(fp, encoding="utf-8").read()
        changed = False

        def repl(m):
            global fixed, checked_count
            prefix, path, anchor, suffix = m.group(1), m.group(2), m.group(3), m.group(4)
            if not anchor:
                return m.group(0)
            if path.startswith(("http://", "https://", "#", "mailto:")):
                return m.group(0)
            # resolve target file
            target = os.path.normpath(os.path.join(os.path.dirname(rel), path.replace("/", os.sep)))
            if target.endswith(".md"):
                target = target[:-3]
            if target.startswith(".." + os.sep):
                # link outside the tree (e.g. ../mcp-2026-07-28/...) - skip
                return m.group(0)
            target = target.replace(os.sep, "/")
            tgt_en = target + ".md" if (target + ".md") in en_head else None
            if tgt_en is None and os.path.isdir(os.path.join(ZH, target)):
                tgt_en = target + "/index.md"
            if tgt_en is None or tgt_en not in en_head:
                return m.group(0)
            a = anchor[1:].lower()
            zhs = zh_head.get(tgt_en, [])
            if a in zhs:
                return m.group(0)  # already resolves
            ens = en_head[tgt_en]
            if a in ens:
                i = ens.index(a)
                if i < len(zhs):
                    checked_count += 1
                    fixed += 1
                    return prefix + path + "#" + zhs[i] + suffix
            # stale ZH slug from a terminology rename: transform and retry
            a2 = transform_slug(a)
            if a2 != a and a2 in zhs:
                checked_count += 1
                fixed += 1
                return prefix + path + "#" + a2 + suffix
            unresolved.append((rel, path + anchor))
            return m.group(0)

        checked_count = 0
        new_text = link_re.sub(repl, text)
        if new_text != text:
            open(fp, "w", encoding="utf-8", newline="\n").write(new_text)
        checked += checked_count

print("checked links:", checked)
print("fixed anchors:", fixed)
print("unresolved:", len(unresolved))
for u in unresolved:
    print("  UNRESOLVED", u)
