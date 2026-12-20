#!/usr/bin/env python3
"""Read simulation results from a live session via Adamspy (no .res parsing).
在活着的会话里读取仿真结果（走 Adamspy，不解析 .res 文件）。

为什么用这条路：会话里 `Adams.Models[m].Analyses[...].results` 直接给出结构化的
`ResultComponent`（`.values` + `.unit`），不需要碰 XML，也不受 `.res` 文件位置影响。

安全前提：整个读取过程在 Python 里执行，任何异常都会被 `run_python` 的壳捕获并
变成结构化失败——不会像 `query` 通道那样把会话打死。

**关键约束**：脚本不能用 `raise SystemExit` 之类的方式提前退出——壳会把任何
BaseException 记成失败。必须写成函数 + `return`。

约定：
  * `keys=None`   → 返回可用结果清单（key + 单位 + 点数）
  * 指定 keys     → 返回降采样曲线 + 统计摘要
"""

from __future__ import annotations

import fnmatch
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

MARKER = "ADAMS_RESULTS:"

# 模型可见输出预算：Claude Code 在约 50KB 时把结果持久化成 ~2KB 预览，
# 更大的直接拒收。清单与曲线都由这里做硬上限，详情用 detail=full 或会话内脚本。
MAX_KEYS_DEFAULT = 100
MAX_KEYS_HARD = 1000
MAX_SERIES_POINTS_DEFAULT = 1000
MAX_SERIES_POINTS_HARD = 4000

_SCRIPT_BODY = r'''
import json, math

MODEL = __MODEL__
ANALYSIS = __ANALYSIS__
KEYS = __KEYS__
DOWNSAMPLE = __DOWNSAMPLE__


def emit(payload):
    print("ADAMS_RESULTS:" + json.dumps(payload, ensure_ascii=False, default=str))


def is_group(node):
    if isinstance(node, dict):
        return True
    if hasattr(node, "values"):
        v = getattr(node, "values", None)
        return callable(v) and not isinstance(v, list)
    return False


def flatten(node, prefix=""):
    for key, val in node.items():
        full = (prefix + "." + key) if prefix else key
        if is_group(val):
            for item in flatten(val, full):
                yield item
        else:
            yield full, val


def values_of(comp):
    try:
        return list(comp.values)
    except BaseException:
        return []


def unit_of(comp):
    try:
        return comp.unit
    except BaseException:
        return None


def main():
    try:
        model = Adams.Models[MODEL] if MODEL else Adams.getCurrentModel()
    except BaseException as exc:
        emit({"ok": False, "code": "NO_MODEL", "message": str(exc)[:300]})
        return

    if model is None:
        emit({"ok": False, "code": "NO_MODEL",
              "message": "没有当前模型，请先打开或指定模型名"})
        return

    available = list(model.Analyses.keys())
    if not available:
        emit({"ok": False, "code": "NO_ANALYSIS",
              "message": "模型 " + str(model.name) + " 还没有任何仿真结果"})
        return

    name = ANALYSIS or available[-1]
    try:
        analysis = model.Analyses[name]
    except BaseException as exc:
        emit({"ok": False, "code": "NO_ANALYSIS", "message": str(exc)[:300],
              "available_analyses": available})
        return

    # Adamspy 的这些属性是从结果里现取的：Car 的悬架分析没有 TIME 分量，
    # 读 end_time 会抛 KeyError。所以每个元数据都单独兜住，缺了就是 None。
    def safe(obj, attr):
        try:
            return getattr(obj, attr, None)
        except BaseException:
            return None

    try:
        results = analysis.results
    except BaseException as exc:
        emit({"ok": False, "code": "NO_RESULTS",
              "message": "读不到该分析的结果：" + type(exc).__name__ + ": " + str(exc)[:200],
              "available_analyses": available})
        return

    leaves = {}
    for key, comp in flatten(results):
        leaves[key] = comp

    base = {
        "ok": True,
        "model": str(safe(model, "name") or MODEL),
        "analysis": name,
        "available_analyses": available,
        "step_count": safe(analysis, "step_count"),
        "end_time": safe(analysis, "end_time"),
        "results_file": str(safe(analysis, "results_file") or "") or None,
        # Car 的扫掠类分析没有 TIME；提示调用方用哪个分量当横轴
        "has_time": "TIME" in leaves,
    }

    if KEYS is None:
        base["keys"] = [
            {"key": k, "unit": unit_of(c), "points": len(values_of(c))}
            for k, c in sorted(leaves.items())
        ]
        emit(base)
        return

    series, units, summary, missing, points = {}, {}, {}, [], {}
    for k in KEYS:
        comp = leaves.get(k)
        if comp is None:
            missing.append(k)
            continue
        raw = values_of(comp)
        points[k] = len(raw)
        units[k] = unit_of(comp)
        stride = 1
        if DOWNSAMPLE and len(raw) > DOWNSAMPLE:
            stride = int(math.ceil(len(raw) / float(DOWNSAMPLE)))
        series[k] = raw[::stride]
        nums = [float(x) for x in raw if isinstance(x, (int, float))]
        if nums:
            summary[k] = {
                "min": min(nums),
                "max": max(nums),
                "mean": sum(nums) / len(nums),
                "rms": math.sqrt(sum(x * x for x in nums) / len(nums)),
            }

    base.update({
        "keys": [k for k in KEYS if k not in missing],
        "units": units,
        "series": series,
        "summary": summary,
        "missing": missing,
        "points": points,
    })
    emit(base)


try:
    main()
except BaseException as exc:
    emit({"ok": False, "code": "SCRIPT_ERROR",
          "message": type(exc).__name__ + ": " + str(exc)[:300]})
'''


