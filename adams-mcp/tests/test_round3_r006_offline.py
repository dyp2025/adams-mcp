#!/usr/bin/env python3
"""修复的离线回归（不启动 Adams、不占 license）。

覆盖：
  assembly/template open 的 URI 契约在 search 结果里可见；裸模型名校验报 error
  单条 run_commands 走 inline send_cmd；多条仍走 .cmd；cwd 重开失败被分类
  超时 + Error 窗口 → CHANNEL_BLOCKED + 对话框文本可用性/不可用声明
  blocked 状态让 model_info / run_python / run_commands 立即失败；窗口关闭后解除
  handler 时间戳与离线搜索不受会话锁影响（结构性检查）

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_round3_r006_offline.py
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import cmdcheck  # noqa: E402
import kbload  # noqa: E402
import cmdsearch  # noqa: E402
import envelope  # noqa: E402
import server  # noqa: E402
import session as session_mod  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def make_mgr(tmp: str):
    runs = Path(tmp) / "runs"
    ws = runs / "s1"
    ws.mkdir(parents=True)
    mgr = session_mod.SessionManager(runs_dir=runs)
    msg = ws / "messages.log"
    msg.write_text("", encoding="utf-8")
    sess = session_mod.Session(
        id="s1", port=5999, workspace=str(ws), mdi_bat="x", module="view",
        model=None, launcher_pid=0, aview_pid=None, product="aview",
        status="ready", msg_log=str(msg),
    )
    mgr._sessions["s1"] = sess
    return mgr, msg, ws


def test_f013_car_open_contract() -> None:
    print("\n== Car open URI 契约 ==")
    res = cmdsearch.search("acar files assembly open", limit=5)
    first = res["results"][0]
    check("search 首条仍是 acar files assembly open",
          first.get("command") == "acar files assembly open", str(first.get("command")))
    check("search 首条带 mdids:// 示例", "mdids://" in (first.get("example") or "")
          and ".asy" in (first.get("example") or ""), str(first.get("example"))[:100])
    check("search 首条 notes 解释裸名失败",
          any("MDI_Demo_Vehicle" in n or "裸模型名" in n for n in first.get("notes", [])),
          str(first.get("notes"))[:100])

    bare = cmdcheck.validate_text('acar files assembly open assembly_name="MDI_Demo_Vehicle"')
    codes = [(i.get("code"), i.get("severity")) for i in bare.get("issues", [])]
    check("裸模型名 → BARE_MODEL_NAME error（默认预校验会拦住）",
          bare.get("ok") is False and bare.get("clean") is False
          and ("BARE_MODEL_NAME", "error") in codes
          and "mdids://" in " ".join(i.get("suggestion", "") for i in bare.get("issues", [])),
          str(codes))
    uri = cmdcheck.validate_text(
        'acar files assembly open assembly_name="mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy"'
    )
    check("正确 mdids URI 仍 clean", uri.get("ok") is True and uri.get("clean") is True,
          f"errors={uri.get('errors')} warnings={uri.get('warnings')}")
    template = cmdcheck.validate_text(
        'acar files template open template_name="mdids://acar_shared/templates.tbl/_trailing_arm.tpl"'
    )
    check("正确 template URI 仍 clean", template.get("ok") is True,
          f"errors={template.get('errors')}")
    info = cmdcheck.validate_text(
        'acar files assembly info assembly_name=.MDI_Demo_Vehicle '
        'subsystem_info=yes communicator_report=no topology_map=no'
    )
    check("assembly info 的模型名不被误报", info.get("ok") is True,
          str([i.get("code") for i in info.get("issues", [])])[:100])


def test_f014_transport_and_cwd() -> None:
    print("\n== 单条 inline / 多条 .cmd / cwd 错误分类 ==")
    old_inline = session_mod.bridge.send_cmd
    old_file = session_mod.bridge.send_command_file
    calls = {"inline": 0, "file": 0}
    try:
        def inline_ok(text, port, host=DEFAULT_HOST, timeout_s=60, hook=None,
                      hook_interval_s=2.0):
            calls["inline"] += 1
            return {"ok": True, "code": "CMD_OK", "sent": text}

        def file_ok(path, port, timeout_s, hook=None, hook_interval_s=2.0):
            calls["file"] += 1
            return {"ok": True, "code": "CMD_OK"}

        session_mod.bridge.send_cmd = inline_ok
        session_mod.bridge.send_command_file = file_ok
        with tempfile.TemporaryDirectory() as tmp:
            mgr, _msg, _ws = make_mgr(tmp)
            out = mgr.run_commands("s1", ["variable set variable=x integer_value=1"])
            check("单条走 inline、不写 .cmd", out.get("ok") is True
                  and out.get("transport") == "inline"
                  and calls["inline"] == 1 and calls["file"] == 0, str(calls))
            out_multi = mgr.run_commands(
                "s1", ["variable set variable=x integer_value=1",
                       "variable delete variable=x"])
            check("多条仍走 .cmd 批量", out_multi.get("transport") == "cmd_file"
                  and calls["file"] == 1, str(calls))

            def cwd_file(path, port, timeout_s, hook=None, hook_interval_s=2.0):
                with (Path(path).parent / "messages.log").open("a", encoding="utf-8") as fh:
                    fh.write(
                        "! ERROR: Error detected on line number 1, character 1 of run_x.cmd.\n"
                        "! ERROR: Unable to re-open file named 'C:/x/run_x.cmd' .\n"
                        "! The file was probably originally opened without a path specified\n"
                        "! and one of the commands in the file changed the current working directory.\n"
                        "! ERROR: The command was not executed.\n"
                    )
                return {"ok": False, "code": "CMD_FAILED"}

            session_mod.bridge.send_command_file = cwd_file
            out_cwd = mgr.run_commands("s1", ["variable set variable=x integer_value=1", "variable delete variable=x"])
            cwd_blob = " ".join([out_cwd.get("error") or "", *(out_cwd.get("errors") or [])])
            check("cwd 重开失败 → CWD_CHANGED_BATCH_ABORTED + 可操作 hint",
                  out_cwd.get("code") == "CWD_CHANGED_BATCH_ABORTED"
                  and "不要原样重试" in (out_cwd.get("hint") or "")
                  and "unable to re-open file" in cwd_blob.lower(),
                  f"{out_cwd.get('code')} errors={str(out_cwd.get('errors'))[:100]}")
    finally:
        session_mod.bridge.send_cmd = old_inline
        session_mod.bridge.send_command_file = old_file


def test_f039_midbatch_errors_on_success_path() -> None:
    print("\n== 成功回执下的批内中途错误 ==")
    old_file = session_mod.bridge.send_command_file
    try:
        with tempfile.TemporaryDirectory() as tmp:
            mgr, msg, ws = make_mgr(tmp)

            def file_ok_with_midbatch_error(path, port, timeout_s,
                                            hook=None, hook_interval_s=2.0):
                name = Path(path).name
                with msg.open("a", encoding="utf-8") as fh:
                    fh.write(
                        "! ERROR:  -----------------------------------------------------\n"
                        f"! ERROR:  Error detected on line number 2, character 115 of {name}.\n"
                        "! ERROR:  No Marker was found because 'cm' does not exist beneath '.x.part_1'.\n"
                        "! ERROR:  The command was not executed.\n"
                        "! ERROR:  >> geometry create shape frustum frustum_name = .x.part_1.fru_1\n"
                        "! ERROR:  -----------------------------------------------------\n"
                    )
                return {"ok": True, "code": "CMD_OK"}

            session_mod.bridge.send_command_file = file_ok_with_midbatch_error
            out = mgr.run_commands(
                "s1", ["part create rigid_body name_and_position part_name=.x.part_1",
                       "geometry create shape frustum frustum_name = .x.part_1.fru_1"])
            check("回执 ok 但批内有错 → ok:false + CMD_FAILED + rejected 指向出错命令",
                  out.get("ok") is False
                  and out.get("code") == "CMD_FAILED"
                  and "fru_1" in (out.get("rejected") or "")
                  and out.get("errors")
                  and "只重发出错的那条" in (out.get("hint") or ""),
                  f"ok={out.get('ok')} code={out.get('code')} "
                  f"rejected={str(out.get('rejected'))[:60]}")

            def file_ok_clean(path, port, timeout_s, hook=None, hook_interval_s=2.0):
                return {"ok": True, "code": "CMD_OK"}

            session_mod.bridge.send_command_file = file_ok_clean
            out_ok = mgr.run_commands(
                "s1", ["variable set variable=x integer_value=1",
                       "variable delete variable=x"])
            check("镜像无错误 → 成功路径不受影响（无假报警）",
                  out_ok.get("ok") is True and out_ok.get("code") == "CMD_OK",
                  str(out_ok))

            def file_ok_with_unrelated_error(path, port, timeout_s,
                                             hook=None, hook_interval_s=2.0):
                with msg.open("a", encoding="utf-8") as fh:
                    fh.write(
                        "! ERROR:  -----------------------------------------------------\n"
                        "! ERROR:  Error detected on line number 1, character 1 of run_OTHER.cmd.\n"
                        "! ERROR:  Some other channel's error.\n"
                        "! ERROR:  -----------------------------------------------------\n"
                    )
                return {"ok": True, "code": "CMD_OK"}

            session_mod.bridge.send_command_file = file_ok_with_unrelated_error
            out_other = mgr.run_commands(
                "s1", ["variable set variable=y integer_value=1",
                       "variable delete variable=y"])
            check("其它批次文件名的错误不误归本批（仍 ok:true）",
                  out_other.get("ok") is True,
                  str(out_other))

            # 单条 inline 不受扫描影响（走 send_cmd 通道，无 .cmd 文件）
            old_inline = session_mod.bridge.send_cmd
            try:
                session_mod.bridge.send_cmd = lambda *a, **k: {
                    "ok": True, "code": "CMD_OK"}
                out_inline = mgr.run_commands(
                    "s1", ["variable set variable=z integer_value=1"])
                check("单条 inline 成功路径保持原样",
                      out_inline.get("ok") is True
                      and out_inline.get("transport") == "inline",
                      str(out_inline))
            finally:
                session_mod.bridge.send_cmd = old_inline
    finally:
        session_mod.bridge.send_command_file = old_file


DEFAULT_HOST = "localhost"


def _blocked_env(windows, texts=None):
    """Patch/replace module-level window helpers; caller restores saved originals."""
    session_mod._window_titles = lambda pid: list(windows)
    session_mod._window_text_parts = (
        lambda hwnd, **_kw: list(texts) if texts is not None else []
    )


def test_f015_blocked_diagnosis() -> None:
    print("\n== 模态期间诊断 + CHANNEL_BLOCKED ==")
    old_win = session_mod._window_titles
    old_txt = session_mod._window_text_parts
    old_inline = session_mod.bridge.send_cmd
    main = {"hwnd": 1, "title": "Adams Car Adams 2024.1", "rect": [0, 0, 10, 10]}
    msgwin = {"hwnd": 2, "title": "Message Window...", "rect": [0, 0, 10, 10]}
    errwin = {"hwnd": 11, "title": "Error", "rect": [1, 1, 200, 100]}
    try:
        _blocked_env([errwin, main])
        session_mod.bridge.send_cmd = lambda *a, **k: {
            "ok": False, "code": "UNEXPECTED_RESPONSE"}
        with tempfile.TemporaryDirectory() as tmp:
            mgr, msg, ws = make_mgr(tmp)
            out = mgr.run_commands(
                "s1", ['acar files assembly open assembly_name="MDI_Demo_Vehicle"'])
            check("超时+Error → CHANNEL_BLOCKED，保留 original_code",
                  out.get("ok") is False and out.get("code") == "CHANNEL_BLOCKED"
                  and out.get("original_code") == "UNEXPECTED_RESPONSE"
                  and out.get("dialog_windows") == ["Error"], str(out.get("code")))
            check("自绘窗口显式标文本不可用", out.get("dialog_text_available") is False
                  and out.get("dialog_texts") == []
                  and "读不到文本" in (out.get("hint") or ""),
                  str(out.get("hint"))[:100])
            check("hint 不再让 agent 反复查 get_messages/继续调 model_info",
                  "get_model_info" in (out.get("hint") or "")
                  and "adams_get_messages" in (out.get("hint") or ""),
                  str(out.get("hint"))[:100])

            dlg = mgr.detect_dialogs("s1")
            check("detect_dialogs 返回 channel_blocked 与空 messages_size",
                  dlg.get("channel_blocked") is True and dlg.get("has_dialogs") is True
                  and dlg.get("messages_size") == 0 and dlg.get("dialog_text_available") is False,
                  f"blocked={dlg.get('channel_blocked')} size={dlg.get('messages_size')}")
            rm = mgr.read_messages("s1")
            check("get_messages 空时明确说 size=0 不是没有错误",
                  rm.get("messages") == [] and rm.get("size") == 0
                  and rm.get("channel_blocked") is True
                  and "不等于没有错误" in (rm.get("hint") or ""),
                  str(rm.get("hint"))[:100])

            rejected = []
            for name, fn in (
                ("model_info", lambda: mgr.model_info("s1")),
                ("run_python", lambda: mgr.run_python("s1", "print(1)")),
                ("run_commands", lambda: mgr.run_commands("s1", ["variable set variable=x integer_value=1"])),
            ):
                t0 = time.perf_counter()
                try:
                    fn()
                    got = None
                except session_mod.SessionError as exc:
                    got = exc
                elapsed = time.perf_counter() - t0
                ok = (got is not None and got.code == "CHANNEL_BLOCKED"
                      and elapsed < 1.0 and "不要继续调用" in (got.as_dict().get("hint") or ""))
                rejected.append((name, ok, round(elapsed, 3)))
                check(f"blocked 后 {name} 立即 CHANNEL_BLOCKED 不再等", ok,
                      f"{getattr(got, 'code', None)} in {elapsed:.3f}s")

            # 用户关闭窗口 → 清除 blocked；消息镜像现在可读；下一次调用恢复。
            _blocked_env([main, msgwin])
            msg.write_text("! ERROR: The assembly file was not found: ./MDI_Demo_Vehicle\n",
                           encoding="utf-8")
            dlg2 = mgr.detect_dialogs("s1")
            check("窗口消失 → channel_blocked 自动解除，messages_tail 有真实错误",
                  dlg2.get("channel_blocked") is False and dlg2.get("has_dialogs") is False
                  and dlg2.get("messages_size", 0) > 0
                  and any("assembly file was not found" in m.get("text", "")
                          for m in (dlg2.get("messages_tail") or [])),
                  str(dlg2.get("messages_tail"))[:80])
            session_mod.bridge.send_cmd = lambda *a, **k: {
                "ok": True, "code": "CMD_OK"}
            out_ok = mgr.run_commands("s1", ["variable set variable=x integer_value=1"])
            check("窗口关闭后通道调用恢复正常（inline ok）",
                  out_ok.get("ok") is True and out_ok.get("transport") == "inline",
                  str(out_ok.get("code")))

        # 有文本的对话框：立刻把文本带进返回/hint，并让 blocked 错误也带文本。
        _blocked_env([errwin, main], texts=["The assembly file was not found: ./MDI_Demo_Vehicle"])
        with tempfile.TemporaryDirectory() as tmp:
            mgr2, _msg2, _ws2 = make_mgr(tmp)
            dlg_text = mgr2.detect_dialogs("s1")
            check("普通控件文本可读 → dialog_text_available:true",
                  dlg_text.get("dialog_text_available") is True
                  and "assembly file was not found" in " ".join(dlg_text.get("dialog_texts", [])),
                  str(dlg_text.get("dialog_texts"))[:100])
    finally:
        session_mod._window_titles = old_win
        session_mod._window_text_parts = old_txt
        session_mod.bridge.send_cmd = old_inline


def test_f016_first_block_via_run_python() -> None:
    print("\n== 直接 run_python 首次撞上模态 → 不丢 CHANNEL_BLOCKED ==")
    old_win = session_mod._window_titles
    old_txt = session_mod._window_text_parts
    old_inline = session_mod.bridge.send_cmd
    old_anyio = None
    try:
        main = {"hwnd": 1, "title": "Adams Car Adams 2024.1", "rect": [0, 0, 10, 10]}
        errwin = {"hwnd": 11, "title": "Error", "rect": [1, 1, 200, 100]}
        _blocked_env([errwin, main], texts=["dialog message text"])
        session_mod.bridge.send_cmd = lambda *a, **k: {
            "ok": False, "code": "UNEXPECTED_RESPONSE"}
        with tempfile.TemporaryDirectory() as tmp:
            mgr, _msg, ws = make_mgr(tmp)
            out = mgr.run_python("s1", "print('never runs')")
            check("run_python 首次阻塞保留 CHANNEL_BLOCKED 与文本",
                  out.get("ok") is False and out.get("code") == "CHANNEL_BLOCKED"
                  and out.get("dialog_text_available") is True
                  and "dialog message text" in (out.get("hint") or ""),
                  str(out.get("code")))
            check("run_python 阻塞分支清理临时脚本",
                  not list(ws.glob("pyrun_*")) and not list(ws.glob("pyres_*")),
                  str([p.name for p in ws.iterdir()]))
            try:
                mgr.model_info("s1")
                info_code = None
            except session_mod.SessionError as exc:
                info_code = exc.code
            check("随后 model_info 不再误报 PY_NO_RESULT 而是 CHANNEL_BLOCKED",
                  info_code == "CHANNEL_BLOCKED", str(info_code))
    finally:
        session_mod._window_titles = old_win
        session_mod._window_text_parts = old_txt
        session_mod.bridge.send_cmd = old_inline


def test_surface_and_docs() -> None:
    print("\n== 错误码 / 指令 / 文档 ==")
    check("新增 ERROR_CODES", "CHANNEL_BLOCKED" in envelope.ERROR_CODES
          and "CWD_CHANGED_BATCH_ABORTED" in envelope.ERROR_CODES)
    text = server.INSTRUCTIONS
    for phrase in ("adams-agent-workflow", "mdids://", "CHANNEL_BLOCKED",
                   "adams_detect_dialogs", "同一个 assistant 批次"):
        check(f"instructions 含 {phrase}", phrase in text)


def main() -> int:
    if kbload.kb_missing():
        # 本套件是知识库时代的功能回归（检索/校验/前置门禁）：
        # CI（无 Adams）无词表时整体 SKIP；本机先按 README「3.3」生成再跑。
        print("SKIP 全部（知识库未生成：knowledge/adams_cmd.json 不存在。")
        print("CI 无 Adams 属正常；本机开发先按 README「3.3 生成知识库」再跑。）")
        return 0

    test_f013_car_open_contract()
    test_f014_transport_and_cwd()
    test_f039_midbatch_errors_on_success_path()
    test_f015_blocked_diagnosis()
    test_f016_first_block_via_run_python()
    test_surface_and_docs()
    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
