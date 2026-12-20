# Adams View Command Server：实测行为记录

> 环境：Adams 2024.1（`<Adams 安装目录>`），Windows，实测记录。
> 用途：这是 `bridge.py` 的设计依据，也是以后排查问题的第一手资料。
> 注意：以下部分行为**与官方手册不一致**，以实测为准。

## 1. 怎么起来

在 Adams View 里执行 `command_server start`，默认监听 **TCP 5002**，绑定 `0.0.0.0`。

自动化启动的做法（无需点界面）：在工作目录放一个 `aviewAS.cmd`，内容一行：

```
command_server start
```

然后 `mdi.bat aview ru-standard i` 从该目录启动。Adams View 启动时会依次查找
工作目录下的 `aviewBS.cmd` → `aview.cmd` → `aviewAS.cmd` 并执行。

服务端会在工作目录下写一个 `mylog.log`，记录每一个连接、每一条命令/查询的
处理过程——排查问题的第一手材料。

## 2. 协议要点

| 操作 | 客户端发送 | 服务端返回 |
|---|---|---|
| 命令 | `cmd <Adams 命令语言>` | `cmd: 0` 成功 / `cmd: 1` 失败 |
| 查询 | `query <Adams 表达式>` | 先回描述 `query: <type> : <len> : <size>`，客户端回 `OK`，再回数据 |
| 二进制开关 | `binary on` / `binary off` | 影响查询数据的编码方式 |

- **每条命令一个新连接**，响应后服务端主动断开。
- 查询的数据以文本形式返回，数组形如 `(-153.44, 388.44, -0.05)` 或 `(19, 20, 17)`，
  恰好是合法的 Python 字面量，可以直接 `ast.literal_eval`。
- `size` 字段在**文本模式下也可能非零**（浮点数组按 `3 * 4 = 12` 报），
  **不能用它判断是否二进制**；是否二进制只由 `binary on/off` 决定。
- 对象引用要带前导点：`.MCPTEST.dv_x`。写成 `MCPTEST.dv_x` 会被判为无法解析。

## 3. 五个关键实测结论（含两个"手册没说"）

### 3.1 单次往返恒定约 2 秒

所有操作（`query 1+1`、建模型、建变量、改值）的往返时间都在 **2.06 ~ 2.12 秒**，
与操作复杂度无关；服务端日志显示命令是在 `MainThread : timer_event` 里执行的。

结论：这是 GUI 事件循环的**固定节拍**，不是网络或计算延迟。

> **设计含义**：优化单次请求没有意义，"减少往返次数"才是唯一有效的性能手段。

### 3.2 多行命令块**不可用**

把多条命令用 `\n` 拼成一个 `cmd` 载荷发过去，服务端日志显示它被当成**一整条**
命令执行（`About to execute: model create ...\n variable create ...`），返回 `cmd: 1`。

> **设计含义**：批量执行必须走 `.cmd` 文件（见 3.3）。

### 3.3 一次往返可以执行整个 `.cmd` —— 最重要的原语

```
cmd file command read file_name="batch_test.cmd"
```

实测在**一次往返**里执行了 11 条命令（建模型 + 10 个变量），随后查询确认
`dv_batch1 = 10`、`dv_batch10 = 100`。

两个坑：

1. **路径必须带引号**：`file_name="..."`。绝对路径、以及相对 Adams 工作目录的文件名
   都可以用；**不加引号会在解析阶段失败**。手册里的 `file command read file='x.cmd'`
   （参数名叫 `file`）同样可用。
2. 文件里**任意一条**命令出错，整体返回 `cmd: 1`，且不告诉你是哪一条。
   → 生成 `.cmd` 时要分块，块小一点便于定位。

> **排错教训**：我最初把这 10 条内部命令失败误判成"路径语法不对"，逐个试了 5 种写法。
> 真凶是文件内容里引用了不存在的模型。`cmd: 1` 只说"整体失败"，
> **必须去看命令窗口日志里被拒绝的那一行**才知道真实原因。

### 3.4 `query` 失败会**永久卡死服务**（手册未记载）

`query` 引用一个无法解析的对象时，服务端日志只写：

```
MainThread : timer_event : This query failed:  .MCPTEST.no_such_var.real_value
```

然后**不再有任何动作**——不回 `SERVER_ERROR`，不断开连接。监听线程从此卡住，
后续所有连接被拒绝（`NOT_LISTENING`），只能重启 command server 或 Adams 恢复。
**已复现两次。**

推测是 Adams 弹出了模态错误对话框，阻塞了 GUI 事件循环。
（手册说非法表达式会回 `SERVER_ERROR`——那是针对 `query jibberish` 这类
**语法都不成立**的输入；**语法成立但对象不存在**会走这条卡死路径。）

> **设计含义**：
> 1. `query` 是危险操作，调用前必须确认名字存在；`cmd` 才是安全通道。
> 2. MCP server 必须**拥有 Adams 进程的生命周期**，才能在卡死后自动杀掉重启。

