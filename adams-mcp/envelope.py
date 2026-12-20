#!/usr/bin/env python3
"""Uniform result envelope for every tool.
统一返回信封。

目标：**任何工具、任何失败路径，返回同一个形状**，调用方只写一套判断。

    {"ok": bool, "code": str, "message": str|None, "hint": str|None,
     "tool": str, "duration_ms": int, ...工具原有字段原样保留...}

三条规则（改代码前请先读）：

1. **只增不删**。工具原有的字段全部留在原位，老调用方不用改一行。
2. **失败是数据**。工具体内任何未捕获异常都变成 `INTERNAL_ERROR` 信封，
   不允许冒成 MCP 协议错误——桥接层与 MCP 层共用这一原则。
3. **stdout 有上限**。超过 `MAX_STDOUT_BYTES` 截断并标记，避免一句 print 打爆上下文。

`ok` 的边界（**容易误解，务必遵守**）：
    只表示"这次调用本身成功"。异步/后台作业"已受理"也是 `ok=True`，
    计算成功与否看返回里的 `state` / `code`。不要让 `ok` 承担两件事。

注意：信封**不占用 `warnings`**。`adams_validate_commands` 已经把 `warnings`
用作计数（int），强行统一成列表会破坏既有契约。以后要统一，得单独翻案。
"""

from __future__ import annotations

import functools
import time
from datetime import datetime
from typing import Any, Callable

MAX_STDOUT_BYTES = 64 * 1024
MAX_TRACEBACK_BYTES = 8 * 1024

# `code` 的公开清单。客户端要能按 code 分支，就得有一份稳定的表；
# 新加 code 必须同时加到这里（`adams://errors` 资源直接读它）。
ERROR_CODES: dict[str, str] = {
    # 通用
    "OK": "调用成功",
    "FAILED": "失败但没有更具体的 code（兜底）",
    "INVALID_ARGUMENT": "参数不合法（取值/组合），未执行任何操作",
    "MISSING_ARGUMENT": "缺少二选一参数（例如 session_id 和 job_id 都没给）",
    "INTERNAL_ERROR": "工具体内未捕获异常；会话未受影响",
    "FILE_NOT_FOUND": "文件不存在",
    # 会话
    "UNKNOWN_SESSION": "没有这个会话记录（内存和磁盘都找不到）",
    "SESSION_NOT_ATTACHED": "磁盘上有记录但当前 MCP 进程未接管；先 adams_attach 再操作",
    "SESSION_CLOSED": "会话已关闭",
    "SESSION_GONE": "会话记录还在，但进程已经不在了",
    "WEDGED": "进程还在但 command server 无应答；用 adams_recover",
    "PORT_BUSY": "端口被占用（多半是上一轮的 Adams 没关干净）",
    "LIMIT_REACHED": "会话数到达上限，先 close 一个",
    "MODULE_NOT_SUPPORTED": "模块没登记（只支持 view / car）",
    "MODE_NOT_SUPPORTED": "界面模式不存在",
    "MODEL_KIND_UNSUPPORTED": "模型类型不认识（只支持 .asy / .tpl / .bin）",
    "MODE_MISMATCH": "模型类型与界面模式不匹配（如 standard 下开 .tpl）",
    "MDI_NOT_FOUND": "找不到 mdi.bat",
    "NOT_READY": "启动超时或服务端未就绪；看返回里的 diagnostics.logs",
    "VERSION_NOT_FOUND": "没有这个版本的 Adams；看返回里的 available 清单",
    # 执行
    "EMPTY_INPUT": "输入为空",
    "MULTILINE_NOT_SUPPORTED": "命令必须单行；多行会被 Adams 当成一整条",
    "CMD_FAILED": "Adams 报告命令执行失败（cmd: 1）；看 error / rejected / errors",
    "CMD_OK": "命令执行成功",
    "TIMEOUT": "等待回执超时",
    "CHANNEL_BLOCKED": "命令通道被模态/候选对话框阻塞；先处理窗口，别继续调用通道工具",
    "CWD_CHANGED_BATCH_ABORTED": "批内命令改变了当前目录，Adams 无法重开命令文件；后续命令未确认执行",
    "NOT_LISTENING": "端口没人监听：Adams 没开或 command server 没起",
    "PY_OK": "Python 执行成功",
    "PY_FAILED": "Python 抛异常；看 traceback",
    "PY_NO_RESULT": "脚本提交了但没写回结果文件",
    # 结果
    "NO_MODEL": "没有当前模型，或模型名不存在",
    "NO_ANALYSIS": "模型还没有任何结果，或分析名不存在",
    "NO_RESULTS": "分析对象存在但读不到结果",
    "NO_RESULT_PAYLOAD": "脚本执行成功却没返回数据",
    "RESULTS_NOT_READY": "作业还没产出 .res（state=accepted/running）",
    "NO_RESULT_FILE": "作业已结束，但目录里没有 .res",
    # 作业
    "UNKNOWN_JOB": "没有这个作业记录",
    "ACCEPTED": "作业已受理，尚未开始执行",
    "RUNNING": "作业执行中",
    "REPLY_OK": "命令回执即完成（reply 判据）",
    "ARTIFACT_OK": "产物判据满足：文件出现且稳定",
    "COMMAND_FAILED": "派发的命令失败，作业未进入等待阶段",
    "JOB_ERROR": "作业线程内异常（参数/环境问题）",
    "JOB_TIMEOUT": "作业时限内没有等到完成判据",
    "DIALOG_PENDING": "命令回执返回但仍有窗口，且没有本次求解产物；未确认成功",
    "NO_RESULT_ARTIFACTS": "interactive 求解命令回执后没有 .msg/.adm/.sdl/.res 产物；未确认成功",
    "CANCELLED": "已标记取消（已派发的求解器杀不掉）",
    "RUN_DIR_ERROR": "作业目录创建失败",
    # 校验
    "VALIDATE_FAILED": "校验器自身异常",
    "VALIDATION_REJECTED": "发送前离线校验有 error 级问题，命令未执行；看 validation.issues",
    "ZH_QUERY_NOT_SUPPORTED": "检索查询需用英文术语；中文查询请先翻译（本工具不做翻译）",
}


