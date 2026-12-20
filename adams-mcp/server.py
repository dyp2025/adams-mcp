#!/usr/bin/env python3
"""Adams MCP server — interactive-session edition.
Adams MCP server — 交互式会话版。

本进程没有 AI 逻辑，只把几个确定性函数暴露成 MCP 工具。
工具面刻意地窄：**只围绕一个活着的交互式 Adams 会话**。

设计依据（改代码前请先读）：
    AGENTS.md                     行为准则（Adams 语义必须先有来源）
    docs/decisions.md             已定案的设计决定
    docs/adams-facts.md           事实台账（✅实测 / 📖手册 / 👤确认 / ❓）
    docs/tool-naming.md           工具命名规则

绝不 print 到 stdout：stdio 模式下那就是协议通道。日志一律走 stderr。
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
import sys
import time
import winreg
from pathlib import Path

import preflight

from mcp.server import MCPServer
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cmdcheck
import kbload
import paths
import cmdsearch
import fnsearch
import pysearch
import envelope
import eventcheck
import jobs as jobs_mod
import maccheck
import results as results_reader
import session as session_mod
from session import SessionError

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stderr,
    format="%(asctime)s %(levelname)s %(message)s",
)

# 全局规则放 instructions（一次加载），工具描述只讲这一个工具。
# 这样 17 条描述不用各自重复"会话怎么开、2 秒节拍、两种提交模式"。
INSTRUCTIONS = """\
你在通过 MCP 驱动本机一个**活着的 Adams 会话**（Adams View / Adams Car）。

## 基本形状
1. `adams_open` 启动会话、拿 `session_id`；执行类工具都要带它。
2. 用完 `adams_close`，否则进程和 license 会一直占着。
3. 会话可以比 MCP 进程活得久：`adams_list_sessions` / `adams_attach` 能把旧的接回来。
4. `adams_open` 选版本：用户指定了 `version` 就用指定的；没指定时服务端按默认规则选，
   实际版本在返回的 `version` 字段里，要把结果报给用户。要打开模型文件而版本未指定时，
   先 `list_adams_installations` 并向用户确认用哪个。版本清单只列**已注册**的安装
   （未注册的目录仍可用 `version=`/`mdi_bat=` 显式指定）。
5. **开始任何多步 Adams 任务前，若你的环境装有 adams-skill 技能库，先加载
   `adams-agent-workflow` skill**（"不加载之前的会话或记忆"只禁止旧会话记忆，
   不禁止加载 skill）；未装技能库则按本指令的全局规则执行。打开 Car 装配优先用
   `adams_open(module="car", model="mdids://…/X.asy")`，不要让模型自己猜 acar 命令写法。

## 执行
- **命令来源纪律（防幻觉铁律）**：Adams 命令只能来自 `adams_search_commands` 的
  检索结果或 `adams_validate_commands` 通过的脚本——**禁止凭记忆拼写命令名与参数名**
  （`file working_directory`、`file text write string=` 都是不存在的幻觉命令，
  曾经被当成真命令执行）。`adams_validate_commands` 报 error 时不要用
  `pre_validate=False` 硬闯：先确认命令真实存在（换关键词重查 search，或对照
  `adams_dump_macro` 导出的宏源码）。`adams_run_python` 里 `Adams.execute_cmd`
  的执行结果会以 `messages` 字段随返回带回——出现 `error` 消息就说明命令执行失败了。
- 命令通道单次往返约 2 秒，**批量总比逐条快**（`adams_run_commands` 一次往返跑完整个 .cmd）。
- 需要循环/条件/读对象 → `adams_run_python`（这是**任意代码执行**，风险自负）。
  写 Adamspy 代码前先 `adams_search_python_api` 查类/函数的真实名字与签名，不要凭记忆写。
- 不确定命令写法先 `adams_search_commands`；写完先 `adams_validate_commands`（离线、不占 license）。
  `adams_run_commands` 默认自带同样的前置校验，error 级直接拒绝发送；自定义宏/未收录命令用 `pre_validate=False`。
- **Car 打开命令的 URI 契约**：手写 `acar files assembly open` 时 `assembly_name` 必须是
  带双引号的 `mdids://…/X.asy`（或真实的 `.asy` 路径）；裸模型名会被当成 `./名` 并报
  `The assembly file was not found`。搜索结果的 `notes` 与 `validation.issues` 要读；
  校验器报错时不要用 `pre_validate=False` 硬闯。
- 写宏文件先 `adams_validate_macro`：离线校验参数定义与命令名冲突（同名宏会被 Adams 拒绝读入）。
- 写 Car 自定义事件四件套先 `adams_validate_event`：suffix 一致性、loadcase/set_inputs 配对、基类与产品匹配。
- 写建模命令前先 `adams_get_model_info` 确认**单位制**：长度和角度都按它解释，要度数就写 `90d`。
- **弹窗操作：专用路线优先**（Adams 对话框是数据库里的可编程对象）：
  ① 先 `adams_dialog_inspect` 导出对话框结构（控件名/类型/标签/命令）——
  ② 用 `interface` 族命令经 `adams_run_commands` 直接操作：`interface field set`
  写值、`interface push_button execute` 点按钮、`interface dialog_box execute/undisplay`
  执行/关闭、`interface entity modify` 改控件状态。**大多数 Adams 自建对话框
  不需要截图**。截图/坐标点击/打字（adams_screenshot / adams_dialog_click /
  adams_dialog_type）只用于 interface 命令够不到的对话框（原生文件对话框、
  自绘窗口）。interface 路线操作后不必"关闭弹窗"——`dialog_box undisplay` 即可。
- **模态/超时先停下**：`adams_run_commands` 返回 `CHANNEL_BLOCKED`（或超时/无回执）表示
  命令通道可能被未关闭的对话框挡住了。先只调一次 `adams_detect_dialogs`（返回带
  `countermeasures` 对策菜单）——按它选择：① Adams 自建对话框走上面的专用路线
  （inspect + interface 族）；② 单按钮确认类弹窗（Information/警告/覆盖询问）
  用 `adams_dialog_confirm` 一次性回车确认；③ 本会话会反复弹同类窗口时用
  `adams_dialog_autoconfirm(enable=true)` 开启会话级自动确认（动作与弹窗溯源都会留痕，
  随返回可见）；④ 弹窗文本读不到（自绘窗口）或按钮不止一个时，用
  `adams_screenshot(target="dialog", hwnd=...)` 截图直接看按钮与文本，要选
  非默认按钮就用 `adams_dialog_click(x=按钮中心像素x, y=按钮中心像素y)` 按
  坐标点击（与截图同坐标系）；⑤ 弹窗要求输入文本时，先截图定位输入框，
  再 `adams_dialog_type(text=..., x=框中心x, y=框中心y, capture_after=true)`
  点框+输入+截图验证；⑥ 多选项弹窗且默认项拿不准时，把窗口标题
  与镜像文本告诉用户，请用户点击。
  不要写外部 PowerShell/UIAutomation/截图脚本，也不要继续调用 `get_model_info` /
  `run_python` / `run_commands`。模态未关闭时 `adams_get_messages` 的 `messages:[] / size:0`
  可能只是尚未落盘，不是"没有错误"；关闭窗口后再读 `messages.log`。
- **同批调用可能按顺序执行**：不要把 `adams_open` / `adams_run_commands` / `run_python` 等
  可能耗时或阻塞的调用与 `adams_search_*` 等离线检索放在同一个 assistant 批次里；
  先等重调用返回，再做离线检索。

## 长任务：两种提交模式
`adams_submit` 立即返回 `job_id`：
- `interactive`：结果回灌 GUI，但**算完之前会话发不了别的命令**；
- `background`：不占会话，结果**只在 run_dir 的文件里**，GUI 里看不到。
选择规则：算完之前还要不要用这个会话？要 → background；不要 → interactive。
等待用 `adams_job_wait`（分段等，超时返回 `still_running`，别一次等到天荒地老）。

## 结果寻址
- 会话寻址：`adams_get_results(session_id=…)`，读 GUI 里的分析；
- 作业寻址：`adams_get_results(job_id=…)`，**只给文件路径和读法**，不解析 .res。