### 3.5 `cmd` 失败是安全的

非法命令立即返回 `cmd: 1`，服务继续可用（实测：报错后 `query 1+1` 仍正常）。

> **设计含义**：所有"可能写错"的操作都应优先走 `cmd`，把 `query` 限制在
> 已确认存在的名字上。

## 4. 会话内执行命令与 Python 的几种方式（实测对比）

同样是"跑一条命令"或"跑一段 Python"，Adams 提供了多条通道，**成败信号的可靠性差别很大**。

| 方式 | 走哪条通道 | 成功 | 失败 | 失败可见性 | stdout |
|---|---|---|---|---|---|
| `cmd file command read file_name="x.cmd"` | cmd | `cmd: 0` | `cmd: 1` | 整体成败，不知哪条 | — |
| `query EXECUTE_VIEW_COMMAND("...")` | query | **`1`** | **`0`** | **逐条精确** | — |
| `cmd file python read file_name="x.py"` | cmd | `cmd: 0` | **也是 `cmd: 0`** | **看不到** | 进 `aview.log` |
| `query RUN_PYTHON_CODE("代码")` | query | **`1`** | **`0`** | 精确 | 不落日志 |
| `query RUN_PYTHON_FILE("x.py")` | query | `1` | **还是 `1`** | **不可信** | 不落日志 |

关键结论：

1. **`EXECUTE_VIEW_COMMAND` 是目前最可靠的命令执行方式**：返回 1/0，逐条精确，
   而且失败不会卡死会话（实测坏命令返回 0，会话仍 `READY`）。
   代价是一次往返只能跑一条（约 2 秒）。
2. **`RUN_PYTHON_FILE` 的返回值不可信**：脚本抛异常它也返回 1。
   它只说明"文件被导入成功"，不代表执行成功。
3. **`RUN_PYTHON_CODE` 的 1/0 可信**，适合短代码；但代码要作为字符串塞进 query，
   多行和引号转义很麻烦。
4. **stdout 的去向取决于通道**：走 `file python read` 时进 `aview.log`（带 `! ` 前缀），
   走 `RUN_PYTHON_*` 时不进日志。
5. 以上所有失败路径**都不会卡死会话**——只有"`query` 引用了无法解析的对象"会。

> **选型建议**
> * 批量命令、要快 → `file command read`（一次往返跑完整个 .cmd）
> * 单条命令、要精确成败 → `EXECUTE_VIEW_COMMAND`
> * 跑 Python、要 stdout 和 traceback → 外层套结果文件（见 4.2）

## 5. 会话内执行 Python

```
cmd file python read file_name = "<临时文件路径>"
```

实测可执行任意 Python（在 Adams 自带解释器里，**2024.1 是 Python 3.11.6**），
文件需 UTF-8 编码。这条通道让会话模式的能力上限等于 Adamspy 的全部能力。

> **不要写死 Python 版本**：每个 Adams 版本内置的 Python 版本不同，基本对应该版本
> 发布时的 Python 版本。代码里应当向 Adams 运行时查询，而不是假设 3.11。

注意：这里的路径实测**可以**用绝对路径（与 `file command read` 一致，带引号即可）。

### 4.1 实测到的运行时细节（Adams 2024.1）

| 项 | 值 |
|---|---|
| Python 版本 | 3.11.6 |
| `sys.executable` | `...\2024_1\aview\win64\aview.exe`（解释器嵌在 aview 里） |
| `sys.path` 前几项 | Adams 自带的 `python\win64\lib`、`site-packages`、`site-packages\mdi` |
| `Adams` 对象 | **已在脚本命名空间里**，可直接用；`from mdi.adamspy import Adams` 也可 |
| `print` 输出 | 出现在 `aview.log`，每行前缀 `! ` |
| 异常 traceback | 同样出现在 `aview.log`，带完整文件路径和行号 |

所以 Python 能做的事等于 Adamspy 的全部能力：建对象、改属性、遍历、循环，
以及通过 `Adams.execute_cmd()` 反过来执行任何命令语言。

### 4.2 致命陷阱：Python 失败时协议仍回 `cmd: 0`

实测：脚本 `raise ValueError(...)`，command server 照样回 `"cmd: 0"`。
**不能靠回执判断 Python 成功与否**，否则会把失败当成功。

可靠做法（`session.py` 的 `run_python()` 就是这么实现的）：在外层套一个壳，

1. 捕获 stdout 和 traceback；
2. 无论成败都把结果写进一个 JSON 文件；
3. 读回那个文件，以**壳的报告**为准。

返回 `PY_OK` / `PY_FAILED`，并附 `stdout`、`error`、`traceback`。
实测失败之后会话仍然可用，不需要重启。

## 6. 命令语言里已有的能力（查手册 + 命令词典得到）

命令词典来自 VS Code 插件，共 **1144 条命令**，含参数名。以下几条直接改变了设计。

