#!/usr/bin/env python3
"""用户层（user_cmds.json）的离线测试：不需要 Adams、不占 license。

覆盖三件事：
  1. kbload 合并：patch 叠加 / 用户命令追加 / 冲突跳过（事实 122）；
  2. importer 端到端：假 dump → 生成 commands 段，patch 段原样保留；
  3. 校验器集成：注册后的命令不再报 UNKNOWN_COMMAND，枚举越界只判 warning。

跑法：
    .venv\\Scripts\\python.exe tests\\test_user_layer_offline.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import cmdcheck  # noqa: E402
import kbload  # noqa: E402

PY = sys.executable
IMPORT_TOOL = ROOT / "tools" / "import_user_macros.py"

# 模拟 list_info macro 导出格式（事实 102：Object Name / User Command / 参数注释）。
# mode 参数带 :c=1（事实 126）：不认它时 :d=fast 会被吞掉，这里兼作回归。
FAKE_DUMP = """\
  Object Name     : mac_my_special

    User Command  : my special analysis
      ! $mode:t=list(fast,full):c=1:d=fast
      ! $factor:t=real:d=1.0

  Object Name     : mac_my_other

    User Command  : my other cmd
      ! $x:t=real

"""

# 模拟用户宏源文件（事实 125~127：USER_ENTERED_COMMAND / HELP_STRING / :c= / END_OF_PARAMETERS）。
# ns 参数限定词乱序（事实 130：任意顺序），旧顺序正则会丢 :d= 默认值——兼作回归。
FAKE_MACRO_FILE = """\
!USER_ENTERED_COMMAND jac demo create
!HELP_STRING: 演示宏。
!$name:t=string:c=1:d=jac
!$mode:t=list(fast,full):c=1:d=fast
!$mount:t=part:c=1,0:d=(none)
!$ns:t=integer:ge=3:le=8:d=3
!END_OF_PARAMETERS
var set var=$_self.x int=1
"""

FAKE_PLAIN_FILE = """\
var set var=$_self.x int=1
"""

# 内联定义版（事实 136：参数定义写在命令正文的首次出现处，头部注释被删）
FAKE_MACRO_FILE_ALT = """\
!USER_ENTERED_COMMAND cyl create
! deleted
! deleted
part create rigid_body name_and_position part_name=.MODEL.PART
geometry create shape cylinder &
    cylinder_name=.MODEL.PART.CYLINDER &
    length=$cyl_length:t=real:u=(200.0mm) &
    radius=$cyl_radius:t=real:u=(50.0mm) &
    angle=360.0d &
    center_marker=.MODEL.PART.MARKER_1