## 返回值约定
所有工具返回 `{ok, code, message, hint, tool, duration_ms, ...}`。
`ok` 只表示这次调用成功；作业/计算成没成看 `state` 与 `code`，失败时先读 `hint`。
可浏览的资源：`adams://sessions`、`adams://jobs`、`adams://errors`。
"""

mcp = MCPServer("adams", instructions=INSTRUCTIONS)

HERE = Path(__file__).resolve().parent

SEARCH_ROOTS = [
    Path(r"D:\MSC_Software"),
    Path(r"C:\MSC.Software"),
    Path(r"C:\Program Files\MSC.Software"),
    Path(r"D:\MSC.Software"),
]

ERROR_PATTERN = re.compile(
    r"\b(error|failed|failure|singular|not converged|diverged|aborted|license)\b", re.I
)
WARN_PATTERN = re.compile(
    r"\b(warning|warn|redundant|overconstrained|large error)\b", re.I
)

# `command_server start` 不接受端口参数，端口固定 5002，
# 所以一台机器同时只保留一个会话。
_manager: session_mod.SessionManager | None = None


# 弹窗溯源：遇到弹窗时按当时情况追源，不预先穷举。
# 模式匹配覆盖已实证的弹窗调用族：alert()（宏内命令形式）、ALERT()/ALERT2()/
# ALERT3()（函数，数字后缀可省略）、各类 *_alert()（如 ac_file_alert）、
# interface dialog display（dbox 弹窗）。
DIALOG_CALL_RE = re.compile(
    r"(?:alert|ALERT|\w*_alert)\d*\s*\([^\n]{0,240}"
    r"|interface\s+dialog\s+display[^\n]{0,120}",
    re.I,
)
# 作业命令 → 可能弹窗的宏链（已实证；查不到就只报镜像文本，fail-open）。
COMMAND_MACRO_CHAIN = [
    (re.compile(r"\bacar\s+analysis\s+suspension\b", re.I),
     [".ACAR.macros.mac_ana_sus_par_sub", ".ACAR.macros.mac_ass_sus_set"]),
    (re.compile(r"\bacar\s+assembly\s+suspension\s+setup\b", re.I),
     [".ACAR.macros.mac_ass_sus_set"]),
]


def _explain_dialog(session_id: str, payload: dict) -> str | None:
    """弹窗溯源（运行时、best-effort）：镜像文本 + 作业命令 → 宏链弹窗调用。

    通道被模态挡住时 dump 会快速失败（blocked 检查），不会拖慢确认动作。
    """
    parts: list[str] = []
    for m in (payload.get("messages_tail") or [])[-3:]:
        t = (m.get("text") or "").strip()
        if t:
            parts.append(f"消息镜像：{t[:200]}")
    try:
        jobs = _get_jobs().list(session_id=session_id)
    except Exception:  # noqa: BLE001
        jobs = []
    running = [j for j in jobs if j.get("state") in ("accepted", "running")]
    if running:
        cmds = "\n".join(running[0].get("commands") or [])
        names: list[str] = []
        for re_cmd, macros in COMMAND_MACRO_CHAIN:
            if re_cmd.search(cmds):
                names.extend(macros)
        for name in dict.fromkeys(names[:2]):  # 有界：最多 dump 2 个宏
            try:
                dumped = _get_manager().dump_macro(session_id, name)
                if dumped.get("ok") and dumped.get("file"):
                    text = Path(dumped["file"]).read_text(
                        encoding="utf-8", errors="replace")
                    m = DIALOG_CALL_RE.search(text)
                    if m:
                        parts.append(
                            f"作业宏 {name} 含弹窗调用：{m.group(0)[:240]}")
            except Exception:  # noqa: BLE001
                continue
    return "；".join(parts) or None


def _get_manager() -> session_mod.SessionManager:
    global _manager
    if _manager is None:
        _manager = session_mod.SessionManager(
            runs_dir=paths.default_runs_dir(), max_sessions=1,
            dialog_explainer=_explain_dialog)
    return _manager


_job_manager: jobs_mod.JobManager | None = None


def _get_jobs() -> jobs_mod.JobManager:
    global _job_manager
    if _job_manager is None:
        # 窗口探测回调：作业生命周期内（submit 等待期 + 求解等待期）的
        # 弹窗感知。注入 SessionManager 的能力，避免 JobManager 反向依赖。
        def _probe_dialogs(session_id: str):
            try:
                return _get_manager().detect_dialogs(session_id)
            except Exception:  # noqa: BLE001
                return {}
        _job_manager = jobs_mod.JobManager(
            paths.default_runs_dir(), dialog_probe=_probe_dialogs)
    return _job_manager


def _fail(exc: SessionError) -> dict:
    return exc.as_dict()


# --------------------------------------------------------------------------
# 安装扫描
# --------------------------------------------------------------------------
def _version_of(mdi_bat: Path) -> str:
    return mdi_bat.parent.parent.name


def _version_key(mdi_bat: Path) -> tuple[int, tuple[int, ...]]:
    numbers = tuple(int(p) for p in re.findall(r"\d+", _version_of(mdi_bat)))
    return (1, numbers) if numbers else (0, ())


def _candidate_installs() -> list[Path]:
    roots: list[Path] = []
    if os.environ.get("ADAMS_HOME"):
        roots.append(Path(os.environ["ADAMS_HOME"]))
    roots.extend(SEARCH_ROOTS)

    seen, found = set(), []
    for root in roots:
        if not root.is_dir():
            continue
        for pattern in ("*/common/mdi.bat", "*/*/common/mdi.bat"):
            for mdi in root.glob(pattern):
                key = str(mdi.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    found.append(mdi)
    found.sort(key=_version_key, reverse=True)
    return found


@functools.lru_cache(maxsize=1)
def _registered_install_dirs() -> tuple[str, ...] | None:
    """从注册表 Uninstall 项收集 Adams 安装目录（归一化后）。

    三处视图都查（64 位/32 位/当前用户）。整个枚举失败（无权限等）返回
    None，由调用方决定退路——见 _is_registered。
    """
    try:
        dirs: set[str] = set()
        views = (
            (winreg.HKEY_LOCAL_MACHINE,
             r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE,
             r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER,
             r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        )
        for root, path in views:
            try:
                key = winreg.OpenKey(root, path)
            except OSError:
                continue
            try:
                i = 0
                while True:
                    try:
                        name = winreg.EnumKey(key, i)
                        i += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(root, path + "\\" + name) as sub:
                            loc = str(winreg.QueryValueEx(sub, "InstallLocation")[0])
                    except OSError:
                        continue
                    if "adams" in loc.lower():
                        dirs.add(os.path.normcase(os.path.normpath(loc)))
            finally:
                key.Close()
        return tuple(dirs)
    except OSError:
        return None


def _is_registered(mdi_bat: Path) -> bool:
    """这个 mdi.bat 所在版本目录有没有注册表安装记录。

    没有注册信息（None 或空集）时一律视为已注册——只有拿到了**肯定性**
    清单才做过滤，避免在注册表被清理/读不了的机器上把全部安装都误杀掉。
    """
    dirs = _registered_install_dirs()
    if not dirs:
        return True
    install_dir = os.path.normcase(os.path.normpath(str(mdi_bat.parent.parent)))
    return install_dir in dirs


def _normalize_version(name: str) -> str:
    """版本名归一（"2024.1" ≡ "2024_1"，大小写/空格不敏感）。"""
    return str(name).strip().lower().replace(".", "_").replace(" ", "")


def _available_versions() -> list[str]:
    """扫描到的版本名：去重、从新到旧（与 _candidate_installs 同序）。

    有注册表信息时只列**已注册**的安装——没有注册项的目录多为安装不完整
    的残留，不配当"可用"。没有注册信息（注册表读不了/无条目）时不过滤，
    退回全量列表。
    """
    installs = _candidate_installs()
    registered = [m for m in installs if _is_registered(m)]
    if registered:
        installs = registered
    seen, out = set(), []
    for mdi in installs:
        v = _version_of(mdi)
        if v not in seen:
            seen.add(v)
            out.append(v)
    return out


def _resolve_mdi(mdi_bat: str | None, version: str | None) -> tuple[str, str]:
    """把"用哪个 mdi.bat"解析出来。返回 (路径, 选择依据)。

    优先级：mdi_bat（显式路径）> version（短选择器）> 环境变量 ADAMS_MDI
            > 固定偏好路径（若已配置）
            > 扫描到的最新版本兜底。
    """
    if mdi_bat:
        return str(mdi_bat), "mdi_bat"
    installs = _candidate_installs()
    if version:
        want = _normalize_version(version)
        for mdi in installs:
            if _normalize_version(_version_of(mdi)) == want:
                return str(mdi), "version"
        available = _available_versions()
        raise SessionError(
            "VERSION_NOT_FOUND",
            f"没有这个版本的 Adams：{version}。可用版本：{available or '（未扫描到安装）'}",
            requested=version, available=available,
        )
    env = os.environ.get("ADAMS_MDI")
    if env:
        return env, "env"
    # 固定偏好：session.DEFAULT_MDI（公开仓库不再硬编码本机路径，通常为 None）。
    # 路径存在**且已注册**才用它；未注册的目录不参与默认选择。
    preferred = session_mod.DEFAULT_MDI
    if preferred is not None and preferred.is_file() and _is_registered(preferred):
        return str(preferred), "preferred"
    if installs:
        registered = [m for m in installs if _is_registered(m)]
        chosen = registered[0] if registered else installs[0]
        return str(chosen), "newest_fallback"
    return str(preferred) if preferred is not None else "", "preferred"  # 交给 open 的 MDI_NOT_FOUND 报出来


# --------------------------------------------------------------------------
# 工具
# --------------------------------------------------------------------------
# 客户端靠 annotations 分级审批：只读的不该弹确认，能删东西的必须弹。
# 集中在这里而不是散在 17 个装饰器上，是为了**新工具漏设时能被测试抓出来**。
#   read_only_hint  : 不改 Adams / 磁盘状态
#   destructive_hint: 可能丢失状态或数据（关会话、杀进程、执行任意命令）
#   idempotent_hint : 同样参数重复调用结果一致
#   open_world_hint : 能触达会话之外的世界（文件系统、进程、网络）
TOOL_ANNOTATIONS: dict[str, dict] = {
    "list_adams_installations": dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_search_commands":    dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_search_python_api":  dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_validate_commands":  dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_validate_macro":     dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_validate_event":     dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "read_solver_message":      dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_list_sessions":      dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_get_results":        dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_get_messages":       dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_search_functions":   dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_detect_dialogs":     dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_dialog_confirm":     dict(read_only_hint=False, idempotent_hint=False, open_world_hint=False),
    "adams_dialog_autoconfirm": dict(read_only_hint=False, idempotent_hint=True, open_world_hint=False),
    "adams_dialog_inspect":     dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_screenshot":         dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_dialog_click":       dict(read_only_hint=False, idempotent_hint=False, open_world_hint=False),
    "adams_dialog_type":        dict(read_only_hint=False, idempotent_hint=False, open_world_hint=False),
    "adams_solver_status":      dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_dump_macro":         dict(read_only_hint=False, idempotent_hint=True, open_world_hint=True),
    "adams_get_model_info":     dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_car_model_summary":  dict(read_only_hint=False, idempotent_hint=True, open_world_hint=False),
    "adams_job_status":         dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_job_wait":           dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_list_jobs":          dict(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_open":               dict(destructive_hint=False, idempotent_hint=False, open_world_hint=True),
    "adams_adopt":              dict(destructive_hint=False, idempotent_hint=False, open_world_hint=True),
    "adams_attach":             dict(destructive_hint=False, idempotent_hint=True, open_world_hint=False),
    "adams_submit":             dict(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    "adams_run_commands":       dict(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    "adams_run_python":         dict(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    "adams_close":              dict(destructive_hint=True, idempotent_hint=True, open_world_hint=False),
    "adams_recover":            dict(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    "adams_job_cancel":         dict(destructive_hint=False, idempotent_hint=True, open_world_hint=False),
}


def _tool(fn):
    """注册工具：套返回信封 + 加 annotations。

    工具名沿用函数名（见 docs/tool-naming.md），annotations 从 `TOOL_ANNOTATIONS`
    查表——漏登记的会在 `tests/test_mcp_surface_offline.py` 里直接失败。
    """
    hints = TOOL_ANNOTATIONS.get(fn.__name__, {})
    annotations = ToolAnnotations(**hints) if hints else None
    return mcp.tool(annotations=annotations)(envelope.wrap(fn.__name__)(fn))


def _tool_image(fn):
    """像 _tool 一样注册，但允许返回 CallToolResult（含 ImageContent）。

    用于 adams_screenshot：图片必须以内容块返回，模型才看得见；信封
    走同一条 normalize 管线，作为 TextContent 附在图片后面。
    """
    hints = TOOL_ANNOTATIONS.get(fn.__name__, {})
    annotations = ToolAnnotations(**hints) if hints else None

    @functools.wraps(fn)
    def wrapper(*args, **kwargs) -> CallToolResult:
        started_at = time.perf_counter()
        started_wall_at = time.time()
        try:
            raw = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - 兜住一切，会话不受影响
            raw = envelope.fail(
                "INTERNAL_ERROR",
                f"{type(exc).__name__}: {exc}",
                hint="工具体内异常已被捕获，会话未受影响；请连同参数一起报告。",
                tool_detail={"args": repr(args)[:400], "kwargs": repr(kwargs)[:400]},
            )
        if isinstance(raw, CallToolResult):
            return raw
        if not isinstance(raw, dict):
            raw = {"ok": True, "value": raw}
        out = envelope.normalize(raw, tool=fn.__name__, started_at=started_at,
                                 started_wall_at=started_wall_at)
        return CallToolResult(content=[
            TextContent(type="text", text=json.dumps(out, ensure_ascii=False))])
    return mcp.tool(annotations=annotations)(wrapper)


@_tool
def list_adams_installations() -> dict:
    """列出本机安装的 Adams 版本以及各自的 mdi.bat 路径。

    **什么时候用**：用户要指定用哪个 Adams 版本，或 adams_open 报找不到 mdi.bat。
    **返回**：按版本从新到旧排列。`default` 是 **adams_open 实际会用的那个**，
    与 adams_open 走同一套解析（依据见 `effective_source`），设了环境变量
    `ADAMS_MDI` 时不一定是版本号最高的那个；`effective_mdi` 是最终路径。
    每条安装带 `registered`：该版本是否由安装程序正常注册（未注册的多为
    安装不完整的目录）；`registered_count` 是 registered=true 的数量。
    """
    installs = [
        {"version": _version_of(m), "mdi_bat": str(m),
         "exists": m.is_file(), "registered": _is_registered(m)}
        for m in _candidate_installs()
    ]

    # 与 adams_open 共用同一套解析，保证"报告的默认"就是"实际会用的"。
    effective, effective_source = _resolve_mdi(None, None)
    default = next(
        (
            i
            for i in installs
            if os.path.normcase(os.path.abspath(i["mdi_bat"]))
            == os.path.normcase(os.path.abspath(effective))
        ),
        None,
    )
    # 有效路径不在扫描目录里（非标准安装）时，如实报出，而不是拿 newest 顶替。
    if default is None:
        effective_path = Path(effective)
        if effective_path.is_file():
            default = {
                "version": _version_of(effective_path),
                "mdi_bat": str(effective_path),
                "exists": True,
            }
    return {
        "count": len(installs),
        "registered_count": sum(1 for i in installs if i["registered"]),
        "default": default,
        "effective_mdi": effective,
        "effective_source": effective_source,
        "installations": installs,
    }


@_tool
def adams_open(
    module: str = "view",
    model: str | None = None,
    mode: str | None = None,
    mdi_bat: str | None = None,
    version: str | None = None,
    port: int = 5002,
    timeout_s: int = 180,
) -> dict:
    """打开一个可交互的 Adams 会话（View 或 Car），等它就绪后返回 session_id。

    会启动 Adams 进程（占一份 license、弹出窗口），并自动开启 command server。

    **module**：`view`（默认）或 `car`。未登记的模块直接拒绝，不启动进程。
    **model**：
        View：位置参数，启动时加载（`.bin`）。
        Car：**不是**位置参数，就绪后执行 `acar files assembly open`（`.asy`）
             或 `template open`（`.tpl`，需 `mode="template"`）。
             打开结果在 `model_open` 里；打开失败**不关会话**，可换一个重试。
    **mode**：Car 的界面模式 `standard` / `template`，其它模块无此参数。

    **选版本**（想开特定版本时用 `version`）：
        `version`：按版本名选，如 `version="2020"`；"2024.1" 与 "2024_1" 等价。
                   没有这个版本会返回 `VERSION_NOT_FOUND` + 可用版本清单。
        `mdi_bat`：非标准安装（扫描不到）时的逃生口，直接给 mdi.bat 路径。
        都不给时：环境变量 `ADAMS_MDI` → 扫描到的已注册最新版本兜底。
        实际用的是哪个在返回的 `mdi_selected_by` 里。
        本机装了哪些版本：`list_adams_installations`。
        注意：默认与兜底只从**已注册**的安装里选（安装程序正常注册的版本）；
        未注册的目录不在清单里，但仍可用 `version=` 或 `mdi_bat=` 显式指定。

    **用户没指定版本时**：先按默认开，把返回里的 `version` 报给用户。
        但用户要打开**模型文件**（给了 `model`）而版本没指定时，先调
        `list_adams_installations` 并向用户确认用哪个版本。

    **什么时候用**：接下来要反复发命令、改模型、跑仿真、看结果。
    **什么时候别用**：只跑一次脚本就走——用 background 作业，别开 GUI。

    **返回**：`session_id`、`module`、`mode`、`process_pid`、`workspace`、
             `version`（实际选中的版本名）、`mdi_bat`、`available_versions`
             （本机可选版本，从新到旧，只含已注册安装）、`mdi_selected_by`
             （version/mdi_bat/env/newest_fallback）；
             给了 Car 模型时另有 `model_command`、`model_open`。
    **失败**：`VERSION_NOT_FOUND` / `PORT_BUSY` / `NOT_READY` / `MDI_NOT_FOUND` /
             `MODEL_KIND_UNSUPPORTED` 等，完整清单见资源 `adams://errors`。
    """
    try:
        mdi, how = _resolve_mdi(mdi_bat, version)
    except SessionError as exc:
        return _fail(exc)
    try:
        payload = _get_manager().open(
            module=module, model=model, mode=mode, mdi_bat=mdi,
            port=port, timeout_s=float(timeout_s),
        )
    except SessionError as exc:
        return _fail(exc)
    payload["mdi_selected_by"] = how
    payload["version"] = _version_of(Path(mdi))
    payload["mdi_bat"] = mdi
    payload["available_versions"] = _available_versions()
    payload["next_step"] = (
        "首次写 Adams 命令前，若装有 adams-skill 技能库先加载 adams-agent-workflow skill（fresh no-memory ≠ 不加载 skill）。"
        "Car 模型优先用 adams_open(model=\"mdids://…/X.asy\") 打开。"
    )
    return payload


@_tool
def adams_run_commands(
    session_id: str, commands: list[str], timeout_s: int = 600, pre_validate: bool = True
) -> dict:
    """在已打开的会话里执行一批 Adams 命令，失败时告诉你是第几条出错。

    **单条命令**直接 inline 发送（不写文件）；**多条命令**才写进一个 .cmd 文件再一次性执行
    ——单次往返约 2 秒，所以批量远比逐条快。每条命令必须是**单行**；多条命令请放进列表。

    **pre_validate**（默认 True）：发送前用 adams_validate_commands 的同一套
    离线校验器检查整批脚本（不占 license、不碰会话）。有 error 级问题直接
    拒绝发送，返回 `VALIDATION_REJECTED` + `validation.issues`；warning 不拦，
    随结果附在 `validation` 里。校验器不认识的命令（自定义宏、未收录命令）
    用 `pre_validate=False` 跳过。

    **什么时候用**：执行确定的 Adams 命令语言（建模、改参数、跑仿真、写文件）。
    **什么时候别用**：需要循环、条件、字符串处理 → 用 adams_run_python；
                    要读仿真结果 → 用 adams_get_results。
    **单位**：数值不写单位时按**模型当前单位制**解释，**角度也跟随该单位制**
             （可能是弧度，也可能是度——写角度前先确认）。要写死度数就用 `90d` 这种形式。
    **返回**：`ok`、`command_count`、`validation`（pre_validate 时）；失败时附
              `rejected`（被拒的那一行，若定位得到）与 `error`（原始报错）以及
              `errors`（从消息镜像捞到的错误列表）。有错误原因时 hint 会指向
              error/rejected；若日志里定位不到，会给出带 since_offset 的
              adams_get_messages 调用提示，而不是指向 null；
    **失败码**：`CHANNEL_BLOCKED`（通道无回执且有对话框；先处理窗口，后续通道类调用会
              立即同样失败，不会继续等待）；`CWD_CHANGED_BATCH_ABORTED`（批内命令改变
              当前目录导致 Adams 无法重开 .cmd，后续命令可能未执行）。`CHANNEL_BLOCKED`
              时若 `dialog_text_available:false`，说明是自绘窗口、文本读不到——请用户查看
              并关闭，不要改去写 PowerShell/UIAutomation/截图脚本。
    **注意**：批次里某条命令报错时整批返回失败（`CMD_FAILED` + `rejected` 指向
         出错那条），但 Adams 会继续执行完整批——错误之前/之后的命令可能都
         已生效。**只重发出错的那条**，不要原样重试整批。
    """
    # 先确认会话存在：未知会话优先报 UNKNOWN_SESSION，别被校验结果抢了风头。
    try:
        _get_manager().describe(session_id)
    except SessionError as exc:
        return _fail(exc)

    validation = None
    if pre_validate:
        report = cmdcheck.validate_text("\n".join(commands))
        if not report.get("ok"):
            return envelope.fail(
                "VALIDATION_REJECTED",
                f"离线校验发现 {report['errors']} 个 error 级问题，未发送到会话",
                validation={
                    "errors": report["errors"],
                    "warnings": report["warnings"],
                    "issues": report["issues"][:10],
                },
                hint="先修 error 再重试；确属校验器误报（自定义宏/未收录命令）时用 pre_validate=False 跳过。",
            )
        validation = {"errors": 0, "warnings": report["warnings"]}
        if report["warnings"]:
            validation["issues"] = [
                i for i in report["issues"] if i["severity"] == "warning"
            ][:10]

    try:
        payload = _get_manager().run_commands(session_id, commands, timeout_s=float(timeout_s))
    except SessionError as exc:
        return _fail(exc)
    if validation is not None:
        payload["validation"] = validation
    return payload


@_tool
def adams_run_python(session_id: str, code: str, timeout_s: int = 300) -> dict:
    """在会话里执行一段 Python，返回 stdout、错误和 traceback。

    这是权限最大的通道：脚本运行在 Adams 自带的 Python 里，可以直接使用
    `Adams` 对象（Adamspy 接口），能访问文件系统、能执行任何命令语言。

    **什么时候用**：需要循环/条件/字符串处理；需要按名字枚举模型对象；
                    需要走 Adamspy 的对象接口而不是命令语言。
    **什么时候别用**：只是几条确定的命令 → 用 adams_run_commands 更直接。
    **执行契约（写代码前必读）**：脚本**顶层直接执行，不会自动调用 `main()`**；
            结果用 `print` 输出到 stdout（函数的 `return` 值被静默丢弃，
            只定义函数不调用 = 什么都不会发生）。
    **返回**：`ok`（以脚本自己写回的结果为准，不以协议回执为准）、`stdout`、
             `error`、`traceback`、`messages`（本段代码执行期间的消息镜像增量，
             含 `Adams.execute_cmd` 的失败证据）。
    """
    try:
        return _get_manager().run_python(session_id, code, timeout_s=float(timeout_s))
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_get_results(
    session_id: str | None = None,
    model: str | None = None,
    analysis: str | None = None,
    keys: list[str] | None = None,
    downsample: int = 200,
    key_filter: str | None = None,
    job_id: str | None = None,
    max_keys: int = 100,
    summary_only: bool = False,
    max_series_points: int = 1000,
) -> dict:
    """读取仿真结果。两种寻址方式，返回结构同形。

    **会话寻址**（`session_id` + 可选 `model`/`analysis`）：从会话的 Adamspy
    （`Adams.Models[m].Analyses[a].results`）取，不解析 `.res`，因此结果必须来自
    **当前会话跑过的仿真**。给 `keys` 返回曲线与统计，不给返回清单。

    **作业寻址**（`job_id`）：后台作业的结果不在会话里，本工具**只返回文件位置和
    读法**，不做解析。返回 `results_file`、`msg_file`、
    `artifacts`、`reader`，由调用方用独立库读取。

    **参数**：
        analysis：不传则用最新一次（通常名为 `Last_Run`）。
        keys：结果分量路径，例如 `TIME`、`p1_XFORM.psiv_x`；
              不确定就先不传，先拿清单。
        key_filter：清单模式的通配筛选（大小写不敏感，fnmatch 语法；
              如 `*yaw*`、`testrig.*`）。整车分析清单可达两万行——
              **先 filter 再挑 keys**，别裸拿全量清单。
        downsample：每根曲线最多保留多少个点。
        max_keys：清单模式最多返回多少条（默认 100，上限 1000）。即使
                key_filter 命中很多也只回前 max_keys 条；total_keys /
                matched_keys / returned_keys / keys_truncated 会如实给出。
        summary_only：取值模式 true 时只回 summary/units/points，不回
                series；先做统计检查时用它最省上下文。此时明确带
                `series_omitted:true`、`series_returned_points:0`、
                `series_points_available`（降采样后原本可返回的点数）
                且 `truncated:false`（没有返回 series，不存在被截断的输出）。
        max_series_points：取值模式返回的 series 总点数预算（默认 1000，
                上限 4000）。超预算会均匀降采样并标 series_truncated=true；
                summary 仍是原始全量数据的统计。
    **返回**：清单模式下是 `keys`；取值模式下是 `units`、`series`、`summary`、
             `missing`、`truncated`（仅实际操作返回 series 时才表示降采样截断）、
             `series_truncated`；summary_only 时以 `series_omitted:true` 和
             `series_returned_points:0` 为准。
             清单模式另有 `total_keys`、`matched_keys`、`returned_keys`、
             `keys_truncated`。作业寻址时是 `source="file"` + 文件清单。
    """
    if job_id:
        try:
            job = _get_jobs().describe(job_id)
        except KeyError:
            return envelope.fail("UNKNOWN_JOB", f"没有这个作业：{job_id}")

        run_dir = Path(job["run_dir"])
        res_files = [a for a in job.get("artifacts", []) if a["name"].lower().endswith(".res")]
        msg_files = [a for a in job.get("artifacts", []) if a["name"].lower().endswith(".msg")]
        if not res_files and job["state"] in ("accepted", "running"):
            return envelope.fail(
                "RESULTS_NOT_READY",
                f"作业还没产出 .res（state={job['state']}）",
                job_id=job_id, run_dir=str(run_dir), state=job["state"],
                hint="先 adams_job_wait；后台求解器可能需要几分钟到几小时。",
            )
        if not res_files:
            return envelope.fail(
                "NO_RESULT_FILE",
                "作业已结束，但目录里没有 .res",
                job_id=job_id, run_dir=str(run_dir), state=job["state"],
                artifacts=job.get("artifacts", []),
            )
        return {
            "ok": True,
            "source": "file",
            "job_id": job_id,
            "state": job["state"],
            "run_dir": str(run_dir),
            "results_file": str(run_dir / res_files[0]["name"]),
            "msg_file": str(run_dir / msg_files[0]["name"]) if msg_files else None,
            "artifacts": job.get("artifacts", []),
            "reader": "res_file_parser",
            "hint": "MCP 不解析 .res，用独立库读取，"
                    "返回结构与 results.py 的会话结果保持一致。",
        }

    if not session_id:
        return envelope.fail(
            "MISSING_ARGUMENT",
            "二选一：session_id（会话结果）或 job_id（后台作业产物）",
        )
    try:
        payload = results_reader.read(
            _get_manager(),
            session_id,
            model=model,
            analysis=analysis,
            keys=keys,
            downsample=downsample,
            key_filter=key_filter,
            max_keys=max_keys,
            summary_only=summary_only,
            max_series_points=max_series_points,
        )
    except SessionError as exc:
        return _fail(exc)

    # 清单筛选/截断、曲线取值的 summary_only/点数预算都在 results_reader.read
    # 内部完成，保证所有调用路径都受同一份输出预算约束。

    # 取值模式 + 全部 missing：key 名大概率与清单不一致，给提示而非沉默。
    if payload.get("ok") and payload.get("missing") and keys:
        have_any = any(v for v in (payload.get("series") or {}).values())
        if not have_any:
            payload["note"] = (
                "请求的 key 全部未命中——key 名与结果清单不一致（大小写/前缀），"
                "或结果为磁盘模式（disk_based_results=yes 时 values 为空）。"
                "先不带 keys 拿清单，用清单里的名字重试。"
            )
    return payload


@_tool
def adams_get_model_info(session_id: str) -> dict:
    """看这个会话现在载入的是什么：模型、**单位制**、零件、分析。

    **为什么需要它**：单位是**会话事实**——同一个会话换一个模型，长度单位可能是
    mm 也可能是 m，角度可能是 Degree 也可能是 rad。写建模命令之前问一次，
    比假设安全（数值不写单位时就按这套单位制解释）。

    **什么时候用**：接管一个陌生会话之后、换模型之后、要按绝对尺寸建模之前。

    **返回**：`model`、`units{length,mass,force,time,angle,frequency,consistency_factor}`、
             `parts`（最多 50 个）、`analyses`（最近 50 个）、`adopted`、`product`、`cwd`、
             `closed_information_windows`（读取过程中 Adams 顺带弹出的 Information
             窗口已自动关闭的标题清单——这是普通窗口清理，不是确认动作；Question/Error
             等有意义的弹窗不受影响）。
    **注意**：读单位只回答"当前是什么"，**不会改**模型设置。
    """
    try:
        return _get_manager().model_info(session_id)
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_get_messages(
    session_id: str,
    since_offset: int = 0,
    severity: str | None = None,
    limit: int = 50,
) -> dict:
    """读会话消息窗口镜像的增量：提示、警告、错误、宏缺参提示，跨所有执行通道。

    镜像由会话就绪时自动开启（`file log_file messages_include=on`），
    把消息窗口内容实时落盘到会话 workspace 的 messages.log。
    **模态窗口未关闭时 messages.log 可能尚未落盘**：`messages:[] / size:0` 不代表没错误；
    此时返回可能带 `channel_blocked:true` 与 hint。先让用户处理窗口，关闭后再重读。

    **什么时候用**：命令"成功"但没效果（怀疑宏静默失败）；job 挂起想确认
    Adams 侧发生了什么；想知道宏执行到哪一步（进度消息也在镜像里）。
    **什么时候别用**：job 正常等待时不要拿它轮询——`adams_job_wait` 的状态
    与报错已包含消息检测（缺参终止会直接判 MACRO_PROMPT）。
    **增量用法**：把返回的 `size` 作为下一次的 `since_offset`。
    **severity**：`error` / `warning` / `info` / `prompt`，不传返回全部。
    """
    try:
        payload = _get_manager().read_messages(session_id, since_offset=since_offset)
    except SessionError as exc:
        return _fail(exc)
    messages = payload.get("messages", [])
    if severity:
        messages = [m for m in messages if m.get("severity") == severity]
    if limit and len(messages) > limit:
        payload["truncated"] = True
        messages = messages[-limit:]
    payload["messages"] = messages
    return payload


@_tool
def adams_detect_dialogs(session_id: str) -> dict:
    """枚举会话进程的可见窗口（标题+屏幕矩形）。

    **什么时候用**：想知道 Adams 界面上弹了什么窗口（如宏缺参的输入框、
    信息提示）。**注意**：Adams 的 Information/Message 窗口**不是模态的**，
    不影响命令通道——检测到窗口 ≠ 会话卡住，**不需要 recover**；
    作业失败原因看 job 的 `message`，修正后直接重提即可。
    "会话卡住"的唯一判据是命令通道无响应（`adams_run_commands` 超时）。
    **返回**：`windows`（全部可见窗口）、`dialog_windows`（主窗口与消息
             窗口之外的其他窗口标题）、`has_dialogs`、`dialog_details`/`dialog_texts`
             （尽力读取的对话框文本）、`dialog_text_available`（false 表示窗口可能是
             自绘、文本读不到，需用户查看）、`messages_tail`/`messages_size`（模态未关闭
             时可为空）、`channel_blocked`（只有"通道超时无回执 + 当时的窗口仍在"才为
             true；单纯的 has_dialogs 可能只是非模态窗口）。
    """
    try:
        return _get_manager().detect_dialogs(session_id)
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_solver_status(session_id: str, sample_s: float = 5.0) -> dict:
    """采样会话进程树，区分「求解中 / 空闲挂起 / 进程已死」。

    **什么时候用**：job 还在 waiting 时想确认求解器到底在不在算。
    **什么时候别用**：别拿它轮询——job 正常等待交给 `adams_job_wait`。
    **返回**：`verdict`（busy=CPU 在涨大概率在算 / idle=进程在但没动静 /
             absent=进程没了）、`children`（子进程清单）、`cpu_ticks_delta`。
    """
    try:
        return _get_manager().solver_status(session_id, sample_s=float(sample_s))
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_dump_macro(session_id: str, macro_name: str, file_name: str | None = None) -> dict:
    """把宏定义导出到文本文件，用于定位宏"静默失败"（检查点 return）。

    **什么时候用**：命令返回成功但没效果，怀疑宏内部某个前置检查静默退出时。
    **macro_name** 用完整路径（如 `.ACAR.macros.mac_ana_ful_imp_sub`）——
    `adams_search_commands` 查到的 `source` 字段就是它。
    **返回**：`file`（导出文件路径）、`size`。文件是 `list_info macro` 的原样输出。
    """
    try:
        return _get_manager().dump_macro(session_id, macro_name, file_name=file_name)
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_car_model_summary(session_id: str, include_report: bool = False,
                            detail: str = "summary") -> dict:
    """读 Car 会话里已打开模型的**结构化摘要**：装配的子系统清单/角色/变体、
    每个子系统的元素分类计数与样本、硬点坐标、部件质量、约束连接（I/J marker）、
    communicator 清单与匹配报告、参数变量样本、单位制。

    **什么时候用**：agent 在 Car 会话里做"案例式改造"之前的模型理解步骤；
    提问候选（改哪个子系统/哪个硬点）从摘要生成。

    **参数**：
        include_report：是否同时做 communicator 对账并附报告（默认 False；
            只有确实需要匹配报告时才设 True）。summary 模式下报告也会裁剪。
        detail："summary"（默认）返回紧凑摘要——element_counts 只取数量最多的
            前 15 类，样本/硬点/部件/约束/communicator/参数变量仅留少量示例，
            并带 summary_trimmed_from 等计数；"full" 返回完整结构。
    **返回**：`path`（assembly/template）、`model_full_name`、`units`、
    `subsystems[]`（含 element_counts/element_samples/hardpoints/parts/joints/
    communicators/parameter_variables；summary 模式为裁剪版）、
    `communicator_report`（include_report 时；summary 模式另有 counts/truncated）。
    **注意**：模板会话返回模板级枚举（element_counts 等）；摘要只取样本与计数，
    全量枚举不进上下文。仅对 Adams Car 会话有效。
    """
    try:
        return _get_manager().car_model_summary(
            session_id, include_report=include_report, detail=detail)
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_close(session_id: str, force: bool = False) -> dict:
    """关闭会话：停掉 command server、结束 Adams 进程、释放 license。

    **什么时候用**：活干完了。请务必调用，否则进程和 license 会一直占着。
    **参数**：`force=True` 跳过优雅停止、直接杀进程（会话已卡死时用）。
    **失败**：若 session_id 只在磁盘记录里、当前 MCP 进程尚未接管，返回
              `SESSION_NOT_ATTACHED` 并提示先 adams_attach(probe=false)（或
              adams_adopt）再 close；不会按陈旧记录直接杀进程，避免 PID 复用误伤。

    **接管来的会话（adopted）行为不同**：默认只解除认领（`DETACHED`），
    不杀进程、不停服务、不动你未保存的模型；要真关掉必须 `force=True`。
    """
    try:
        running_bg = [
            j for j in _get_jobs().list(session_id=session_id)
            if j.get("mode") == "background"
            and j.get("state") in ("accepted", "running")
        ]
        payload = _get_manager().close(session_id, force=force)
        if payload.get("ok") and running_bg:
            ids = [j["id"] for j in running_bg]
            payload["background_jobs_running"] = ids
            payload["hint"] = (payload.get("hint") or "") + (
                f"本会话还有 {len(ids)} 个 background 作业未完成（{', '.join(ids)}）。"
                "关闭会话会终止其求解进程，这些作业将因无产物而超时。")
        return payload
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_dialog_inspect(session_id: str, name: str | None = None) -> dict:
    """导出对话框结构与控件属性（弹窗操作的**专用路线第一步**）。

    Adams 的对话框是数据库里的可编程对象：本工具枚举控件并逐个导出
    属性（类型/标签/命令/preload/可编辑性等）——拿到结构后，agent 用
    `interface` 族命令经 `adams_run_commands` 直接操作，**大多数 Adams
    对话框无需截图**：
    - 写值：`interface field set field_name=... strings="..." action=replace execute=yes`
    - 点按钮：`interface push_button execute push_button_name=... action=single_click`
    - 执行/关闭对话框：`interface dialog_box execute dialog_box_name=... undisplay=yes`
    - 控件状态：`interface entity modify entity=... enabled=no`
    
    **参数**：`name` 缺省时列出 .gui 下所有对话框（含 title），最多 30 个。
    **什么时候用**：遇到 Adams 自建对话框（建模对话框、参数面板、macro
    弹窗）时，先本工具看结构再走 interface 命令；截图/点击/打字工具只留给
    interface 命令够不到的对话框（原生文件对话框、自绘窗口）。
    """
    try:
        out = _get_manager().dialog_inspect(session_id, name=name)
    except SessionError as exc:
        return envelope.fail(exc.code, exc.message)
    return out


@_tool_image
def adams_screenshot(
    session_id: str,
    target: str = "view",
    name: str | None = None,
    hwnd: int | None = None,
    format: str = "png",
) -> CallToolResult:
    """对会话截图，图片以图像内容返回（模型可直接看见）。

    两条路线：target=view/window/page 走 Adams 引擎渲染
    （hardcopy，遮挡无关、~1s）；target=dialog 走 PrintWindow 窗口抓取
    （hardcopy 不覆盖对话框）。

    **参数**：
    - `target`：view=单个视图（默认 .gui.main.front）；window=整窗
      （含工具栏与多视图布局，默认 .gui.main）；page=PostProcessor 绘图页
      （窗口需已打开，用 `name` 给页面名，view_name 对绘图视图无效）；
      dialog=对话框（用 `hwnd` 指定，缺省取当前检测到的第一个对话框）。
    - `name`：view/window/page 的对象名（缺省用上面默认值）。
    - `hwnd`：对话框窗口句柄（target=dialog 时用；来源：adams_detect_dialogs）。
    - `format`：png / jpg / bmp（dialog 恒为 png）。

    **什么时候用**：建模后验证几何真的变了；仿真后看结果视图；绘图页内容；
    弹窗文本读不到时看按钮（配合按钮矩形坐标可做多按钮决策）。

    **返回**：图像内容块 + 文本信封（target/method/object/hwnd/title/rect/
    width/height/path）。失败时只返回文本信封（is_error）。
    **陷阱**：产物经过 magic bytes 校验——未显示的目标会静默产出 0 字节
    文件或 PDF 冒充 .png，此时报 SCREENSHOT_INVALID_ARTIFACT 而不是交坏图。
    """
    try:
        out = _get_manager().screenshot(
            session_id, target=target, name=name, hwnd=hwnd, fmt=format)
    except SessionError as exc:
        out = envelope.fail(exc.code, exc.message)
    if not out.get("ok"):
        return CallToolResult(
            is_error=True,
            content=[TextContent(
                type="text", text=json.dumps(out, ensure_ascii=False))])
    mime = out.pop("mime", "image/png")
    data = out.pop("image_base64", None)
    return CallToolResult(content=[
        ImageContent(type="image", data=data or "", mimeType=mime),
        TextContent(type="text", text=json.dumps(out, ensure_ascii=False)),
    ])


@_tool
def adams_dialog_click(session_id: str, x: int, y: int,
                       hwnd: int | None = None) -> dict:
    """按坐标点击对话框按钮（消息级投递，不动真实鼠标）。

    **坐标空间**：与 `adams_screenshot(target="dialog")` 返回的图一致——
    原点在窗口左上角（含标题栏），单位像素。把按钮中心在图里的像素坐标
    传进来即可；内部会换算成客户区坐标投递 WM_LBUTTONDOWN/UP。

    **参数**：
    - `x` / `y`：按钮中心的像素坐标（必填）。
    - `hwnd`：目标窗口句柄（缺省取当前检测到的第一个对话框；来源：
      adams_detect_dialogs 或 screenshot 信封）。

    **什么时候用**：多按钮弹窗要选**非默认**按钮（Apply/Close/No 等），
    先截图看按钮位置，再按坐标点击。单按钮确认仍优先用
    `adams_dialog_confirm`（回车=默认按钮，无需坐标）。

    **返回**：`clicked_at_window_coords` / `clicked_at_client_coords` +
    `dialog_state_after`（点击后重扫的窗口状态：has_dialogs=false 表示
    弹窗已关闭）。若弹窗仍在，说明坐标没落在按钮上——重新截图再点。
    **安全**：只向当前窗口清单里的 hwnd 投递；窗口已消失会拒绝或落空，
    不可能点到别的东西。
    """
    try:
        out = _get_manager().dialog_click(session_id, hwnd=hwnd, x=x, y=y)
    except SessionError as exc:
        return envelope.fail(exc.code, exc.message)
    return out


@_tool_image
def adams_dialog_type(
    session_id: str,
    text: str,
    hwnd: int | None = None,
    x: int | None = None,
    y: int | None = None,
    clear_chars: int = 0,
    capture_after: bool = False,
) -> CallToolResult:
    """向对话框的输入控件输入文本（像人打字一样，消息级投递）。

    **机制**：可选先按 (x, y) 点击输入框获得焦点（坐标空间同截图），
    再逐字符投递 WM_CHAR——Qt 按焦点控件插入文本，不需要修饰键状态；
    可选先退格 clear_chars 次清空旧内容。

    **参数**：
    - `text`：要输入的文本（支持中文等 Unicode）。
    - `x` / `y`：输入框中心的截图像素坐标（必成对；不给则直接向当前焦点输入）。
    - `clear_chars`：输入前先退格 N 次（清掉框里旧内容）。
    - `capture_after`：true 时附带输入后的对话框截图（图像内容块），
      可直接看见框里的文本验证效果。
    - `hwnd`：目标窗口句柄（缺省取当前检测到的第一个对话框）。

    **什么时候用**：弹窗要求输入文本（如宏缺参的 "Enter text" 提示、
    带输入框的对话框）。先 adams_screenshot 看布局定位输入框，再点框+输入。
    **注意**：只负责输入，不点按钮；输入后看截图确认，再决定点哪个按钮提交。
    """
    try:
        out = _get_manager().dialog_type(
            session_id, text=text, hwnd=hwnd, x=x, y=y,
            clear_chars=int(clear_chars or 0), capture_after=bool(capture_after))
    except SessionError as exc:
        out = envelope.fail(exc.code, exc.message)
    if not out.get("ok"):
        return CallToolResult(
            is_error=True,
            content=[TextContent(
                type="text", text=json.dumps(out, ensure_ascii=False))])
    cap = out.pop("capture_after", None)
    if cap and cap.get("image_base64"):
        data = cap.pop("image_base64")
        mime = cap.pop("mime", "image/png")
        out["capture_after"] = cap
        return CallToolResult(content=[
            ImageContent(type="image", data=data, mimeType=mime),
            TextContent(type="text", text=json.dumps(out, ensure_ascii=False)),
        ])
    return CallToolResult(content=[
        TextContent(type="text", text=json.dumps(out, ensure_ascii=False))])


@_tool
def adams_dialog_confirm(session_id: str) -> dict:
    """一次性确认当前模态对话框：对候选窗口发回车（=默认按钮）。

    **什么时候用**：`adams_run_commands` 返回 `CHANNEL_BLOCKED`、`countermeasures`
    提示模态窗口挡路时，且弹窗是**单按钮确认类**（Information/警告/覆盖询问等）——
    调用本工具立即确认并解除阻塞，不用人工。
    **返回**：与 `adams_detect_dialogs` 同构，另带 `auto_confirmed`（逐窗动作结果：
    是否投递、是否关闭）、`dialog_explanation`（弹窗溯源：消息镜像文本 + 作业宏链里的
    弹窗调用）、`autoconfirm_log`；动作全部写进 `runs/<sid>/autoconfirm.log`。
    **注意**：回车=默认按钮。多按钮弹窗若默认项不是你要选的，先看
    `dialog_explanation` 再决定，拿不准就把窗口标题与镜像文本告诉用户，请用户点击。
    """
    try:
        return _get_manager().confirm_dialogs_now(session_id)
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_dialog_autoconfirm(session_id: str, enable: bool) -> dict:
    """会话级开关：自动确认模态对话框（单按钮语义：回车=默认按钮）。默认关。

    开启后：`adams_detect_dialogs`、作业派发/等待期间的周期窗口检测，发现模态对话框时
    自动发回车确认，并把「弹窗溯源（镜像文本+作业宏链）+ 动作结果」写进
    `runs/<sid>/autoconfirm.log`，随 `detect_dialogs` 返回可见（`auto_confirmed` /
    `dialog_explanation` / `autoconfirm_log`）。开关持久化到 session.json，跨 MCP
    重启保留；可随时关闭。
    **自动确认 = 记录 + 继续，不是忽略**：弹窗文本与动作都留痕。
    **注意**：只按默认按钮；多按钮弹窗的非默认选项用 `adams_dialog_click`