def build_script(
    model: str | None, analysis: str | None, keys: list[str] | None, downsample: int
) -> str:
    return (
        _SCRIPT_BODY.replace("__MODEL__", repr(model))
        .replace("__ANALYSIS__", repr(analysis))
        .replace("__KEYS__", repr(keys))
        .replace("__DOWNSAMPLE__", repr(int(downsample)))
    )


def _parse_stdout(stdout: str) -> dict | None:
    for line in (stdout or "").splitlines():
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER) :])
            except json.JSONDecodeError:
                return None
    return None


def _finalize_listing(payload: dict, key_filter: str | None, max_keys: int) -> None:
    """Apply key_filter, then always bound the returned key list.

    `total_keys` is the number of all available result components;
    `matched_keys` is after filtering; `returned_keys` is after the cap.
    The full list stays in the session; callers can narrow the filter or use
    adams_run_python for bulk processing.
    """
    keys = payload.get("keys")
    if not isinstance(keys, list):
        return
    total = len(keys)
    matched = keys
    if key_filter:
        pat = key_filter.lower()
        matched = [k for k in keys
                   if fnmatch.fnmatch(str(k.get("key", "")).lower(), pat)]
        payload["key_filter"] = key_filter
        if not matched:
            payload["note"] = (
                f"key_filter `{key_filter}` 无命中（总 key 数 {total}）。"
                "换个模式，或先拿前几条看 key 命名风格。"
            )
    try:
        limit = int(max_keys)
    except (TypeError, ValueError):
        limit = MAX_KEYS_DEFAULT
    limit = max(1, min(limit, MAX_KEYS_HARD))
    payload["total_keys"] = total
    payload["matched_keys"] = len(matched)
    payload["returned_keys"] = min(len(matched), limit)
    payload["keys_truncated"] = len(matched) > limit
    payload["keys"] = matched[:limit]
    if len(matched) > limit:
        payload["hint"] = (
            f"清单总 key {total} 个，key_filter 命中 {len(matched)} 个，"
            f"本次只返回前 {limit} 条。请收窄 key_filter 或提高 max_keys"
            f"（上限 {MAX_KEYS_HARD}）；需要全量统计请在会话内用 "
            "adams_run_python 处理/落盘。"
        )