"""

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def write(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="user_layer_") as tmp:
        tmpd = Path(tmp)

        # ---- 1. kbload 合并 ----
        kb = tmpd / "kb.json"
        write(kb, {"commands": [
            {"keywords": ["native", "one"], "params": [
                {"name": "p1", "kind": "unknown"}]},
        ]})
        user = tmpd / "user.json"
        write(user, {
            "patch": [{"command": "native one",
                       "params": {"p1": {"kind": "bool", "options": ["yes", "no"]}}}],
            "commands": [
                {"keywords": ["my", "new", "cmd"], "params": [],
                 "source": {"kind": "user"}},
                {"keywords": ["native", "one"], "params": [],
                 "source": {"kind": "user"}},  # 事实 122：不可能，应被跳过
            ],
        })

        records = kbload.merged_commands(kb_path=kb, user_path=user)
        by = {" ".join(r["keywords"]): r for r in records}
        check("patch 覆盖了原生参数类型",
              by["native one"]["params"][0]["kind"] == "bool"
              and by["native one"]["params"][0].get("options") == ["yes", "no"],
              str(by["native one"]["params"]))
        check("用户命令被追加", "my new cmd" in by, str(sorted(by)))
        check("与原生命令冲突的用户条目被跳过（原生优先）",
              by["native one"].get("source", {}).get("kind") != "user"
              and "my new cmd" in by,
              str(by["native one"].get("source")))

        user_bad = tmpd / "user_bad.json"
        write(user_bad, {"patch": [{"command": "no such command",
                                    "params": {"x": {"kind": "real"}}}],
                         "commands": []})
        records2 = kbload.merged_commands(kb_path=kb, user_path=user_bad)
        check("patch 指向不存在的命令时静默跳过（不崩、不加）",
              len(records2) == 1, str(len(records2)))

        # ---- 2. importer 端到端（假 dump） ----
        dump = tmpd / "macros_fake.txt"
        dump.write_text(FAKE_DUMP, encoding="utf-8")
        out_user = tmpd / "out_user.json"
        write(out_user, {"patch": [{"command": "native one",
                                    "params": {"p1": {"kind": "real"}}}],
                         "commands": []})

        proc = subprocess.run(
            [PY, str(IMPORT_TOOL), "--dump", str(dump),
             "--macro", "mac_my_special", "--user-cmds", str(out_user)],
            capture_output=True, text=True, timeout=60,
        )
        check("importer 退出码 0", proc.returncode == 0, proc.stderr[-300:])

        got = json.loads(out_user.read_text(encoding="utf-8"))
        cmds = {" ".join(c["keywords"]): c for c in got.get("commands", [])}
        check("用户宏生成了条目", "my special analysis" in cmds, str(sorted(cmds)))
        if "my special analysis" in cmds:
            entry = cmds["my special analysis"]
            params = {p["name"]: p for p in entry["params"]}
            check("参数定义被解析（enum+options / real）",
                  params.get("mode", {}).get("kind") == "enum"
                  and params["mode"].get("options") == ["fast", "full"]
                  and params.get("factor", {}).get("kind") == "real",
                  str(entry["params"]))
            check("参数标 options_source=user（warning 级）",
                  all(p.get("options_source") == "user" for p in entry["params"]),
                  str([p.get("options_source") for p in entry["params"]]))
            check("溯源齐全（kind=user / macros / sha256）",
                  entry["source"].get("kind") == "user"
                  and entry["source"].get("sha256")
                  and entry.get("macros") == ["mac_my_special"],
                  str(entry["source"]))
        check("patch 段原样保留", got.get("patch") and got["patch"][0]["command"] == "native one",
              str(got.get("patch")))

        # ---- 3. 校验器集成：注册后不再误报，枚举越界只 warning ----
        kb2 = cmdcheck.Knowledge.from_records(
            kbload.merged_commands(kb_path=kb, user_path=out_user))
        checker = cmdcheck.Checker(kb2)
        issues = checker.check_text("my special analysis mode=fast\n")
        check("注册后的命令不再报 UNKNOWN_COMMAND",
              not any(i.code == "UNKNOWN_COMMAND" for i in issues),
              str([i.code for i in issues]))
        issues = checker.check_text("my special analysis mode=slow\n")
        bad = [i for i in issues if i.code == "BAD_OPTION"]
        check("用户枚举越界只判 warning（信任阶梯最低位）",
              bool(bad) and all(i.severity == "warning" for i in bad),
              str([(i.code, i.severity) for i in issues]))

        # ---- 3.5 importer --file（宏源文件直读，事实 125~127） ----
        macro_file = tmpd / "mac_demo_cre.cmd"
        macro_file.write_text(FAKE_MACRO_FILE, encoding="utf-8")
        plain_file = tmpd / "not_a_macro.cmd"
        plain_file.write_text(FAKE_PLAIN_FILE, encoding="utf-8")

        out2 = tmpd / "out_user2.json"
        write(out2, {"patch": [], "commands": []})
        proc = subprocess.run(
            [PY, str(IMPORT_TOOL), "--file", str(macro_file),
             "--file", str(plain_file), "--user-cmds", str(out2)],
            capture_output=True, text=True, timeout=60,
        )
        got2 = json.loads(out2.read_text(encoding="utf-8"))
        cmds2 = {" ".join(c["keywords"]): c for c in got2.get("commands", [])}
        check("宏源文件导入成功（非宏文件被跳过）",
              proc.returncode == 0 and list(cmds2) == ["jac demo create"],
              f"rc={proc.returncode} cmds={sorted(cmds2)} err={proc.stderr[-200:]}")
        if "jac demo create" in cmds2:
            entry = cmds2["jac demo create"]
            params = {p["name"]: p for p in entry["params"]}
            check(":c= 被容忍且默认值保留（事实 126）",
                  params.get("mode", {}).get("default") == "fast"
                  and params.get("name", {}).get("default") == "jac",
                  str(entry["params"]))
            check(":c=1,0 与 :d=(none) 正确解析（part→object）",
                  params.get("mount", {}).get("kind") == "object"
                  and params["mount"].get("default") == "(none)",
                  str(params.get("mount")))
            check("HELP_STRING 被记录",
                  entry.get("help") == "演示宏。", str(entry.get("help")))
            check("乱序限定词不丢默认值，range 被存档（事实 130）",
                  params.get("ns", {}).get("default") == "3"
                  and params["ns"].get("range") == {"ge": "3", "le": "8"},
                  str(params.get("ns")))

        # ---- 3.6 内联定义版宏文件（事实 136：正文扫描兜底） ----
        alt_file = tmpd / "cyl_alt.cmd"
        alt_file.write_text(FAKE_MACRO_FILE_ALT, encoding="utf-8")
        out3 = tmpd / "out_user3.json"
        write(out3, {"patch": [], "commands": []})
        proc = subprocess.run(
            [PY, str(IMPORT_TOOL), "--file", str(alt_file), "--user-cmds", str(out3)],
            capture_output=True, text=True, timeout=60,
        )
        got3 = json.loads(out3.read_text(encoding="utf-8"))
        entry3 = (got3.get("commands") or [{}])[0]
        params3 = {p["name"]: p for p in entry3.get("params", [])}
        check("内联定义被正文扫描捕获（事实 136）",
              proc.returncode == 0
              and " ".join(entry3.get("keywords", [])) == "cyl create"
              and params3.get("cyl_length", {}).get("kind") == "real"
              and params3.get("cyl_radius", {}).get("kind") == "real",
              f"rc={proc.returncode} params={list(params3)}")

        # ---- 4. --remove ----
        proc = subprocess.run(
            [PY, str(IMPORT_TOOL), "--remove", "my special analysis",
             "--user-cmds", str(out_user)],
            capture_output=True, text=True, timeout=60,
        )
        got = json.loads(out_user.read_text(encoding="utf-8"))
        check("--remove 删除条目", proc.returncode == 0 and got.get("commands") == [],
              str(got.get("commands")))

    print()
    if failures:
        print(f"失败 {len(failures)} 项: {failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
