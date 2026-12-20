#!/usr/bin/env python3
"""cmdcheck 的离线测试：不需要 Adams、不占 license。

两条硬标准：
  1. 工作区里**跑通过**的 `MODEL_1.cmd` 必须零 error、零 warning——
     工具对真实正确脚本一句话都不该说。
  2. 人为注入的错误必须被逐条抓住，且级别符合约定
     （文本自证 = error，依赖词表 = warning）。

跑法：
    .\\.venv\\Scripts\\python.exe tests\\test_cmdcheck_offline.py
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import cmdcheck  # noqa: E402
import kbload  # noqa: E402

# 金标准：仓库内嵌样例（缺失即失败，不允许静默跳过——分享后别人机器上同样有效）。
GOLDEN = HERE / "fixtures" / "golden_script.cmd"
# 历史真实脚本（可选附加检查）：本机有这个文件时额外跑一遍。
EXTRA_GOLDEN = Path(r"E:\adams_mcp\MODEL_1.cmd")
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def issues_of(text: str) -> list[dict]:
    return cmdcheck.validate_text(text)["issues"]


def codes(text: str) -> list[str]:
    return [i["code"] for i in issues_of(text)]


def main() -> int:
    if kbload.kb_missing():
        # 本套件全部用例都是词表语义（金标准零 issue、拼错判 error 等）：
        # 无知识库时"校验"只剩文本自证，13 项全部失去意义。
        # CI（无 Adams）与新装环境跳过属正常；本机先按 README「3.3」生成。
        print("SKIP 全部（知识库未生成：knowledge/adams_cmd.json 不存在。")
        print("CI 无 Adams 属正常；本机开发先按 README「3.3 生成知识库」再跑。）")
        return 0
    kb = cmdcheck.Knowledge.load()
    print(f"knowledge: {len(kb.by_path)} 条命令\n")

    print("== 1. 金标准：仓库内嵌样例必须零问题 ==")
    if not GOLDEN.is_file():
        check("金标准文件存在", False, f"缺少 {GOLDEN}")
    else:
        text = GOLDEN.read_text(encoding="utf-8", errors="replace")
        res = cmdcheck.validate_text(text)
        check("golden_script.cmd 零 issue", res["clean"] is True,
              f"errors={res['errors']} warnings={res['warnings']}")
        for item in res["issues"][:5]:
            print(f"    L{item['line']} {item['code']} {item['message'][:70]}")
    if EXTRA_GOLDEN.is_file():
        text = EXTRA_GOLDEN.read_text(encoding="utf-8", errors="replace")
        res = cmdcheck.validate_text(text)
        check("外部真实脚本（可选）零 issue", res["clean"] is True,
              f"errors={res['errors']} warnings={res['warnings']}")
        for item in res["issues"][:5]:
            print(f"    L{item['line']} {item['code']} {item['message'][:70]}")

    print("\n== 2. 结构：注释与续行 ==")
    commented = """\
! 整行注释
marker create &          ! 续行 + 注释
   marker_name = m1 &
   location = 1, 2, 3
"""
    check("注释/续行不误报", codes(commented) == [], str(codes(commented)))

    print("\n== 3. 文本自证的结构错误 ==")
    check("if 没有 end", "UNCLOSED_BLOCK" in codes("if condition=(1 > 0)\nmarker create marker_name=m1\n"))
    check("孤立 end", "STRAY_END" in codes("end\n"))
    check("孤立 else", "STRAY_BRANCH" in codes("else\n"))
    check("重复参数", "DUPLICATE_PARAM" in codes("marker create marker_name=m1 marker_name=m2\n"))
    check("空值", "EMPTY_VALUE" in codes("marker create marker_name=\n"))
    check("字符串没闭合", "UNTERMINATED_STRING" in codes('marker create marker_name=m1 comments="abc\n'))
    check("括号不配平", "UNBALANCED_PAREN" in codes("marker create marker_name=m1 location=(1,2,3\n"))
    check("结尾悬空续行", "DANGLING_CONTINUATION" in codes("marker create &\n"))
    check("没有关键字", "NO_KEYWORD" in codes("= 3\n"))

    print("\n== 4. 命令识别 ==")
    typo = "part create rigid_body name_and_positon part_name=p1\n"
    got = issues_of(typo)
    check("拼错命令 → error", any(i["severity"] == "error" and i["code"] == "UNKNOWN_COMMAND"
                                  for i in got), str([i["code"] for i in got]))
    check("拼错命令给建议", any(i.get("suggestion") and "name_and_position" in i["suggestion"]
                                for i in got), str([i.get("suggestion") for i in got]))

    print("\n== 5. 参数名（词表不完整 → warning） ==")
    got = issues_of("part modify rigid_body mass_properties part_name=.M.p1 cm=.M.p1.m1\n")
    unk = [i for i in got if i["code"] == "UNKNOWN_PARAM"]
    check("未知参数是 warning", bool(unk) and all(i["severity"] == "warning" for i in unk),
          str([i["code"] for i in got]))
    check("未知参数给建议", any(i.get("suggestion") == "center_of_mass_marker" for i in unk),
          str([i.get("suggestion") for i in unk]))

    print("\n== 6. 取值域 ==")
    got = issues_of("simulation single_run transient type=dynamicx\n")
    check("手册内联枚举越界 → error",
          any(i["code"] == "BAD_OPTION" and i["severity"] == "error" for i in got),
          str([(i["code"], i["severity"]) for i in got]))

    got = issues_of("simulation single_run transient type=dyna\n")
    check("唯一缩写（dyna→DYNAMIC）不报", not any(i["code"] == "BAD_OPTION" for i in got),
          str([i["code"] for i in got]))

    got = issues_of("marker create marker_name=m1 location=1,2\n")
    check("location 分量不对 → warning",
          any(i["code"] == "TUPLE_ARITY" for i in got), str([i["code"] for i in got]))

    got = issues_of("marker create marker_name=m1 location=(eval(ip)),0,0\n")
    check("表达式值放行", codes("marker create marker_name=m1 location=(eval(ip)),0,0\n") == [],
          str(got))

    print("\n== 7. 缩写 ==")
    got = issues_of("mar cre mar=m1\n")
    check("缩写 → warning", any(i["code"] == "ABBREVIATED" and i["severity"] == "warning"
                                for i in got), str([i["code"] for i in got]))

    got = issues_of("p\n")
    check("歧义缩写 → AMBIGUOUS_ABBREVIATION（不瞎猜第一个）",
          any(i["code"] == "AMBIGUOUS_ABBREVIATION" for i in got),
          str([i["code"] for i in got]))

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