def _apply_value_budget(payload: dict, summary_only: bool,
                        max_series_points: int) -> None:
    """Bound returned curve points; summary_only drops series but keeps stats."""
    series = payload.get("series")
    if not isinstance(series, dict):
        return
    total = sum(len(v) for v in series.values() if isinstance(v, list))
    if summary_only:
        payload.pop("series", None)
        payload["series_omitted"] = True
        payload["summary_only"] = True
        # 实际没有返回任何 series 点。total 只是 downsample 后“若返回本可得到”
        # 的点数；不能继续叫 series_returned_points，也不能沿用降采样 truncated 标志。
        payload["series_points_available"] = total
        payload["series_returned_points"] = 0
        payload["truncated"] = False
        note = (
            "summary_only=true：只返回 summary/units/points，未返回 series。"
            "需要曲线数据时用 summary_only=false 并控制 keys/downsample。"
        )
        payload["hint"] = (payload.get("hint") + " " + note) if payload.get("hint") else note
        return
    payload["series_returned_points"] = total
    try:
        budget = int(max_series_points)
    except (TypeError, ValueError):
        budget = MAX_SERIES_POINTS_DEFAULT
    budget = max(1, min(budget, MAX_SERIES_POINTS_HARD))
    if total > budget:
        n = max(1, len(series))
        per = max(1, budget // n)
        for k, values in list(series.items()):
            if isinstance(values, list) and len(values) > per:
                stride = math.ceil(len(values) / per)
                series[k] = values[::stride][:per]
        payload["series_truncated"] = True
        payload["series_points_budget"] = budget
        payload["series_returned_points"] = sum(
            len(v) for v in series.values() if isinstance(v, list))
        payload["hint"] = (
            f"曲线总点数超过预算 {budget}，已均匀降采样；"
            "summary 仍是原始数据的统计。需要更多点可减少 keys 或提高 "
            f"max_series_points（上限 {MAX_SERIES_POINTS_HARD}），"
            "或在会话内用 adams_run_python 读取/保存完整数据。"
        )
    else:
        payload["series_truncated"] = False


def read(
    manager,
    session_id: str,
    model: str | None = None,
    analysis: str | None = None,
    keys: list[str] | None = None,
    downsample: int = 200,
    timeout_s: float = 120.0,
    key_filter: str | None = None,
    max_keys: int = MAX_KEYS_DEFAULT,
    summary_only: bool = False,
    max_series_points: int = MAX_SERIES_POINTS_DEFAULT,
) -> dict:
    """读结果。`manager` 是 SessionManager 实例。

    返回统一的信封，与来源无关（会话 / 将来的离线库共用同一形状）。
    """
    if keys is not None:
        keys = [str(k) for k in keys if str(k).strip()]
        if not keys:
            keys = None

    script = build_script(model, analysis, keys, downsample)
    run = manager.run_python(session_id, script, timeout_s=timeout_s)

    if not run.get("ok"):
        return {
            "ok": False,
            "code": run.get("code") or "PY_FAILED",
            "message": run.get("error") or "读取结果的脚本执行失败",
            "traceback": run.get("traceback"),
            "session_id": session_id,
        }

    payload = _parse_stdout(run.get("stdout", ""))
    if payload is None:
        return {
            "ok": False,
            "code": "NO_RESULT_PAYLOAD",
            "message": "脚本执行成功但没有返回结果数据",
            "stdout_tail": (run.get("stdout") or "")[-800:],
            "session_id": session_id,
        }

    payload["session_id"] = session_id
    payload["source"] = "session"
    if keys is not None and payload.get("ok"):
        lengths = payload.get("points") or {}
        payload["truncated"] = any(
            n > len(payload.get("series", {}).get(k, [])) for k, n in lengths.items()
        )
        _apply_value_budget(payload, summary_only, max_series_points)
    elif keys is None and payload.get("ok"):
        _finalize_listing(payload, key_filter, max_keys)
    return payload
