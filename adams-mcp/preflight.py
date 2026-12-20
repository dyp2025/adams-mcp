"""Pre-submit semantic checks.
提交前语义检查。

独立模块：不依赖 server/session/mcp 依赖栈，可用假 manager 离线测试。

设计原则：
  * **通用表驱动**：分析命令族 → 期望装配层级。新知识以
    "命令族前缀 + 期望标记 + 提示" 追加，不为单个工况特化；
  * **fail-open**：探针失败/会话忙时不警告、绝不阻塞提交；
  * **只提醒不拒绝**：Adams 支持合法的替代路径（整车装配 + 交互式自动组装），
    所以这里给 warning 而不是 VALIDATION_REJECTED。
"""

from __future__ import annotations

import re
from pathlib import Path

# 分析命令族 → (期望 event_class 标记, 提示)
ANALYSIS_LEVEL_EXPECTATION = [
    (
        re.compile(r"\bacar\s+analysis\s+suspension\b", re.I),
        "SUSPENSION_TESTRIG",
        "悬架级分析应作用在悬架 testrig 装配上（event_class 含 SUSPENSION_TESTRIG，共享库自带 "
        "mdi_front_vehicle.asy / mdi_rear_vehicle.asy）。对整车装配提交会触发交互式自动组装："
        "命令行下其它子系统仍留在装配里，.adm 会引用断裂的 marker 而求解失败；"
        "无人值守的覆盖询问还会默认 No 静默中止。建议改用现成悬架装配后再提交。",
    ),
]

# auto_clean 可安全删除的输出文件后缀（求解产物 + 配置/日志，不含模型源文件）。
OUTPUT_ARTIFACT_SUFFIXES = (".acf", ".adm", ".msg", ".res", ".sdl", ".wev", ".log", ".xml")


def _probe_assembly_event_class(manager, session_id: str, assembly: str) -> str | None:
    """向会话探一次装配的 event_class；失败返回 None（绝不阻塞提交）。"""
    code = (
        f"name = {assembly!r}\n"
        "try:\n"
        "    print('EVENT_CLASS=' + str(Adams.evaluate_exp(name + '.event_class.string_value')))\n"
        "except Exception as e:\n"
        "    print('PROBE_ERROR=' + type(e).__name__)\n"
    )
    try:
        res = manager.run_python(session_id, code, timeout_s=30.0)
    except Exception:  # noqa: BLE001 - 探测失败不能拖垮提交
        return None
    if not isinstance(res, dict) or not res.get("ok"):
        return None
    for line in str(res.get("stdout") or "").splitlines():
        if line.startswith("EVENT_CLASS="):
            return line[len("EVENT_CLASS="):].strip()
    return None


def submit_preflight(manager, session_id: str, commands: list[str],
                     auto_clean: bool = False) -> list[str]:
    """提交前的语义检查：装配层级 + 输出前缀冲突。只警告、不拒绝（fail-open）。"""
    warnings: list[str] = []
    text = "\n".join(commands or [])
    if not text.strip():
        return warnings
    # ① 分析族 → 装配层级
    for family_re, marker, hint in ANALYSIS_LEVEL_EXPECTATION:
        if not family_re.search(text):
            continue
        m = re.search(r"assembly\s*=\s*([^\s]+)", text)
        assembly = m.group(1).strip('"') if m else None
        if not assembly:
            continue
        ec = _probe_assembly_event_class(manager, session_id, assembly)
        if ec is None:
            continue  # 探不到就不警告
        if marker not in ec:
            warnings.append(f"装配层级不匹配：{assembly} 的 event_class={ec}。{hint}")
    # ② output_prefix 同名产物（覆盖询问无人值守默认 No → 静默中止）
    m = re.search(r"output_prefix\s*=\s*(\"[^\"]+\"|\S+)", text)
    if m:
        prefix = m.group(1).strip('"')
        prefix_path = Path(prefix.replace("\\", "/"))
        stem = prefix_path.name
        base_dir = prefix_path.parent
        if stem and base_dir.exists():
            # Adams 的产物名是 output_prefix 加分析名后缀（pt_demo_parallel_travel.msg），
            # 也可能是前缀本身（pt_demo.msg）——两种分隔符都算同名产物。
            def _conflicts(p: Path) -> bool:
                return p.name.startswith(stem + ".") or p.name.startswith(stem + "_")
            existing = sorted(
                p.name for p in base_dir.iterdir() if p.is_file() and _conflicts(p)
            )
            if existing:
                sample = ", ".join(existing[:3]) + ("…" if len(existing) > 3 else "")
                if auto_clean:
                    removed, skipped = 0, 0
                    for p in base_dir.iterdir():
                        if not p.is_file() or not _conflicts(p):
                            continue
                        if p.suffix.lower() in OUTPUT_ARTIFACT_SUFFIXES:
                            try:
                                p.unlink()
                                removed += 1
                            except OSError:
                                skipped += 1
                    warnings.append(
                        f"输出目标已存在同名产物（{sample}），已按 auto_clean 清理 {removed} 个"
                        + (f"，跳过 {skipped} 个（占用中？）" if skipped else "")
                    )
                else:
                    warnings.append(
                        f"输出目标已存在同名产物（{sample}）：Adams 会弹覆盖询问，无人值守时默认 No，"
                        "分析会静默中止。建议先清理旧产物或换 output_prefix；"
                        "也可用 auto_clean=true 让 MCP 提交前自动清理。"
                    )
    return warnings
