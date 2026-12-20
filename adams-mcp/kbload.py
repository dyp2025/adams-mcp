#!/usr/bin/env python3
"""Knowledge-base loader: native dictionary plus user-layer overlay.
命令库加载：原生词典（adams_cmd.json）+ 用户层（user_cmds.json）的加载期叠加。

为什么用户层放在**加载期**而不是建库期：
  * 物理隔离即持久——adams_cmd.json 是抽取产物，重建/换版本都不会碰
    user_cmds.json，所以"重建不丢"天然成立，不需要建库期再并入一遍；
  * 单一应用点，避免"建库时并入 + 加载时再叠加"的双重应用问题。

用户层两段：
  patch    修复既有命令里不确定的参数（按命令关键字路径定位）
  commands 用户宏实现的新命令（由 tools/import_user_macros.py 生成）

信任阶梯：用户层条目的取值域校验一律判 warning，永不判 error
（cmdcheck._option_severity 只认 format*/override 为 error 级）。
误录的最坏后果是噪音，不会把对的代码判成 error。

用户宏与原生命令不可能同名（Adams 拒绝读入同名宏），所以冲突即录入错误：
原生优先 + stderr 警告。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_KB = ROOT / "knowledge" / "adams_cmd.json"
DEFAULT_USER = ROOT / "knowledge" / "user_cmds.json"


def _warn(msg: str) -> None:
    # 日志走 stderr：stdio 模式下 stdout 是协议通道。
    print(f"[kbload] {msg}", file=sys.stderr)


def _path_of(p: str | Path | None, default: Path) -> Path:
    return Path(p) if p else default


def load_user(user_path: str | Path | None = None) -> dict:
    path = _path_of(user_path, DEFAULT_USER)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _warn(f"用户层文件读不了，本次忽略：{exc}")
        return {}
    return data if isinstance(data, dict) else {}


def kb_missing(kb_path: str | Path | None = None) -> bool:
    """原生词典文件是否存在。供检索/校验工具给出"先生成知识库"的明确提示。"""
    return not _path_of(kb_path, DEFAULT_KB).is_file()


def merged_commands(
    kb_path: str | Path | None = None, user_path: str | Path | None = None
) -> list[dict]:
    """原生记录 + 用户层 patch 叠加 + 用户命令追加。返回合并后的记录列表。

    原生词典不存在时降级：只返回用户层命令并告警，不抛异常——
    首次安装还没生成知识库是正常状态，检索应返回空结果并提示生成步骤，
    而不是把 FileNotFoundError 漏成 INTERNAL_ERROR。
    """
    kb = _path_of(kb_path, DEFAULT_KB)
    if kb.is_file():
        try:
            data = json.loads(kb.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            _warn(f"原生词典读不了，本次只用用户层：{exc}")
            data = None
        records = (
            data.get("commands") if isinstance(data, dict) else data
        ) if data else []
    else:
        _warn(
            f"原生词典不存在：{kb}（先按 README「快速开始 → 生成知识库」生成；"
            f"本次只用用户层）"
        )
        records = []
    by_path: dict[str, dict] = {
        " ".join(r.get("keywords", [])).lower(): dict(r) for r in records
    }

    user = load_user(user_path)

    for patch in user.get("patch") or []:
        if not isinstance(patch, dict):
            continue
        command = patch.get("command") or " ".join(patch.get("keywords") or [])
        path = command.strip().lower()
        rec = by_path.get(path)
        if rec is None:
            _warn(f"patch 目标命令不存在，跳过：{path!r}（检查路径拼写）")
            continue
        for name, spec in (patch.get("params") or {}).items():
            if not isinstance(spec, dict):
                continue
            target = next(
                (p for p in rec.get("params", []) if p.get("name") == name), None
            )
            if target is None:
                rec.setdefault("params", []).append({"name": name, **spec})
            else:
                target.update(spec)

    for cmd in user.get("commands") or []:
        if not isinstance(cmd, dict) or not cmd.get("keywords"):
            continue
        path = " ".join(cmd["keywords"]).lower()
        if path in by_path:
            _warn(
                f"用户命令与原生命令同路径（事实 122：Adams 不允许同名宏入库），"
                f"跳过：{path!r}"
            )
            continue
        by_path[path] = dict(cmd)

    return list(by_path.values())


def kb_state(
    kb_path: str | Path | None = None, user_path: str | Path | None = None
) -> tuple[float, float]:
    """(原生词典 mtime, 用户层 mtime)。缓存据此失效——用户层更新后无需重启。"""

    def mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    return (
        mtime(_path_of(kb_path, DEFAULT_KB)),
        mtime(_path_of(user_path, DEFAULT_USER)),
    )
