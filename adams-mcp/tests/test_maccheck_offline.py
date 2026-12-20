#!/usr/bin/env python3
"""maccheck 的离线测试：不需要 Adams、不占 license。

两条硬标准（与 cmdcheck 同哲学）：
  1. 官方 KB8014517 的两版宏文件（注释头版 + 内联版）必须零 error；
  2. 人为注入的错误必须被逐条抓住，且级别符合约定
     （文本/词典自证 = error，依赖知识 = warning）。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_maccheck_offline.py
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import kbload  # noqa: E402
import maccheck  # noqa: E402

# 与原生命令同路径/前缀扩展的判断依赖命令词表；CI（无 Adams）缺词表时
# 这两项 SKIP，其余（宏文件解析类）照常跑。
KB_MISSING = kbload.kb_missing()

# 金标准：仓库内嵌样例（缺失即失败，不允许静默跳过）。
GOLDEN_HEADER = HERE / "fixtures" / "macro_header.cmd"
GOLDEN_INLINE = HERE / "fixtures" / "macro_inline.cmd"
# 官方 KB8014517 原始文件（可选附加检查）：本机有该目录时额外跑一遍。
KB_DIR = Path(r"E:\新建文件夹\Training\training_project\macro\KB8014517")

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def issues_of(text: str) -> list[dict]:
    return maccheck.validate_macro(text)["issues"]


def codes(text: str) -> list[str]:
    return [i["code"] for i in issues_of(text)]


def main() -> int:
    print("== 1. 金标准：仓库内嵌两版宏文件必须零 issue ==")
    for label, path in (("注释头定义版", GOLDEN_HEADER), ("内联定义版", GOLDEN_INLINE)):
        if not path.is_file():
            check(f"金标准文件存在（{label}）", False, f"缺少 {path}")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        res = maccheck.validate_macro(text)
        check(f"{label}零 issue（事实 136 正文扫描）", res["clean"] is True,
              f"errors={res['errors']} warnings={res['warnings']} "
              f"{[(i['code'], i['message'][:40]) for i in res['issues'][:4]]}")

    # 官方 KB8014517 原始文件（可选附加检查）：本机有该目录时额外跑一遍
    kb_header = KB_DIR / "KB8014517 - cylinder_mac.cmd"
    kb_inline = KB_DIR / "KB8014517 - cylinder_mac_alternative.cmd"
    if kb_header.is_file():
        text = kb_header.read_text(encoding="utf-8", errors="replace")
        res = maccheck.validate_macro(text)
        check("官方 KB 注释头版（可选）零 error", res["ok"] is True,
              f"errors={res['errors']} warnings={res['warnings']}")
    if kb_inline.is_file():
        text = kb_inline.read_text(encoding="utf-8", errors="replace")
        res = maccheck.validate_macro(text)
        check("官方 KB 内联版（可选）零 error", res["ok"] is True,
              f"errors={res['errors']} warnings={res['warnings']}")

    print("\n== 2. 文本/词典自证的 error ==")
    check("没有 USER_ENTERED_COMMAND", "NO_USER_COMMAND" in codes("var set var=x int=1\n"))
    if KB_MISSING:
        print("SKIP  与原生命令同路径 → NATIVE_COMMAND_CLASH（知识库未生成）")
    else:
        check("与原生命令同路径 → NATIVE_COMMAND_CLASH（事实 122，手册例子 marker create）",
              "NATIVE_COMMAND_CLASH" in codes(
                  "!USER_ENTERED_COMMAND marker create\n!$x:t=real:d=1\n!END_OF_PARAMETERS\n"))
    check("参数定义行无法解析 → BAD_PARAM_DEF（事实 129）",
          "BAD_PARAM_DEF" in codes(
              "!USER_ENTERED_COMMAND my cmd\n!$1P:t=real\n!END_OF_PARAMETERS\n"))

    print("\n== 3. 依赖知识的 warning ==")
    got = issues_of(
        "!USER_ENTERED_COMMAND my cmd\n"
        "!$mode:t=list(a,b):c=1:d=a\n"
        "!$weird:t=real:zz=9:d=1\n"
        "!$n:t=real:c=1,2,3\n"
        "!$req:t=string:c=1\n"
        "!$color:t=string:gt=0:d=red\n"
        "!END_OF_PARAMETERS\n"
    )
    by_code = {i["code"]: i for i in got}
    check("未知限定词 → UNKNOWN_QUALIFIER", "UNKNOWN_QUALIFIER" in by_code,
          str(sorted(by_code)))
    check("count 格式非法 → BAD_COUNT（事实 131）", "BAD_COUNT" in by_code,
          str(sorted(by_code)))
    check("无默认值 → REQUIRED_PARAM（事实 132）",
          "REQUIRED_PARAM" in by_code and by_code["REQUIRED_PARAM"]["severity"] == "warning",
          str(by_code.get("REQUIRED_PARAM")))
    check("非数值类型用范围 → RANGE_ON_NONNUMERIC（事实 130）",
          "RANGE_ON_NONNUMERIC" in by_code, str(sorted(by_code)))
    check("全部判级正确（error 类都不出现）",
          all(i["severity"] == "warning" for i in got), str([i["severity"] for i in got]))

    got = issues_of(
        "!USER_ENTERED_COMMAND my create special\n!$x:t=real:d=1\n!END_OF_PARAMETERS\n")
    check("合法新命令零 issue", got == [], str(got[:2]))

    print("\n== 4. 扩展原生命令（事实 128：合法，仅提示） ==")
    if KB_MISSING:
        print("SKIP  前缀扩展原生命令 → EXTENDS_NATIVE warning（知识库未生成）")
    else:
        got = issues_of(
            "!USER_ENTERED_COMMAND part create my_special\n!$x:t=real:d=1\n!END_OF_PARAMETERS\n")
        check("前缀扩展原生命令 → EXTENDS_NATIVE warning，且不是 error",
              any(i["code"] == "EXTENDS_NATIVE" and i["severity"] == "warning" for i in got)
              and not any(i["severity"] == "error" for i in got),
              str([(i["code"], i["severity"]) for i in got]))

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
