#!/usr/bin/env python3
"""Registry of Adams product modules (view / car) and their launch behavior.
Adams 产品模块登记表。

`adams_open(module=...)` 接受的就是这里的 key。新增一个可打开的产品 =
在 MODULES 里加一条记录 + 跑一遍 tests/test_open_modules_live.py，
**不需要改 open() 的逻辑**。每条记录回答四个问题：

    product    mdi.bat / menu.exe 认的产品代号（不是给用户看的名字）
    label      人类可读名，回给调用方和日志
    startup    工作目录里要写哪个启动脚本（每个产品各叫各的）
    run_type   mdi.bat 的运行类型；取厂商快捷方式里的写法

事实来源（Adams 2024.1）：

  📖 help/adams_view/customizing_view.26.39.html「Executing Commands at Startup」
     启动脚本按**产品名**命名，View 是 aviewBS.cmd → aview.cmd → aviewAS.cmd；
     "Adams Car and other Adams View based products work the same way"：
     acarBS.cmd → acar.cmd → acarAS.cmd。
     查找顺序：当前工作目录 → <安装>\\aview → $HOME；同一类型只执行找到的第一个。
     Car 必须写自己的 acarBS.cmd/acar.cmd/acarAS.cmd；写 aviewAS.cmd 不会被读取。

  📖 官方快捷方式（Adams 2024.1，Start Menu）：
     `mdi.bat acar ru-st i` ／ `mdi.bat aview ru-st i`，工作目录 %USERPROFILE%。

  📖 menu.exe 内嵌用法表：产品代号 acar / aview / aengine / adriveline /
     aircraft / ainsight / appt / aexplore …，运行类型 ru-standard / ru-user 等。
     这里**只登记已经验证过的**；其余等有人要的时候再加一条即可。

  📖 help/adams_view/command_server.html：
     "The Adams Command Server is an Adams View (or Adams Car) component"，
     所以 Car 用的是同一套 TCP 5002 协议，bridge.py 不需要分叉。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

# 启动时让 command server 起来；写进工作目录的启动脚本里。
STARTUP_LINES = "command_server start\n"

# mdi.bat 的动作代号：产品代号之后那一位（📖 adams_configure/command_line.html）。
#   i  交互模式
#   f  交互 + 启动时自动执行指定文件（.cmd 或 .bin）——**带模型进来必须用这个**
#   b  批处理模式（无界面；很多命令在没有界面时执行不了）
ACTION_INTERACTIVE = "i"
ACTION_INTERACTIVE_FILE = "f"
ACTION_BATCH = "b"

# Car 的模型文件后缀决定用哪条 `acar files … open` 命令（👤确认：只看后缀，没有其它类型）。
CAR_ASSEMBLY_SUFFIX = ".asy"
CAR_TEMPLATE_SUFFIX = ".tpl"

# `acar files assembly open` 的两个参数（👤确认）：
#   variant=   变体名。变体是"同一模型大框架相同、细节不同"的另存版本；
#              "default" 表示不带变体。
#   open_all=  是否打开变体内定义的所有子系统；**没有变体时这个值没有意义**，
#              取值只有 yes / no。
# 用户明确说"可以用默认值"，所以这里写死、不暴露成工具参数。
CAR_OPEN_VARIANT = "default"
CAR_OPEN_ALL = "no"


class UnknownModelKind(Exception):
    """给了 Car 一个它不认识的模型文件类型。"""

    def __init__(self, model: str, supported: tuple[str, ...]):
        self.model = model
        self.supported = supported
        super().__init__(
            f"不认识的模型文件：{model!r}；当前支持 {' / '.join(supported)}。"
            "Car 打开模型靠 `acar files … open`，命令形状随类型不同。"
        )


class ModelModeMismatch(Exception):
    """模型类型和界面模式不匹配（例如 standard 模式下开 .tpl）。"""

    def __init__(self, model: str, mode: str, required: str):
        self.model = model
        self.mode = mode
        self.required = required
        super().__init__(
            f"{model!r} 需要 mode={required!r}，当前是 {mode!r}。"
            "模板只能在 template 模式里打开（👤确认：模式决定能打开什么）。"
        )


def car_model_command(model: str, mode: str = "standard") -> str:
    """把“要打开的模型”翻译成 Car 的命令（这些 acar 命令不在帮助文档里，依据实例确认）。

    实例（路径用 `//`，因为 `\\` 在 Adams 里是转义符）：

        acar files assembly open &
            assembly_name="mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy" &
            variant=default &
            open_all=no

        acar files template open &
            template_name="mdids://acar_shared/templates.tbl/_trailing_arm.tpl"

    行末 `&` 只是续行符；命令文件里写成单行等价，
    而且 `adams_run_commands` 本来就要求每条命令单行。

    注意：Car 是**基于模板的产品**，它有一批只存在于 Car 环境的命令，
    这些在帮助里查不到——本函数的依据是实测，不是手册。
    """
    name = str(model).strip()
    if not name:
        raise UnknownModelKind(name, (CAR_ASSEMBLY_SUFFIX, CAR_TEMPLATE_SUFFIX))
    low = name.lower()
    if low.endswith(CAR_ASSEMBLY_SUFFIX):
        return (
            f'acar files assembly open assembly_name="{name}" '
            f"variant={CAR_OPEN_VARIANT} open_all={CAR_OPEN_ALL}"
        )
    if low.endswith(CAR_TEMPLATE_SUFFIX):
        if mode != "template":
            raise ModelModeMismatch(name, mode, "template")
        return f'acar files template open template_name="{name}"'
    raise UnknownModelKind(name, (CAR_ASSEMBLY_SUFFIX, CAR_TEMPLATE_SUFFIX))


class UnknownModule(Exception):
    """请求了一个没登记的产品。"""

    def __init__(self, name: str, known: list[str]):
        self.name = name
        self.known = known
        super().__init__(
            f"没有登记名为 {name!r} 的 Adams 产品；"
            f"当前支持：{', '.join(known)}。"
            "新增产品请在 modules.py 的 MODULES 里加一条（product/startup 必须来自手册或实测）。"
        )


@dataclass(frozen=True)
class Module:
    key: str  # 对外名，也是 session.json 里记的 module
    product: str  # 传给 mdi.bat 的产品代号
    label: str  # 人类可读名
    startup: tuple[str, ...]  # 要写进工作目录的启动脚本
    run_type: str = "ru-st"
    aliases: tuple[str, ...] = ()
    # 模型怎么带进会话：
    #   None      → 位置参数透传（View 认 .bin，启动时加载）
    #   可调用对象 → 启动就绪后执行它生成的命令（Car 必须这样，👤确认）
    model_opener: Callable[[str, str], str] | None = None
    # 界面模式 → 启动脚本里要先执行的命令（👤确认：切换靠 `acar interface switch …`，
    # 而 mdi.bat 后面只能跟产品/模式，**不能**跟 Adams 命令）。
    # 命令放在 `command_server start` **之前**：界面先切好，服务再起，避免切界面把服务带掉。
    modes: dict[str, tuple[str, ...]] = field(default_factory=dict)
    default_mode: str = "standard"

    def startup_content(self, mode: str) -> str:
        """启动脚本内容：先按模式切界面，最后起 command server。"""
        lines = list(self.modes.get(mode, ()))
        lines.append(STARTUP_LINES.strip())
        return "\n".join(lines) + "\n"

    def describe(self) -> dict:
        return {
            "key": self.key,
            "product": self.product,
            "label": self.label,
            "startup_scripts": list(self.startup),
            "run_type": self.run_type,
            "aliases": list(self.aliases),
            "model_by_command": self.model_opener is not None,
            "modes": list(self.modes) or [self.default_mode],
            "default_mode": self.default_mode,
        }


MODULES: dict[str, Module] = {
    "view": Module(
        key="view",
        product="aview",
        label="Adams View",
        startup=("aviewAS.cmd",),
        aliases=("aview",),
    ),
    "car": Module(
        key="car",
        product="acar",
        label="Adams Car",
        startup=("acarAS.cmd",),
        aliases=("acar",),
        model_opener=car_model_command,
        # 👤确认：standard ↔ template 用 `acar interface switch …` 切换
        # 👤确认（事实 #171）：启动页 .gui.new_session 用 dialog_box undisplay 关闭，
        # 两种模式都写进启动脚本，顺序在 command_server start 之前
        modes={
            "standard": (
                "interface dialog_box undisplay dialog_box_name = .gui.new_session",
            ),
            "template": (
                "acar interface switch template_builder",
                "interface dialog_box undisplay dialog_box_name = .gui.new_session",
            ),
        },
    ),
}

_LOOKUP: dict[str, Module] = {}
for _mod in MODULES.values():
    _LOOKUP[_mod.key] = _mod
    for _alias in _mod.aliases:
        _LOOKUP[_alias] = _mod
del _mod, _alias


class UnknownMode(Exception):
    """请求了一个该产品没有的界面模式。"""

    def __init__(self, module: str, mode: str, known: list[str]):
        self.module = module
        self.mode = mode
        self.known = known
        super().__init__(
            f"{module} 没有模式 {mode!r}；可选：{', '.join(known)}。"
        )


def known_keys() -> list[str]:
    """对外可用的名字（不含别名），用于错误信息。"""
    return list(MODULES)


def resolve(name: str | None) -> Module:
    """把用户/模型给的名字解析成 Module。大小写与首尾空白不敏感。

    未知名字抛 UnknownModule——调用方应当在启动任何进程**之前**调用它，
    这样"写错了模块名"不会先花掉一份 license。
    """
    key = str(name or "").strip().lower()
    module = _LOOKUP.get(key)
    if module is None:
        raise UnknownModule(str(name), known_keys())
    return module


def resolve_mode(module: Module, mode: str | None) -> str:
    """把界面模式解析成登记表里的 key（大小写不敏感，None → 默认模式）。"""
    name = str(mode if mode is not None else module.default_mode).strip().lower()
    available = list(module.modes) or [module.default_mode]
    if name not in available:
        raise UnknownMode(module.key, name, available)
    return name



def describe_all() -> list[dict]:
    return [m.describe() for m in MODULES.values()]
