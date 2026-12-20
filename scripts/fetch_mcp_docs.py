# -*- coding: utf-8 -*-
"""Download modelcontextprotocol.io docs (version 2026-07-28) as markdown.

- Fetches raw markdown via Mintlify's .md view
- Dedupes section pages that redirect to their /index page
- Downloads images (mintcdn etc.) into assets/ and rewrites links to relative paths
- Rewrites internal links between downloaded pages to local relative paths
"""
import os
import re
import time
import hashlib
import urllib.request
import urllib.parse

BASE = "https://modelcontextprotocol.io"
VERSION = "2026-07-28"
WORK = r"e:\adams_mcp"
ROOT = os.path.join(WORK, "docs", "mcp-" + VERSION)
LIST_FILE = os.path.join(WORK, "temp", "mcp_union.txt")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}


def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read(), r.headers.get("Content-Type", "")


def site_to_local(site_path):
    """'/docs/2026-07-28/a/b' -> 'docs/a/b' (drops the version segment)."""
    parts = [p for p in site_path.strip("/").split("/") if p]
    return os.path.join(*([parts[0]] + parts[2:]))


def unescape_url(u):
    return u.replace("\\&", "&").replace("\\(", "(").replace("\\)", ")")


def main():
    os.makedirs(ROOT, exist_ok=True)

    # ---------- 1. download pages ----------
    pages = {}  # local_rel -> (site_path, bytes)
    for line in open(LIST_FILE, encoding="utf-8"):
        p = line.strip()
        if not p or p.startswith("#"):
            continue
        url = BASE + p + ".md"
        try:
            data, _ = fetch(url)
        except Exception as e:
            print("FAIL", p, "->", e)
            continue
        pages[site_to_local(p)] = (p, data)
        print("OK  ", p)
        time.sleep(0.15)

    # ---------- 2. dedupe (section URLs 301 to their index page) ----------
    byhash = {}
    for rel, (site, data) in pages.items():
        byhash.setdefault(hashlib.sha256(data).hexdigest(), []).append(rel)
    removed = set()
    for h, rels in byhash.items():
        if len(rels) > 1:
            rels.sort(key=len)  # keep the longest path (the .../index variant)
            for r in rels[:-1]:
                removed.add(r)
                print("DUP  drop", r)

    # ---------- 3. write markdown files ----------
    target_files = {}
    for rel, (site, data) in pages.items():
        if rel in removed:
            continue
        fp = os.path.join(ROOT, rel + ".md")
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        with open(fp, "wb") as f:
            f.write(data)
        target_files[rel] = fp

    # ---------- 4. download images ----------
    img_re = re.compile(r"!\[[^\]]*\]\((<[^>]+>|https?://[^)\s]+|[^)\s]+)\)")
    all_imgs = {}
    for rel, fp in target_files.items():
        text = open(fp, encoding="utf-8").read()
        for m in img_re.finditer(text):
            u = m.group(1)
            if u.startswith("<") and u.endswith(">"):
                u = u[1:-1]
            if u.startswith("//"):
                u = "https:" + u
            elif u.startswith("/"):
                u = BASE + u
            if u.startswith("http"):
                all_imgs[unescape_url(u)] = None

    asset_map = {}
    extmap = {"image/png": ".png", "image/jpeg": ".jpg", "image/svg+xml": ".svg",
              "image/gif": ".gif", "image/webp": ".webp", "image/x-icon": ".ico"}
    for u in sorted(all_imgs):
        try:
            data, ctype = fetch(u)
        except Exception as e:
            print("IMG FAIL", u, "->", e)
            continue
        if not ctype.startswith("image/"):
            print("IMG SKIP (not image)", u, ctype)
            continue
        parsed = urllib.parse.urlsplit(u)
        path = parsed.path.lstrip("/")
        if not os.path.splitext(path)[1]:
            path += extmap.get(ctype.split(";")[0], ".img")
        dest = os.path.join(ROOT, "assets", parsed.netloc, *path.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)
        asset_map[u] = dest
        print("IMG OK  ", u, "->", os.path.relpath(dest, ROOT))
        time.sleep(0.1)

    # ---------- 5. rewrite image links + internal links per file ----------
    link_re = re.compile(
        r"(\[[^\]]*\]\()(https?://modelcontextprotocol\.io/(?:docs|specification)/"
        + VERSION + r"/[^)\s#]*)(#[^)\s]*)?(\))"
    )
    for rel, fp in target_files.items():
        text = open(fp, encoding="utf-8").read()
        base_dir = os.path.dirname(fp)
        for m in img_re.finditer(text):
            u = m.group(1)
            if u.startswith("<") and u.endswith(">"):
                u = u[1:-1]
            orig = u
            if u.startswith("//"):
                u = "https:" + u
            elif u.startswith("/"):
                u = BASE + u
            u = unescape_url(u)
            if u in asset_map:
                new = os.path.relpath(asset_map[u], base_dir).replace("\\", "/")
                text = text.replace(m.group(0), m.group(0).replace(orig, new), 1)
        for m in link_re.finditer(text):
            prefix, target, anchor, suffix = m.group(1), m.group(2), m.group(3) or "", m.group(4)
            path = urllib.parse.urlsplit(target).path
            path = re.sub(r"\.md$", "", path).rstrip("/")
            rel_t = site_to_local(path)
            if rel_t == "docs":
                rel_t = os.path.join("docs", "getting-started", "intro")
            chosen = None
            for cand in (rel_t, rel_t + os.sep + "index"):
                if cand in target_files:
                    chosen = cand
                    break
            if chosen:
                new = os.path.relpath(target_files[chosen], base_dir).replace("\\", "/")
                text = text.replace(m.group(0), prefix + new + anchor + suffix, 1)
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    print("\nDONE. pages:", len(target_files), " images:", len(asset_map))


if __name__ == "__main__":
    main()
