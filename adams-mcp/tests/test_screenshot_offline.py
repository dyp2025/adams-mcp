#!/usr/bin/env python3
"""截图功能的离线回归（不启动 Adams、不占 license）。

覆盖：
  PNG 编码器往返（BGRA → PNG → 解析回宽高）
  产物校验：PDF 冒充 PNG / 0 字节 / 缺失文件 → SCREENSHOT_INVALID_ARTIFACT
  engine 路线：hardcopy 成功 + 有效产物 → image_base64 + method=hardcopy
  engine 路线：hardcopy 命令失败 → SCREENSHOT_FAILED
  dialog 路线：PrintWindow 假像素 → PNG + title/rect/hwnd 信封；无窗口 → NO_DIALOG
  工具注册：adams_screenshot 在 31 个工具里、annotations 只读

跑法（本机 venv 是低完整性进程，用系统 python + stub）：
    PYTHONPATH="E:/adams_mcp/.venv/Lib/site-packages;E:/mcp_reports/.testtmp/stub" \\
    TEMP=E:/mcp_reports/.testtmp python tests/test_screenshot_offline.py
"""

from __future__ import annotations

import base64
import json
import struct
import sys
import tempfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import screenshot as shot_mod  # noqa: E402
import session as session_mod  # noqa: E402
import server  # noqa: E402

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


def png_size(data: bytes) -> tuple[int, int] | None:
    """用 stdlib 解 PNG 头拿宽高（不依赖 PIL）。"""
    if len(data) < 24 or data[:8] != shot_mod.MAGIC["png"]:
        return None
    return struct.unpack(">II", data[16:24])


def png_pixels_decoded(data: bytes) -> int:
    """解码 IDAT 校验数据完整性（返回解压后的字节数）。"""
    i = 8
    total = 0
    idat = b""
    while i < len(data):
        ln = struct.unpack(">I", data[i:i + 4])[0]
        tag = data[i + 4:i + 8]
        if tag == b"IDAT":
            idat += data[i + 8:i + 8 + ln]
        i += 12 + ln
    return len(zlib.decompress(idat))


def test_png_roundtrip() -> None:
    print("\n== PNG 编码器往返 ==")
    w, h = 5, 3
    # 构造已知 BGRA 像素：左红右蓝
    bgra = bytearray()
    for y in range(h):
        for x in range(w):
            if x < w // 2:
                bgra += bytes((0, 0, 255, 255))  # BGRA 红
            else:
                bgra += bytes((255, 0, 0, 255))  # BGRA 蓝
    png = shot_mod.to_png(bytes(bgra), w, h)
    check("PNG magic 正确", png[:8] == shot_mod.MAGIC["png"], repr(png[:8]))
    check("IHDR 宽高正确", png_size(png) == (w, h), str(png_size(png)))
    expect = (1 + w * 4) * h
    check("IDAT 解压字节数 = (1+4w)*h", png_pixels_decoded(png) == expect,
          f"{png_pixels_decoded(png)} vs {expect}")
    dims = shot_mod.image_dimensions(png, "png")
    check("image_dimensions 读 PNG", dims == (w, h), str(dims))


def test_validate_artifact() -> None:
    print("\n== 产物校验 ==")
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        pdf_as_png = p / "a.png"
        pdf_as_png.write_bytes(b"%PDF-1.7 ...")
        ok1, r1 = shot_mod.validate_artifact(pdf_as_png, "png")
        check("PDF 冒充 PNG 被拒", ok1 is False and "PDF" in r1, r1)

        empty = p / "b.png"
        empty.write_bytes(b"")
        ok2, r2 = shot_mod.validate_artifact(empty, "png")
        check("0 字节被拒", ok2 is False and "0 字节" in r2, r2)

        missing = p / "c.png"
        ok3, _ = shot_mod.validate_artifact(missing, "png")
        check("缺失文件被拒", ok3 is False)

        good = p / "d.png"
        good.write_bytes(shot_mod.to_png(b"\x00" * 16, 2, 2))
        ok4, r4 = shot_mod.validate_artifact(good, "png")
        check("有效 PNG 通过", ok4 is True, r4)