按坐标点击，或把窗口内容告诉用户请用户点击。
    """
    try:
        state = _get_manager().set_dialog_autoconfirm(session_id, bool(enable))
        return {
            "ok": True, "code": "OK", "session_id": session_id,
            "dialog_autoconfirm": state,
            "note": (
                "已开启会话级自动确认：检测到模态对话框即回车确认并留痕（记录+继续，不是忽略）。"
                if state else "已关闭会话级自动确认。"),
        }
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_list_sessions(include_closed: bool = False,
                        detail: str = "compact") -> dict:
    """列出 Adams 会话，默认只返回**活跃会话的紧凑清单**。

    信息来自 `runs/*/session.json`（runs 默认在 %LOCALAPPDATA%dams-mcp
uns，会话落盘的"身份证"）+ 进程探活，
    所以 MCP 进程重启之后仍然看得到上一轮的会话。

    **什么时候用**：`adams_open` 返回 PORT_BUSY；或不确定有没有残留会话要清理；
    或 MCP 重启后想把旧会话接回来。
    **参数**：
        include_closed：是否包含历史 closed 记录（默认 False；通常不需要）。
        detail："compact"（默认）每项只含 session_id、status、alive、module、
                product、product_label、mode、model、adopted、age_s；
                "full" 返回原全部字段（含 pid/port/workspace/msg_log 等）。
    **返回**：`sessions[]`（本次筛选后的列表）、`count`（本次返回数）、
              `total_count`（全部记录数）、`active_count`、`closed_count`。
              active 指 status 不为 closed 或 alive 为 true 的会话。
    **注意**：`alive` 只看进程在不在，**不探端口**（探活要 15 秒，不适合列表）。
    """
    try:
        all_sessions = _get_manager().list_sessions()
        if detail not in ("compact", "full"):
            return envelope.fail(
                "INVALID_ARGUMENT", "detail 只能是 \"compact\" 或 \"full\"",
                detail=detail)
        active = [s for s in all_sessions
                  if s.get("status") != "closed" or s.get("alive")]
        selected = all_sessions if include_closed else active
        if detail == "compact":
            fields = ("session_id", "status", "alive", "module", "product",
                      "product_label", "mode", "model", "adopted", "age_s")
            selected = [{k: s.get(k) for k in fields if k in s} for s in selected]
        return {
            "ok": True,
            "count": len(selected),
            "total_count": len(all_sessions),
            "active_count": len(active),
            "closed_count": len(all_sessions) - len(active),
            "sessions": selected,
        }
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_attach(session_id: str, probe: bool = True) -> dict:
    """把一个已经在跑的会话接回来（不启动任何东西，不占新 license）。

    典型场景：MCP 进程重启过，但用户没关 Adams。

    **参数**：`probe=True` 会用一次 query 确认 command server 真的应答
              （约 15 秒）；只想认领记录、不想等就传 `False`。
    **失败**：`UNKNOWN_SESSION`（磁盘上没这条记录）/ `SESSION_GONE`（进程没了）/
              `WEDGED`（进程在但 command server 不应答，建议 `adams_recover`）。
    """
    try:
        return _get_manager().attach(session_id, probe=probe)
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_adopt(port: int = 5002, handshake: bool = True) -> dict:
    """接管**你自己打开的那个 Adams**，不重启、不丢当前模型状态。

    前提：那个 Adams 里已经启动了 command server
    （在命令窗口执行 `command_server start`，或 Tools > Command Server）。
    没启动的话端口上没人监听，会返回 `PORT_NOT_LISTENING` 并提示怎么做。

    与 `adams_attach` 的分工：
        attach —— 接回**本工具启动过**的会话（靠磁盘记录）；
        adopt  —— 接管**任何**在监听端口的 Adams（没有记录也行，现场认一个）。

    接管之后所有执行类工具都能用：`adams_run_commands` / `adams_run_python` /
    `adams_submit`，操作的就是你屏幕上那个模型。

    **关闭语义不同**：`adams_close` 对接管来的会话默认只**解除认领**，
    不杀进程、不停 command server；要真关掉必须 `force=True`。
    `adams_recover` 对它会直接拒绝（那等于杀掉你的 Adams）。

    **参数**：`handshake=True` 会问一次产品/当前模型/工作目录，用来填 module 和 model；
              问不到也照样接管（module 记为 unknown，并在返回里给 warning）。
    **返回**：会话描述，多一个 `adopted=true`；握手成功时另有 `adams_cwd`。
    """
    try:
        return _get_manager().adopt(port=port, handshake=handshake)
    except SessionError as exc:
        return _fail(exc)


@_tool
def adams_recover(session_id: str, timeout_s: int = 180) -> dict:
    """杀掉卡死的会话并用同样的模块/模型重开一个，返回**新的** session_id。

    **什么时候用**：`adams_attach` 返回 WEDGED，或命令通道已经发不出东西。
    **代价**：原会话里的内存状态（未保存的模型改动、GUI 里的分析）都会丢；
    `previous_workspace` 指向旧工作目录，文件还在。
    """
    try:
        return _get_manager().recover(session_id, timeout_s=float(timeout_s))
    except SessionError as exc:
        return _fail(exc)


# --------------------------------------------------------------------------
# 作业：把"提交"和"等结果"拆开
# --------------------------------------------------------------------------
@_tool
def adams_submit(
    session_id: str,
    commands: list[str] | None = None,
    python: str | None = None,
    mode: str = "interactive",
    wait_for: dict | None = None,
    timeout_s: int = 1800,
    run_dir: str | None = None,
    auto_clean: bool = False,
) -> dict:
    """派发一个作业，**立即返回 job_id**，不阻塞调用方。

    `interactive` 结果回灌 GUI，但独占会话直到算完；`background` 不独占，
    结果只在 `run_dir` 的文件里。取舍规则见 server instructions。

    **参数**：
        commands：单行命令列表。`{run_dir}` 替换成作业目录——后台提交必须把
                  `output_prefix` 指过去，否则产物落在别处、作业等不到文件而超时。
                  **`{run_dir}` 之后必须用正斜杠分隔**（写成 `"{run_dir}/name"`，
                  不要写 `"{run_dir}\\name"`——Adams 把 `\\` 当转义符，反斜杠会被吞掉）。
        python：与 commands 二选一，在会话里跑一段 Python。
        wait_for：完成判据。`background` 缺省为
                  `{"glob":"*.msg","contains":"Termination status=","stable_ms":800}`；
                  判据在作业目录**和会话工作目录**两个地方找（Adams 宏会把
                  求解产物写到会话工作目录）。
        timeout_s：作业总时限，默认 1800 秒。
        auto_clean：提交前发现 output_prefix 已有同名产物时，自动删除旧的求解产物
                    （.acf/.adm/.msg/.res/.sdl/.wev/.log/.xml），避免覆盖询问被无人
                    值守默认 No 静默中止。默认 False（不删任何文件）。
    **返回**：`job_id`、`run_dir`、`state`、`in_gui`、`result_artifacts_present`
              （是否出现了本次作业的 .msg/.adm/.sdl/.res 求解产物）。派发结果（命令是否被
              Adams 接受）会同步带回 `submit` 字段——解析错误/缺参终止会立即
              置 `failed` 并在 `message` 里给出原因，不用等到超时。
              可能带 `preflight_warnings`：提交前的语义检查提醒（装配层级不匹配、
              输出前缀冲突），只提醒不阻止派发。
    **注意**：interactive 的 job_wait 返回 done 不代表求解成功——必须看
              result_artifacts_present 并读取求解器消息确认 Termination status=0。
              若命令回执返回时仍检测到窗口且没有本次求解产物，会报
              state=failed / code=DIALOG_PENDING；求解类命令（acar analysis …）
              回执后没有任何本次求解产物则报 NO_RESULT_ARTIFACTS（未确认成功）。
              产物会在会话目录及 Adams 当前 cwd 中查（兼容 os.chdir/CHDIR）。
              终态作业带求解判定字段：`solver_state`（succeeded/failed/unknown）、
              `termination_status`（.msg 里的数值）、`effect_verified`（成功是否被证据
              确认）——用这三个字段代替自己翻 .msg。
    """
    warnings: list[str] = []
    if commands:
        try:
            warnings = preflight.submit_preflight(
                _get_manager(), session_id, commands, auto_clean=bool(auto_clean))
        except Exception:  # noqa: BLE001 - 检查失败不阻止派发
            warnings = []
    try:
        payload = _get_jobs().submit(
            _get_manager(), session_id,
            commands=commands, python=python, mode=mode,
            wait_for=wait_for, timeout_s=float(timeout_s), run_dir=run_dir,
        )
        if warnings:
            payload.setdefault("preflight_warnings", []).extend(warnings)
            payload.setdefault(
                "preflight_note",
                "提交前语义检查给出的提醒，不阻止派发；按提醒修正后重提可避免一次失败。")
        return payload
    except SessionError as exc:
        return _fail(exc)
    except ValueError as exc:
        return envelope.fail("INVALID_ARGUMENT", str(exc))
    except OSError as exc:
        return envelope.fail("RUN_DIR_ERROR", f"建不了作业目录：{exc}")


@_tool
def adams_job_status(job_id: str) -> dict:
    """查作业状态。**不依赖内存**：MCP 重启后照样能查。

    `state`：`accepted` / `running` / `done` / `failed` / `cancelled`。
    `ok` 跟随作业本身（失败作业返回 `ok=false`）；查不到这个 job_id 时是 `UNKNOWN_JOB`。
    `in_gui=false` 表示结果不在 GUI，去 `run_dir` 的 `artifacts` 里找。
    """
    try:
        return _get_jobs().describe(job_id)
    except KeyError:
        return envelope.fail("UNKNOWN_JOB", f"没有这个作业：{job_id}")


@_tool
def adams_job_wait(job_id: str, timeout_s: int = 120) -> dict:
    """等作业结束，最多等 `timeout_s` 秒（默认 120）。

    **分段等**：小时级的算例不要一次等到底——超时返回 `still_running=true`，
    调用方可以继续干别的再回来查。

    超时返回时附带 `diagnostics` 诊断摘要（求解器进程状态、模态框、
    消息镜像增量里的最后几条）——先看摘要，通常不用再单独查诊断工具。
    **成功判据**：interactive 命令回执返回时若仍检测到窗口且没有本次作业的
    求解产物（.msg/.adm/.sdl/.res），返回 `state=failed`、
    `code=DIALOG_PENDING`；求解类命令（acar analysis …）如果没有任何新鲜
    求解产物，返回 `state=failed`、`code=NO_RESULT_ARTIFACTS`，避免把
    "命令返回"误报成分析成功。产物搜索目录包含 Adams 当前 cwd（兼容
    os.chdir/CHDIR）；结果是 `result_artifacts_present` / `result_artifacts`，
    仍应结合求解器消息（Termination status=0）做最终确认。
    """
    try:
        payload = _get_jobs().wait(job_id, timeout_s=float(timeout_s))
    except KeyError:
        return envelope.fail("UNKNOWN_JOB", f"没有这个作业：{job_id}")
    if payload.get("still_running") and payload.get("session_id"):
        diagnostics: dict = {"state": payload.get("state"), "code": payload.get("code")}
        try:
            diagnostics["solver"] = {
                k: v for k, v in _get_manager().solver_status(
                    payload["session_id"], sample_s=3.0).items()
                if k in ("verdict", "children", "alive")
            }
        except Exception:  # noqa: BLE001 - 诊断失败不能拖垮主返回
            diagnostics["solver"] = None
        try:
            dlg = _get_manager().detect_dialogs(payload["session_id"])
            diagnostics["dialogs"] = {
                "has_modal": dlg.get("has_modal"),
                "modal_suspects": dlg.get("modal_suspects"),
            }
        except Exception:  # noqa: BLE001
            diagnostics["dialogs"] = None
        try:
            msgs = _get_manager().read_messages(payload["session_id"], 0)
            diagnostics["messages_tail"] = [
                {"severity": m["severity"], "text": m["text"][:120]}
                for m in msgs.get("messages", [])[-5:]
            ]
        except Exception:  # noqa: BLE001
            diagnostics["messages_tail"] = None
        payload["diagnostics"] = diagnostics
    return payload


@_tool
def adams_job_cancel(job_id: str) -> dict:
    """只把 MCP 作业跟踪器标为取消；不会向 Adams 发送中止命令。

    **注意**：已经派发出去的 Adams 求解器无法从 MCP 侧终止，可能仍在运行；
    标记为 cancelled 时返回 `abort:"not_supported"`、`solver_may_still_run:true`；
    已完成的作业不会被改成 cancelled（保持原状态）。要确认真实结果，请看
    求解器消息（`read_solver_message`）、产物和 `adams_get_results`，不要因为
    状态是 cancelled 就认为作业失败或求解已停止。
    """
    try:
        payload = _get_jobs().cancel(job_id)
    except KeyError:
        return envelope.fail("UNKNOWN_JOB", f"没有这个作业：{job_id}")
    if payload.get("state") == "cancelled":
        payload["abort"] = "not_supported"
        payload["solver_may_still_run"] = True
        payload["hint"] = (
            "这里只取消了 MCP 作业跟踪器，没有向 Adams 发送命令，也不能停止已派发的"
            "求解器。请用 read_solver_message / 产物 / adams_get_results 确认真实结果。"
        )
    return payload


@_tool
def adams_list_jobs(session_id: str | None = None, detail: bool = False) -> dict:
    """列出作业（可按会话过滤），包含磁盘上其他进程提交的。

    默认返回**紧凑清单**（每个作业一行摘要：id/会话/模式/状态/产物有无/求解判定），
    作业多时不会被客户端拒收；`detail=true` 才返回完整字段
    （commands/artifacts/search_dirs/wait_for 等）。超期仍显示 running 的
    磁盘记录在列出时会被惰性收割成终态（见各作业的 message）。
    """
    items = _get_jobs().list(session_id=session_id)
    if not detail:
        compact = []
        for j in items:
            row = {k: v for k, v in j.items() if k in (
                "id", "session_id", "mode", "state", "code", "ok", "created_at",
                "elapsed_s", "in_gui", "result_artifacts_present",
                "solver_state", "termination_status", "effect_verified")}
            msg = j.get("message")
            row["message"] = (msg[:200] + "…") if msg and len(msg) > 200 else msg
            compact.append(row)
        items = compact
    return {"ok": True, "count": len(items), "jobs": items}


@_tool
def read_solver_message(msg_file: str, tail_lines: int = 120) -> dict:
    """读取 Adams 求解器 .msg 文件的尾部，并标出错误与警告行。

    **什么时候用**：仿真失败、或用户问"为什么不收敛"，需要看求解器原始输出。
    **返回**：`errors`、`warnings` 和 `tail`（已截断，避免把整份文件塞进上下文）。
    """
    tail_lines = max(10, min(int(tail_lines), 2000))
    path = Path(msg_file).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    if not path.is_file():
        return envelope.fail(
            "FILE_NOT_FOUND",
            f"找不到 .msg 文件：{path}",
            exists=False,
            path=str(path),
            errors=[f"File not found: {path}"],
            warnings=[],
            tail="",
        )

    raw = path.read_bytes()
    text = None
    for encoding in ("utf-8", "gbk"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")

    lines = text.splitlines()
    tail = "\n".join(lines[-tail_lines:])
    if len(tail) > 20000:
        tail = tail[-20000:]
    return {
        "ok": True,
        "code": "OK",
        "exists": True,
        "path": str(path),
        "total_lines": len(lines),
        "errors": [ln.strip() for ln in tail.splitlines() if ERROR_PATTERN.search(ln)][:40],
        "warnings": [ln.strip() for ln in tail.splitlines() if WARN_PATTERN.search(ln)][:40],
        "tail": tail,
    }


@_tool
def adams_search_commands(query: str, limit: int = 5) -> dict:
    """按意图查 Adams 命令的正确写法（离线，不需要会话）。

    覆盖两套命令，来源不同：
        View：本机帮助 `help/adams_view_cmd`，带关键字路径、参数、类型、枚举和**一个真实示例**；
        Car：`acar …` 命令，帮助里没有记录，来自 Car 会话里导出的**宏定义**
             （每个宏的 `User Command` 与参数定义注释），因此**没有示例**。

    **什么时候用**：要写命令但不确定命令名/参数名/枚举取值。
    **什么时候别用**：已经写好脚本要检查 → `adams_validate_commands`；
                    要真正执行 → `adams_run_commands`。
    **参数**：`query` 用**英文**（Adams 命令术语，如 "parallel wheel travel"）；
    `limit` 默认 5，最多 20。中文查询会返回提示要求先翻译——翻译是调用方的
    职责（词表索引是英文关键词，本工具不做翻译）。
    **返回**：`results[{command, params[{name, kind, options?, default?}], example, source}]`。
             `count` 是**完全命中**数（查询里每个词都出现的命令），
             `matched_partial` 是部分命中数，`returned` 是本次返回条数
             （完全命中在前，不足时用部分命中补足）。
    **注意**：这是原始写法的摘录，不是我的推断；但两套来源都**不完整**
             （View 的某些参数只在示例里出现；Car 的参数来自宏的对话框定义），
             所以"查不到"不等于"不存在"。用户自己注册的命令
             （knowledge/user_cmds.json）也在检索范围内，`source` 会标明。
             **当 `count` 为 0 时**，返回会带 `note`：大概率是命令拼错——
             不要凭记忆编命令，先按意图换关键词再查；坚持要用时先
             `adams_validate_commands` 确认（校验器不认识也会给出判断）。
    """
    limit = max(1, min(int(limit), 20))
    payload = cmdsearch.search(query, limit=limit)
    if kbload.kb_missing():
        payload["note"] = (
            "命令知识库未生成（knowledge/adams_cmd.json 不存在），检索结果必然为空。"
            "先按 README「3.3 生成知识库」生成。"
        )
    elif payload.get("count") == 0:
        payload["note"] = (
            "词表无完全命中。查不到≠不存在，但更可能是命令名/关键词不对——"
            "禁止凭记忆拼写命令；换关键词重查，或先用 adams_validate_commands 判断。"
        )
    return payload


@_tool
def adams_search_functions(query: str, limit: int = 5) -> dict:
    """按意图查 Adams **设计时函数**的正确用法（离线，不需要会话）。

    词表来自帮助 `adams_view_fn`，含分类与说明。

    **什么时候用**：表达式/仿真里"能做什么"——数学、矩阵、字符串、数据库、
    运行时（STEP/IF/IMPACT）、系统（文件/目录/环境变量）、位置方向、Car 专属。
    命令查不到时先想：这可能是函数层的问题（如"改变工作目录"→CHDIR）。
    **什么时候别用**：查命令 → `adams_search_commands`；查 Python API →
    `adams_search_python_api`。
    **返回**：`results[{name, format, category, brief(中文), description,
             args, example, source}]`；`count` 是完全命中数，零命中带 `note`。
    """
    limit = max(1, min(int(limit), 20))
    return fnsearch.search(query, limit=limit)


@_tool
def adams_search_python_api(query: str, limit: int = 5) -> dict:
    """检索 Adams Python 接口的类与函数（离线，不需要会话）。

    覆盖两个产品：View 侧 Adamspy（类、模块级函数与类方法，含签名与简介），
    以及 Car 侧 `msc.ADAMS.acar.*`（类条目，product=car）。

    **什么时候用**：准备用 `adams_run_python` 写代码之前——先查类/函数的
    真实名字与参数形状，不要凭记忆写。
    **什么时候别用**：写 Adams 命令（非 Python）→ `adams_search_commands`；
                    查模型里的对象 → `adams_get_model_info`。
    **参数**：`query` 用**英文**名字片段或自然语言（如 results get_result）；
    `limit` 默认 5，最多 20。中文查询返回提示要求先翻译。
    **返回**：`results[{name, qualified, module, kind, signature, brief, doc_ref?}]`；
    有全词命中且排第一的那条带文档时，附 `doc`（完整说明）。
    """
    return pysearch.search(query, limit=min(max(limit, 1), 20))


@_tool
def adams_validate_commands(script: str) -> dict:
    """校验一段 Adams 命令脚本（离线，不执行、不占 license、不改 Adams 状态）。

    同时覆盖 View 命令与 Car 的 `acar …` 命令（后者来自会话里导出的宏定义）。

    先看 `ok`：`false` 表示有 error，**不要直接拿去跑**；`true` 但有 warning 表示
    可以跑、但某几处需要确认（词表不完整或版本差异，不一定是错）。

    **什么时候用**：写完脚本、交给 `adams_run_commands` 之前。
    **什么时候别用**：要查命令写法 → `adams_search_commands`；要执行 → `adams_run_commands`。
    **参数**：`script` 是整段文本（支持 `!` 注释、行末 `&` 续行、IF/FOR/WHILE 块）。
    **返回**：`ok`、`clean`、`errors`、`warnings`、`issues[{line, severity, code,
             message, suggestion}]`（最多 50 条）。
    **判定原则**：能从文本自身证明的是 error（括号不配平、块没闭合、参数重复/空值、
             拼错的命令、手册内联枚举越界、行中 `&` 续行）；依赖词表的是 warning
             （未知参数名、词典来源的枚举、缩写）。**不判必填/可选**——帮助不标，
             判了就是猜。**边界**：校验器对**词表外命令**（未收录的
             宏/私有命令）只报 warning 不报 error，参数名不在词表时同样只 warning——
             `clean=true` 不代表命令在 Adams 里必然可执行，运行时失败以
             `adams_get_messages` 的报错为准。
    """
    try:
        result = cmdcheck.validate_text(script)
    except Exception as exc:  # noqa: BLE001 - 校验器不该让 MCP 调用失败
        return {
            "ok": False,
            "code": "VALIDATE_FAILED",
            "message": f"{type(exc).__name__}: {exc}",
            "issues": [],
        }
    if len(result["issues"]) > 50:
        result["issues"] = result["issues"][:50]
        result["issues_truncated"] = True
    if not result["ok"]:
        result["hint"] = "先修 error；warning 可以之后再确认。改完再调一次本工具。"
    elif result["warnings"]:
        result["hint"] = "没有硬错误，可以跑；warning 属于'不确定'，值得先看一眼。"
    return result


@_tool
def adams_validate_macro(macro: str) -> dict:
    """校验一段 Adams 宏文件文本（离线，不执行、不占 license、不改 Adams 状态）。

    对象是 Macro Read 读入格式的宏文件：
    `!USER_ENTERED_COMMAND` + 参数定义注释块 + `!END_OF_PARAMETERS` + 正文。
    参数定义也可以内联在正文首次出现处，两种写法都认。

    **独有能力**：离线检测命令名冲突——与原生命令完全相同 → error
    （Adams 会拒绝读入）；扩展原生命令 → 合法。
    这是写宏之前唯一能在不占 license 的情况下拦下"命令名不行"的检查。

    判级与 `adams_validate_commands` 同哲学：文本/词典自证 → error；
    依赖知识（未知限定词、类型认不出、必填提示）→ warning。

    **什么时候用**：写完宏文件、准备 macro read 之前。
    **返回**：`ok`、`clean`、`errors`、`warnings`、`issues[{line, severity, code,
             message, suggestion?}]`。
    """
    try:
        result = maccheck.validate_macro(macro)
    except Exception as exc:  # noqa: BLE001 - 校验器不该让 MCP 调用失败
        return {
            "ok": False,
            "code": "VALIDATE_FAILED",
            "message": f"{type(exc).__name__}: {exc}",
            "issues": [],
        }
    if len(result["issues"]) > 50:
        result["issues"] = result["issues"][:50]
        result["issues_truncated"] = True
    if not result["ok"]:
        result["hint"] = "先修 error；warning 可以之后再确认。改完再调一次本工具。"
    elif result["warnings"]:
        result["hint"] = "没有硬错误，可以拿去 macro read；warning 属于'不确定'，值得先看一眼。"
    return result


@_tool
def adams_validate_event(
    macro: str | None = None,
    container: str | None = None,
    python: str | None = None,
    readin: str | None = None,
) -> dict:
    """校验 Adams Car 自定义事件的四件套文本（离线，不执行、不占 license）。

    四件套：宏 `mac_ana_*_<suffix>_sub.cmd`、容器 `cont_<suffix>.cmd`、
    Python 事件类、注册脚本 readin.cmd。给几份就验几份；多份同给时做**跨件一致性检查**。

    **独有能力**（写事件之前拦下的坑）：
    * suffix 三处一致性（output_suffix() / parameters= / cont_<suffix>）→ error；
    * **有 loadcase create 但无 static_load set_inputs → warning**——载荷会静默为零；
    * 基类与产品错配（悬架继承 SDIEvent 族 → 属性污染）→ warning；
    * 事件宏缺 `$caller:t=list(event,none)` → warning；
    * readin 四步注册链缺步 / 容器 read 无 DB_EXISTS 守卫 → warning。

    宏部分同时跑 `adams_validate_macro` 的全部检查（参数定义块、命令名冲突等）。

    **返回**：`ok`、`clean`、`errors`、`warnings`、
             `issues[{part, line, severity, code, message, suggestion?}]`。
    """
    if not any(v is not None for v in (macro, container, python, readin)):
        return envelope.fail(
            "INVALID_ARGUMENT",
            "至少给一件：macro / container / python / readin（四件套文本）",
        )
    try:
        result = eventcheck.validate_event(
            macro=macro, container=container, python=python, readin=readin
        )
    except Exception as exc:  # noqa: BLE001 - 校验器不该让 MCP 调用失败
        return {
            "ok": False,
            "code": "VALIDATE_FAILED",
            "message": f"{type(exc).__name__}: {exc}",
            "issues": [],
        }
    if len(result["issues"]) > 50:
        result["issues"] = result["issues"][:50]
        result["issues_truncated"] = True
    if not result["ok"]:
        result["hint"] = "先修 error（suffix 三处一致是硬约定）；warning 过目后决定。"
    elif result["warnings"]:
        result["hint"] = "没有硬错误；重点看 LOADCASE_WITHOUT_SET_INPUTS——那是载荷静默为零的坑。"
    return result


# --------------------------------------------------------------------------
# 资源：可浏览的只读视图
# --------------------------------------------------------------------------
# 会话、作业、错误码天然是"可列举、可寻址"的，用 resources 比再造几个查询工具合适。
# 模板参数（{session_id}）由 SDK 解析后按名字传进来。
def _json_text(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=1, default=str)


@mcp.resource(
    "adams://sessions",
    name="sessions",
    description="所有 Adams 会话（含磁盘上残留的），alive 表示进程是否还在。",
    mime_type="application/json",
)
def resource_sessions() -> str:
    return _json_text({"sessions": _get_manager().list_sessions()})


@mcp.resource(
    "adams://sessions/{session_id}",
    name="session",
    description="单个会话的详细信息（端口、pid、工作目录、模型）。",
    mime_type="application/json",
)
def resource_session(session_id: str) -> str:
    try:
        return _json_text(_get_manager().describe(session_id))
    except SessionError as exc:
        return _json_text(exc.as_dict())


@mcp.resource(
    "adams://sessions/{session_id}/model",
    name="session-model",
    description="会话里当前模型的信息：名称、单位制、零件、分析。",
    mime_type="application/json",
)
def resource_session_model(session_id: str) -> str:
    try:
        return _json_text(_get_manager().model_info(session_id))
    except SessionError as exc:
        return _json_text(exc.as_dict())


@mcp.resource(
    "adams://jobs",
    name="jobs",
    description="所有作业，含状态、用时与产物清单。",
    mime_type="application/json",
)
def resource_jobs() -> str:
    return _json_text({"jobs": _get_jobs().list()})


@mcp.resource(
    "adams://jobs/{job_id}",
    name="job",
    description="单个作业的详细状态与产物。",
    mime_type="application/json",
)
def resource_job(job_id: str) -> str:
    try:
        return _json_text(_get_jobs().describe(job_id))
    except KeyError:
        return _json_text({"ok": False, "code": "UNKNOWN_JOB", "job_id": job_id})


@mcp.resource(
    "adams://errors",
    name="error-codes",
    description="所有工具的 code 清单与含义，客户端按 code 分支时用。",
    mime_type="application/json",
)
def resource_errors() -> str:
    return _json_text({"count": len(envelope.ERROR_CODES), "codes": envelope.ERROR_CODES})


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
