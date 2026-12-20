#!/usr/bin/env python3
"""Jobs: split “submit” from “wait for results”.
作业（Job）：把"提交"和"等结果"拆开。

为什么需要这一层：
    * 会话内提交（interactive）在**命令返回时**结果就回灌了；
    * 后台提交（background）命令 1 秒就回来，求解器是另一个进程，
      结果只落在文件里，GUI 连 Analysis 对象都不会生成。
    两者的"完成"判据完全不同，调用方不该自己猜。

设计：
    * 一个作业 = 一个 `run_dir`，产物全部落在里面（结构上不可能互相覆盖）；
    * 两种完成判据：`reply`（命令回执即完成）、`file`（等文件出现且稳定）；
    * 作业记录落 `run_dir/job.json`，**MCP 重启后仍能查**（status 会重新判定文件）；
    * 等待发生在 MCP 进程，不在 Adams 里——会话内阻塞会占住 GUI 定时器。

不做的：调度器、配额、进度条、停滞检测。Adams 的算例是小时级，
这些能力等真需要时再加。
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from session import parse_messages

JOB_FILE = "job.json"

# 后台求解器的默认完成判据。Adams 的 .msg 在正常结束时必写这一行；
# 只看"文件出现"会误判（license 失败时也会留下半截 .msg）。
DEFAULT_WAIT_FOR = {
    "glob": "*.msg",
    "contains": "Termination status=",
    "stable_ms": 800,
}

# Result-bearing artifacts for an Adams analysis. .acf/.xml/.log alone mean the
# command/script was written, not that a solver ran.
RESULT_ARTIFACT_SUFFIXES = (".msg", ".adm", ".sdl", ".res")

# Interactive "submit" style commands that are expected to run a solver and
# leave result artifacts. Plain interactive jobs (e.g. one modeling command or
# a Python snippet) do not need solver artifacts and stay REPLY_OK.
SOLVER_CMD_RE = re.compile(
    r"\b(?:acar\s+analysis|simulation\s+single_run|simulation\s+transient|"
    r"simulation\s+dynamic)\b", re.I)

# A failed interactive solve can still leave fresh .msg/.res/.adm/.sdl files.
# Fresh artifacts therefore prove only that files exist, not that the solver
# succeeded.  These are the failure markers observed in Adams 2024_1 .msg
# output; Termination status is the primary machine-readable verdict.
SOLVER_FAILURE_TEXT_RE = re.compile(
    r"\b(?:Static Solution failed to converge|Simulation failed|Program Error)\b",
    re.I,
)


def _same_path(a: str | Path, b: str | Path) -> bool:
    """Windows 路径比较（大小写、斜杠差异归一）；仅用于 search_dirs 去重。"""
    try:
        return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(
            os.path.abspath(str(b)))
    except (OSError, TypeError, ValueError):
        return str(a) == str(b)


def _looks_like_solver(job: "Job") -> bool:
    return bool(SOLVER_CMD_RE.search("\n".join(job.commands or [])))


def _result_artifact_names(job: "Job", artifacts: list[dict] | None = None,
                           fresh_only: bool = True) -> list[str]:
    """Names of solver-result artifacts, optionally only those created for this job."""
    # Files from an earlier job can sit in the same workspace; only count
    # artifacts whose mtime is at/after this job's creation (no loose tolerance
    # that would mistake a just-finished previous job's .msg for this job's).
    # _scan_artifacts rounds mtime to 0.1s, so allow that rounding slack.
    cutoff = job.created_at - 0.1 if fresh_only else None
    names = []
    for a in (artifacts if artifacts is not None else (job.artifacts or [])):
        name = str(a.get("name") or "")
        if not name.lower().endswith(RESULT_ARTIFACT_SUFFIXES):
            continue
        mtime = a.get("mtime")
        if cutoff is not None and isinstance(mtime, (int, float)) and mtime < cutoff:
            continue
        names.append(name)
    return names

# 判据文件在这么多秒内没有进展时，回头查一次消息镜像——宏缺参终止
# （"Enter xxx (required)"）不会写任何产物，只有镜像里能看到。
MSG_CHECK_INTERVAL_S = 2.0


@dataclass
class Job:
    id: str
    session_id: str
    mode: str                 # interactive | background
    run_dir: str
    state: str                # accepted | running | done | failed | cancelled
    created_at: float
    updated_at: float
    timeout_s: float = 1800.0
    wait_for: dict | None = None
    commands: list[str] = field(default_factory=list)
    artifacts: list[dict] = field(default_factory=list)
    code: str = "RUNNING"
    message: str | None = None
    # 提交那一步的原始返回（cmd 回执），排查用；不塞整个结果
    submit: dict | None = None
    # 判据与产物的扫描目录。Adams 的宏会把求解产物写到**会话工作目录**
    # （str_filename 提取纯文件名所致），而不是 output_prefix 目录——
    # 所以这里必须含会话 workspace，光扫 run_dir 会漏。
    search_dirs: list[str] = field(default_factory=list)
    # 会话的消息镜像路径；_wait_file 用它检测"宏缺参终止"等无产物失败。
    msg_log: str | None = None
    # 提交时刻的镜像大小（字节）：_wait_file 从这个偏移起扫增量。
    # 必须取**提交前**的值——缺参 prompt 在命令执行期间就写入了。
    msg_offset_start: int = 0
    # 派发期间检测到的模态框标题（如宏缺参的输入框）：提交在等回执时
    # 会周期性查一次，发现就提前返回，不用等 120s 派发超时。
    submit_pending_dialog: list | None = None
    # 求解判定：终态时给出机器可读的成败证据，调用方不用再自己翻 .msg。
    # solver_state：succeeded / failed / unknown；None 表示非求解类作业（不适用）。
    # effect_verified：True 表示"本次作业确实生效/成功"已被证据确认。
    solver_state: str | None = None
    termination_status: int | None = None
    effect_verified: bool | None = None
    # 弹窗事件：派发/等待期间检测到的对话框与自动确认动作。
    # 随 submit/job_wait/job_status 信封返回——自动确认是"记录+继续"，记录必须让
    # agent 看得到，否则等于忽略。每项：{ts, titles, action, auto_confirmed, explanation}。
    dialog_events: list[dict] = field(default_factory=list)

    @property
    def finished(self) -> bool:
        return self.state in ("done", "failed", "cancelled")


class JobManager:
    def __init__(self, runs_dir: Path | str,
                 dialog_probe=None) -> None:
        self.runs_dir = Path(runs_dir)
        self._jobs: dict[str, Job] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.RLock()
        # 窗口探测回调（session_id -> detect_dialogs 结果）。由 server 层注入
        # （JobManager 不依赖 SessionManager）；None 时跳过窗口检测（离线测试）。
        self._dialogs = dialog_probe

    # ---------------------------------------------------------------- 查询
    def get(self, job_id: str) -> Job:
        job = self._jobs.get(job_id)
        if job is not None:
            return job
        job = self._load(job_id)
        if job is None:
            raise KeyError(job_id)
        with self._lock:
            self._jobs[job_id] = job
        return job

    def describe(self, job_id: str) -> dict:
        """状态查询。**不依赖内存**：磁盘记录 + 文件判据足以回答。"""
        job = self.get(job_id)
        self._refresh(job)
        return self._as_dict(job)

    def list(self, session_id: str | None = None) -> list[dict]:
        with self._lock:
            jobs = list(self._jobs.values())
        known = {j.id for j in jobs}
        for path in sorted(self.runs_dir.glob(f"*/jobs/*/{JOB_FILE}")):
            job = self._load(path.parent.name)
            if job is not None and job.id not in known:
                jobs.append(job)
        if session_id:
            jobs = [j for j in jobs if j.session_id == session_id]
        out = []
        for j in sorted(jobs, key=lambda j: j.created_at):
            # 列表也要惰性收割——磁盘上超期仍在 running 的记录（求解器
            # 可能早已随会话退出）在 list 时就翻终态，不再以 running 面目示人。
            if j.state in ("accepted", "running"):
                self._refresh(j)
            out.append(self._as_dict(j))
        return out

    @staticmethod
    def _cwd_from_manager(manager, session_id: str,
                          timeout_s: float = 30.0) -> str | None:
        """向会话问一次 Adams 当前 cwd；拿不到就返回 None（绝不能拖死作业）。"""
        fn = getattr(manager, "model_info", None)
        if not callable(fn):
            return None
        try:
            info = fn(session_id, timeout_s=timeout_s)
        except TypeError:
            try:
                info = fn(session_id)
            except Exception:  # noqa: BLE001
                return None
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(info, dict) or info.get("ok") is False:
            return None
        cwd = info.get("cwd")
        return str(cwd).strip() if isinstance(cwd, str) and cwd.strip() else None

    # ---------------------------------------------------------------- 提交
    def submit(
        self,
        manager,
        session_id: str,
        *,
        commands: list[str] | None = None,
        python: str | None = None,
        mode: str = "interactive",
        wait_for: dict | None = None,
        timeout_s: float = 1800.0,
        run_dir: str | None = None,
        started: bool = True,
    ) -> dict:
        """派发一个作业并立即返回。`started=True` 时后台线程开始跑。"""
        if not commands and not python:
            raise ValueError("commands 和 python 至少要给一个")
        if mode not in ("interactive", "background"):
            raise ValueError(f"未知 mode: {mode}")

        session = manager.describe(session_id)
        workspace = Path(session["workspace"])
        job_id = "j" + secrets.token_hex(3)
        job_dir = Path(run_dir) if run_dir else workspace / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        # {run_dir} 占位符：让调用方把 output_prefix 之类指到作业自己的目录。
        # **必须转成正斜杠**：Adams 把 `\` 当转义符，C:\Users\... 会被吃成 C:Users...
        # （见 docs/adams-facts.md 第 78 条；实测：后台求解器会挂在
        #  "Cannot find command file ... Enter the name" 的提示上）。
        adams_path = str(job_dir).replace("\\", "/")
        resolved = [str(c).replace("{run_dir}", adams_path) for c in (commands or [])]
        if python:
            python = python.replace("{run_dir}", adams_path)

        if wait_for is None and mode == "background":
            wait_for = dict(DEFAULT_WAIT_FOR)

        # 所有带 wait_for 的作业在派发前一次性确认 Adams 当前 cwd，并加入
        # search_dirs。此前 cwd 探测只在 wait_for=None 的 immediate 分支跑；
        # 显式 wait_for 的作业会被 CHDIR 后的产物"看不见"，空等到超时。
        # 只在派发前空闲时查一次（不放到 _wait_file 循环里，避免求解期间
        # 占用 command server）；结果写进 job.search_dirs，重启后仍可查。
        search_dirs = [str(job_dir), str(workspace)]
        if wait_for is not None:
            cwd = self._cwd_from_manager(manager, session_id)
            if cwd and not any(_same_path(cwd, d) for d in search_dirs):
                search_dirs.append(cwd)

        msg_log = Path(workspace) / "messages.log"
        msg_offset = msg_log.stat().st_size if msg_log.exists() else 0

        now = time.time()
        job = Job(
            id=job_id, session_id=session_id, mode=mode, run_dir=str(job_dir),
            state="accepted", created_at=now, updated_at=now,
            timeout_s=float(timeout_s), wait_for=wait_for, commands=resolved,
            code="ACCEPTED",
            # 判据/产物扫描目录：作业目录 + 会话工作目录（Adams 宏的产物实际落点）。
            # 消息镜像固定路径：open/recover/adopt 就绪后由 MCP 自动开启。
            search_dirs=search_dirs,
            msg_log=str(msg_log), msg_offset_start=msg_offset,
        )
        with self._lock:
            self._jobs[job_id] = job
        self._persist(job)

        if started:
            self._start(manager, job, python)
            # 等派发回执：命令被拒（解析错误/无效命令）是秒级的事，
            # 必须在返回里可见，而不是让调用方等到 job_wait 才发现。
            deadline = time.monotonic() + min(30.0, job.timeout_s)
            last_dlg_check = 0.0
            while time.monotonic() < deadline:
                if job.submit is not None or job.finished:
                    break
                # 弹框提前检测：交互式宏缺参/确认框会卡住派发直到
                # 120s 超时——每 3 秒查一次窗口，发现就提前返回给调用方。
                now = time.monotonic()
                if now - last_dlg_check >= 3.0:
                    last_dlg_check = now
                    try:
                        dlg = manager.detect_dialogs(job.session_id)
                        self._record_dialog_event(job, dlg)
                        if dlg.get("has_modal"):
                            job.submit_pending_dialog = dlg.get("modal_suspects")
                            with self._lock:
                                self._persist(job)
                            break
                    except Exception:  # noqa: BLE001 - 检测失败不影响提交
                        pass
                time.sleep(0.3)
        payload = self._as_dict(job)
        # 缺参终止（MACRO_PROMPT）时附一次窗口检测：GUI 可能残留输入框。
        # 语义提醒：Adams 的窗口不模态、不影响重提——信息仅供"知道弹了什么"。
        if job.finished and job.code == "MACRO_PROMPT":
            try:
                dlg = manager.detect_dialogs(job.session_id)
                payload["dialogs"] = {
                    "windows": dlg.get("dialog_windows"),
                    "note": "窗口不阻塞操作，修正参数后直接重提；只有命令通道"
                            "无响应（run_commands 超时）才需要 adams_recover。",
                }
            except Exception:  # noqa: BLE001
                pass
        return payload

    def _start(self, manager, job: Job, python: str | None) -> None:
        thread = threading.Thread(
            target=self._run, args=(manager, job, python), daemon=True,
            name=f"job-{job.id}",
        )
        self._threads[job.id] = thread
        thread.start()

    # ---------------------------------------------------------------- 执行
    def _run(self, manager, job: Job, python: str | None) -> None:
        try:
            self._mark(job, "running", "RUNNING")
            # 派发本身应该"很快回"；求解是后面靠文件判据等的事。
            # 如果路径写错（Adams 读不到 .cmd），命令会**一直不返回**，
            # 所以派发用短超时，别让它吃掉整个作业时限。
            # 下限 10 秒：Adams 事件循环节拍约 2 秒，太短的超时连正常往返都完不成。
            dispatch_timeout = max(10.0, min(job.timeout_s, 120.0))
            if python:
                sent = manager.run_python(job.session_id, python,
                                          timeout_s=dispatch_timeout)
            else:
                sent = manager.run_commands(job.session_id, job.commands,
                                            timeout_s=dispatch_timeout)
            job.submit = {k: sent.get(k) for k in ("ok", "code", "rejected", "error")}
            if not sent.get("ok"):
                # 派发失败：查模态框把标题附进报错（弹框卡死是派发超时的
                # 常见原因，标题能让调用方直接知道"卡在哪"）。
                extra = ""
                try:
                    dlg = manager.detect_dialogs(job.session_id)
                    if dlg.get("has_modal"):
                        extra = "；检测到模态框：%s" % dlg.get("modal_suspects")
                except Exception:  # noqa: BLE001
                    pass
                self._fail(job, sent.get("code") or "COMMAND_FAILED",
                           (sent.get("error") or sent.get("message") or "") + extra,
                           artifacts=True)
                return

            if job.wait_for is None:
                # interactive：命令返回本应即完成。但"命令返回"≠"分析完成"——
                # 宏缺必填参数时批处理上下文会快速返回（cmd:0）且不写产物，
                # 只有消息镜像里有一行 prompt。先查一遍，避免把终止误判成 done。
                _, pcode, pmsg = self._scan_msg_failures(job, job.msg_offset_start)
                if pcode:
                    if _looks_like_solver(job):
                        job.solver_state = "unknown"
                        job.effect_verified = False
                    self._fail(job, pcode, pmsg, artifacts=True)
                    return
                fresh_names = self._fresh_result_artifact_names(job, manager)
                solver_success = False
                if _looks_like_solver(job):
                    # A failed solve often writes fresh .msg/.res/.adm/.sdl files.
                    # Those are failure artifacts, not proof of success. Parse
                    # this job's fresh solver messages before allowing REPLY_OK.
                    success_known, fcode, fmsg, status = self._fresh_solver_verdict(job)
                    job.termination_status = status
                    if fcode:
                        job.solver_state = "failed"
                        job.effect_verified = False
                        self._fail(job, fcode, fmsg, artifacts=True)
                        return
                    solver_success = success_known is True
                if job.submit_pending_dialog and not fresh_names:
                    # 命令回执 ≠ 分析成功：提交期间已检测到窗口（例如 Information）。
                    # 此时如果没有本次作业新产生的求解产物，就不能报 done/REPLY_OK。
                    titles = ", ".join(str(x) for x in job.submit_pending_dialog)
                    if _looks_like_solver(job):
                        job.solver_state = "unknown"
                        job.effect_verified = False
                    self._fail(
                        job, "DIALOG_PENDING",
                        f"命令已返回，但仍检测到窗口 [{titles}]，且没有本次作业的求解产物"
                        "（.msg/.adm/.sdl/.res）——未确认成功。先查看窗口或 "
                        "adams_get_messages 的原因，修正后重提。",
                        artifacts=True,
                    )
                    return
                if job.submit_pending_dialog and _looks_like_solver(job) and not solver_success:
                    # 本次有产物但仍检测到模态窗口，且产物中没有 Termination
                    # status=0 的成功证据：不能因为"有文件"就报 done。
                    titles = ", ".join(str(x) for x in job.submit_pending_dialog)
                    job.solver_state = "unknown"
                    job.effect_verified = False
                    self._fail(
                        job, "DIALOG_PENDING",
                        f"命令已返回，但仍有窗口 [{titles}]，且本次求解产物未给出 "
                        "Termination status=0 的成功证据——未确认成功。先处理窗口/"
                        "读取求解器消息，修正后重提。",
                        artifacts=True,
                    )
                    return
                if _looks_like_solver(job) and not fresh_names:
                    job.solver_state = "unknown"
                    job.effect_verified = False
                    self._fail(
                        job, "NO_RESULT_ARTIFACTS",
                        "命令回执已完成，但未发现本次作业的求解产物（.msg/.adm/.sdl/.res）"
                        "——求解很可能没有真正执行（例如 output_prefix 或参数错误使宏提前退出）。"
                        "请查 adams_get_messages/窗口，修正后重提。",
                        artifacts=True,
                    )
                    return
                self._apply_solver_fields(job)
                self._mark(job, "done", "REPLY_OK", artifacts=True)
                return
            self._wait_file(job)
        except Exception as exc:  # noqa: BLE001 - 作业线程不能把异常带走
            self._fail(job, "JOB_ERROR", f"{type(exc).__name__}: {exc}", artifacts=True)

    def _fresh_result_artifact_names(self, job: Job, manager) -> list[str]:
        """Find result artifacts for this job, including Adams' current cwd.

        `session.workspace` is the MCP runs directory, but the Adams process
        cwd may have been changed with os.chdir/CHDIR before submit; macros
        with relative output_prefix write solver outputs there. Ask the live
        session for its cwd only when the initial dirs do not already show a
        fresh result artifact (so normal jobs pay no extra probe).
        """
        fresh = _scan_artifacts(job.search_dirs or [job.run_dir])
        names = _result_artifact_names(job, fresh)
        if names:
            return names
        cwd = self._cwd_from_manager(manager, job.session_id)
        if not cwd or any(_same_path(cwd, d) for d in (job.search_dirs or [])):
            return []
        try:
            cutoff = job.created_at - 0.1
            extra = []
            for p in Path(cwd).glob(str(job.wait_for.get("glob", "*")) if job.wait_for else "*"):
                if not p.is_file() or not p.name.lower().endswith(RESULT_ARTIFACT_SUFFIXES):
                    continue
                try:
                    mt = p.stat().st_mtime
                    if mt >= cutoff:
                        extra.append({"name": p.name, "dir": cwd,
                                      "bytes": p.stat().st_size, "mtime": round(mt, 1)})
                except OSError:
                    pass
            names = _result_artifact_names(job, extra)
            if names:
                job.search_dirs = list(job.search_dirs or [job.run_dir]) + [cwd]
                try:
                    self._persist(job)
                except Exception:  # noqa: BLE001
                    pass
            return names
        except OSError:
            return []

    def _fresh_solver_verdict(self, job: Job) -> tuple[bool | None, str | None, str | None, int | None]:
        """Inspect only this job's fresh .msg files for a solver verdict.

        Returns ``(success_known, failure_code, failure_message, status)``.
        ``success_known=True`` requires an explicit ``Termination status=0`` in
        a fresh .msg.  A non-zero termination status or an explicit solver
        failure message wins over any artifact-presence check.
        ``status`` is the parsed Termination status value (None when unseen).
        """
        cutoff = job.created_at - 0.1
        seen: set[Path] = set()
        success_seen = False
        for a in _scan_artifacts(job.search_dirs or [job.run_dir]):
            name = str(a.get("name") or "")
            if not name.lower().endswith(".msg"):
                continue
            mtime = a.get("mtime")
            if isinstance(mtime, (int, float)) and mtime < cutoff:
                continue
            path = Path(str(a.get("dir") or "")) / name
            if path in seen:
                continue
            seen.add(path)
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            m = re.search(r"Termination\s+status\s*=\s*(-?\d+)", text)
            if m:
                status = int(m.group(1))
                if status != 0:
                    return False, "SOLVER_FAILED", (
                        f"求解器非零退出：Termination status={status}（见 {path}）；"
                        "产物存在不代表求解成功。"
                    ), status
                success_seen = True
                continue
            fm = SOLVER_FAILURE_TEXT_RE.search(text)
            if fm:
                return False, "SOLVER_FAILED", (
                    f"求解器报告失败：{fm.group(0)}（见 {path}）；产物存在不代表求解成功。"
                ), None
        return (True, None, None, None) if success_seen else (None, None, None, None)

    def _apply_solver_fields(self, job: Job) -> None:
        """给终态作业补求解判定字段：扫新鲜 .msg 的 Termination status。"""
        if not _looks_like_solver(job):
            return
        status = None
        cutoff = job.created_at - 0.1
        for a in _scan_artifacts(job.search_dirs or [job.run_dir]):
            name = str(a.get("name") or "")
            if not name.lower().endswith(".msg"):
                continue
            mtime = a.get("mtime")
            if isinstance(mtime, (int, float)) and mtime < cutoff:
                continue
            try:
                text = Path(str(a.get("dir") or ""), name).read_text(
                    encoding="utf-8", errors="replace")
            except OSError:
                continue
            m = re.search(r"Termination\s+status\s*=\s*(-?\d+)", text)
            if m:
                status = int(m.group(1))
                break
        job.termination_status = status
        if status is None:
            job.solver_state = "unknown"
            job.effect_verified = False
        elif status == 0:
            job.solver_state = "succeeded"
            job.effect_verified = True
        else:
            job.solver_state = "failed"
            job.effect_verified = False

    def _record_dialog_event(self, job: Job, dlg: dict) -> None:
        """把检测到的弹窗/自动确认动作写进作业信封（去重：同窗口重复检测不刷屏）。

        自动确认是"记录+继续"，记录必须随作业信封让 agent
        看得到，否则等于忽略。
        """
        titles = list(dlg.get("dialog_windows") or [])
        auto = list(dlg.get("auto_confirmed") or [])
        if not titles and auto:
            # 动作后 detect 已重扫窗口，dialog_windows 可能是空的——用动作结果
            # 里的标题回填，信封里"弹过什么"仍然可见。
            titles = [r.get("title") for r in auto if r.get("title")]
        if not titles and not auto:
            return
        last = job.dialog_events[-1] if job.dialog_events else None
        if last and last.get("titles") == titles:
            if not auto:
                return  # 同一窗口还在，之前已记过
            if last.get("action") == "auto_confirmed" and not any(
                    r.get("closed") for r in auto):
                return  # 同一窗口的重复确认尝试且无新关闭结果，不再记
        event: dict = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "titles": titles,
            "action": "auto_confirmed" if auto else "detected",
        }
        if auto:
            event["auto_confirmed"] = [
                {k: r.get(k) for k in ("title", "posted", "closed", "retried")}
                for r in auto
            ]
        if dlg.get("dialog_explanation"):
            event["explanation"] = dlg["dialog_explanation"]
        job.dialog_events = (job.dialog_events + [event])[-20:]
        with self._lock:
            self._persist(job)

    def _wait_file(self, job: Job) -> None:
        deadline = time.monotonic() + job.timeout_s
        msg_offset = job.msg_offset_start
        last_msg_check = 0.0
        last_dlg_check = 0.0
        dlg_titles: list | None = None
        while time.monotonic() < deadline:
            if job.state == "cancelled":
                return
            ok, code, message = self._file_state(job)
            if ok:
                self._apply_solver_fields(job)
                self._mark(job, "done", "ARTIFACT_OK", artifacts=True)
                return
            if code == "SOLVER_FAILED":
                self._apply_solver_fields(job)
                self._mark(job, "failed", code, message, artifacts=True)
                return
            now = time.monotonic()
            # 周期性查消息镜像：宏缺参终止不写产物，只有镜像能看见。
            if now - last_msg_check >= MSG_CHECK_INTERVAL_S:
                last_msg_check = now
                msg_offset, mcode, mmsg = self._scan_msg_failures(job, msg_offset)
                if mcode:
                    self._mark(job, "failed", mcode, mmsg, artifacts=True)
                    return
            # 周期性查窗口（与 submit 等待期同一机制，覆盖作业生命周期全程）：
            # 求解期间 GUI 弹的错误框不写产物，等文件判据会挂到超时。
            if now - last_dlg_check >= 15.0 and self._dialogs is not None:
                last_dlg_check = now
                try:
                    dlg = self._dialogs(job.session_id)
                    self._record_dialog_event(job, dlg)
                    if dlg.get("has_modal"):
                        dlg_titles = dlg.get("modal_suspects")
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(0.4)
        ok, code, message = self._file_state(job)
        if ok:
            self._apply_solver_fields(job)
            self._mark(job, "done", "ARTIFACT_OK", artifacts=True)
        else:
            # 超时：把等待期间收集的失败证据（消息镜像 + 窗口）附进报错，
            # 减少调用方二次排查。
            _, mcode, mmsg = self._scan_msg_failures(job, msg_offset)
            parts = []
            if mmsg:
                parts.append(f"消息镜像显示：{mmsg}")
            if dlg_titles:
                parts.append(f"检测到窗口：{dlg_titles}")
            extra = ("；" + "；".join(parts)) if parts else ""
            self._apply_solver_fields(job)
            self._mark(job, "failed", mcode or "JOB_TIMEOUT",
                       f"{job.timeout_s:.0f} 秒内没有等到 {job.wait_for}{extra}",
                       artifacts=True)

    def _file_state(self, job: Job) -> tuple[bool, str, str | None]:
        """文件判据：产物出现 + 内容命中 + 大小稳定。

        在 job.search_dirs（作业目录 + 会话工作目录）里找——Adams 宏把
        求解产物写到会话工作目录而不是 output_prefix 目录，只扫 run_dir 会
        永远等不到。

        多文件语义：**所有**匹配文件都要命中判据且稳定——多分析场景
        （qstatic 先完、动态后完，各写一个 .msg）若只看最新文件，qstatic
        的 .msg 会提前满足判据。
        """
        spec = job.wait_for or {}
        dirs = [Path(d) for d in job.search_dirs] or [Path(job.run_dir)]
        files: list[Path] = []
        cutoff = job.created_at - 0.1
        for d in dirs:
            for path in sorted(d.glob(spec.get("glob", "*"))):
                try:
                    # 旧作业留在同一 cwd 的 .msg 不算本次产物；否则加 cwd 搜索后
                    # 会被上一轮成功文件立即误判 done。
                    if path.stat().st_mtime < cutoff:
                        continue
                except OSError:
                    continue
                files.append(path)
        if not files:
            return False, "WAITING", None
        needle = spec.get("contains")
        texts: dict[Path, str] = {}
        if needle:
            for f in files:
                try:
                    text = f.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    return False, "WAITING", None
                if needle not in text:
                    return False, "WAITING", None
                texts[f] = text
                # 判据命中但求解器非零退出（license 失败等）——文件判据的盲区，
                # 用 Termination status 数值补上。
                m = re.search(r"Termination status=(-?\d+)", text)
                if m and m.group(1) != "0":
                    return False, "SOLVER_FAILED", (
                        "求解器非零退出：Termination status=%s（见 %s）"
                        % (m.group(1), f)
                    )

        stable_ms = float(spec.get("stable_ms") or 0)
        if stable_ms:
            sizes = {}
            for f in files:
                try:
                    sizes[f] = f.stat().st_size
                except OSError:
                    return False, "WAITING", None
            time.sleep(stable_ms / 1000.0)
            for f, size in sizes.items():
                try:
                    if f.stat().st_size != size:
                        return False, "WAITING", None
                except OSError:
                    return False, "WAITING", None
        return True, "ARTIFACT_OK", None

    def _scan_msg_failures(self, job: Job, since: int) -> tuple[int, str | None, str | None]:
        """扫消息镜像增量，找"无产物失败"的证据（宏缺参终止等）。

        返回 (新偏移, code, message)。宏缺必填参数时批处理上下文直接终止，
        不写任何产物——文件判据等不到，只有镜像里有一行
        "Enter xxx (required)"。
        """
        path = Path(job.msg_log) if job.msg_log else None
        if path is None or not path.exists():
            return since, None, None
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(since)
                text = fh.read()
            size = path.stat().st_size
        except OSError:
            return since, None, None
        for msg in parse_messages(text):
            if msg["severity"] == "prompt":
                return size, "MACRO_PROMPT", (
                    "Adams 宏因缺必填参数终止：%s（命令已结束，无产物会写出）"
                    % msg["text"]
                )
        return size, None, None

    # ---------------------------------------------------------------- 状态
    def _refresh(self, job: Job) -> None:
        """从磁盘补充信息；对还在跑的 file 类作业做一次无状态判定。"""
        if job.finished:
            return
        if job.wait_for:
            ok, code, message = self._file_state(job)
            if ok:
                self._apply_solver_fields(job)
                self._mark(job, "done", "ARTIFACT_OK", artifacts=True)
            elif code == "SOLVER_FAILED":
                self._apply_solver_fields(job)
                self._mark(job, "failed", code, message, artifacts=True)
        if time.time() - job.created_at > job.timeout_s and not job.finished:
            # 惰性收割：求解器可能早已随会话关闭退出，记录却一直
            # running；读到时按 deadline 收尾，并说明最常见的无产物原因。
            note = ""
            if not _result_artifact_names(job):
                note = "；无本次作业产物，求解器可能已随会话关闭退出"
            if _looks_like_solver(job):
                job.solver_state = "unknown"
                job.effect_verified = False
            self._mark(job, "failed", "JOB_TIMEOUT",
                       f"{job.timeout_s:.0f} 秒内没有完成{note}", artifacts=True)

    def wait(self, job_id: str, timeout_s: float = 120.0) -> dict:
        deadline = time.monotonic() + max(1.0, timeout_s)
        while time.monotonic() < deadline:
            payload = self.describe(job_id)
            if payload["state"] in ("done", "failed", "cancelled"):
                return payload
            time.sleep(0.5)
        payload = self.describe(job_id)
        payload["still_running"] = True
        return payload

    def cancel(self, job_id: str) -> dict:
        job = self.get(job_id)
        # 先按文件判据刷新：已经产出并稳定的作业必须保持 done，不能因为调用
        # cancel 会把成功作业改成 cancelled（曾出现过假 cancelled 的问题）。
        self._refresh(job)
        if job.finished:
            return self._as_dict(job)
        self._mark(job, "cancelled", "CANCELLED",
                   "已标记取消，但已派发的 Adams 求解器无法从 MCP 侧杀掉", artifacts=True)
        return self._as_dict(job)

    # ---------------------------------------------------------------- 内部
    def _mark(self, job: Job, state: str, code: str, message: str | None = None,
              artifacts: bool = False) -> None:
        with self._lock:
            job.state = state
            job.code = code
            job.message = message
            job.updated_at = time.time()
            if artifacts:
                job.artifacts = _scan_artifacts(
                    job.search_dirs or [job.run_dir])
            self._persist(job)

    def _fail(self, job: Job, code: str, message: str | None, artifacts: bool = False) -> None:
        self._mark(job, "failed", code, message, artifacts)

    def _as_dict(self, job: Job) -> dict:
        payload = asdict(job)
        payload["ok"] = job.state in ("accepted", "running", "done")
        payload["elapsed_s"] = round(time.time() - job.created_at, 1)
        payload["in_gui"] = job.mode == "interactive"
        names = _result_artifact_names(job)
        payload["result_artifacts_present"] = bool(names)
        payload["result_artifacts"] = names[:20]
        if job.mode == "background":
            payload["note"] = "结果不在 GUI 里，在 run_dir 的产物文件中"
        return payload

    def _persist(self, job: Job) -> None:
        path = Path(job.run_dir) / JOB_FILE
        try:
            path.write_text(json.dumps(asdict(job), ensure_ascii=False, indent=1),
                            encoding="utf-8")
        except OSError:
            pass

    def _load(self, job_id: str) -> Job | None:
        for path in self.runs_dir.glob(f"*/jobs/{job_id}/{JOB_FILE}"):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            known = {f for f in Job.__dataclass_fields__}
            return Job(**{k: v for k, v in raw.items() if k in known})
        return None


def _scan_artifacts(dirs: list[str]) -> list[dict]:
    found = []
    for d in dirs:
        base = Path(d)
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.name == JOB_FILE:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            found.append({"name": str(path.relative_to(base)),
                          "dir": str(base),
                          "bytes": stat.st_size, "mtime": round(stat.st_mtime, 1)})
    return found[:200]