### 6.1 `list_info`：44 条，绝大多数支持 `file_name`

共同参数：`brief`、`write_to_terminal`、`file_name`。

| 命令 | 用途 |
|---|---|
| `list_info model` | 列出模型 |
| `list_info part` | 部件 |
| `list_info variable` | 设计变量 |
| `list_info constraint` | 约束（joint/gear/motion/…） |
| `list_info force` | 力元（bushing/beam/gravity/…） |
| `list_info marker` / `geometry` / `group` / `measure` / `notes` | 各类实体 |
| `list_info output_control request` | **输出请求（也就是"通道"）** |
| `list_info topology model_name=…` | 拓扑结构 |
| `list_info statistics entity_name=… depth=…` | 计数统计 |
| `list_info macro` / `analysis` / `results` / `files` | 宏、仿真、结果、文件 |

**意义**：模型清单、变量、约束、通道名都能**直接写进文件**，不需要用 `query`
去试探对象是否存在——而试探正是会把会话打死的操作。

**已验证**（2024.1，command server 下）：

| 命令 | 结果 |
|---|---|
| `list_info model file_name="li_a.txt"`（相对路径） | ✅ `cmd: 0`，492 B 报告，终端无输出 |
| `list_info model file_name="<绝对路径>"` | ✅ 同样成功 |
| `list_info part file_name="li_e.txt"` | ✅ 186 B |
| `list_info model write_to_terminal=no file_name=…` | ❌ `cmd: 1` |
| `list_info model write_to_terminal=yes` | ❌ `cmd: 1` |

两点结论：

1. **`file_name` 是真正生效的**：不弹 Information Window，也不往命令窗口写，
   直接落盘。所以"`list_info` 只能弹窗"这个印象只对**不带 `file_name`** 的用法成立。
2. `write_to_terminal` 是 `On_Off` 类型，**要写 `on` / `off`，不是 `yes` / `no`**；
   写成 `yes/no` 会直接 `cmd: 1`。上面两次失败就是这个原因。

输出是给人读的报告格式，解析友好：

```
  Object Name     :  .MCPTEST
  Object Type     :  Model
  Title           :  None

  Part:
  ground     ADAMS ID: 1          TYPE: Part
```

抓 `Object Name` / `Object Type` 两列就能得到实体清单。

### 6.2 `file log_file`：自己控制日志文件

```
file log_file file_name="…" write_switch=on messages_include=on commands_include=on expand_commands=on
```

不必再依赖 `aview.log` 的固定位置和格式；还可以选择是否包含消息、是否展开命令。

### 6.3 `file text write`：从命令语言写格式化文本

```
file text write file_name="…" format_for_output="x = %s" values_for_output="1" newline=yes
```

也支持 `variable_name`（vvar）。这是命令语言层面"把结果落到文件"的正规方式。

### 6.4 跑仿真的命令是 `simulation single_run transient`

```
simulation single_run transient model_name=… initial_static=no type=DYNAMIC \
  number_of_steps=50 end_time=1
```

参数：`initial_static`、`type`（DYNAMIC/KINEMATIC/STATIC/AUTO_SELECT）、
`number_of_steps`、`step_size`、`end_time`、`duration`、`forever`。

> **注意**：词典里没有 `simulate` 这条命令（`^simulate` 零命中）。
> 以后不要凭印象写 `simulate`。

### 6.5 宏是命令容器

`macro create macro_name=… commands_to_be_executed=…`、
`macro read macro_name=… file_name=…`、`macro write macro_name=… file_name=…`
——`.cmd` 文件可以读成宏再执行，也便于"录制一段操作"。

## 7. 与 Adams Controls 的 TCP/IP 不是一回事

| | Command Server | Controls TCP/IP |
|---|---|---|
| 端口 | 5002 | 30001 |
| 传什么 | Adams 命令 + 表达式 | 协同仿真的输入/输出信号 |
| 前提 | 无 | 必须先做 Plant Export |
| 用途 | 实时操作 Adams | 与 MATLAB/Easy5 联合仿真 |

后者由 `controls/utils/adams_daemon.py` 实现，不认 Adams 命令，不能用来"操作软件"。

## 6. 验证脚本

| 脚本 | 作用 | 需要 Adams 吗 |
|---|---|---|
| `tests/test_bridge_offline.py` | 协议逻辑、握手、错误映射（假服务端） | 不需要 |
| `tests/test_bridge_live.py` | 真机常规能力；`--dangerous` 才跑卡死用例 | 需要 |
| `tests/test_batch_exec.py` | `.cmd` 批量执行与路径写法 | 需要 |

启动真机测试的前置：

```powershell
# E:\adams_mcp\live-test\aviewAS.cmd 内容：command_server start
Start-Process '<Adams 安装>\common\mdi.bat' `
  -ArgumentList 'aview','ru-standard','i' -WorkingDirectory 'E:\adams_mcp\live-test'
```