def test_engine_route() -> None:
    print("\n== engine 路线（hardcopy）==")
    old_inline = session_mod.bridge.send_cmd
    try:
        with tempfile.TemporaryDirectory() as tmp:
            mgr, _msg, ws = make_mgr(tmp)
            out_dir = ws / "screenshots"
            out_dir.mkdir(parents=True)

            def cmd_ok_writes_png(text, port, host="localhost", timeout_s=60,
                                  hook=None, hook_interval_s=2.0):
                # hardcopy 的 file_name 在命令文本里；直接把产物写进预期路径
                import re as _re
                m = _re.search(r'file_name = "([^"]+)"', text)
                assert m, text
                base = Path(m.group(1))
                png = shot_mod.to_png(b"\x40\x80\xc0\xff" * 4, 2, 2)
                (Path(str(base) + ".png")).write_bytes(png)
                return {"ok": True, "code": "CMD_OK"}

            session_mod.bridge.send_cmd = cmd_ok_writes_png
            out = mgr.screenshot("s1", target="view")
            check("engine 成功 → ok + method=hardcopy + base64 可解",
                  out.get("ok") is True and out.get("method") == "hardcopy"
                  and png_size(base64.b64decode(out["image_base64"])) == (2, 2)
                  and out.get("width") == 2 and out.get("height") == 2,
                  f"code={out.get('code')} w={out.get('width')}")
            check("默认视图对象是 .gui.main.front",
                  out.get("object") == ".gui.main.front", str(out.get("object")))
            check("产物落在会话 screenshots 目录",
                  Path(out.get("path") or "").parent == out_dir,
                  str(out.get("path")))

            def cmd_fails(text, port, host="localhost", timeout_s=60,
                          hook=None, hook_interval_s=2.0):
                return {"ok": False, "code": "CMD_FAILED",
                        "error": "No View was found because 'x' does not exist"}

            session_mod.bridge.send_cmd = cmd_fails
            out_fail = mgr.screenshot("s1", target="view", name=".gui.main.x")
            check("hardcopy 失败 → SCREENSHOT_FAILED",
                  out_fail.get("ok") is False
                  and out_fail.get("code") == "SCREENSHOT_FAILED",
                  str(out_fail.get("code")))

            def cmd_ok_writes_pdf(text, port, host="localhost", timeout_s=60,
                                  hook=None, hook_interval_s=2.0):
                import re as _re
                m = _re.search(r'file_name = "([^"]+)"', text)
                (Path(str(m.group(1)) + ".png")).write_bytes(b"%PDF-1.7 fake")
                return {"ok": True, "code": "CMD_OK"}

            session_mod.bridge.send_cmd = cmd_ok_writes_pdf
            out_bad = mgr.screenshot("s1", target="view", name=".gui.main.iso")
            check("回执成功但产物是 PDF → SCREENSHOT_INVALID_ARTIFACT",
                  out_bad.get("ok") is False
                  and out_bad.get("code") == "SCREENSHOT_INVALID_ARTIFACT",
                  f"code={out_bad.get('code')} msg={out_bad.get('message')}")

            check("format 非法 → BAD_FORMAT",
                  mgr.screenshot("s1", target="view", fmt="gif").get("code")
                  == "BAD_FORMAT")
            check("target 非法 → BAD_TARGET",
                  mgr.screenshot("s1", target="screen").get("code")
                  == "BAD_TARGET")
    finally:
        session_mod.bridge.send_cmd = old_inline


