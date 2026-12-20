#!/usr/bin/env python3
r"""Import user macros into the user-layer command dictionary.
"把用户宏导入用户层命令库（knowledge/user_cmds.json）。

用户只负责提供宏，本脚本负责把宏的参数定义转成用户层条目
（事实 121：cmd = 宏的 execute command；事实 124：用户宏文件是标准格式模板）。

来源两条路：

  ① 宏源文件直读（--file / --dir）—— 不需要 Adams 会话。
     解析 Macro Read 读入格式（事实 125~127）：!USER_ENTERED_COMMAND 给命令路径，
     !$name:t=type[:c=...][:d=...] 给参数定义，!END_OF_PARAMETERS 结束参数块。

  ② 会话导出（list_info macro，事实 102~104）—— 宏只在 Adams 数据库里、
     没有源文件时用。**必须用 --macro 点名**：库里导出的是全部宏（Car 1874 个），
     原生宏已经在 adams_cmd.json 里，全量导入会把原生命令重复注册成用户条目。

生成规则：

  * 按命令关键字路径 upsert 进 user_cmds.json 的 `commands` 段（同路径覆盖）；
  * `patch` 段与 `_说明` 原样保留，本脚本只动 `commands` 段；
  * 每条带 `source{kind: user, via: dump, sha256}` 溯源，参数标
    `options_source: "user"`（校验判 warning，永不判 error）；
  * 与原生命令同路径的条目预检拦截（事实 122：Adams 不允许同名宏入库，
    出现即录入错误）。

用法：

    python tools/import_user_macros.py --file E:\plugin\macro\mac_foo.cmd
    python tools/import_user_macros.py --dir E:\plugin\macro
    python tools/import_user_macros.py --dump runs/s9eb869/macros_all.txt \
        --macro mac_my_special --macro mac_my_other
    python tools/import_user_macros.py --remove "my special analysis"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))  # 复用宏导出解析器
sys.path.insert(0, str(ROOT))

import kbload  # noqa: E402
from extract_macro_commands import parse_dump, parse_macro_file  # noqa: E402

DEFAULT_USER_CMDS = ROOT / "knowledge" / "user_cmds.json"


def _say(msg: str) -> None:
    print(msg, file=sys.stderr)


def load_user_cmds(path: Path) -> dict:
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError) as exc:
            _say(f"警告：{path} 读不了（{exc}），将按空文件重建 commands 段")
    return {}


def native_paths() -> set[str]:
    """原生命令路径集合（不含用户层），用于冲突预检（事实 122）。"""
    try:
        data = json.loads(kbload.DEFAULT_KB.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _say(f"警告：原生词典读不了，跳过冲突预检（{exc}）")
        return set()
    return {" ".join(r.get("keywords", [])).lower() for r in data.get("commands", [])}


def make_entry(rec: dict, via: str, origin: str, sha: str) -> dict:
    entry = {
        "keywords": rec["keywords"],
        "params": [],
        "macros": list(rec.get("macros", [])),
        "source": {
            "kind": "user",
            "via": via,
            "origin": origin,
            "sha256": sha,
            "imported": "",
        },
    }
    if rec.get("help"):
        entry["help"] = rec["help"]
    for p in rec.get("params", []):
        item = {k: v for k, v in p.items() if k != "options_source"}
        # user 层取值域一律 warning 级（信任阶梯最低位）
        item["options_source"] = "user"
        entry["params"].append(item)
    return entry


def upsert(user: dict, entries: list[dict]) -> dict:
    """按命令路径 upsert 进 commands 段。返回 {added, updated, skipped, paths}。"""
    natives = native_paths()
    commands: dict[str, dict] = {}
    for c in user.get("commands") or []:
        if isinstance(c, dict) and c.get("keywords"):
            commands[" ".join(c["keywords"]).lower()] = c
    for entry in entries:
        path = " ".join(entry["keywords"]).lower()
        if path in natives:
            _say(f"跳过（与原生命令同路径，事实 122）：{path}")
            continue
        commands[path] = entry
    user["commands"] = list(commands.values())
    return user


def remove_command(user: dict, path: str) -> bool:
    key = path.strip().lower()
    before = len(user.get("commands") or [])
    user["commands"] = [
        c for c in (user.get("commands") or [])
        if " ".join(c.get("keywords", [])).lower() != key
    ]
    return len(user["commands"]) < before


def save_user_cmds(user: dict, path: Path) -> None:
    path.write_text(json.dumps(user, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把用户宏导入用户层命令库")
    ap.add_argument("--dump", type=Path, help="list_info macro 导出文件（会话路线）")
    ap.add_argument("--macro", action="append", default=[],
                    help="宏短名（list_info 只认短名，事实 105）；可多次指定")
    ap.add_argument("--file", type=Path, action="append", default=[],
                    help="宏源文件（Macro Read 读入格式，事实 125~127）；可多次指定")
    ap.add_argument("--dir", type=Path, default=None,
                    help="目录：递归扫描 *.cmd / *.mac 宏源文件")
    ap.add_argument("--remove", metavar="COMMAND", help="按命令路径删除一条用户命令")
    ap.add_argument("--user-cmds", type=Path, default=DEFAULT_USER_CMDS,
                    help=f"用户层文件（默认 {DEFAULT_USER_CMDS.name}）")
    args = ap.parse_args(argv)

    user = load_user_cmds(args.user_cmds)

    if args.remove:
        removed = remove_command(user, args.remove)
        save_user_cmds(user, args.user_cmds)
        print("已删除" if removed else "没有这条命令",
              repr(args.remove), file=sys.stderr)
        return 0 if removed else 1

    if not (args.dump or args.file or args.dir):
        ap.error("--dump / --file / --dir / --remove 至少要给一个")

    entries: list[dict] = []

    # 路线一：宏源文件直读（事实 125~127）
    files: list[Path] = list(args.file)
    if args.dir:
        if not args.dir.is_dir():
            ap.error(f"目录不存在：{args.dir}")
        files.extend(sorted(set(
            list(args.dir.rglob("*.cmd")) + list(args.dir.rglob("*.mac"))
        )))
    for f in files:
        if not f.is_file():
            _say(f"跳过（不是文件）：{f}")
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        rec = parse_macro_file(text, origin=f.name)
        if rec is None:
            _say(f"跳过（没有 !USER_ENTERED_COMMAND）：{f}")
            continue
        sha = hashlib.sha256(f.read_bytes()).hexdigest()[:16]
        entries.append(make_entry(rec, via="file", origin=f.name, sha=sha))

    # 路线二：会话导出（事实 102~105）
    if args.dump:
        text = args.dump.read_text(encoding="utf-8", errors="replace")
        records = parse_dump(text, only_prefix=None)
        if not args.macro:
            ap.error("会话导出必须 --macro 点名（库里含全部原生宏，全量导入会重复注册）")
        wanted = {m.strip() for m in args.macro if m.strip()}

        picked = [r for r in records if set(r.get("macros", [])) & wanted]
        missing = sorted(wanted - {m for r in records for m in r.get("macros", [])})
        if missing:
            _say(f"警告：导出里没有这些宏（检查短名拼写，事实 105）：{missing}")

        sha = hashlib.sha256(args.dump.read_bytes()).hexdigest()[:16]
        entries.extend(
            make_entry(r, via="dump", origin=args.dump.name, sha=sha) for r in picked
        )

    if not entries:
        _say("没有可导入的宏，用户层未改动。")
        return 1

    upsert(user, entries)
    save_user_cmds(user, args.user_cmds)

    print(f"导入     : {len(entries)} 条用户命令", file=sys.stderr)
    print(f"用户层   : {args.user_cmds}（commands 共 {len(user.get('commands', []))} 条）",
          file=sys.stderr)
    for e in entries:
        origin = e["source"].get("origin")
        print(f"  {' '.join(e['keywords'])}   <- {origin}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