# --------------------------------------------------------------------------
# 构造
# --------------------------------------------------------------------------
def ok(payload: dict | None = None, **extra: Any) -> dict:
    """成功信封。`payload` 先合并，`extra` 后合并（后者优先）。"""
    out: dict = {"ok": True, "code": "OK"}
    if payload:
        out.update(payload)
    out.update(extra)
    return out


def fail(
    code: str,
    message: str,
    *,
    hint: str | None = None,
    details: dict | None = None,
    **extra: Any,
) -> dict:
    """失败信封。`details` 用来放结构化补充，避免和顶层字段打架。"""
    out: dict = {"ok": False, "code": code, "message": message}
    if hint:
        out["hint"] = hint
    if details:
        out["details"] = details
    out.update(extra)
    return out


# --------------------------------------------------------------------------
# 归一化
# --------------------------------------------------------------------------
def _cap(text: str, limit: int) -> tuple[str, int]:
    """截断长文本，保留头部 2/3、尾部 1/3（报错通常在后半段）。"""
    size = len(text)
    if size <= limit:
        return text, 0
    head = text[: limit * 2 // 3]
    tail = text[-(limit // 3) :]
    return f"{head}\n... [truncated {size - len(head) - len(tail)} chars] ...\n{tail}", size


def _first_reason(out: dict) -> str | None:
    """失败但没给 message 时，从常见字段里捞一句。"""
    for key in ("rejected", "error"):
        value = out.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    errors = out.get("errors")
    if isinstance(errors, list) and errors:
        return str(errors[0])[:300]
    return None


def normalize(raw: Any, *, tool: str, started_at: float,
              started_wall_at: float | None = None) -> dict:
    """把工具返回的任何东西变成一个合规信封。永不抛异常。"""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raw = {"ok": True, "value": raw}

    out = dict(raw)
    ok_flag = bool(out.get("ok", True))
    out["ok"] = ok_flag

    if not out.get("code"):
        out["code"] = "OK" if ok_flag else "FAILED"
    if not ok_flag and not out.get("message"):
        reason = _first_reason(out)
        out["message"] = reason or out["code"]

    stdout = out.get("stdout")
    if isinstance(stdout, str) and len(stdout) > MAX_STDOUT_BYTES:
        text, original = _cap(stdout, MAX_STDOUT_BYTES)
        out["stdout"] = text
        out["stdout_bytes"] = original
        out["stdout_truncated"] = True
    elif isinstance(stdout, str):
        out["stdout_bytes"] = len(stdout)
        out["stdout_truncated"] = False

    tb = out.get("traceback")
    if isinstance(tb, str) and len(tb) > MAX_TRACEBACK_BYTES:
        out["traceback"], _ = _cap(tb, MAX_TRACEBACK_BYTES)
        out["traceback_truncated"] = True

    out["tool"] = tool
    out["duration_ms"] = int((time.perf_counter() - started_at) * 1000)
    if started_wall_at is not None:
        # Wall-clock handler boundaries: clients/observers can compare these with
        # their own send/receive times to separate queue/transport wait from
        # handler work (duration_ms alone cannot show queueing).
        out["handler_started_at"] = datetime.fromtimestamp(started_wall_at).astimezone().isoformat(timespec="milliseconds")
        out["handler_finished_at"] = datetime.now().astimezone().isoformat(timespec="milliseconds")
    return out


# --------------------------------------------------------------------------
# 装饰器
# --------------------------------------------------------------------------
def wrap(tool_name: str) -> Callable[[Callable[..., Any]], Callable[..., dict]]:
    """把工具体包成"异常也不外泄 + 统一信封"。

    用 functools.wraps 保留签名，MCP SDK 生成 input schema 时依赖它。
    """

    def decorator(fn: Callable[..., Any]) -> Callable[..., dict]:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> dict:
            started_at = time.perf_counter()
            started_wall_at = time.time()
            try:
                raw = fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - 这里就是要兜住一切
                raw = fail(
                    "INTERNAL_ERROR",
                    f"{type(exc).__name__}: {exc}",
                    hint="工具体内异常已被捕获，会话未受影响；请连同参数一起报告。",
                    tool_detail={"args": repr(args)[:400], "kwargs": repr(kwargs)[:400]},
                )
            return normalize(raw, tool=tool_name, started_at=started_at,
                             started_wall_at=started_wall_at)

        return wrapper

    return decorator