def test_dialog_route() -> None:
    print("\n== dialog 路线（PrintWindow）==")
    old_titles = session_mod._window_titles
    old_suspects = session_mod._dialog_suspects
    old_capture = shot_mod.capture_window
    try:
        with tempfile.TemporaryDirectory() as tmp:
            mgr, _msg, ws = make_mgr(tmp)

            def fake_titles(pid):
                return [
                    {"hwnd": 111, "title": "Adams View Adams 2024.1 ",
                     "rect": [0, 0, 800, 600]},
                    {"hwnd": 4242, "title": "Question", "rect": [10, 10, 400, 200]},
                ]

            def fake_suspects(windows):
                return [w for w in windows if w["title"] == "Question"]

            def capture_fake(hwnd):
                if hwnd != 4242:
                    return None
                return 4, 2, bytes(range(4 * 2 * 4))

            session_mod._window_titles = fake_titles
            session_mod._dialog_suspects = fake_suspects
            shot_mod.capture_window = capture_fake

            out = mgr.screenshot("s1", target="dialog")
            check("dialog 自动选中 → ok + printwindow + title/rect/hwnd",
                  out.get("ok") is True and out.get("method") == "printwindow"
                  and out.get("title") == "Question"
                  and out.get("rect") == [10, 10, 400, 200]
                  and out.get("hwnd") == 4242,
                  f"code={out.get('code')} title={out.get('title')}")
            check("dialog PNG 可解且尺寸正确",
                  png_size(base64.b64decode(out["image_base64"])) == (4, 2))

            out2 = mgr.screenshot("s1", target="dialog", hwnd=999)
            check("显式 hwnd 不在清单 → NO_DIALOG",
                  out2.get("ok") is False and out2.get("code") == "NO_DIALOG",
                  str(out2.get("code")))

            out3 = mgr.screenshot("s1", target="dialog", hwnd=4242)
            check("显式 hwnd 命中 → 抓取该窗口",
                  out3.get("ok") is True and out3.get("hwnd") == 4242)

            def fake_titles_none(pid):
                return []

            def fake_suspects_none(windows):
                return []

            session_mod._window_titles = fake_titles_none
            session_mod._dialog_suspects = fake_suspects_none
            out4 = mgr.screenshot("s1", target="dialog")
            check("无任何窗口 → NO_DIALOG + 提示先 detect",
                  out4.get("ok") is False and out4.get("code") == "NO_DIALOG",
                  str(out4.get("code")))
    finally:
        session_mod._window_titles = old_titles
        session_mod._dialog_suspects = old_suspects
        shot_mod.capture_window = old_capture


def test_dialog_click_route() -> None:
    print("\n== dialog 坐标点击 ==")
    old_titles = session_mod._window_titles
    old_suspects = session_mod._dialog_suspects
    old_offset = session_mod.dialogctl.client_offset
    old_post = session_mod.dialogctl.post_click
    try:
        with tempfile.TemporaryDirectory() as tmp:
            mgr, _msg, ws = make_mgr(tmp)
            state = {"open": True}
            clicks = []

            def fake_titles(pid):
                if state["open"]:
                    return [{"hwnd": 4242, "title": "Question",
                             "rect": [10, 10, 400, 200]}]
                return []

            def fake_suspects(windows):
                return [w for w in windows if w["title"] == "Question"]

            def fake_offset(hwnd):
                return (8, 30)

            def fake_post(hwnd, cx, cy):
                clicks.append((hwnd, cx, cy))
                state["open"] = False  # 点击后窗口关闭
                return True

            session_mod._window_titles = fake_titles
            session_mod._dialog_suspects = fake_suspects
            session_mod.dialogctl.client_offset = fake_offset
            session_mod.dialogctl.post_click = fake_post

            out = mgr.dialog_click("s1", x=100, y=80)
            check("点击投递成功 + 坐标换算正确",
                  out.get("ok") is True
                  and clicks == [(4242, 92, 50)]  # 100-8, 80-30
                  and out.get("clicked_at_window_coords") == [100, 80]
                  and out.get("clicked_at_client_coords") == [92, 50],
                  f"clicks={clicks} out={out.get('clicked_at_client_coords')}")
            check("点击后窗口状态已刷新（弹窗已关）",
                  out.get("dialog_state_after") == {"has_dialogs": False,
                                                    "dialog_windows": []},
                  str(out.get("dialog_state_after")))

            check("缺 x/y → BAD_CLICK_POINT",
                  mgr.dialog_click("s1").get("code") == "BAD_CLICK_POINT")

            state["open"] = False
            out_stale = mgr.dialog_click("s1", x=10, y=10, hwnd=4242)
            check("hwnd 已不在清单 → NO_DIALOG（窗口消失保护）",
                  out_stale.get("ok") is False
                  and out_stale.get("code") == "NO_DIALOG",
                  str(out_stale.get("code")))

            state["open"] = True

            def fake_post_fail(hwnd, cx, cy):
                return False
            session_mod.dialogctl.post_click = fake_post_fail
            out_fail = mgr.dialog_click("s1", x=10, y=10)
            check("投递失败 → CLICK_NOT_POSTED",
                  out_fail.get("ok") is False
                  and out_fail.get("code") == "CLICK_NOT_POSTED",
                  str(out_fail.get("code")))
    finally:
        session_mod._window_titles = old_titles
        session_mod._dialog_suspects = old_suspects
        session_mod.dialogctl.client_offset = old_offset
        session_mod.dialogctl.post_click = old_post


