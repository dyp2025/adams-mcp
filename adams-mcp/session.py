#!/usr/bin/env python3
"""Adams session lifecycle: launch, probe, lease, wedge recovery, close.
Adams 会话管理：启动、探活、租约、卡死恢复、关闭。

这一层不含 MCP，只做进程与状态管理。MCP 工具（adams_open / adams_run_commands / adams_close）只是它的薄壳。

为什么单独一层：会话管理是这个项目唯一真正复杂的地方（孤儿进程、端口占用、
卡死恢复），而它跟 MCP 协议毫无关系。混在一起写出问题就分不清是协议错还是会话错。

关键约束：
    * command server 只能靠 5002 探活；本机连接未监听端口表现为超时而非拒绝。
    * query 引用不存在的对象会把服务永久打死，只能杀进程重启。
    * 启动后必须等就绪才能发命令，否则首条命令会打在还没起来的端口上。

目录约定（runs 根目录默认 %LOCALAPPDATA%\\adams-mcp\\runs，见 paths.default_runs_dir()）：
    runs/<session_id>/<product>AS.cmd  产品启动时执行，内容是 command_server start
                                       （view → aviewAS.cmd，car → acarAS.cmd；
                                        文件名由 modules.py 登记，不能想当然写 aviewAS.cmd）
    runs/<session_id>/session.json  租约记录（进程重启后仍能找到孤儿会话）
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bridge
import carsummary
import dialogctl
import modules
import screenshot as shot_mod
import paths

CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

# 默认 mdi.bat 不再硬编码本机路径：env ADAMS_MDI 优先，其次由 server 的
# 解析链（注册表/目录扫描）决定；独立使用 session.py 时请显式传 mdi_bat
# 或设 ADAMS_MDI。None 表示"没有可用默认"。
DEFAULT_MDI = Path(os.environ["ADAMS_MDI"]) if os.environ.get("ADAMS_MDI") else None
SESSION_FILE = "session.json"

ERROR_PATTERN = re.compile(
    r"\b(error|failed|failure|singular|not converged|diverged|aborted|license)\b", re.I
)
WARN_PATTERN = re.compile(r"\b(warning|warn|redundant|overconstrained)\b", re.I)

MODEL_INFO_MARKER = "MODEL_INFO:"

# 在会话内取"这个模型是什么"。用标记行回传（run_python 的 stdout 会被原样带回）。
# 单位制读法：`.system_defaults.<量>` 是索引，`.mdi.<量>_s[索引+1]` 是字符串表。
_MODEL_INFO_SCRIPT = r'''
import json

UNITS = {
    "length": ".mdi.length_s[.system_defaults.length+1]",
    "mass": ".mdi.mass_s[.system_defaults.mass+1]",
    "force": ".mdi.force_s[.system_defaults.force+1]",
    "time": ".mdi.time_s[.system_defaults.time+1]",
    "angle": ".mdi.angle_s[.system_defaults.angle+1]",
    "frequency": ".mdi.frequency_s[.system_defaults.frequency+1]",
}


def emit(payload):
    print("MODEL_INFO:" + json.dumps(payload, ensure_ascii=False, default=str))


def main():
    out = {"model": None, "parts": [], "part_count": 0,
           "analyses": [], "analysis_count": 0, "units": {}, "product": None}
    try:
        model = Adams.getCurrentModel()
    except BaseException:
        model = None
    if model is not None:
        try:
            out["model"] = model.name
        except BaseException:
            pass
        try:
            parts = list(model.Parts.keys())
            out["part_count"] = len(parts)
            out["parts"] = parts[:50]
        except BaseException:
            pass
        try:
            analyses = list(model.Analyses.keys())
            out["analysis_count"] = len(analyses)
            out["analyses"] = analyses[-50:]
        except BaseException:
            pass
    for key, expr in UNITS.items():
        try:
            out["units"][key] = Adams.evaluate_exp(expr)
        except BaseException:
            out["units"][key] = None
    try:
        out["units"]["consistency_factor"] = Adams.evaluate_exp(
            ".system_defaults.units_consistency_factor")
    except BaseException:
        out["units"]["consistency_factor"] = None
    try:
        out["product"] = Adams.evaluate_exp('prod_info("product")')
    except BaseException:
        pass
    try:
        out["cwd"] = Adams.evaluate_exp("getcwd()")
    except BaseException:
        pass
    emit(out)


try:
    main()
except BaseException as exc:
    emit({"error": type(exc).__name__ + ": " + str(exc)[:200]})
'''


def _parse_marker(stdout: str, marker: str) -> dict | None:
    """从脚本 stdout 里捞出标记行后面的 JSON。"""
    for line in (stdout or "").splitlines():
        if line.startswith(marker):
            try:
                payload = json.loads(line[len(marker):])
            except json.JSONDecodeError:
                return None
            return payload if isinstance(payload, dict) else None
    return None


class SessionError(Exception):
    """会话操作失败。MCP 层负责把它翻译成结构化错误。"""

    def __init__(self, code: str, message: str, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra

    def as_dict(self) -> dict:
        return {"ok": False, "code": self.code, "message": self.message, **self.extra}


@dataclass
class Session:
    id: str
    port: int
    workspace: str
    mdi_bat: str
    module: str
    model: str | None
    launcher_pid: int
    aview_pid: int | None = None
    product: str = ""  # 实际传给 mdi.bat 的产品代号（aview / acar / …）
    mode: str = ""  # 界面模式：Car 有 standard / template
    model_command: str | None = None  # 就绪后用来打开模型的命令（Car）
    model_open: dict | None = None  # 上面那条命令的执行结果
    # True = 这个会话是"接管"来的（Adams 由用户自己打开），不是本进程启动的。
    # 区别只在 close：接管来的默认**只解除认领**，不杀进程、不动它的 command server。
    adopted: bool = False
    started_at: float = field(default_factory=time.time)
    status: str = "starting"  # starting | ready | wedged | closed | detached
    # file log_file 消息镜像路径（workspace/messages.log）。就绪后由
    # _enable_message_log 开启：消息窗口内容（提示/警告/错误/宏缺参提示）
    # 实时落盘，是执行反馈闭环的主通道（见 docs/adams-facts.md）。
    msg_log: str | None = None
    # 会话级自动确认开关：默认关。
    # 开启后 detect_dialogs 检测到模态对话框时自动发回车确认（单按钮语义），
    # 动作与弹窗解释写进 workspace/autoconfirm.log 并随返回可见。
    dialog_autoconfirm: bool = False

    @property
    def age_s(self) -> float:
        return time.time() - self.started_at


# --------------------------------------------------------------------------
# 进程与端口工具
# --------------------------------------------------------------------------
def _run_quiet(cmd: list[str], timeout: float = 20.0) -> str:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, errors="replace", timeout=timeout
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _window_titles(pid: int | None) -> list[dict]:
    """枚举指定进程的可见顶层窗口（ctypes user32，无外部依赖）。

    返回窗口标题与屏幕矩形；模态框（如宏缺参的输入框）会以非主窗口
    标题出现（例如：主窗口 "Adams Car Adams 2024.1"、"Message Window..."、
    模态框 "Information"）。
    """
    import ctypes
    from ctypes import wintypes

    if not pid:
        return []
    user32 = ctypes.windll.user32
    windows: list[dict] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        pid_out = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_out))
        if pid_out.value != pid:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        windows.append({
            "hwnd": hwnd,
            "title": buf.value,
            "rect": [rect.left, rect.top, rect.right, rect.bottom],
        })
        return True

    try:
        user32.EnumWindows(_enum, 0)
    except OSError:
        return []
    return windows


def _dialog_suspects(windows: list[dict]) -> list[dict]:
    """从可见窗口里挑出「主窗口 / Message Window 之外」的候选对话框。

    共享给 detect_dialogs 与 blocked 状态复查。保持旧字段 has_dialogs /
    modal_suspects 的语义不变：存在候选窗口，不代表一定模态阻塞。
    """
    main = [w for w in windows if "Adams" in w["title"]]
    known = [w for w in windows if "Message Window" in w["title"]]
    return [
        w for w in windows
        if w not in main and w not in known and w["title"] != "Adams"
    ]


def _close_information_windows(session: "Session") -> list[str]:
    """关闭会话进程的 Information 窗口（读模型顺带弹出的普通窗口）。

    Information 只是众多窗口中的一个、并不特殊——工具读完
    模型就把它关掉，避免残留窗口被误当成模态。只关标题恰为 Information 的
    窗口；Question/Error 等有意义的弹窗不碰。返回投递了关闭消息的标题。
    """
    closed: list[str] = []
    for w in _window_titles(session.aview_pid):
        if w.get("title") == "Information":
            if dialogctl.post_close(w.get("hwnd")):
                closed.append(w["title"])
    return closed


def _window_text_parts(hwnd: int, max_items: int = 20, max_chars: int = 500) -> list[str]:
    """尽力读取窗口/子控件的文本（只读、带短超时）。

    普通 Win32 对话框的 Static/Edit 子控件可经 WM_GETTEXT 读到；Adams 的自绘
    对话框可能没有任何子控件，此时返回 []，调用方必须显式标 dialog_text_available=False，
    不能拿空 messages_tail 让 agent 猜。本函数绝不抛异常。
    """
    if not hwnd:
        return []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        send = user32.SendMessageTimeoutW
        send.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
        ]
        send.restype = ctypes.c_size_t
        WM_GETTEXT = 0x000D
        WM_GETTEXTLENGTH = 0x000E
        SMTO_ABORTIFHUNG = 0x0002
        texts: list[str] = []

        def read_one(handle: int) -> None:
            if len(texts) >= max_items:
                return
            result = ctypes.c_size_t(0)
            ok = send(handle, WM_GETTEXTLENGTH, 0, 0, SMTO_ABORTIFHUNG, 80,
                      ctypes.byref(result))
            length = int(result.value) if ok else 0
            if length <= 0 or length > 4096:
                return
            buf = ctypes.create_unicode_buffer(length + 1)
            got = ctypes.c_size_t(0)
            ok = send(handle, WM_GETTEXT, length + 1, ctypes.addressof(buf),
                      SMTO_ABORTIFHUNG, 80, ctypes.byref(got))
            if not ok:
                return
            text = " ".join(buf.value.split())
            if text and text not in texts:
                texts.append(text[:max_chars])

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _child(child: int, _lparam: int) -> bool:
            if len(texts) >= max_items:
                return False
            read_one(child)
            return True

        try:
            user32.EnumChildWindows(wintypes.HWND(hwnd), _child, 0)
        except OSError:
            pass
        return texts[:max_items]
    except Exception:  # noqa: BLE001 - 诊断功能不能影响主流程
        return []


def _process_children(pid: int | None) -> list[dict]:
    """列出直接子进程（如后台求解器）。wmic 无外部依赖，但每查一次约 1 秒。"""
    if not pid:
        return []
    out = _run_quiet(
        ["wmic", "process", "where", f"ParentProcessId={pid}",
         "get", "ProcessId,Name", "/format:csv"]
    )
    children = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3 or not parts[2].isdigit():
            continue
        children.append({"pid": int(parts[2]), "name": parts[1]})
    return children


def _cpu_ticks(pids: list[int]) -> dict[int, int]:
    """一次性采样多个进程的 CPU 时间（UserMode+KernelMode，单位 100ns tick）。"""
    if not pids:
        return {}
    where = " or ".join(f"ProcessId={p}" for p in pids)
    out = _run_quiet(
        ["wmic", "process", "where", where,
         "get", "ProcessId,UserModeTime,KernelModeTime", "/format:csv"]
    )
    ticks: dict[int, int] = {}
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4:
            continue
        try:
            proc_id = int(parts[2])
            user = int(parts[3]) if parts[3].isdigit() else 0
        except ValueError:
            continue
        kern = 0
        if len(parts) > 4 and parts[4].isdigit():
            kern = int(parts[4])
        ticks[proc_id] = user + kern
    return ticks


def _listening_pids(port: int) -> list[int]:
    """用 netstat 找监听指定端口的 PID，不依赖 psutil。"""
    pids = []
    for line in _run_quiet(["netstat", "-ano", "-p", "TCP"]).splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[3].upper() != "LISTENING":
            continue
        if parts[1].endswith(f":{port}") and parts[4].isdigit():
            pids.append(int(parts[4]))
    return pids


def _pid_alive(pid: int | None) -> bool:
    """进程在不在。

    注意：`tasklist` 在受限环境（沙箱/权限收紧）里会**返回 Access denied**，
    这时它和"进程已死"看起来一模一样。所以凡是需要"活着才能办事"的地方，
    不要只信这一条——见 `_session_alive()`。
    """
    if not pid:
        return False
    out = _run_quiet(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"])
    return str(pid) in out


def _session_alive(session: "Session") -> bool:
    """会话是否还活着：进程在，或者**端口仍被这个 pid 占着**。

    第二条是给 `tasklist` 不可用的环境兜底的——`netstat` 只要能看到
    LISTENING 的属主，就足以证明它还没死。
    """
    if _pid_alive(session.aview_pid):
        return True
    try:
        return session.aview_pid in _listening_pids(session.port)
    except OSError:
        return False


def _kill_tree(pid: int | None) -> None:
    if not pid:
        return
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)],
                       capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


def _wait_listening(port: int, timeout_s: float, interval_s: float = 1.0) -> tuple[bool, float]:
    """等端口进入 LISTENING。用 netstat 轮询，比发查询探测安全得多。

    为什么不直接循环 probe：探测一旦先超时断开，会把服务端监听线程带死
    （已复现）。所以先等端口出现，再用一次**足够长**的超时去验证。
    """
    started = time.monotonic()
    while time.monotonic() - started < timeout_s:
        if _listening_pids(port):
            return True, round(time.monotonic() - started, 1)
        time.sleep(interval_s)
    return False, round(time.monotonic() - started, 1)


def launch_argv(
    mdi_bat: str | Path,
    module: "modules.Module | str",
    model: str | None = None,
    action: str | None = None,
) -> list[str]:
    """构造启动命令行。模块之间的差异只体现在两个地方：产品代号、启动脚本名。

    命令形状是统一的（依据厂商快捷方式与手册的 Command-Line Parameters 表）：

        mdi.bat <product> <run_type> <action> [file]

    `<action>` 是运行模式，**不是**随便填的占位符（📖 command_line.html）：

        i  交互模式
        f  交互 + 启动时自动执行指定文件（.cmd 或 .bin）
        b  批处理

    所以带模型进来必须切到 `f`，把文件名作为下一个参数——这也是 View 的
    `model` 参数唯一正确的传递方式；Car 不走这条路（`model_opener` 非空），
    它的 `i` 后面跟的是 `.acf`，不是装配文件（帮助文档 + 实例确认）。

    `action` 显式传入时以传入为准；默认按有没有文件自动选 `f` / `i`。
    """
    mod = module if isinstance(module, modules.Module) else modules.resolve(module)
    with_file = bool(model) and mod.model_opener is None
    if action is None:
        action = modules.ACTION_INTERACTIVE_FILE if with_file else modules.ACTION_INTERACTIVE
    argv = ["cmd.exe", "/c", str(mdi_bat), mod.product, mod.run_type, action]
    if with_file:
        argv.append(str(model))
    return argv


def _adams_launch_env() -> dict[str, str]:
    """启动 Adams 子进程的环境：剔除 NoDefaultCurrentDirectoryInExePath。

    VSCode/Claude Code 宿主环境带 NoDefaultCurrentDirectoryInExePath=1（安全加固），
    禁止 cmd 从当前目录搜索可执行文件；Adams 启动链（mdi.bat → menu.exe 生成
    adamsctl_<rand>.bat 后按裸名 call）依赖这个搜索，变量存在时启动 5 秒内夭折
    （表现为 'adamsctl_xxx.bat' is not recognized）。剔除后启动正常。
    注意 Windows 环境变量不区分大小写而 Python 字典键区分——键名是
    全大写 NODEFAULTCURRENTDIRECTORYINEXEPATH，必须小写化比较。
    """
    return {
        k: v for k, v in os.environ.items()
        if k.lower() != "nodefaultcurrentdirectoryinexepath"
    }


def _module_label(module: str) -> str | None:
    """人类可读的产品名。老 session.json 里可能存着不认识的 module，返回 None。"""
    try:
        return modules.resolve(module).label
    except modules.UnknownModule:
        return None


def _log_path(session: "Session") -> Path:
    """产品自己的命令窗口日志：View → aview.log，Car → acar.log。

    日志名跟着产品代号走，所以不能写死 aview.log —— 否则 Car 会话里
    "失败定位"会一直读到不存在的文件，静默退化成 None。
    """
    workspace = Path(session.workspace)
    preferred = workspace / f"{session.product or 'aview'}.log"
    if preferred.exists():
        return preferred
    legacy = workspace / "aview.log"
    return legacy if legacy.exists() else preferred


def _startup_diagnostics(session: "Session", tail_lines: int = 40) -> dict:
    """启动失败时把工作目录里的日志尾部带回去。

    产品启动失败的原因（license、配置、数据库不可写）只出现在它自己的日志里，
    而这些进程的 stdout 是被丢弃的。不带回日志，调用方只能靠猜。
    """
    workspace = Path(session.workspace)
    logs = []
    for path in sorted(workspace.glob("*.log")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lines = text.splitlines()
        logs.append({
            "file": path.name,
            "lines": len(lines),
            "errors": [ln.strip() for ln in lines if ERROR_PATTERN.search(ln)][:10],
            "tail": "\n".join(lines[-tail_lines:])[-4000:],
        })
    return {"logs": logs}


# --------------------------------------------------------------------------
# 会话管理器
# --------------------------------------------------------------------------
class SessionManager:
    def __init__(self, runs_dir: Path | str | None = None, max_sessions: int = 2,
                 dialog_explainer=None):
        self.runs_dir = Path(runs_dir) if runs_dir else paths.default_runs_dir()
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.max_sessions = max_sessions
        self._sessions: dict[str, Session] = {}
        # 每个会话一把可重入锁：command server 是一问一答的，两个线程同时发命令
        # 会把监听线程搅乱（2 秒节拍让它比想象的更容易撞上）。
        self._locks: dict[str, threading.RLock] = {}
        # 瞬态的通道阻塞状态：只在当前 MCP 进程有效，不落盘（重启后旧状态会误导）。
        # 只有在「通道超时/无回执 + 确实还有当时那个窗口」时才存在；detect_dialogs
        # 一旦看不到旧窗口就清掉。
        self._blocked: dict[str, dict] = {}
        # 弹窗溯源回调（session_id, detect_payload) -> str|None：由 server 层注入
        # （它同时知道作业系统），自动确认时尽力解释"这个弹窗是谁弹的、说什么"。
        self._dialog_explainer = dialog_explainer

    def _lock_for(self, session_id: str) -> threading.RLock:
        lock = self._locks.get(session_id)
        if lock is None:
            lock = self._locks[session_id] = threading.RLock()
        return lock

    # ---------------------------------------------------------------- 阻塞状态
    def _remember_blocked(self, session_id: str, from_code: str, dialogs: dict) -> None:
        """记下「通道无回执 + 窗口未消失」的阻塞状态（瞬态、仅当前进程）。"""
        titles = list(dialogs.get("dialog_windows") or [])
        if not titles:
            return
        self._blocked[session_id] = {
            "since": time.time(),
            "from_code": from_code,
            "dialog_windows": titles,
            "dialog_text_available": bool(dialogs.get("dialog_text_available")),
            "dialog_texts": list(dialogs.get("dialog_texts") or []),
            "dialog_details": list(dialogs.get("dialog_details") or []),
        }

    def _active_block(self, session_id: str, session: Session | None = None) -> dict | None:
        """返回仍有效的 blocked 状态；旧窗口消失时自动清除。"""
        blocked = self._blocked.get(session_id)
        if not blocked:
            return None
        if session is None:
            try:
                session = self._get_from_disk(session_id)
            except SessionError:
                self._blocked.pop(session_id, None)
                return None
        try:
            current = {
                w["title"] for w in _dialog_suspects(_window_titles(session.aview_pid))
            }
        except Exception:  # noqa: BLE001 - 诊断失败不能冒充已解除
            return blocked
        wanted = set(blocked.get("dialog_windows") or [])
        if not (wanted & current):
            self._blocked.pop(session_id, None)
            return None
        return blocked

    def _raise_if_blocked(self, session_id: str, session: Session) -> None:
        """通道类工具入口的统一短路：模态没关时不要继续等 60–600 秒。"""
        blocked = self._active_block(session_id, session)
        if not blocked:
            return
        titles = blocked.get("dialog_windows") or []
        texts = blocked.get("dialog_texts") or []
        shown = " / ".join(f"「{t}」" for t in titles)
        message = (
            f"会话被窗口 {shown} 阻塞，命令通道暂不可用"
            "（上次命令超时/无回执时该窗口仍在）。"
        )
        if texts:
            message += " 窗口文本：" + " | ".join(texts[:5])
        hint = (
            "先让用户查看并关闭该对话框；模态未关闭时 messages.log 可能尚未落盘。"
            "不要继续调用 run_commands / run_python / get_model_info 等通道工具，"
            "也不要原样重试整批命令。关闭后用 adams_detect_dialogs 确认 "
            "has_dialogs:false / channel_blocked:false，再读 adams_get_messages 或重试。"
        )
        raise SessionError(
            "CHANNEL_BLOCKED", message, hint=hint,
            dialog_windows=titles,
            dialog_text_available=bool(texts),
            dialog_texts=texts[:5],
            dialog_details=blocked.get("dialog_details") or [],
            blocked_since=time.strftime(
                "%Y-%m-%dT%H:%M:%S%z", time.localtime(blocked.get("since", time.time()))
            ),
            last_code=blocked.get("from_code"),
        )

    # ---------------------------------------------------------------- 打开
    def open(
        self,
        module: str = "view",
        model: str | None = None,
        mode: str | None = None,
        mdi_bat: str | Path | None = None,
        port: int = 5002,
        timeout_s: float = 180.0,
        spawn: bool = True,
    ) -> dict:
        """打开一个交互式会话。spawn=False 只做准备工作，不真的启动 Adams。

        `module` 走 modules.py 的登记表（view / car，另接受 aview / acar 别名）。
        解析失败会在**占用 license 之前**就报错。
        """
        try:
            mod = modules.resolve(module)
        except modules.UnknownModule as exc:
            raise SessionError(
                "MODULE_NOT_SUPPORTED", str(exc),
                requested=module, supported=modules.known_keys(),
            ) from exc

        # 界面模式：Car 的 standard / template 靠启动脚本里的 `acar interface switch …` 切。
        try:
            mode_key = modules.resolve_mode(mod, mode)
        except modules.UnknownMode as exc:
            raise SessionError(
                "MODE_NOT_SUPPORTED", str(exc), module=mod.key,
                requested_mode=mode, supported=list(mod.modes) or [mod.default_mode],
            ) from exc

        # Car 的模型要靠命令打开；先把命令算出来（类型不认识就在启动前失败）。
        model_command = None
        if model and mod.model_opener is not None:
            try:
                model_command = mod.model_opener(str(model), mode_key)
            except modules.UnknownModelKind as exc:
                raise SessionError(
                    "MODEL_KIND_UNSUPPORTED", str(exc),
                    module=mod.key, requested_model=str(model),
                    supported=list(exc.supported),
                ) from exc
            except modules.ModelModeMismatch as exc:
                raise SessionError(
                    "MODE_MISMATCH", str(exc),
                    module=mod.key, mode=mode_key, requested_model=str(model),
                ) from exc

        alive = [s for s in self._sessions.values() if s.status != "closed"]
        if len(alive) >= self.max_sessions:
            raise SessionError(
                "LIMIT_REACHED",
                f"已有 {len(alive)} 个会话在运行，上限 {self.max_sessions}。先 close 一个。",
                sessions=[s.id for s in alive],
            )

        busy = _listening_pids(port)
        if busy:
            raise SessionError(
                "PORT_BUSY",
                f"端口 {port} 已被进程 {busy} 占用，可能是上一次的 Adams 没关干净。",
                port=port, pids=busy,
            )

        mdi = Path(mdi_bat) if mdi_bat else DEFAULT_MDI
        if spawn and (mdi is None or not mdi.is_file()):
            raise SessionError("MDI_NOT_FOUND", f"找不到 mdi.bat：{mdi}",
                               mdi_bat=str(mdi),
                               hint="设环境变量 ADAMS_MDI 指向 mdi.bat，或显式传 mdi_bat。")

        session_id = "s" + secrets.token_hex(3)
        workspace = self.runs_dir / session_id
        workspace.mkdir(parents=True, exist_ok=True)
        # 每个产品只读自己名字的启动脚本：View 读 aviewAS.cmd，Car 读 acarAS.cmd。
        # 写错名字的后果是"命令一次都不执行"，静默超时。
        # 内容按顺序是：先按模式切界面，最后起 command server。
        for script_name in mod.startup:
            (workspace / script_name).write_text(
                mod.startup_content(mode_key), encoding="ascii"
            )

        session = Session(
            id=session_id, port=port, workspace=str(workspace), mdi_bat=str(mdi),
            module=mod.key, product=mod.product, mode=mode_key, model=model,
            launcher_pid=0, model_command=model_command,
        )
        self._sessions[session_id] = session

        if spawn:
            args = launch_argv(mdi, mod, model=model)
            proc = subprocess.Popen(
                args, cwd=str(workspace), env=_adams_launch_env(),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=CREATE_NEW_CONSOLE,
            )
            session.launcher_pid = proc.pid
        self._persist(session)

        # 第一步：等端口进入 LISTENING（netstat 轮询，安全且快）
        listening, waited = _wait_listening(port, timeout_s)
        if not listening:
            self._force_kill(session)
            session.status = "closed"
            self._persist(session)
            raise SessionError(
                "NOT_READY",
                f"{timeout_s:.0f} 秒内 command server 没有监听 {port}。"
                f"检查 {mod.label} 是否弹出 license/错误对话框，"
                f"或 {mod.startup[0]} 未被执行（产品只读自己名字的启动脚本）。",
                port=port, launcher_pid=session.launcher_pid, module=mod.key,
                product=mod.product, waited_s=waited, phase="listening",
                diagnostics=_startup_diagnostics(session),
            )

        # 第二步：用一次足够长的超时验证端到端可用
        ready = bridge.probe(port=port, timeout_s=30.0)
        if not ready.get("ok"):
            self._force_kill(session)
            session.status = "closed"
            self._persist(session)
            raise SessionError(
                "NOT_READY",
                f"端口已监听，但查询验证失败（{ready.get('code')}）。"
                "服务端可能已被过短的探测打断。",
                port=port, launcher_pid=session.launcher_pid,
                waited_s=waited, phase="query",
            )

        owner = _listening_pids(port)
        session.aview_pid = owner[0] if owner else session.launcher_pid
        session.status = "ready"
        self._persist(session)

        # 第三步：**先**开启消息窗口镜像，再打开模型——这样装配过程的消息
        # （"Opening the front suspension subsystem..." 等）也会被镜像记录。
        # 失败不影响会话可用（镜像只是增值通道），调用方可用 adams_get_messages 自检。
        self._enable_message_log(session_id)

        # 第四步（仅 Car 这类"模型靠命令打开"的产品）：起界面之后再打开模型。
        # 失败不杀会话——界面是好的，调用方可以换一个模型重试。
        if model_command:
            sent = self.run_commands(session_id, [model_command], timeout_s=300.0)
            session.model_open = {
                "ok": bool(sent.get("ok")),
                "command": model_command,
                "code": sent.get("code"),
                "rejected": sent.get("rejected"),
                "error": sent.get("error"),
            }
            self._persist(session)
        return self.describe(session_id)

    # ---------------------------------------------------------------- 状态
    def describe(self, session_id: str) -> dict:
        return self._describe_obj(self._get(session_id))

    def _describe_obj(self, session: Session) -> dict:
        payload = {
            "ok": True,
            "session_id": session.id,
            "status": session.status,
            "port": session.port,
            "module": session.module,
            "product": session.product,
            "product_label": _module_label(session.module),
            "mode": session.mode,
            # aview_pid 是历史字段名；Car 里它同样是"监听 5002 的那个进程"。
            # process_pid 是与模块无关的别名，两者永远相同。
            "aview_pid": session.aview_pid,
            "process_pid": session.aview_pid,
            "launcher_pid": session.launcher_pid,
            "workspace": session.workspace,
            "model": session.model,
            "adopted": session.adopted,
            "age_s": round(session.age_s, 1),
        }
        if session.model_command:
            payload["model_command"] = session.model_command
        if session.model_open is not None:
            payload["model_open"] = session.model_open
        payload["msg_log"] = session.msg_log
        return payload


    # ------------------------------------------------------------ 磁盘索引
    # session.json 是会话的"身份证"：MCP 进程重启后，靠它把还活着的 Adams 接回来。
    _RECORD_FIELDS = (
        "id", "port", "workspace", "mdi_bat", "module", "model",
        "launcher_pid", "aview_pid", "product", "mode",
        "model_command", "model_open", "adopted", "started_at", "status",
        "msg_log",
    )

    def _read_record(self, session_id: str) -> Session | None:
        path = self.runs_dir / session_id / SESSION_FILE
        if not path.is_file():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        data = {k: raw[k] for k in self._RECORD_FIELDS if k in raw}
        try:
            return Session(**data)
        except TypeError:
            return None

    def _discover(self) -> dict[str, Session]:
        """内存里的会话 + 磁盘上的记录，同名时内存优先。"""
        found: dict[str, Session] = {}
        if self.runs_dir.is_dir():
            for record in sorted(self.runs_dir.glob("*/" + SESSION_FILE)):
                session = self._read_record(record.parent.name)
                if session is not None:
                    found[session.id] = session
        found.update(self._sessions)
        return found

    def list_sessions(self) -> list[dict]:
        """列出所有会话（**含磁盘上残留的**），不探端口（探活 15 秒，太慢）。"""
        entries = [self._describe_obj(s) | {"alive": _session_alive(s)}
                   for s in self._discover().values()]
        entries.sort(key=lambda e: e.get("age_s") or 0)
        return entries

    def attach(self, session_id: str, probe: bool = True) -> dict:
        """认领一个不是本进程打开的会话（MCP 重启后最常用）。

        与 open 的区别：**不启动任何东西**，只把磁盘记录读回来并确认它真的活着。

        判定顺序很重要：**先探端口，再看进程**。
        因为 `tasklist` 在受限环境里会返回 Access denied，和"进程已死"无法区分；
        而 command server 只要还应答，会话就一定是活的。
        """
        if session_id not in self._sessions:
            record = self._read_record(session_id)
            if record is None:
                raise SessionError(
                    "UNKNOWN_SESSION", f"没有这个会话：{session_id}",
                    runs_dir=str(self.runs_dir),
                )
            self._sessions[session_id] = record

        session = self._sessions[session_id]
        if session.status == "closed":
            raise SessionError("SESSION_CLOSED", "该会话已关闭", session_id=session_id)

        if probe:
            ready = bridge.probe(session.port, timeout_s=15.0)
            if not ready.get("ok"):
                if not _session_alive(session):
                    # 不把 status 改成 closed：探活本身可能被环境干扰，
                    # 一次误判就把记录写死成"已关闭"，用户再也接不回来。
                    raise SessionError(
                        "SESSION_GONE", "会话记录还在，但 Adams 进程已不在（端口也没人监听）",
                        session_id=session_id, pid=session.aview_pid,
                        workspace=session.workspace,
                    )
                session.status = "wedged"
                self._persist(session)
                raise SessionError(
                    "WEDGED", "进程还在，但 command server 无应答",
                    session_id=session_id, port=session.port, probe=ready,
                    hint="用 adams_recover 重开，或先 adams_close(force=True)。",
                )
        elif not _session_alive(session):
            raise SessionError(
                "SESSION_GONE", "会话记录还在，但 Adams 进程已不在",
                session_id=session_id, pid=session.aview_pid,
                workspace=session.workspace,
            )

        session.status = "ready"
        self._persist(session)
        # 接回来时补开消息镜像（MCP 重启后 file log_file 会随进程失效）。
        if not session.msg_log or not Path(session.msg_log).exists():
            self._enable_message_log(session_id)
        return self.describe(session_id)

    def adopt(self, port: int = 5002, handshake: bool = True,
              timeout_s: float = 30.0) -> dict:
        """接管一个**用户自己打开**的 Adams：不启动、不认领记录，直接从端口上去找。

        前提是那个 Adams 已经开了 command server（`command_server start`，
        Tools > Command Server）。没开的话端口上没人监听，这里会明确报错。

        与 attach 的区别：
            attach —— 靠 `runs/<id>/session.json` 这条记录把**本工具启动过**的会话接回来；
            adopt  —— 完全没有记录，靠"谁在监听 5002"现场认一个。
        """
        pids = _listening_pids(port)
        if not pids:
            raise SessionError(
                "PORT_NOT_LISTENING",
                f"{port} 上没有人在监听：Adams 是否开着？command server 是否启动了？",
                port=port,
                hint="在 Adams 窗口里执行 `command_server start`（Tools > Command Server），再重试。",
            )

        # 端口上如果有已知会话（比如刚 detach 过），复用它，
        # 避免对同一个 Adams 造出两条记录。判据是 pid 对得上——
        # 只比端口会把"上一轮的旧记录"错认成新进程。
        # 复用不新增会话，所以放在上限检查**之前**。
        for known in self._discover().values():
            if known.port == port and known.status != "closed" and known.aview_pid in pids:
                self._sessions[known.id] = known
                known.status = "ready"
                self._persist(known)
                if not known.msg_log or not Path(known.msg_log).exists():
                    self._enable_message_log(known.id)
                payload = self.describe(known.id)
                payload["reused"] = True
                return payload

        if len(self._sessions) >= self.max_sessions:
            raise SessionError(
                "LIMIT_REACHED",
                f"已有 {len(self._sessions)} 个会话在运行，上限 {self.max_sessions}。先 close 一个。",
                sessions=[s.id for s in self._sessions.values()],
            )

        ready = bridge.probe(port, timeout_s=min(timeout_s, 15.0))
        if not ready.get("ok"):
            raise SessionError(
                "WEDGED", "端口在监听，但 command server 不应答",
                port=port, pids=pids, probe=ready,
                hint="那个端口可能不是 Adams 的；或它已被卡死，需要在 Adams 里重启 command server。",
            )

        session_id = "s" + secrets.token_hex(3)
        workspace = self.runs_dir / session_id
        workspace.mkdir(parents=True, exist_ok=True)
        session = Session(
            id=session_id, port=port, workspace=str(workspace),
            mdi_bat=str(DEFAULT_MDI) if DEFAULT_MDI else "", module="unknown", model=None,
            launcher_pid=0, aview_pid=pids[0], product="unknown", mode="",
            adopted=True, status="ready",
        )
        self._sessions[session_id] = session
        self._persist(session)

        payload = self.describe(session_id)
        if handshake:
            info, warning = self._handshake(session)
            if info:
                product = info.get("product") or ""
                session.product = product or "unknown"
                session.module = {"Adams Car": "car", "Adams View": "view"}.get(product, "unknown")
                session.mode = "standard" if session.module == "car" else ""
                session.model = info.get("model")
                session.status = "ready"
                self._persist(session)
                payload = self.describe(session_id)
                payload["adams_cwd"] = info.get("cwd")
            if warning:
                payload["warning"] = warning
        self._enable_message_log(session_id)
        return payload

    def _handshake(self, session: Session) -> tuple[dict | None, str | None]:
        """问一句"你是谁"：产品、当前模型、工作目录。问不到不影响接管。"""
        script = (
            "import json\n"
            "_out = {}\n"
            "try:\n"
            "    _out['product'] = Adams.evaluate_exp('prod_info(\"product\")')\n"
            "except BaseException:\n"
            "    _out['product'] = None\n"
            "try:\n"
            "    _m = Adams.getCurrentModel()\n"
            "    _out['model'] = _m.name if _m else None\n"
            "except BaseException:\n"
            "    _out['model'] = None\n"
            "try:\n"
            "    _out['cwd'] = Adams.evaluate_exp('getcwd()')\n"
            "except BaseException:\n"
            "    _out['cwd'] = None\n"
            "print('ADOPT_INFO:' + json.dumps(_out))\n"
        )
        run = self.run_python(session.id, script, timeout_s=60.0)
        if not run.get("ok"):
            return None, ("接管成功，但读不出产品信息（可能是非 Adamspy 环境或命令通道忙）："
                          f"{run.get('code')}。会话仍可用，但 module 记为 unknown。")
        for line in (run.get("stdout") or "").splitlines():
            if line.startswith("ADOPT_INFO:"):
                try:
                    return json.loads(line[len("ADOPT_INFO:"):]), None
                except json.JSONDecodeError:
                    break
        return None, "接管成功，但握手输出无法解析；module 记为 unknown。"

    def is_alive(self, session_id: str, timeout_s: float = 15.0) -> dict:
        """探活。卡死时这里会等满 timeout，所以默认给得比较小。"""
        session = self._get(session_id)
        if not _pid_alive(session.aview_pid):
            session.status = "closed"
            return {"ok": False, "code": "PROCESS_GONE", "session_id": session_id}
        if not bridge.probe(session.port, timeout_s=timeout_s).get("ok"):
            session.status = "wedged"
            self._persist(session)
            return {
                "ok": False, "code": "WEDGED", "session_id": session_id,
                "message": "进程还在，但 command server 无应答；会话可能已被失败查询卡死。",
                "hint": "用 recover() 重开，或 close(force=True) 后重新 open。",
            }
        session.status = "ready"
        return {"ok": True, "code": "READY", "session_id": session_id}

    def model_info(self, session_id: str, timeout_s: float = 60.0) -> dict:
        """这个会话现在载入的是什么：模型、**单位制**、零件、分析。

        单位是**会话事实**（同一个会话换成另一个模型就可能不同），所以只能现查、
        不能写死。读取方式来自 Adams 单位设置面板自己的取值表达式
        （`.system_defaults.<量>` 取索引，`.mdi.<量>_s[...]` 取字符串表）。
        """
        session = self._get(session_id)
        self._raise_if_blocked(session_id, session)
        run = self.run_python(session_id, _MODEL_INFO_SCRIPT, timeout_s=timeout_s)

        if not run.get("ok"):
            extra = {
                key: run[key] for key in (
                    "hint", "dialog_windows", "dialog_texts", "dialog_text_available",
                    "dialog_details", "blocked_since", "original_code",
                ) if key in run
            }
            raise SessionError(
                run.get("code") or "MODEL_INFO_FAILED",
                run.get("error") or run.get("message") or "读取模型信息失败",
                session_id=session_id, traceback=run.get("traceback"), **extra,
            )

        payload = _parse_marker(run.get("stdout") or "", MODEL_INFO_MARKER)
        if payload is None:
            raise SessionError(
                "MODEL_INFO_FAILED", "脚本跑完了但没有返回模型信息",
                session_id=session_id,
                stdout_tail=(run.get("stdout") or "")[-400:],
            )
        if payload.get("error"):
            raise SessionError("MODEL_INFO_FAILED", str(payload["error"]),
                               session_id=session_id)

        payload.update({
            "ok": True,
            "code": "OK",
            "session_id": session_id,
            "adopted": session.adopted,
            "port": session.port,
        })
        # 读模型会顺带弹 Information 窗口——它只是普通窗口，读完就关掉；
        # Question/Error 等有意义的弹窗不碰。
        closed = _close_information_windows(session)
        payload["closed_information_windows"] = closed
        if closed:
            payload["information_note"] = (
                "读取模型时 Adams 顺带弹出的 Information 窗口已自动关闭"
                "（普通窗口清理，非确认动作）；若其内容重要，见消息镜像。"
            )
        return payload

    def car_model_summary(self, session_id: str, include_report: bool = False,
                          detail: str = "summary",
                          timeout_s: float = 120.0) -> dict:
        """Car 会话的模型摘要：装配/子系统/模板的结构化读取。

        三条通道：Python API 枚举+参数（摘要主体）、`acar files assembly info`
        的 communicator 匹配报告（仅装配路径、可关）、模板路径用模块级枚举。
        不是 Car 会话时报错，不误报。

        detail="summary"（默认）返回紧凑摘要（裁剪大列表并保留计数/示例），
        detail="full" 返回完整结构；include_report=True 时才抓取并对账报告，
        summary 模式下报告也按条数裁剪。
        """
        session = self._get(session_id)
        if detail not in ("summary", "full"):
            raise SessionError(
                "INVALID_ARGUMENT", "detail 只能是 \"summary\" 或 \"full\"",
                detail=detail,
            )
        if session.product != "acar":
            raise SessionError(
                "NOT_CAR_SESSION",
                f"当前会话是 {session.product!r}（模块 {session.module}），"
                "Car 模型摘要只对 Adams Car 会话有效。",
                session_id=session_id, product=session.product,
            )
        run = self.run_python(
            session_id, carsummary.script_for(session.model), timeout_s=timeout_s)
        if not run.get("ok"):
            raise SessionError(
                run.get("code") or "CAR_SUMMARY_FAILED",
                run.get("error") or "Car 摘要采集失败",
                session_id=session_id, traceback=run.get("traceback"),
            )
        payload = _parse_marker(run.get("stdout") or "", carsummary.CAR_SUMMARY_MARKER)
        if payload is None:
            raise SessionError(
                "CAR_SUMMARY_FAILED", "脚本跑完了但没有返回摘要",
                session_id=session_id,
                stdout_tail=(run.get("stdout") or "")[-400:],
            )
        if payload.get("error"):
            raise SessionError("CAR_SUMMARY_FAILED", str(payload["error"]),
                               session_id=session_id)
        if include_report and payload.get("path") == "assembly":
            model_name = str(payload.get("model_full_name", "")).lstrip(".")
            if model_name:
                self.run_commands(session_id, [
                    f'acar files assembly info assembly_name="{model_name}" '
                    'subsystem_info=no communicator_report=yes topology_map=no '
                    'file_name="car_summary_comm.txt"',
                ], timeout_s=120.0)
                report_file = Path(session.workspace) / "car_summary_comm.txt"
                if report_file.is_file():
                    text = report_file.read_text(encoding="utf-8", errors="replace")
                    payload["communicator_report"] = carsummary.parse_report(text)
        if detail == "summary":
            payload = carsummary.summarize_payload(payload)
        else:
            payload["detail"] = "full"
        payload.update({
            "ok": True,
            "code": "OK",
            "session_id": session_id,
            "adopted": session.adopted,
            "port": session.port,
        })
        # 与 model_info 相同：读模型顺带弹出的 Information 是普通窗口，读完关闭。
        closed = _close_information_windows(session)
        payload["closed_information_windows"] = closed
        return payload

    # ---------------------------------------------------------------- 执行
    def run_commands(self, session_id: str, commands: list[str],
                     timeout_s: float = 600.0) -> dict:
        """在会话里执行一批命令：写成 .cmd 再一次往返。

        失败时尽力定位是哪一条出错 —— 回读命令窗口日志里最近的
        "ERROR: >>" 行。这是 cmd: 1 唯一可靠的补充信息。
        """
        session = self._get(session_id)
        self._raise_if_blocked(session_id, session)
        lines = [str(c).strip() for c in commands if str(c).strip()]
        if not lines:
            raise SessionError("EMPTY_INPUT", "命令列表为空")

        bad = [ln for ln in lines if "\n" in ln or "\r" in ln]
        if bad:
            raise SessionError(
                "MULTILINE_NOT_SUPPORTED",
                "每条命令必须是单行；多行会被 Adams 当成一整条解析而失败。",
                offending=bad[:3],
            )

        # 单条命令直接 inline：不落 .cmd、不走 `file command read`。实测（Adams
        # 2024_1）打开装配的命令改变工作目录后，命令文件会 "Unable to re-open file"
        # 并把一次可秒回的输入错误升级为 Error 模态 + 数分钟无回执。
        # 多条命令仍走 .cmd（性能原语）；改 cwd 的批内命令风险由错误分类提示。
        use_file = len(lines) > 1
        script: Path | None = None
        if use_file:
            script = Path(session.workspace) / f"run_{int(time.time() * 1000)}.cmd"
            script.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
        log_before = self._log_size(session)
        msg_log = Path(session.msg_log or (Path(session.workspace) / "messages.log"))
        try:
            msg_before = msg_log.stat().st_size if msg_log.exists() else 0
        except OSError:
            msg_before = 0

        # 等待期间每 2 秒查一次窗口：命令长短未知，固定超时不合理——
        # 短命令卡在弹窗几秒内就发现并提前返回；长命令
        # 没有弹窗就一直等到自然回执（timeout_s 只是兜底预算）。
        # 会话级自动确认开启时，detect 会顺手确认掉弹窗（has_modal 变
        # false），hook 不中止，回执随后到达——run_commands 通道也因此
        # 获得"即时"自动确认，且不引入任何新线程（就本线程轮询）。
        def _dialog_hook() -> bool:
            try:
                dlg = self.detect_dialogs(session_id)
            except Exception:  # noqa: BLE001
                return False
            return bool(dlg.get("has_modal"))

        # command server 是一问一答的：两个线程同时发命令会把监听线程搅乱，
        # 所以所有实际收发都在这把会话锁里做（run_python 内部再调这里，RLock 可重入）。
        try:
            with self._lock_for(session_id):
                if use_file:
                    result = bridge.send_command_file(
                        str(script), port=session.port, timeout_s=timeout_s,
                        hook=_dialog_hook)
                else:
                    result = bridge.send_cmd(
                        lines[0], port=session.port, host="localhost", timeout_s=timeout_s,
                        hook=_dialog_hook)
        finally:
            if script is not None:
                try:
                    script.unlink(missing_ok=True)
                except OSError:
                    pass

        payload = {
            "ok": result.get("ok", False),
            "code": result.get("code"),
            "session_id": session_id,
            "command_count": len(lines),
            "port": session.port,
            "transport": "cmd_file" if use_file else "inline",
        }
        if result.get("ok"):
            self._blocked.pop(session_id, None)
            # 成功回执不代表批内无错（真机实测）：Adams 对 .cmd
            # 是中间出错继续执行，cmd: 0 只表示"文件执行到终点"；批内错误
            # 只留在 messages.log。按批次文件名归属核对，有错按失败返回。
            if use_file and script is not None:
                batch_errors = self._batch_errors_since(
                    msg_log, msg_before, script.name)
                if batch_errors:
                    first = batch_errors[0]
                    payload["ok"] = False
                    payload["code"] = "CMD_FAILED"
                    payload["errors"] = [
                        str(e.get("text") or "") for e in batch_errors[:5]]
                    payload["rejected"] = (
                        first.get("cmd_text") or first.get("text"))
                    payload["error"] = (
                        first.get("text") or " ".join(payload["errors"]))
                    payload["message"] = payload["error"]
                    payload["hint"] = (
                        "批内某条命令报错，但 Adams 继续执行了整批并返回成功回执："
                        "错误发生在批次中途，错误之前的命令已生效、之后的命令也可能已执行。"
                        "只重发出错的那条，不要原样重试整批；"
                        f"可调 adams_get_messages(session_id=\"{session_id}\", "
                        f"since_offset={msg_before}, severity=\"error\") 核对明细。"
                    )
                    return payload
            return payload

        payload |= self._explain_failure(session, log_before)
        # 有些错误只在消息窗口镜像里（例如参数值里的非法字符），
        # aview/acar 日志里没有 "ERROR: ... >> ..." 行。此时从本次
        # 偏移起的 messages.log 增量里提取 error 文本，避免让调用方
        # 再猜一次或面对一个指向 null rejected 的 hint。
        if not payload.get("rejected") and not payload.get("error"):
            errors = self._message_errors_since(msg_log, msg_before)
            if errors:
                payload["errors"] = [str(e.get("text") or "") for e in errors[:5]]
                first = errors[0]
                if first.get("cmd_text"):
                    payload["rejected"] = first["cmd_text"]
                payload["error"] = first.get("text") or " ".join(payload["errors"])

        error_blob = " ".join(
            str(v) for v in (
                payload.get("error"), payload.get("message"), payload.get("rejected"),
                " ".join(payload.get("errors") or []),
            ) if v
        ).lower()
        cwd_abort = (
            "unable to re-open file" in error_blob
            or "changed the current working directory" in error_blob
        )
        if cwd_abort:
            payload["code"] = "CWD_CHANGED_BATCH_ABORTED"
            payload["message"] = (
                payload.get("error")
                or "Adams 无法重开命令文件：批内命令改变了当前工作目录。"
            )
            payload["hint"] = (
                "批内某条命令改变了 Adams 当前目录，文件无法重开；后续命令可能没有执行。"
                "把打开装配/改目录类命令单独发（单条会自动 inline），检查 messages.log "
                "后只重发尚未生效的步骤，不要原样重试整批。"
            )
        elif payload.get("rejected") or payload.get("error"):
            if payload.get("error"):
                payload["message"] = payload["error"]
            payload["hint"] = (
                "命令执行失败，按 error / rejected 修正；"
                "注意批次里前面成功的命令可能已经生效。"
            )
        else:
            # 无回执/超时往往不是"再查一次 messages"能解决：模态 Error 会在
            # 关闭前让 messages.log 保持为空，同时挡住整个命令通道。此时立即
            # 调查窗口并记下 blocked 状态，给出可恢复的下一步；后续通道工具
            # 入口会直接 CHANNEL_BLOCKED，不再各等 60–600 秒。
            if payload.get("code") in ("UNEXPECTED_RESPONSE", "TIMEOUT", "DIALOG_DETECTED"):
                try:
                    dialogs = self.detect_dialogs(session_id)
                except Exception:  # noqa: BLE001 - 诊断失败不能代替原始错误
                    dialogs = {}
                if dialogs.get("has_dialogs"):
                    original_code = payload.get("code")
                    self._remember_blocked(session_id, original_code, dialogs)
                    payload["original_code"] = original_code
                    payload["code"] = "CHANNEL_BLOCKED"
                    payload["message"] = (
                        "命令通道无回执，且会话仍有对话框窗口："
                        + " / ".join(dialogs.get("dialog_windows") or [])
                    )
                    payload["dialog_windows"] = dialogs.get("dialog_windows") or []
                    payload["dialog_details"] = dialogs.get("dialog_details") or []
                    payload["dialog_texts"] = dialogs.get("dialog_texts") or []
                    payload["dialog_text_available"] = bool(
                        dialogs.get("dialog_text_available"))
                    texts = dialogs.get("dialog_texts") or []
                    if texts:
                        payload["hint"] = (
                            "窗口文本：" + " | ".join(texts[:3]) +
                            "。先按 error 修正；模态关闭后再重试。"
                            "不要再并发调用 get_model_info / run_python / run_commands。"
                        )
                    else:
                        payload["hint"] = (
                            "对话框在当前进程中读不到文本（可能是自绘窗口），而模态未关闭时 "
                            "messages.log 可能为空（messages:[]/size:0 不是「没有错误」）。"
                            "先按 countermeasures 处理窗口，关闭后再调 adams_get_messages "
                            "读真实报错；不要写外部 PowerShell/UIAutomation/截图脚本，"
                            "也不要再并发调用 get_model_info / run_python / run_commands。"
                        )
                    # 事实 218：list_info 导出大量宏时，Information 窗口是其输出
                    # 展示、随逐条输出持续刷新（关掉又会很快重开）——不是错误弹窗，
                    # 命令往往仍在执行、产物是异步写出的。此时"处理窗口"是歧路。
                    if any("list_info" in (c or "").lower() for c in commands):
                        payload["hint"] += (
                            "本批含 list_info：Information 窗口是其输出展示，"
                            "会随逐条输出持续刷新（关掉又会很快重开），命令可能仍在执行——"
                            "先等导出完成、检查 file_name 指向的产物（大小不再增长），"
                            "再决定下一步；不必关窗口或杀会话。"
                        )
                    # 对策菜单：被模态阻塞时明确告诉 agent
                    # 有什么工具可用，而不是干等。
                    payload["countermeasures"] = {
                        "state": "modal_dialog_blocking",
                        "dialog_autoconfirm_enabled": bool(
                            getattr(session, "dialog_autoconfirm", False)),
                        "options": [
                            {
                                "tool": "adams_dialog_inspect",
                                "when": "弹窗是 Adams 自建对话框（建模对话框/参数面板/macro 弹窗）",
                                "effect": "导出控件结构，随后用 interface field set / push_button execute / dialog_box execute 直接操作（专用路线，无需截图）",
                            },
                            {
                                "tool": "adams_dialog_confirm",
                                "when": "单按钮确认类（Information/警告/覆盖询问）且默认项就是要选的那个",
                                "effect": "对当前对话框发回车（默认按钮），立即解除阻塞",
                            },
                            {
                                "tool": "adams_dialog_autoconfirm",
                                "when": "本次会话还会反复弹同类窗口，希望之后自动确认",
                                "effect": "开启会话级自动确认（可随时关闭），此后检测到即自动回车并留痕",
                            },
                            {
                                "tool": "adams_detect_dialogs",
                                "when": "需要先看弹窗清单/文本/自动确认日志",
                                "effect": "只读诊断，不动作",
                            },
                            {
                                "tool": "adams_screenshot",
                                "when": "弹窗文本读不到（自绘窗口）、按钮不止一个或内容需要确认",
                                "effect": "截图返回图像（agent 可直接看见按钮与文本），再决定按哪个",
                            },
                            {
                                "tool": "adams_dialog_click",
                                "when": "多按钮弹窗要选非默认按钮（Apply/Close/No 等），已从截图拿到按钮位置",
                                "effect": "按按钮中心的像素坐标投递点击（与截图同坐标系），点击后返回弹窗状态",
                            },
                            {
                                "tool": "adams_dialog_type",
                                "when": "弹窗要求输入文本（如宏缺参的 Enter text 提示、带输入框的对话框）",
                                "effect": "先点输入框获得焦点，再逐字符投递文本（支持 Unicode），可带输入后截图验证",
                            },
                            {
                                "tool": "user",
                                "when": "多选项弹窗且不确定默认项，或窗口内容需要人眼确认",
                                "effect": "把窗口标题与镜像文本告诉用户，请用户点击",
                            },
                        ],
                        "note": "自动确认=记录+继续，不是忽略：动作与镜像文本都会写进 "
                                "autoconfirm.log 并随工具返回可见。",
                    }
                    return payload
            payload["hint"] = (
                "命令执行失败，但命令日志与消息镜像里都没有定位到原因。"
                f"可调用 adams_get_messages(session_id=\"{session_id}\", "
                f"since_offset={msg_before}, severity=\"error\") 查看；"
                "若它返回空，立即只调一次 adams_detect_dialogs(session_id) 看是否有"
                "模态窗口——有就告诉用户并等待，不要继续调用其它通道工具。"
                "注意批次里前面成功的命令可能已经生效。"
            )
        return payload

    # ---------------------------------------------------------------- 截图
    def screenshot(self, session_id: str, target: str = "view",
                   name: str | None = None, hwnd: int | None = None,
                   fmt: str = "png") -> dict:
        """截图（视觉闭环）。

        target=view/window/page 走引擎渲染（hardcopy，遮挡无关）；
        target=dialog 走 PrintWindow 窗口抓取（hardcopy 不覆盖对话框）。

        产物必须校验 magic bytes：Adams 对未显示目标会静默产出 0 字节
        文件或 PDF 冒充 .png（回执却是成功），不校验就会把坏图交给 agent。
        """
        import base64
        session = self._get(session_id)
        fmt = (fmt or "png").lower()
        if fmt == "jpeg":
            fmt = "jpg"
        if fmt not in shot_mod.MAGIC:
            return {"ok": False, "code": "BAD_FORMAT",
                    "message": f"format 只支持 {sorted(shot_mod.MAGIC)}",
                    "hint": "截图格式只有 png / jpg / bmp 三种。"}
        if target not in ("view", "window", "page", "dialog"):
            return {"ok": False, "code": "BAD_TARGET",
                    "message": f"target 只支持 view / window / page / dialog（收到 {target!r}）",
                    "hint": "view=单个视图；window=整窗（含工具栏与多视图布局）；"
                            "page=PostProcessor 绘图页（窗口需已打开）；dialog=对话框。"}

        out_dir = Path(session.workspace) / "screenshots"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "code": "RUN_DIR_ERROR",
                    "message": f"截图目录创建失败：{exc}"}

        if target == "dialog":
            return self._screenshot_dialog(session, out_dir, hwnd)

        # 引擎渲染路线：hardcopy 单条命令（inline），产物在会话目录里。
        param = {"view": "view_name", "window": "window_name",
                 "page": "page_name"}[target]
        obj = name or (".gui.main" if target == "window" else ".gui.main.front")
        base = out_dir / f"shot_{int(time.time() * 1000)}"
        cmd = ('hardcopy %s = %s file_name = "%s" language = %s image_width_height = 1,1'
               % (param, obj, str(base).replace("\\", "/"), fmt))
        res = self.run_commands(session_id, [cmd], timeout_s=60.0)
        if not res.get("ok"):
            return {"ok": False, "code": "SCREENSHOT_FAILED",
                    "message": (res.get("error") or res.get("message")
                                or "hardcopy 未成功"),
                    "hint": ("hardcopy 失败：看 error/rejected；目标视图/窗口/页面"
                             "需要处于已显示状态。"),
                    "details": {k: res.get(k) for k in
                                ("error", "rejected", "errors") if res.get(k)}}

        art = Path(str(base) + "." + fmt)
        valid, reason = shot_mod.validate_artifact(art, fmt)
        if not valid:
            return {"ok": False, "code": "SCREENSHOT_INVALID_ARTIFACT",
                    "message": reason,
                    "hint": ("目标可能未显示或不在可渲染状态：视图用 target=view 且"
                             "确保已显示（未显示的标准视图会回退成 PDF）；绘图页先 "
                             "interface window display 打开 PostProcessor；"
                             "或改用 target=window 抓整窗。"),
                    "path": str(art)}
        data = art.read_bytes()
        dims = shot_mod.image_dimensions(data, fmt)
        return {
            "ok": True, "code": "OK", "session_id": session_id,
            "target": target, "method": "hardcopy", "object": obj,
            "format": fmt, "mime": shot_mod.MIME[fmt],
            "width": dims[0] if dims else None,
            "height": dims[1] if dims else None,
            "bytes": len(data), "path": str(art),
            "image_base64": base64.b64encode(data).decode("ascii"),
        }

    def _screenshot_dialog(self, session, out_dir: Path,
                           hwnd: int | None) -> dict:
        """PrintWindow 抓对话框。hwnd 缺省时取检测到的第一个对话框窗口。"""
        import base64
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        # 无副作用枚举（detect_dialogs 在自动确认开启时会顺手回车确认，
        # 截图是只读工具，不该顺手改窗口状态）。
        windows = _window_titles(session.aview_pid)
        suspects = _dialog_suspects(windows)
        candidates = list(suspects) or list(windows)
        dlg = None
        if hwnd:
            dlg = next((d for d in candidates if d.get("hwnd") == int(hwnd)), None)
        else:
            # 排除主窗/消息窗这类常驻窗口，优先标题像对话框的
            dlg = next((
                d for d in candidates
                if d.get("title") not in ("Message Window...",)
            ), None)
        if dlg is None:
            return {"ok": False, "code": "NO_DIALOG",
                    "message": ("没有可截图的对话框窗口"
                                + (f"（hwnd={hwnd} 不在窗口清单里）" if hwnd else "")),
                    "hint": ("先调 adams_detect_dialogs 拿窗口清单与 hwnd，"
                             "再传 hwnd 重试；或把窗口标题告诉用户请用户查看。")}
        px = shot_mod.capture_window(int(dlg.get("hwnd") or 0))
        if px is None:
            return {"ok": False, "code": "CAPTURE_FAILED",
                    "message": "PrintWindow 抓取失败（窗口可能刚关闭或已无效）",
                    "hint": "重新 adams_detect_dialogs 确认窗口仍在；"
                            "窗口标题：" + str(dlg.get("title", "")),
                    "window": dlg}
        w, h, bgra = px
        png = shot_mod.to_png(bgra, w, h)
        path = out_dir / f"dlg_{int(time.time() * 1000)}.png"
        try:
            path.write_bytes(png)
        except OSError as exc:
            return {"ok": False, "code": "RUN_DIR_ERROR",
                    "message": f"截图写入失败：{exc}"}
        return {
            "ok": True, "code": "OK", "session_id": session.id,
            "target": "dialog", "method": "printwindow",
            "hwnd": int(dlg.get("hwnd") or 0),
            "title": dlg.get("title"),
            "rect": dlg.get("rect"),
            "format": "png", "mime": "image/png",
            "width": w, "height": h, "bytes": len(png), "path": str(path),
            "image_base64": base64.b64encode(png).decode("ascii"),
        }

    def dialog_click(self, session_id: str, hwnd: int | None = None,
                     x: int | None = None, y: int | None = None) -> dict:
        """按坐标点击对话框按钮（多按钮弹窗的非默认选项）。

        坐标空间 = adams_screenshot(target="dialog") 的图：原点在窗口
        左上角（含标题栏）。内部换算成客户区坐标后投递 WM_LBUTTONDOWN/UP。
        只对当前检测到的窗口投递——窗口已消失/句柄过期时拒绝，消息落空
        也不会点到别处。点击后重新检测窗口状态返回，让调用方确认效果。
        """
        session = self._get(session_id)
        if x is None or y is None:
            return {"ok": False, "code": "BAD_CLICK_POINT",
                    "message": "x / y 必填（截图像素坐标，原点=窗口左上角）",
                    "hint": "先 adams_screenshot(target=\"dialog\") 看按钮位置，"
                            "把按钮中心的像素坐标传进来。"}
        try:
            x, y = int(x), int(y)
        except (TypeError, ValueError):
            return {"ok": False, "code": "BAD_CLICK_POINT",
                    "message": "x / y 必须是整数像素坐标"}
        # 用无副作用的原始窗口枚举（detect_dialogs 在自动确认开启时会顺手
        # 回车确认——点击前把窗口关了，坐标点击就落空）。
        windows = _window_titles(session.aview_pid)
        suspects = _dialog_suspects(windows)
        candidates = list(suspects) or list(windows)
        if hwnd is not None:
            dlg = next((d for d in candidates
                        if d.get("hwnd") == int(hwnd)), None)
            if dlg is None:
                return {"ok": False, "code": "NO_DIALOG",
                        "message": f"hwnd={hwnd} 不在当前窗口清单里（窗口可能已关闭）",
                        "hint": "重新 adams_detect_dialogs 确认窗口仍在，再点。"}
        else:
            dlg = next((
                d for d in candidates
                if d.get("title") not in ("Message Window...",)
            ), None)
            if dlg is None:
                return {"ok": False, "code": "NO_DIALOG",
                        "message": "当前没有可点击的对话框窗口",
                        "hint": "先 adams_detect_dialogs 拿窗口清单；或用 hwnd 显式指定。"}
        target_hwnd = int(dlg.get("hwnd") or 0)
        off = dialogctl.client_offset(target_hwnd)
        if off is None:
            return {"ok": False, "code": "CAPTURE_FAILED",
                    "message": "窗口坐标换算失败（窗口可能刚关闭或已无效）",
                    "window": dlg}
        cx, cy = x - off[0], y - off[1]
        posted = dialogctl.post_click(target_hwnd, cx, cy)
        if not posted:
            return {"ok": False, "code": "CLICK_NOT_POSTED",
                    "message": "点击消息投递失败（窗口可能刚关闭）",
                    "window": dlg}
        # 点击后重扫窗口状态（同样不带自动确认副作用）：让调用方知道
        # 按钮点没点中、弹窗关没关。
        time.sleep(0.8)
        windows2 = _window_titles(session.aview_pid)
        suspects2 = _dialog_suspects(windows2)
        return {
            "ok": True, "code": "OK", "session_id": session_id,
            "hwnd": target_hwnd,
            "title": dlg.get("title"),
            "clicked_at_window_coords": [x, y],
            "clicked_at_client_coords": [cx, cy],
            "dialog_state_after": {
                "has_dialogs": bool(suspects2),
                "dialog_windows": [w["title"] for w in suspects2],
            },
            "hint": ("点击已投递。dialog_state_after.has_dialogs 为 true 表示弹窗仍在："
                     "坐标可能没落在按钮上，用 adams_screenshot 重新看布局再点；"
                     "为 false 表示弹窗已关闭，用 adams_get_messages 或 detect 确认后续状态。"),
        }

    def dialog_type(self, session_id: str, text: str,
                    hwnd: int | None = None, x: int | None = None,
                    y: int | None = None, clear_chars: int = 0,
                    capture_after: bool = False) -> dict:
        """向对话框的输入控件输入文本（消息级输入，模拟打字）。

        机制：先按 (x, y) 点击输入框获得焦点（可选，坐标空间同截图），
        再逐字符投递 WM_CHAR（可选先退格 clear_chars 次清空旧内容）。
        Qt 按焦点控件插入文本，不需要修饰键状态。

        capture_after=True 时附带输入后的对话框截图（image_base64），
        让调用方直接看见框里的文本验证效果。
        """
        import base64
        session = self._get(session_id)
        if not text:
            return {"ok": False, "code": "EMPTY_INPUT",
                    "message": "text 不能为空",
                    "hint": "要清空输入框可以 clear_chars 退格，本工具负责输入不是删除。"}
        # 先点输入框获得焦点（点完窗口仍在，dialog_click 的 ok 不受影响）
        clicked = None
        if x is not None or y is not None:
            if x is None or y is None:
                return {"ok": False, "code": "BAD_CLICK_POINT",
                        "message": "x / y 必须成对给出（输入框的截图像素坐标）"}
            clicked = self.dialog_click(session_id, hwnd=hwnd, x=x, y=y)
            if not clicked.get("ok"):
                return clicked
            hwnd = int(clicked.get("hwnd") or 0)
        # 无副作用枚举拿目标窗口（detect_dialogs 在自动确认开启时会回车）
        windows = _window_titles(session.aview_pid)
        suspects = _dialog_suspects(windows)
        candidates = list(suspects) or list(windows)
        if hwnd is not None:
            dlg = next((d for d in candidates
                        if d.get("hwnd") == int(hwnd)), None)
        else:
            dlg = next((
                d for d in candidates
                if d.get("title") not in ("Message Window...",)
            ), None)
        if dlg is None:
            return {"ok": False, "code": "NO_DIALOG",
                    "message": "没有可输入的对话框窗口（或 hwnd 已失效）",
                    "hint": "先 adams_detect_dialogs 确认窗口仍在。"}
        target_hwnd = int(dlg.get("hwnd") or 0)
        # WM_CHAR 由拥有 Win32 键盘焦点的窗口路由——非模态/脚本弹出的窗口
        # 没有焦点，文本会被别处吞掉（真机实测）。点击后显式夺焦点再输入。
        focused = dialogctl.focus_window(target_hwnd)
        if clicked is not None:
            time.sleep(0.3)  # 等窗口处理完点击/焦点切换
        posted = dialogctl.post_text(target_hwnd, text, clear_chars=clear_chars)
        out = {
            "ok": True, "code": "OK", "session_id": session_id,
            "hwnd": target_hwnd,
            "title": dlg.get("title"),
            "text": text,
            "clear_chars": int(clear_chars),
            "char_messages_posted": posted,
            "focused_by_click": clicked is not None,
            "focus_set": bool(focused),
        }
        if clicked is not None:
            out["clicked_at_window_coords"] = clicked.get(
                "clicked_at_window_coords")
        if not posted:
            out["ok"] = False
            out["code"] = "CLICK_NOT_POSTED"
            out["message"] = "文本消息投递失败（窗口可能刚关闭）"
            return out
        if capture_after:
            shot = self._screenshot_dialog(session, Path(session.workspace)
                                           / "screenshots", target_hwnd)
            if shot.get("ok"):
                out["capture_after"] = {
                    "width": shot.get("width"), "height": shot.get("height"),
                    "bytes": shot.get("bytes"), "path": shot.get("path"),
                    "image_base64": shot.get("image_base64"),
                }
            else:
                out["capture_after_failed"] = shot.get("code")
        out["hint"] = (
            "文本已投递到焦点控件。capture_after 的截图可直接看框内文本确认；"
            "没有截图时用 adams_screenshot(target=\"dialog\") 验证，"
            "再决定点哪个按钮提交。")
        return out

    # ---------------------------------------------------------------- 对话框结构导出（专用路线）
    def dialog_inspect(self, session_id: str, name: str | None = None) -> dict:
        """导出对话框结构与控件属性（专用路线第一步）。

        界面对象是 Adams 自己的可编程对象：db_children 枚举控件 +
        list_info entity 逐个导出属性（label/commands/preload/editable…），
        交给 agent 后用 interface 族命令直接操作（field set 写值、
        push_button execute 点按钮、dialog_box execute/undisplay 收尾）——
        不必截图。类型过滤器名是长名（graphic_interface_dialog_box 等）。
        """
        import json
        session = self._get(session_id)
        tmp = Path(session.workspace) / "dlg_inspect_tmp"
        script = _DIALOG_INSPECT_SCRIPT.replace("__NAME__", json.dumps(name)).replace(
            "__TMP__", json.dumps(str(tmp).replace("\\", "/")))
        res = self.run_python(session_id, script, timeout_s=120.0)
        if not res.get("ok"):
            return {"ok": False, "code": "PY_FAILED",
                    "message": res.get("error") or "导出脚本执行失败",
                    "traceback": res.get("traceback")}
        stdout = (res.get("stdout") or "").strip()
        try:
            data = json.loads(stdout.splitlines()[-1])
        except (json.JSONDecodeError, IndexError):
            return {"ok": False, "code": "PY_NO_RESULT",
                    "message": "导出脚本没有返回可解析的 JSON",
                    "stdout": stdout[:500]}
        return {"ok": True, "code": "OK", "session_id": session_id, **data}

    # ---------------------------------------------------------------- 跑 Python
    def run_python(self, session_id: str, code: str, timeout_s: float = 300.0) -> dict:
        """在会话里执行一段 Python，并可靠地拿到成功/失败与输出。

        为什么不能只看 command server 的回执：Python 抛异常时它仍然回
        "cmd: 0"（已复现）。所以这里在外层套一个壳，把结果写进 JSON 文件再读回来，
        成功与否以**壳自己的报告**为准，而不是以协议回执为准。
        """
        session = self._get(session_id)
        self._raise_if_blocked(session_id, session)
        if not code or not code.strip():
            raise SessionError("EMPTY_INPUT", "Python 代码为空")

        # 消息镜像偏移：代码执行期间产生的消息（含 execute_cmd 的失败证据——
        # 该通道不抛异常只写消息窗口）执行完附进返回，agent 无需再查。
        msg_path = Path(session.msg_log or (Path(session.workspace) / "messages.log"))
        try:
            msg_before = msg_path.stat().st_size if msg_path.exists() else 0
        except OSError:
            msg_before = 0

        stamp = int(time.time() * 1000)
        workspace = Path(session.workspace)
        script = workspace / f"pyrun_{stamp}.py"
        result_file = workspace / f"pyres_{stamp}.json"

        # 用 repr 嵌入用户代码，避免 {} 和转义问题
        source = (
            "import io, json, traceback, contextlib\n"
            f"USER_CODE = {code!r}\n"
            f"RESULT_PATH = {str(result_file)!r}\n"
            "_res = {'ok': True, 'error': None, 'traceback': None, 'stdout': ''}\n"
            "_buf = io.StringIO()\n"
            "try:\n"
            "    with contextlib.redirect_stdout(_buf):\n"
            "        exec(compile(USER_CODE, '<mcp_run_python>', 'exec'), globals())\n"
            "except BaseException as _exc:\n"
            "    _res['ok'] = False\n"
            "    _res['error'] = type(_exc).__name__ + ': ' + str(_exc)\n"
            "    _res['traceback'] = traceback.format_exc()\n"
            "finally:\n"
            "    _res['stdout'] = _buf.getvalue()\n"
            "    with open(RESULT_PATH, 'w', encoding='utf-8') as _fh:\n"
            "        _fh.write(json.dumps(_res, ensure_ascii=False))\n"
        )
        script.write_text(source, encoding="utf-8")

        sent = self.run_commands(
            session_id, [f'file python read file_name = "{script}"'], timeout_s=timeout_s
        )

        if not sent.get("ok") and sent.get("code") == "CHANNEL_BLOCKED":
            for path in (script, result_file):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            blocked = {
                key: sent[key] for key in (
                    "code", "message", "hint", "dialog_windows", "dialog_texts",
                    "dialog_text_available", "dialog_details", "blocked_since",
                    "original_code",
                ) if key in sent
            }
            blocked.update({
                "ok": False, "session_id": session_id, "command_result": sent,
            })
            return blocked

        payload: dict = {}
        for _ in range(20):  # 最多等 4 秒
            if result_file.exists():
                try:
                    payload = json.loads(result_file.read_text(encoding="utf-8"))
                    break
                except (OSError, json.JSONDecodeError):
                    pass
            time.sleep(0.2)

        for path in (script, result_file):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

        if not payload:
            return {
                "ok": False,
                "code": "PY_NO_RESULT",
                "session_id": session_id,
                "message": "脚本已提交，但没有写回结果文件——脚本可能在写出结果前就中断了。",
                "command_result": sent,
            }

        response = {
            "ok": bool(payload.get("ok")),
            "code": "PY_OK" if payload.get("ok") else "PY_FAILED",
            "session_id": session_id,
            "stdout": payload.get("stdout", ""),
            "error": payload.get("error"),
            "traceback": payload.get("traceback"),
        }
        # 附本段代码期间的消息镜像增量（截尾，避免 context 膨胀）。
        try:
            msgs = self.read_messages(session_id, since_offset=msg_before)
            tail = msgs.get("messages", [])[-20:]
            if tail:
                response["messages"] = [
                    {"severity": m["severity"], "text": m["text"][:200]}
                    for m in tail
                ]
        except SessionError:
            pass
        return response

    def _log_size(self, session: Session) -> int:
        log = _log_path(session)
        return log.stat().st_size if log.exists() else 0

    def _explain_failure(self, session: Session, since: int) -> dict:
        """从命令窗口日志里捞出被拒绝的那一行和报错原文。"""
        log = _log_path(session)
        if not log.exists():
            return {"rejected": None, "error": None}
        try:
            with log.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(since)
                text = fh.read()
        except OSError:
            return {"rejected": None, "error": None}

        lines = text.splitlines()
        for i, line in enumerate(lines):
            if "ERROR:" in line and ">>" in line:
                rejected = line.split(">>", 1)[1].strip()
                # 报错原文在 ">>" 行**之前**，不是之后。向上找到分隔线为止，
                # 把这一段里的 ERROR 行拼起来（Adams 会把一句话拆成多行）。
                start = i
                while start > 0 and "---" not in lines[start - 1]:
                    start -= 1
                parts = [
                    ln.split("ERROR:", 1)[1].strip()
                    for ln in lines[start:i]
                    if "ERROR:" in ln and "---" not in ln
                ]
                return {"rejected": rejected, "error": " ".join(parts) or None}
        return {"rejected": None, "error": None}

    def _message_errors_since(self, path: Path, since: int) -> list[dict]:
        """Parse ERROR entries written to messages.log after byte offset `since`."""
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(since)
                text = fh.read()
        except OSError:
            return []
        return [m for m in parse_messages(text) if m.get("severity") == "error"][:10]

    def _batch_errors_since(self, path: Path, since: int,
                            script_name: str) -> list[dict]:
        """成功路径核对：从镜像增量里挑出属于本批次 .cmd 的错误。

        Adams 的错误块正文带 "of run_XXX.cmd" 文件名，按它归属可以避免把
        异步落盘的其它错误（别的通道、残留作业）误归到本批。
        """
        entries = self._message_errors_since(path, since)
        return [
            e for e in entries
            if script_name in (str(e.get("text") or "") + " "
                               + str(e.get("cmd_text") or ""))
        ][:5]

    # ---------------------------------------------------------------- 消息镜像
    def _enable_message_log(self, session_id: str) -> dict:
        """就绪后开启消息窗口镜像：`file log_file` 把消息窗口内容实时落盘。

        messages_include=on 时，信息/警告/错误（跨所有执行通道，含 Python 通道）
        都会实时写进文件；只记开启后的增量。开启失败不视为会话故障——
        msg_log 保持 None，调用方从 describe 里能看出来。
        """
        session = self._get(session_id)
        log_path = Path(session.workspace) / "messages.log"
        try:
            sent = self.run_commands(
                session_id,
                ['file log_file file_name="%s" write_switch=on '
                 "messages_include=on commands_include=on"
                 % str(log_path).replace("\\", "/")],
                timeout_s=30.0,
            )
        except SessionError as exc:
            sent = {"ok": False, "code": exc.code, "error": exc.message}
        session.msg_log = str(log_path) if sent.get("ok") else None
        self._persist(session)
        return {"ok": bool(sent.get("ok")), "msg_log": session.msg_log,
                "error": sent.get("error")}

    def read_messages(self, session_id: str, since_offset: int = 0) -> dict:
        """读消息镜像的增量（自 `since_offset` 字节起）。

        返回 `size` 是读完后的文件大小，作为下一次的 since_offset 传入，
        即可实现"每次只拿新消息"。
        """
        session = self._get_from_disk(session_id)
        blocked = self._active_block(session_id, session)
        blocked_fields = {}
        if blocked:
            blocked_fields = {
                "channel_blocked": True,
                "dialog_windows": blocked.get("dialog_windows") or [],
                "blocked_since": time.strftime(
                    "%Y-%m-%dT%H:%M:%S%z",
                    time.localtime(blocked.get("since", time.time())),
                ),
            }
        path = Path(session.msg_log or (Path(session.workspace) / "messages.log"))
        if not path.exists():
            return {
                "ok": True, "code": "NO_MSG_LOG", "session_id": session_id,
                "messages": [], "size": 0,
                "hint": "会话没有开启消息镜像。新会话在 open/recover/adopt 就绪后会"
                        "自动开启；老会话可手动执行 file log_file 开启。",
                **blocked_fields,
            }
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(since_offset)
                text = fh.read()
            size = path.stat().st_size
        except OSError as exc:
            return {"ok": False, "code": "MSG_LOG_READ_FAILED",
                    "session_id": session_id, "message": str(exc)}
        payload = {
            "ok": True, "code": "OK", "session_id": session_id,
            "messages": parse_messages(text), "size": size,
        }
        payload.update(blocked_fields)
        if blocked and not payload["messages"]:
            payload["hint"] = (
                "当前有未解除的模态阻塞，messages.log 还是空的；模态窗口未关闭时"
                "错误不会落盘。messages:[] / size:0 不等于没有错误——先让用户查看并"
                "关闭窗口，再用 adams_detect_dialogs 确认 has_dialogs:false 后重读。"
            )
        return payload

    # ---------------------------------------------------------------- 挂起诊断
    def detect_dialogs(self, session_id: str) -> dict:
        """枚举会话进程的可见顶层窗口。

        语义：Adams 的 Information/Message 窗口**不是模态的**，
        不影响其他操作——命令通道照常响应。检测到窗口 ≠ 会话卡住；
        "卡住"的唯一判据是**命令通道无响应**（run_commands 超时），
        窗口枚举只是给"宏可能在等什么"提供线索。窗口残留时**不需要 recover**，
        作业失败原因看 job 的 message，修正后直接重提。

        诊断能力扩展：对候选对话框尽力读控件文本；自绘对话框读不到时显式标
        dialog_text_available=False，绝不把空 messages_tail 当成"没有原因"。
        channel_blocked 只有在"通道超时无回执 + 当时那个窗口仍在"时才为 True，
        与单纯的 has_dialogs（可能只是非模态 Information）区分开。
        """
        session = self._get_from_disk(session_id)
        windows = _window_titles(session.aview_pid)
        suspects = _dialog_suspects(windows)
        details: list[dict] = []
        texts: list[str] = []
        for window in suspects:
            got = _window_text_parts(window["hwnd"])
            for text in got:
                if text not in texts:
                    texts.append(text)
            details.append({**window, "texts": got})
        # 旧 blocked 记录的窗口不在了 → 自动解除；窗口换了（同类 Error 新弹）
        # 不继承旧的阻塞标记，避免错误地把新错误当旧阻塞。
        blocked = self._blocked.get(session_id)
        if blocked:
            current_titles = {w["title"] for w in suspects}
            if not (set(blocked.get("dialog_windows") or []) & current_titles):
                self._blocked.pop(session_id, None)
                blocked = None
        payload = {
            "ok": True,
            "code": "OK",
            "session_id": session_id,
            "pid": session.aview_pid,
            "windows": windows,
            "dialog_windows": [w["title"] for w in suspects],
            "has_dialogs": bool(suspects),
            # 兼容字段（旧名）：语义同上，仅表示"存在其他可见窗口"，
            # **不代表模态、不代表会话卡住**。
            "modal_suspects": [w["title"] for w in suspects],
            "has_modal": bool(suspects),
            "dialog_details": details,
            "dialog_texts": texts[:20],
            "dialog_text_available": bool(texts),
            "channel_blocked": bool(blocked),
            "dialog_autoconfirm": bool(getattr(session, "dialog_autoconfirm", False)),
        }
        if blocked:
            payload["blocked_since"] = time.strftime(
                "%Y-%m-%dT%H:%M:%S%z",
                time.localtime(blocked.get("since", time.time())),
            )
            payload["blocked_from_code"] = blocked.get("from_code")
        if suspects and not texts:
            payload["dialog_text_note"] = (
                "检测到窗口但未能读到内部文本（Adams 自绘对话框可能是空白控件树）。"
                "请用户查看该窗口；模态未关闭时 messages_tail 可能为空。"
            )
        # 自足性：附消息镜像最近几条——一次调用给"弹了什么 + 为什么"，
        # 省掉 agent 组合 detect_dialogs + get_messages 两次调用。
        try:
            msgs = self.read_messages(session_id, 0)
            payload["messages_size"] = msgs.get("size")
            payload["messages_tail"] = [
                {"severity": m["severity"], "text": m["text"][:160]}
                for m in msgs.get("messages", [])[-5:]
            ]
        except SessionError:
            payload["messages_tail"] = None
        # 会话级自动确认：开启后对候选对话框
        # 发回车（单按钮=确认默认项）。先溯源、再动作、再留痕。
        # （阻塞标记的解除在 _confirm_and_refresh 内统一处理。）
        if bool(getattr(session, "dialog_autoconfirm", False)) and suspects:
            self._confirm_and_refresh(session, payload, details, "autoconfirm")
        return payload

    def _confirm_and_refresh(self, session: Session, payload: dict,
                             details: list[dict], action: str) -> list[dict]:
        """对候选对话框发回车确认：溯源 → 动作 → 重扫窗口 → 回填 payload → 留痕。

        返回动作后的候选对话框清单。所有副作用都记录到 workspace/autoconfirm.log。
        """
        explanation = None
        if self._dialog_explainer is not None:
            try:
                explanation = self._dialog_explainer(
                    payload.get("session_id"), payload)
            except Exception:  # noqa: BLE001 - 溯源失败不影响确认
                explanation = None
        results = dialogctl.confirm_dialogs(
            details,
            lambda: [w["title"] for w in _window_titles(session.aview_pid)],
        )
        payload["auto_confirmed"] = results
        payload["auto_confirmed_count"] = sum(
            1 for r in results if r.get("closed"))
        payload["dialog_explanation"] = explanation
        windows2 = _window_titles(session.aview_pid)
        suspects2 = _dialog_suspects(windows2)
        payload["windows"] = windows2
        payload["dialog_windows"] = [w["title"] for w in suspects2]
        payload["has_dialogs"] = bool(suspects2)
        payload["modal_suspects"] = [w["title"] for w in suspects2]
        payload["has_modal"] = bool(suspects2)
        payload["dialog_details"] = [
            {**w, "texts": _window_text_parts(w["hwnd"])} for w in suspects2
        ]
        # 确认掉的窗口从清单消失 → 对应的阻塞标记一并解除（返回如实反映现状）。
        blocked = self._blocked.get(payload.get("session_id"))
        if blocked and not (
            set(blocked.get("dialog_windows") or [])
            & {w["title"] for w in suspects2}
        ):
            self._blocked.pop(payload.get("session_id"), None)
            payload["channel_blocked"] = False
            payload.pop("blocked_since", None)
            payload.pop("blocked_from_code", None)
        try:
            log_rows = dialogctl.append_log(
                session.workspace,
                {
                    "session_id": payload.get("session_id"),
                    "action": action,
                    "results": results,
                    "explanation": explanation,
                },
            )
            payload["autoconfirm_log"] = [
                {"ts": r["ts"], "results": r["results"],
                 "explanation": r["explanation"]}
                for r in log_rows[-5:]
            ]
        except OSError:
            pass
        return suspects2

    def confirm_dialogs_now(self, session_id: str) -> dict:
        """一次性确认当前模态对话框（不依赖会话级开关；agent 被阻塞时的即时对策）。"""
        session = self._get_from_disk(session_id)
        windows = _window_titles(session.aview_pid)
        suspects = _dialog_suspects(windows)
        details = [{**w, "texts": _window_text_parts(w["hwnd"])} for w in suspects]
        if not suspects:
            return {
                "ok": True, "code": "OK", "session_id": session_id,
                "has_modal": False, "dialog_windows": [], "auto_confirmed": [],
                "note": "当前没有候选对话框窗口，无需确认。",
            }
        payload = self.detect_dialogs(session_id)  # 拿镜像文本等自足字段
        self._confirm_and_refresh(session, payload, details, "confirm_once")
        return payload

    def set_dialog_autoconfirm(self, session_id: str, enable: bool) -> bool:
        """会话级自动确认开关；持久化到 session.json（跨 MCP 重启保留）。"""
        session = self._get_from_disk(session_id)
        session.dialog_autoconfirm = bool(enable)
        self._persist(session)
        return session.dialog_autoconfirm

    def solver_status(self, session_id: str, sample_s: float = 5.0) -> dict:
        """采样会话进程树：区分「求解中 / 空闲挂起 / 进程已死」。

        verdict:
            absent —— aview 进程不在了（求解器也没了）；
            busy   —— 采样窗口内 CPU 有活动（大概率在算）；
            idle   —— 进程在但 CPU 不涨（挂起/等框/真空闲）。
        """
        session = self._get_from_disk(session_id)
        if not _session_alive(session):
            return {"ok": True, "code": "OK", "session_id": session_id,
                    "pid": session.aview_pid, "alive": False,
                    "children": [], "verdict": "absent"}
        children = _process_children(session.aview_pid)
        pids = [session.aview_pid] + [c["pid"] for c in children]
        before = _cpu_ticks(pids)
        time.sleep(max(0.5, min(sample_s, 10.0)))
        after = _cpu_ticks(pids)
        delta = sum(after.get(p, 0) - before.get(p, 0) for p in pids)
        # 约 10 ticks/秒 以下视为空闲（Adams 事件循环空转的背景噪声）
        verdict = "busy" if delta > 10 * sample_s else "idle"
        return {
            "ok": True, "code": "OK", "session_id": session_id,
            "pid": session.aview_pid, "alive": True,
            "children": children, "cpu_ticks_delta": delta,
            "sample_s": sample_s, "verdict": verdict,
        }

    def dump_macro(self, session_id: str, macro_name: str,
                   file_name: str | None = None) -> dict:
        """把宏定义导出到文本文件（用于定位宏静默 return）。

        宏名要完整路径（如 .ACAR.macros.mac_ana_ful_imp_sub），
        用 adams_search_commands 查到的 source 字段就是。
        """
        session = self._get(session_id)
        target = Path(file_name) if file_name else (
            Path(session.workspace)
            / f"macro_dump_{macro_name.replace('.', '_').strip('_')[:60]}.txt"
        )
        sent = self.run_commands(
            session_id,
            ['list_info macro macro_name=%s brief=off file_name="%s"'
             % (macro_name, str(target).replace("\\", "/"))],
            timeout_s=120.0,
        )
        if not target.exists():
            return {"ok": False, "code": "MACRO_DUMP_FAILED",
                    "session_id": session_id, "macro_name": macro_name,
                    "error": sent.get("error") or "导出文件未生成（宏名可能不对）",
                    "hint": "用 adams_search_commands 查宏的 source 字段确认完整名。"}
        return {"ok": True, "code": "OK", "session_id": session_id,
                "macro_name": macro_name, "file": str(target),
                "size": target.stat().st_size}

    # ---------------------------------------------------------------- 恢复
    def recover(self, session_id: str, timeout_s: float = 180.0) -> dict:
        """杀掉并重开一个卡死的会话，返回新会话（新 id）。"""
        session = self._get(session_id)
        if session.adopted:
            raise SessionError(
                "ADOPTED_SESSION",
                "这是接管来的会话，recover 会杀掉用户正在用的 Adams，不做。",
                session_id=session_id,
                hint="先 adams_close(force=True) 明确放弃，再 adams_open 重开。",
            )
        port, module, model, mdi = session.port, session.module, session.model, session.mdi_bat
        old_workspace = session.workspace
        self.close(session_id, force=True)
        reopened = self.open(module=module, model=model, mdi_bat=mdi,
                             port=port, timeout_s=timeout_s)
        reopened["recovered_from"] = session_id
        reopened["previous_workspace"] = old_workspace
        return reopened

    # ---------------------------------------------------------------- 关闭
    def close(self, session_id: str, force: bool = False) -> dict:
        self._blocked.pop(session_id, None)
        session = self._sessions.get(session_id)
        if session is None:
            record = self._read_record(session_id)
            if record is None:
                raise SessionError("UNKNOWN_SESSION", f"没有这个会话：{session_id}",
                                   known=list(self._sessions))
            if record.status == "closed":
                return {"ok": True, "code": "ALREADY_CLOSED", "session_id": session_id}
            # 磁盘记录不等于本进程可执行：adams_attach 会做进程/端口确认。
            # 这里不直接按陈旧记录 kill，避免 PID 复用误杀；给一条可执行的提示。
            raise SessionError(
                "SESSION_NOT_ATTACHED",
                f"会话 {session_id} 在磁盘记录中存在（status={record.status}），"
                "但当前 MCP 进程还没有接管它。",
                session_id=session_id,
                status=record.status,
                hint=(f"先调用 adams_attach(session_id=\"{session_id}\", probe=false) "
                      "接管它（或 adams_adopt），再调用 adams_close；"
                      "不要对未接管的记录直接按 PID 关闭。"),
            )
        if session.status == "closed":
            return {"ok": True, "code": "ALREADY_CLOSED", "session_id": session_id}

        # 接管来的会话：默认**只解除认领**。用户自己的 Adams 和它的 command server
        # 都保持原样——我们没资格替人家关窗口、停服务、丢未保存的模型。
        if session.adopted and not force:
            session.status = "detached"
            self._persist(session)
            self._sessions.pop(session_id, None)
            return {
                "ok": True,
                "code": "DETACHED",
                "session_id": session_id,
                "message": "已解除认领；Adams 进程和 command server 都没有动。",
                "port": session.port,
                "pid": session.aview_pid,
                "hint": "要真的关掉它，用 adams_close(force=True)，或直接在 Adams 里关。",
            }

        stopped_server = False
        if not force:
            stopped_server = bool(bridge.stop_server(session.port, timeout_s=20.0).get("ok"))

        killed = [p for p in (session.aview_pid, session.launcher_pid) if p]
        self._force_kill(session)
        session.status = "closed"
        self._persist(session)

        # 杀进程是异步的：端口要几秒才释放。等一小段再报告，避免"其实关干净了
        # 却报 PORT_STILL_BUSY"的假象。
        remaining = _listening_pids(session.port)
        for _ in range(15):
            if not remaining:
                break
            time.sleep(1.0)
            remaining = _listening_pids(session.port)
        return {
            "ok": not remaining,
            "code": "CLOSED" if not remaining else "PORT_STILL_BUSY",
            "session_id": session_id,
            "stopped_server": stopped_server,
            "killed_pids": killed,
            "port": session.port,
            "remaining_pids": remaining,
        }

    def close_all(self) -> list[dict]:
        return [self.close(s.id, force=True) for s in list(self._sessions.values())]

    def _force_kill(self, session: Session) -> None:
        # 不先问 _pid_alive：tasklist 在受限环境会 Access denied，
        # 那样会**静默跳过**杀进程，留下孤儿 Adams 占着 license。
        # taskkill 对一个已经不存在的 pid 只会返回错误码，无害。
        for pid in {session.aview_pid, session.launcher_pid}:
            if pid:
                _kill_tree(pid)

    def _get(self, session_id: str) -> Session:
        session = self._sessions.get(session_id)
        if not session:
            raise SessionError("UNKNOWN_SESSION", f"没有这个会话：{session_id}",
                               known=list(self._sessions))
        return session

    def _get_from_disk(self, session_id: str) -> Session:
        """内存没有时回退磁盘记录——只供**只读诊断**用。

        执行类（run_commands/run_python/dump_macro）必须严格 _get：对未 attach
        的会话发命令没有经过"还活着"的确认。诊断类（read_messages/
        detect_dialogs/solver_status）读的是文件与进程，磁盘记录足够。
        """
        session = self._sessions.get(session_id)
        if session is None:
            record = self._read_record(session_id)
            if record is None:
                raise SessionError("UNKNOWN_SESSION", f"没有这个会话：{session_id}",
                                   known=list(self._sessions))
            self._sessions[session_id] = record
            session = record
        return session

    def _persist(self, session: Session) -> None:
        try:
            (Path(session.workspace) / SESSION_FILE).write_text(
                json.dumps(asdict(session), ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            pass


# --------------------------------------------------------------------------
# 消息镜像解析
# --------------------------------------------------------------------------
_DIALOG_INSPECT_SCRIPT = r'''
import json
import os

name = __NAME__
tmp = __TMP__

try:
    os.makedirs(tmp, exist_ok=True)
except OSError:
    pass


def child_names(expr):
    """把 db_children 的元组字符串 ('.a', '.b') 解析成名字列表。"""
    try:
        s = str(Adams.evaluate_exp(expr)).strip()
    except Exception:
        return []
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1]
    out = []
    for part in s.split(", "):
        part = part.strip()
        if len(part) >= 2 and part.startswith("'") and part.endswith("'"):
            out.append(part[1:-1])
    return out


def dump_to(ent, path):
    Adams.execute_cmd(
        'list_info entity entity_name = %s brief = off write_to_terminal = off '
        'file_name = "%s"' % (ent, path.replace("\\", "/")))


def parse(path):
    rows = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if ":" in line:
                    k, v = line.split(":", 1)
                    k = k.strip()
                    v = v.strip()
                    if k:
                        rows[k] = v
    except OSError:
        pass
    return rows


def attr(obj, name):
    try:
        return str(Adams.evaluate_exp("%s.%s" % (obj, name)))
    except Exception:
        return None


targets = [name] if name else child_names(
    'db_children(".gui", "graphic_interface_dialog_box")')[:30]

result = {"dialogs": [], "dialog": None, "note": None}
for t in targets:
    result["dialogs"].append({
        "name": t,
        "title": attr(t, "title"),
        "displayed": attr(t, "displayed"),
    })

if targets:
    t = targets[0]
    box_path = os.path.join(tmp, "dlg_box.txt")
    dump_to(t, box_path)
    box = parse(box_path)
    result["dialog"] = {"name": t, "attributes": box, "controls": []}
    if not box:
        result["note"] = ("list_info 没有导出到属性——对象可能不存在或不是对话框；"
                          "可用 adams_get_messages 查看镜像里的报错。")
    kids = child_names('db_children("%s", "all")' % t)[:40]
    for i, kid in enumerate(kids):
        p = os.path.join(tmp, "ctrl_%d.txt" % i)
        dump_to(kid, p)
        info = parse(p)
        result["dialog"]["controls"].append({
            "name": kid,
            "type": info.get("Object Type"),
            "label": (info.get("Label") or info.get("Preload Strings")
                      or info.get("Icon Label")),
            "commands": info.get("Commands"),
            "attributes": info,
        })

print(json.dumps(result, ensure_ascii=False))
'''


def parse_messages(text: str) -> list[dict]:
    """把消息镜像的增量文本解析成结构化消息。

    镜像格式（`file log_file messages_include=on`）：
        ! 普通消息（print_message / acar toolkit message / 宏进度消息）
        ! ERROR:  -----           ← 错误块开始分隔线
        ! ERROR:  错误文本（可多行，Adams 会拆行）
        ! ERROR:  >> 命令原文
        ! ERROR:  -----           ← 错误块结束分隔线
        Enter xxx (required)      ← 宏缺必填参数的交互提示（批处理上下文=终止）

    分类：`info` / `warning`（文本含 warning 字样）/ `error`（含 cmd_text）/
    `prompt`（宏缺参提示）。连续 ERROR 行合并成一条。
    """
    messages: list[dict] = []
    current: dict | None = None

    def _flush() -> None:
        nonlocal current
        if current and current["text"]:
            messages.append(current)
        current = None

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("! ERROR:"):
            body = line.split("ERROR:", 1)[1].strip()
            if body.startswith(">>"):
                if current is not None:
                    current["cmd_text"] = body[2:].strip()
                continue
            if set(body) <= {"-"}:
                _flush()
                continue
            if current is None:
                current = {"severity": "error", "text": body, "cmd_text": None}
            else:
                current["text"] += " " + body
        elif line.startswith("Enter ") and "(required)" in line:
            _flush()
            messages.append({"severity": "prompt", "text": line, "cmd_text": None})
        elif line.startswith("!"):
            body = line[1:].strip()
            if not body:
                continue
            _flush()
            # 宏缺必填参数的提示带 "! " 前缀（镜像格式），单独归类。
            if body.startswith("Enter ") and "(required)" in body:
                messages.append({"severity": "prompt", "text": body, "cmd_text": None})
                continue
            severity = "warning" if re.search(r"\bwarning\b", body, re.I) else "info"
            messages.append({"severity": severity, "text": body, "cmd_text": None})
    _flush()
    return messages


# --------------------------------------------------------------------------
# 后台批处理（无会话）
# --------------------------------------------------------------------------
def run_batch(
    cmd_file: str | Path,
    mdi_bat: str | Path | None = None,
    module: str = "aview",
    timeout_s: float = 900.0,
) -> dict:
    """后台独立跑一个 .cmd 直到结束：不开窗口、不建会话、跑完退出。"""
    script = Path(cmd_file).expanduser().resolve()
    if not script.is_file():
        raise SessionError("FILE_NOT_FOUND", f"找不到命令文件：{script}", cmd_file=str(script))

    mdi = Path(mdi_bat) if mdi_bat else DEFAULT_MDI
    if mdi is None or not mdi.is_file():
        raise SessionError("MDI_NOT_FOUND", f"找不到 mdi.bat：{mdi}",
                           mdi_bat=str(mdi),
                           hint="设环境变量 ADAMS_MDI 指向 mdi.bat，或显式传 mdi_bat。")

    started = time.monotonic()
    proc = subprocess.Popen(
        ["cmd.exe", "/c", str(mdi), module, "ru-standard", "b", str(script)],
        cwd=str(script.parent), env=_adams_launch_env(),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=CREATE_NO_WINDOW,
    )
    timed_out = False
    try:
        raw, _ = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc.pid)
        raw, _ = proc.communicate()
    elapsed = time.monotonic() - started

    text = bridge._decode(raw or b"")
    tail = "\n".join(text.splitlines()[-120:])
    errors = [ln.strip() for ln in text.splitlines() if ERROR_PATTERN.search(ln)][:40]
    warnings = [ln.strip() for ln in text.splitlines() if WARN_PATTERN.search(ln)][:40]
    ok = proc.returncode == 0 and not timed_out and not errors
    return {
        "ok": ok,
        "code": "BATCH_OK" if ok else "BATCH_FAILED",
        "run_id": "b" + secrets.token_hex(3),
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "duration_s": round(elapsed, 2),
        "cmd_file": str(script),
        "log_tail": tail,
        "errors": errors,
        "warnings": warnings,
    }
