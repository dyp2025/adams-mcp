# -*- coding: utf-8 -*-
"""In-session Car macro/API dump (run inside an Adams session).
在**活着的 Car 会话**里导出 msc.ADAMS.acar 中仅 .pyc 模块的 API。

背景:Car Python API 包里 utils / fmu_export 等模块只发布 .pyc(无源码),
独立解释器又导不进去(依赖 Adams 运行时)。本脚本在会话内跑,把这些模块的
公开函数/类的签名与 docstring 落盘,供 tools/extract_python_api.py 合并。

用法(二选一):
  1. 通过 MCP:adams_run_python 执行本文件内容;
  2. 在 Adams 的 Python 窗口里直接跑。

输出:%LOCALAPPDATA%\\adams-mcp\\car_api_dump.json(路径可改 OUTPUT 变量)。
"""
import inspect
import json
import os
import sys
from pathlib import Path

OUTPUT = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "adams-mcp" / "car_api_dump.json"
MODULES = [
    "msc.ADAMS.acar.utils",
    "msc.ADAMS.acar.fmu_export",
    "msc.ADAMS.acar.adams_car_api",
]


def _sig(obj):
    try:
        return str(inspect.signature(obj))
    except (TypeError, ValueError):
        return None


# Doxygen 帮助里记录的 Car 类:编译类(__module__ 为空)靠它兜底收录。
DOCUMENTED_CLASSES = {"Assembly", "CarModelBase", "Database", "Event", "EventSet",
                      "EventSetManager", "ExportFMU", "StandardInterfaceModel",
                      "Subsystem", "SubsystemBase", "Testrig"}


def _wanted(obj, name: str) -> bool:
    """收:__module__ 在 msc 下的对象,或文档类名单里的编译类。
    不收:View 侧 Adamspy 的再导出(utils.Adams,__module__ 为 Adams/Expression 等,
    这些已由 .pyi 存根收录),以及 stdlib/第三方。"""
    mod = str(getattr(obj, "__module__", "") or "")
    if mod.startswith("msc"):
        return True
    return inspect.isclass(obj) and name in DOCUMENTED_CLASSES


def _dump_module(mod_name: str) -> dict:
    mod = __import__(mod_name, fromlist=["*"])
    out = {}
    for name in dir(mod):
        if name.startswith("_"):
            continue
        try:
            obj = getattr(mod, name)
        except Exception:
            continue
        if inspect.isclass(obj) and _wanted(obj, name):
            rec = {"kind": "class", "signature": _sig(obj), "doc": inspect.getdoc(obj)}
            methods = {}
            # classmethod 经类访问是 bound method,必须同时收 isfunction 与 ismethod
            for mname, mobj in inspect.getmembers(obj, callable):
                if mname.startswith("_"):
                    continue
                if not (inspect.isfunction(mobj) or inspect.ismethod(mobj)):
                    continue
                # 文档类名单里的类:公开方法一律收(编译类的方法 module 可能落在
                # mdi.* 或为空);其余类只收 msc 前缀
                if name not in DOCUMENTED_CLASSES and not _wanted(mobj, mname):
                    continue
                methods[mname] = {"signature": _sig(mobj), "doc": inspect.getdoc(mobj)}
            if methods:
                rec["methods"] = methods
            out[name] = rec
        elif inspect.isfunction(obj) and _wanted(obj, name):
            out[name] = {"kind": "function", "signature": _sig(obj),
                         "doc": inspect.getdoc(obj)}
    return out


result = {}
errors = []
for m in MODULES:
    try:
        result[m] = _dump_module(m)
    except Exception as exc:  # 模块导不进去时如实记录,不中断整体
        errors.append(f"{m}: {type(exc).__name__}: {exc}")

payload = {
    "generated_by": "tools/dump_car_api_in_session.py",
    "note": "在活着的 Car 会话里运行;合并入口见 tools/extract_python_api.py --car-dump。"
            "已知差异:帮助页示例里的 backup_file 在本安装(2024_1)的 utils 中不存在,"
            "utils 仅导出 leaf_info 与 View 侧 Adamspy 的再导出(后者已由 .pyi 存根收录)。",
    "modules": result,
    "errors": errors,
}
OUTPUT.parent.mkdir(parents=True, exist_ok=True)
OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"dumped -> {OUTPUT}")
print(f"modules: {list(result)}, errors: {errors}")