def test_dialog_type_route() -> None:
    print("\n== dialog 文本输入 ==")
    old_titles = session_mod._window_titles
    old_suspects = session_mod._dialog_suspects
    old_post = session_mod.dialogctl.post_text
    old_shot = session_mod.SessionManager._screenshot_dialog
    old_click = session_mod.SessionManager.dialog_click
    old_focus = session_mod.dialogctl.focus_window
    try:
        with tempfile.TemporaryDirectory() as tmp:
            mgr, _msg, ws = make_mgr(tmp)
            typed = []
            focused = []

            def fake_focus(hwnd):
                focused.append(hwnd)
                return True

            session_mod.dialogctl.focus_window = fake_focus

            def fake_titles(pid):
                return [{"hwnd": 4242, "title": "Enter text",
                         "rect": [10, 10, 400, 200]}]

            def fake_suspects(windows):
                return [w for w in windows if w["title"] == "Enter text"]

            def fake_post(hwnd, text, clear_chars=0):
                typed.append((hwnd, text, clear_chars))
                return len(text) + clear_chars

            session_mod._window_titles = fake_titles
            session_mod._dialog_suspects = fake_suspects
            session_mod.dialogctl.post_text = fake_post

            # 不带点击：直接向焦点输入
            out = mgr.dialog_type("s1", text="hello 123")
            check("直接输入 → ok + 投递参数正确",
                  out.get("ok") is True and typed == [(4242, "hello 123", 0)]
                  and out.get("char_messages_posted") == 9
                  and out.get("focus_set") is True,
                  f"typed={typed} out={out.get('char_messages_posted')}")

            # 带点击焦点 + 退格 + 截图验证
            def fake_click(self, sid, hwnd=None, x=None, y=None):
                return {"ok": True, "hwnd": 4242,
                        "clicked_at_window_coords": [x, y]}

            session_mod.SessionManager.dialog_click = fake_click
            fake_png = shot_mod.to_png(b"\x11\x22\x33\xff" * 4, 2, 2)

            def fake_shot(self, session, out_dir, hwnd):
                return {"ok": True, "width": 2, "height": 2, "bytes": len(fake_png),
                        "path": str(out_dir / "x.png"),
                        "image_base64": base64.b64encode(fake_png).decode()}

            session_mod.SessionManager._screenshot_dialog = fake_shot
            out2 = mgr.dialog_type("s1", text="新值", x=100, y=50,
                                   clear_chars=3, capture_after=True)
            check("点框+退格+输入+截图验证全链路",
                  out2.get("ok") is True
                  and typed[-1] == (4242, "新值", 3)
                  and out2.get("focused_by_click") is True
                  and out2.get("clicked_at_window_coords") == [100, 50]
                  and out2.get("capture_after", {}).get("width") == 2
                  and "image_base64" in out2.get("capture_after", {}),
                  f"typed={typed[-1]} cap={list((out2.get('capture_after') or {}).keys())}")

            check("text 为空 → EMPTY_INPUT",
                  mgr.dialog_type("s1", text="").get("code") == "EMPTY_INPUT")
            check("x 无 y → BAD_CLICK_POINT",
                  mgr.dialog_type("s1", text="x", x=10).get("code")
                  == "BAD_CLICK_POINT")

            def fake_post_fail(hwnd, text, clear_chars=0):
                return 0
            session_mod.dialogctl.post_text = fake_post_fail
            out_fail = mgr.dialog_type("s1", text="abc")
            check("投递失败 → CLICK_NOT_POSTED",
                  out_fail.get("ok") is False
                  and out_fail.get("code") == "CLICK_NOT_POSTED",
                  str(out_fail.get("code")))
    finally:
        session_mod._window_titles = old_titles
        session_mod._dialog_suspects = old_suspects
        session_mod.dialogctl.post_text = old_post
        session_mod.SessionManager._screenshot_dialog = old_shot
        session_mod.SessionManager.dialog_click = old_click
        session_mod.dialogctl.focus_window = old_focus


