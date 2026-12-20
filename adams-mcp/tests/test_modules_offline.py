#!/usr/bin/env python3
"""模块登记表的离线验证：不起 Adams、不占 license。

验的是"启动一个产品需要知道什么"这件事本身：
  1. 模块名与别名能被解析（含大小写、首尾空格）；
  2. 未登记的模块**在启动进程之前**就报错，而不是先花一份 license 再超时；
  3. 每个产品的启动脚本名不同（View 是 aviewAS.cmd，Car 是 acarAS.cmd）；
  4. 启动命令行形状与厂商快捷方式一致：mdi.bat <product> ru-st i [model]。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_modules_offline.py
"""

from __future__ import annotations

import sys
import os
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import modules  # noqa: E402
import session as session_mod  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def main() -> int:
    print("== 1. 名字解析 ==")
    for given, expect_key, expect_product in [
        ("view", "view", "aview"),
        ("aview", "view", "aview"),
        ("car", "car", "acar"),
        ("acar", "car", "acar"),
        ("CAR", "car", "acar"),
        ("  Car  ", "car", "acar"),
        ("view", "view", "aview"),
    ]:
        try:
            mod = modules.resolve(given)
            check(f"resolve({given!r})", (mod.key, mod.product) == (expect_key, expect_product),
                  f"→ {mod.key}/{mod.product}")
        except Exception as exc:  # noqa: BLE001
            check(f"resolve({given!r})", False, f"{type(exc).__name__}: {exc}")

    print("\n== 2. 未登记模块：必须在启动进程前失败 ==")
    try:
        modules.resolve("ppt")
        check("未知模块抛 UnknownModule", False, "居然解析成功了")
    except modules.UnknownModule as exc:
        check("未知模块抛 UnknownModule", True, str(exc)[:100])
        check("错误信息列出已支持模块",
              "view" in exc.known and "car" in exc.known, str(exc.known))

    with tempfile.TemporaryDirectory() as tmp:
        manager = session_mod.SessionManager(runs_dir=Path(tmp) / "runs", max_sessions=1)
        try:
            manager.open(module="ppt", spawn=False)
            check("open 拒绝未登记模块", False, "居然打开了")
        except session_mod.SessionError as exc:
            check("open 拒绝未登记模块", exc.code == "MODULE_NOT_SUPPORTED",
                  f"code={exc.code} supported={exc.extra.get('supported')}")
            check("拒绝时不碰端口/进程", not exc.extra.get("port"), str(exc.extra)[:120])

    print("\n== 3. 启动脚本名按产品走 ==")
    view, car = modules.resolve("view"), modules.resolve("car")
    check("View 写 aviewAS.cmd", view.startup == ("aviewAS.cmd",), str(view.startup))
    check("Car 写 acarAS.cmd", car.startup == ("acarAS.cmd",), str(car.startup))
    check("两者不重名", set(view.startup).isdisjoint(car.startup))
    check("启动内容一致", modules.STARTUP_LINES.strip() == "command_server start",
          modules.STARTUP_LINES.strip())

    print("\n== 4. 启动命令行 ==")
    mdi = os.environ.get("ADAMS_MDI") or r"C:\\Adams\\2024_1\\common\\mdi.bat"
    check("View 命令行",
          session_mod.launch_argv(mdi, "view")
          == ["cmd.exe", "/c", mdi, "aview", "ru-st", "i"],
          str(session_mod.launch_argv(mdi, "view")))
    check("Car 命令行",
          session_mod.launch_argv(mdi, "car")
          == ["cmd.exe", "/c", mdi, "acar", "ru-st", "i"],
          str(session_mod.launch_argv(mdi, "car")))
    check("别名与 key 生成同一条命令",
          session_mod.launch_argv(mdi, "acar") == session_mod.launch_argv(mdi, "car"))
    check("model 作为位置参数追加（View）",
          session_mod.launch_argv(mdi, "view", model=r"D:\x\a.bin")[-1] == r"D:\x\a.bin",
          str(session_mod.launch_argv(mdi, "view", model=r"D:\x\a.bin")[-2:]))
    check("接受 Module 对象",
          session_mod.launch_argv(mdi, car) == session_mod.launch_argv(mdi, "car"))

    print("\n== 5. Car 的模型命令（不是位置参数） ==")
    asy = "mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy"
    tpl = "mdids://acar_shared/templates.tbl/_trailing_arm.tpl"
    expect_asy = (
        f'acar files assembly open assembly_name="{asy}" variant=default open_all=no'
    )
    expect_tpl = f'acar files template open template_name="{tpl}"'
    check("装配 → acar files assembly open",
          modules.car_model_command(asy) == expect_asy,
          modules.car_model_command(asy))
    check("模板 → acar files template open",
          modules.car_model_command(tpl, "template") == expect_tpl,
          modules.car_model_command(tpl, "template"))
    check("后缀大小写不敏感",
          modules.car_model_command(asy.upper()) ==
          expect_asy.replace(asy, asy.upper()))
    try:
        modules.car_model_command(r"D:\x\model.bin")
        check("不认识的模型类型被拒", False, "居然接受了")
    except modules.UnknownModelKind as exc:
        check("不认识的模型类型被拒", ".asy" in exc.supported, str(exc)[:90])

    check("car 标记为按命令开模型", modules.resolve("car").describe()["model_by_command"] is True)
    check("view 仍按位置参数", modules.resolve("view").describe()["model_by_command"] is False)
    check("Car 命令行里不再出现模型",
          all("MDI_Demo" not in a for a in session_mod.launch_argv(mdi, "car", model=asy)),
          str(session_mod.launch_argv(mdi, "car", model=asy)))
    check("View 命令行仍带模型",
          session_mod.launch_argv(mdi, "view", model=r"D:\x\a.bin")[-1] == r"D:\x\a.bin")
    view_with_model = session_mod.launch_argv(mdi, "view", model=r"D:\x\a.bin")
    check("带模型必须切到 f 模式（手册 command_line.html）",
          view_with_model[3:6] == ["aview", "ru-st", "f"],
          str(view_with_model[3:]))
    check("不带文件时是 i 模式",
          session_mod.launch_argv(mdi, "view")[3:6] == ["aview", "ru-st", "i"])

    print("\n== 6. 界面模式（acar interface switch …） ==")
    check("默认模式是 standard", modules.resolve("car").default_mode == "standard")
    check("car 有 standard/template 两种",
          set(modules.resolve("car").modes) == {"standard", "template"},
          str(sorted(modules.resolve("car").modes)))
    check("模式名大小写不敏感",
          modules.resolve_mode(modules.resolve("car"), "  TEMPLATE ") == "template")
    try:
        modules.resolve_mode(modules.resolve("car"), "expert")
        check("不存在的模式被拒", False, "居然接受了")
    except modules.UnknownMode as exc:
        check("不存在的模式被拒", "standard" in exc.known, str(exc))

    standard_script = modules.resolve("car").startup_content("standard")
    template_script = modules.resolve("car").startup_content("template")
    Dismiss = "interface dialog_box undisplay dialog_box_name = .gui.new_session"
    check("standard 关启动页再起服务（事实 #171）",
          standard_script == Dismiss + "\ncommand_server start\n",
          repr(standard_script))
    check("template 先切界面、再关启动页、再起服务",
          template_script ==
          "acar interface switch template_builder\n" + Dismiss + "\ncommand_server start\n",
          repr(template_script))
    check("关启动页与切界面都在起服务之前（切界面不会带掉服务）",
          template_script.index("switch") < template_script.index("command_server")
          and template_script.index("undisplay") < template_script.index("command_server"),
          template_script.splitlines()[:3])

    try:
        modules.car_model_command(tpl, "standard")
        check("standard 下开 .tpl 被拒", False, "居然接受了")
    except modules.ModelModeMismatch as exc:
        check("standard 下开 .tpl 被拒", exc.required == "template", str(exc)[:80])

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        raise SystemExit(2)
