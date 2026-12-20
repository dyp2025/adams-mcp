#!/usr/bin/env python3
"""Vendor command-name data from the MSC Adams VSCode extension.
把 MSC Adams VS Code 插件里的命令词典复制进本项目，并留下可审计的来源记录。

为什么要复制，而不是运行时去读插件目录：

    %USERPROFILE%\\.vscode\\extensions\\savvyanalyst.msc-adams-*\\ 会随插件升级、
    降级、卸载而消失或改名。项目不能把运行期依赖压在一个会被外部改动的目录上。

合规做法（本脚本强制执行）：

    * 数据文件按字节原样复制，绝不修改内容；
    * 原始 LICENSE.txt 原样保留在 vendor/ 下，不做任何形式的重写；
    * 生成 vendor/PROVENANCE.json，记录来源路径、插件版本、SHA256、复制时间；
    * 源文件缺失时直接失败退出，不静默跳过。

用法（用你自己的 PowerShell / cmd 跑一次，写权限属于你的账号）：

    python tools\\vendor_from_vscode.py
    python tools\\vendor_from_vscode.py --source "C:\\path\\to\\savvyanalyst.msc-adams-2.3.1"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
VENDOR = PROJECT / "vendor"
EXT_GLOB = "savvyanalyst.msc-adams-*"

# (源相对路径, 本地相对路径)
FILES = [
    ("resources/adams_view_commands/structured.json", "adams_view_commands/structured.json"),
    ("resources/adams_view_commands/argument_options.json", "adams_view_commands/argument_options.json"),
    ("LICENSE.txt", "MSC-ADAMS-VSCODE-LICENSE.txt"),
]


def find_source() -> Path | None:
    root = Path(os.environ.get("USERPROFILE", "~")) / ".vscode" / "extensions"
    if not root.is_dir():
        return None
    candidates = sorted(root.glob(EXT_GLOB))
    return candidates[-1] if candidates else None


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_version(source: Path) -> str:
    manifest = source / "package.json"
    if not manifest.is_file():
        return "unknown"
    try:
        return json.loads(manifest.read_text(encoding="utf-8")).get("version", "unknown")
    except (json.JSONDecodeError, OSError):
        return "unknown"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="复制插件命令词典并记录来源")
    parser.add_argument("--source", help="插件目录；默认从 ~/.vscode/extensions 里找最新的")
    args = parser.parse_args(argv)

    source = Path(args.source) if args.source else find_source()
    if not source or not source.is_dir():
        print("找不到插件目录。请用 --source 指定，例如：", file=sys.stderr)
        print(r'  python tools\vendor_from_vscode.py --source "C:\Users\me\.vscode\extensions\savvyanalyst.msc-adams-2.3.1"', file=sys.stderr)
        return 2

    missing = [rel for rel, _ in FILES if not (source / rel).is_file()]
    if missing:
        print(f"源里缺少文件，已中止（不做部分复制）：{missing}", file=sys.stderr)
        return 2

    records = []
    for src_rel, dst_rel in FILES:
        src = source / src_rel
        dst = VENDOR / dst_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        records.append(
            {
                "source": str(src),
                "destination": str(dst.relative_to(PROJECT)),
                "bytes": dst.stat().st_size,
                "sha256": sha256(dst),
                "identical_to_source": sha256(src) == sha256(dst),
            }
        )
        print(f"copied  {src_rel}  ->  vendor/{dst_rel}  ({dst.stat().st_size} bytes)")

    provenance = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "generated_by": "tools/vendor_from_vscode.py",
        "upstream": {
            "extension": "savvyanalyst.msc-adams",
            "version": read_version(source),
            "directory": str(source),
            "repository": "https://github.com/bthornton191/adams_vscode",
            "license": "MIT",
            "copyright": "Copyright (c) 2023 Ben Thornton",
        },
        "files": records,
        "note": "文件按字节原样复制，未做任何修改。许可证原文见 vendor/MSC-ADAMS-VSCODE-LICENSE.txt。",
    }
    (VENDOR / "PROVENANCE.json").write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"\nwrote   vendor/PROVENANCE.json  (extension version {provenance['upstream']['version']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