def test_dialog_inspect_route() -> None:
    print("\n== 对话框结构导出（专用路线） ==")
    old_runpy = session_mod.SessionManager.run_python
    try:
        with tempfile.TemporaryDirectory() as tmp:
            mgr, _msg, ws = make_mgr(tmp)

            def fake_runpy(self, sid, code, timeout_s=300.0):
                assert "graphic_interface_dialog_box" in code
                assert "list_info entity" in code
                return {"ok": True, "stdout": json.dumps(
                    {"dialogs": [{"name": ".gui.type_test", "title": "Type Test"}],
                     "dialog": {"name": ".gui.type_test",
                                "controls": [{"name": ".gui.type_test.f_in",
                                              "type": "Graphic_Interface_Field",
                                              "label": "OLD TEXT"}]}})}

            session_mod.SessionManager.run_python = fake_runpy
            out = mgr.dialog_inspect("s1", name=".gui.type_test")
            check("导出成功 → 结构透传",
                  out.get("ok") is True
                  and out["dialog"]["controls"][0]["name"].endswith("f_in"),
                  str(out)[:150])

            def fake_runpy_fail(self, sid, code, timeout_s=300.0):
                return {"ok": False, "code": "PY_FAILED", "error": "boom"}

            session_mod.SessionManager.run_python = fake_runpy_fail
            out_fail = mgr.dialog_inspect("s1")
            check("脚本失败 → PY_FAILED 透传",
                  out_fail.get("ok") is False
                  and out_fail.get("code") == "PY_FAILED",
                  str(out_fail.get("code")))

            def fake_runpy_garbage(self, sid, code, timeout_s=300.0):
                return {"ok": True, "stdout": "not json at all"}

            session_mod.SessionManager.run_python = fake_runpy_garbage
            out_bad = mgr.dialog_inspect("s1")
            check("stdout 不可解析 → PY_NO_RESULT",
                  out_bad.get("ok") is False
                  and out_bad.get("code") == "PY_NO_RESULT",
                  str(out_bad.get("code")))
    finally:
        session_mod.SessionManager.run_python = old_runpy


def test_dialog_call_pattern() -> None:
    print("\n== 弹窗调用识别模式（DIALOG_CALL_RE） ==")
    import re as _re
    cases = {
        "alert(\"info\")": True,                       # 宏内命令形式
        "ALERT(\"Question\", \"t\", \"Yes\", \"No\", \"\", 2)": True,   # 函数
        "ALERT2(var, type)": True,                     # 数字后缀
        "ALERT3(var, type, b1, b2, b3, choice)": True,
        "ac_alert(\"x\")": True,                       # Car 特有 *._alert 族
        "ac_file_alert($caller.filename, 1, 2, 3)": True,
        "FILE_ALERT(name)": True,
        "interface dialog display dialog=.gui.x": True,  # dbox 弹窗
        "alert_me_not(foo)": False,                    # 不误报：无 () 紧跟/无 _alert 后缀
        "ALERTBOX(y)": False,
        "warning(\"not a dialog\")": False,
    }
    ok = True
    for text, expect in cases.items():
        got = server.DIALOG_CALL_RE.search(text) is not None
        if got != expect:
            ok = False
            print(f"  MISMATCH: {text!r} expect={expect} got={got}")
    check("弹窗调用族全命中、非弹窗调用不误报", ok, "")


def test_tool_registered() -> None:
    print("\n== 工具注册 ==")
    tools = [t.name for t in server.mcp._tool_manager.list_tools()]
    check("adams_screenshot 已注册", "adams_screenshot" in tools, str(len(tools)))
    check("adams_dialog_click 已注册", "adams_dialog_click" in tools, str(len(tools)))
    check("adams_dialog_type 已注册", "adams_dialog_type" in tools, str(len(tools)))
    check("adams_dialog_inspect 已注册", "adams_dialog_inspect" in tools, str(len(tools)))
    ann = server.TOOL_ANNOTATIONS.get("adams_screenshot")
    check("screenshot annotations 只读",
          ann is not None and ann.get("read_only_hint") is True, str(ann))
    ann2 = server.TOOL_ANNOTATIONS.get("adams_dialog_click")
    check("dialog_click 标注可动作",
          ann2 is not None and ann2.get("read_only_hint") is False, str(ann2))
    ann3 = server.TOOL_ANNOTATIONS.get("adams_dialog_type")
    check("dialog_type 标注可动作",
          ann3 is not None and ann3.get("read_only_hint") is False, str(ann3))


def main() -> int:
    test_png_roundtrip()
    test_validate_artifact()
    test_engine_route()
    test_dialog_route()
    test_dialog_click_route()
    test_dialog_type_route()
    test_dialog_inspect_route()
    test_dialog_call_pattern()
    test_tool_registered()
    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
