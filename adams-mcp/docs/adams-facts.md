# Adams 事实台账

> 目的：把"已确认的"和"猜测的"分开。凡涉及 Adams 语义的断言，必须有来源才能写进代码。
>
> **状态图例**：`✅实测` = 本机真机验证过｜`📖手册` = 来自帮助文档｜`👤确认` = 用户确认｜`❓待确认` = 假设，禁止进入实现

---

## 1. 连接与执行通道

| # | 事实 | 状态 | 来源 | 影响的设计决定 |
|---|---|---|---|---|
| 1 | Command Server 走 TCP 5002，每条命令一个新连接 | ✅ | 实测 | 连接策略：即用即断 |
| 2 | 单次往返恒定约 **2 秒**（GUI timer 节拍，与复杂度无关） | ✅ | 实测 | 减少往返次数 > 优化单次请求 |
| 3 | `command_server start` **无参数**；端口固定 5002，先按单会话处理 | 👤❓ | 用户不确定 | `max_sessions` 实际只能是 1 |
| 4 | `cmd` 语法错误 → `cmd: 1`，服务不受影响 | ✅ | 实测 | `cmd` 是安全通道 |
| 5 | `query` 引用无法解析的对象 → **不回响应，监听线程永久卡死** | ✅ | 实测×3 | `query` 必须前置守卫 |
| 6 | 多行 `cmd` 块会被当成一整条 → `cmd: 1` | ✅ | 实测 | 批量必须走 `.cmd` 文件 |
| 7 | `file command read file_name="x.cmd"`：一次往返执行整个文件 | ✅ | 实测 | 批量原语 |
| 8 | `EXECUTE_VIEW_COMMAND("…")` 返回 1/0，失败**不**卡死 | ✅ | 实测 | 单条命令的精确成败判定 |
| 9 | 路径参数要带引号；不加引号解析失败 | ✅ | 实测 | 生成命令时统一加引号 |
| 10 | 推荐用正斜杠写路径（跨平台），字符串里反斜杠需翻倍 | 📖 | 技能 adams-cmd-syntax | 生成路径时用 `/` |

## 2. 表达式与 DB_ 函数（内省）

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 11 | `db_exists("字面路径")` 返回 1/0；**路径不存在也不卡死** | ✅ | 实测 | **安全探测原语** |
| 12 | `db_children(父对象, "类型")` 返回对象名的字符串数组 | ✅ | 实测 | 内省主通道 |
| 13 | `db_children(.M, "part")` → `('.M.ground', '.M.p1', …)` | ✅ | 实测 | 实体枚举 |
| 14 | `db_type(obj)` → `'Part'` 等类型名 | ✅ | 实测 | 实体分类 |
| 15 | **除 `db_exists` 外，传不存在的对象给函数 → 卡死会话** | ✅ | 实测 | 必须先 `db_exists` 再取 |
| 16 | `db_exists` 里的路径必须写字面量；写 `$变量` 会被展开成值 | 📖 | 技能 adams-cmd-var | 生成表达式时禁止插值 |
| 17 | 表达式里对象引用要带前导点 `.MODEL.part`；同模型内可短名 | ✅📖 | 实测+技能 | 生成路径时补全 |

## 3. 内省（拿模型清单）

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 18 | `list_info <实体> file_name="…"` 直接写文件，**不弹窗、不写终端** | ✅ | 实测 | 备选方案（文本报告） |
| 19 | `list_info` 共 44 条，含 model/part/variable/constraint/force/request/topology | 📖 | 命令词典 | 覆盖面确认 |
| 20 | `write_to_terminal` 是 `On_Off`，要写 `on`/`off`，写 `yes`/`no` 会 `cmd: 1` | ✅ | 实测 | 生成命令时用 on/off |
| 21 | 自由度/冗余约束用 `model verify` 或 `list_info topology` 获取 | 👤 | 用户确认 | `describe_model` 的数据来源 |

## 4. 仿真

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 22 | 单次仿真是 `simulation single_run transient`（**没有 `simulate` 命令**） | 📖 | 命令词典 | 生成命令时用全名 |
| 23 | 仿真命令族共 41 条（single_run 12 + nastran 5 + vibration 2 + script 6 + multi_run 9 + set/config 3 …） | 📖 | 命令词典 | 不要只记一条 |
| 24 | **会话内跑仿真会阻塞到结束**（除非 solver settings 里配了 external） | 👤 | 用户确认 | 仿真工具必须异步/长超时 |
| 25 | 推荐用 `simulation script create` + `single_run scripted`，比直接写 transient 通用 | 👤 | 用户确认 | 主路线待定 |
| 26 | Car 里不是这套流程 | 👤 | 用户确认 | 模块差异要分支 |
| 27 | 写 solver 命令本身是个专门技能，可单独立一个工具 | 👤 | 用户确认 | 后续工具规划 |

## 5. Python

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 28 | 2024.1 内置 Python **3.11.6**；版本随 Adams 版本变，不可写死 | ✅👤 | 实测+用户 | 启动时探测 |
| 29 | `sys.executable` = `…\aview\win64\aview.exe` | ✅ | 实测 | 解释器内嵌 |
| 30 | 脚本命名空间里**已有 `Adams`**；`from mdi.adamspy import Adams` 也可 | ✅ | 实测 | 可直接用 adamspy |
| 31 | `file python read` 执行脚本；print/traceback 进 `aview.log`（带 `! ` 前缀） | ✅ | 实测 | stdout 可捕获 |
| 32 | 走 `file python read` 时，Python 抛异常仍回 `cmd: 0` | ✅ | 实测 | 必须外层包结果文件 |
| 33 | `run_python_code("…")` 返回 1/0，**异常时返回 0**，且不卡死 | ✅📖 | 实测+技能 | 官方推荐的内联方式 |
| 34 | `run_python_file("…")` 异常时**仍返回 1** | ✅ | 实测 | 返回值不可信，勿用 |
| 35 | `language switch_to python` + `Adams.switchToCmd()` 是官方混写模式；但已有注释/缩进坑 | 📖 | 技能 adams-cmd-python | 不优先采用 |

## 6. 生命周期

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 36 | 启动时按顺序执行工作目录的 `aviewBS.cmd` → `aview.cmd` → `aviewAS.cmd` | ✅📖 | 实测+手册 | 用它拉起 command server |
| 37 | 关闭要 `taskkill /T /F`，否则 cmd 树残留 | ✅ | 实测 | close 实现 |
| 38 | 打开到就绪约 9.3 秒 | ✅ | 实测 | 超时给 180s |
| 39 | 探测超时必须明显大于 2 秒，否则打断服务端线程 | ✅ | 实测×2 | 统一 20~30 秒 |

## 6.5 Adamspy（在会话内用 Python 操作 Adams 的正路）

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 45 | `Adams.evaluate_exp(expr)` 求值失败抛 `ValueError`，**可捕获，会话存活** | ✅ | 实测 | **可彻底替代危险的 `query` 通道** |
| 46 | `Adams.Models.keys()` / `Adams.Models[name]` 枚举与取模型 | ✅ | 实测 | 内省主路径 |
| 47 | `Adams.Analyses` **不存在**；分析挂在模型上：`model.Analyses` | ✅ | 实测 | 取结果的入口 |
| 48 | 仿真结束后自动出现名为 `Last_Run` 的分析 | ✅ | 实测 | 默认取最新分析 |
| 49 | `Analysis` 有 `step_count` / `end_time` / `results_file` 等只读属性 | ✅ | 实测 | 结果元信息 |
| 50 | `analysis.results` 是 OrderedDict：**叶子是 `ResultComponent`**（`.values: list[float]`、`.unit`），**组是嵌套 dict** | ✅ | 实测 | 结果 key 的枚举与读取 |
| 51 | 结果里有内置的 `TIME` 分量（unit=`sec`），可直接当时间轴 | ✅ | 实测 | 曲线横轴 |
| 52 | `Adams.execute_cmd()` 执行失败**不抛异常**，也不返回状态 | ✅ | 实测 | 和 `cmd: 0` 一样不可信，要另找判据 |
| 53 | `Adams.stoo(".FULL.NAME")` 按完整名取对象；`read_command_file` / `write_command_file` 读写 .cmd | 📖 | Adams.pyi | 生成/复用命令文件的接口 |
| 54 | `part modify rigid_body mass_properties` 的质心参数是 **`center_of_mass_marker`**，不是 `cm` | 📖 | 命令词典 | 生成建模命令时用 |
| 55 | 只有质量没有质心标记的部件 → 仿真报 `Missing CM marker` 并失败 | ✅ | 实测 | 生成模型的校验点 |
| 56 | 部件的变换结果 key 形如 `p1_XFORM.X / Y / Z / VX / VY / VZ / ACCX / ACCY / ACCZ / PHI / PSI / THETA / WX / WY / WZ / WDX / WDY / WDZ`，另有全局 `TIME` 与 `p1_XFORM.TIME` | ✅ | 实测 | `get_results` 的 key 语法 |
| 57 | 单位随分量给出：`meter`、`meter/sec`、`meter/sec**2`、`deg`、`deg/sec`、`deg/sec**2`、`sec` | ✅ | 实测 | 返回值带单位，模型可直接引用 |
| 58 | 结果脚本里**不能用 `raise SystemExit`** 提前退出——`run_python` 的壳把任何 `BaseException` 记成失败 | ✅ | 实测 | 脚本写成函数 + `return` |
| 59 | UDE 弹簧（`.MDI.Forces.spring`）的结果 key：`<实例>.deformation.Q`(mm)、`.deformation_velocity.Q`(mm/sec)、`.force.Q`(N)、`.sforce.FX…TZ`、`.I_graphic_VECTOR.*`、`.J_graphic_VECTOR.*` | ✅ | 实测 MODEL_1 | **弹簧变形就是 `deformation.Q`** |
| 60 | 平移副的结果 key：`JOINT_1.FX/FY/FZ`(N)、`TX/TY/TZ`(N·mm) | ✅ | 实测 | 约束反力可取 |
| 61 | 2 秒 / 0.01 秒的动力学分析产生 **201 个输出点**（含 t=0） | ✅ | 实测 | 降采样与分页的基准 |
| 62 | `deformation.Q` **压缩为负**；静平衡 -13.77 mm 对应 `force.Q` = 688.5 N（k=50 N/mm） | ✅ | 实测 | 符号约定 |
| 63 | 结果清单里混有 `I_graphic_VECTOR` / `sforce` 等噪声 key（51 个里约 12 个是噪声） | ✅ | 实测 | 清单模式应支持按实体前缀过滤 |

## 6.6 产品模块（`adams_open` 的 `module` 参数）

> 背景：`adams_open` 原来只按 View 写死（产品代号 `aview`、启动脚本 `aviewAS.cmd`），
> 所以 Car 从来打不开。下面几条把"打开一个产品需要知道什么"钉死，实现见 `modules.py`。

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 64 | Car 的启动代号是 **`acar`**，命令行与 View 同形：`mdi.bat acar ru-st i` | 📖✅ | 官方快捷方式 + 实测 22.6 s 就绪 | `module="car"` 映射到 `acar` |
| 65 | 启动脚本按**产品名**命名：View `aviewAS.cmd`、Car `acarAS.cmd`；产品只读自己名字的那个 | 📖✅ | 手册「Executing Commands at Startup」+ 实测 | 写错名字 = 命令一条都不执行，只能等超时 |
| 66 | 命令窗口日志名跟随产品代号：View `aview.log`、Car `acar.log` | ✅ | 实测 | 失败定位不能写死 `aview.log` |
| 67 | Car 的 command server 与 View **同一套 TCP 5002 协议**：`query 1+1` 应答 `2`，日志同为 `mylog.log` | 📖✅ | 手册「Command Server」+ 实测 | `bridge.py` 不需要为 Car 分叉 |
| 68 | Car 启动要求**可写的 `$HOME`**：`$HOME/.acar.cfg` 的 `DEFAULT_WRITE_DB private` 指向 `$HOME/private.cdb`；不可写则在配置初始化阶段 ABORT（`No default writable database exists`），**不会执行启动脚本** | ✅ | 实测 acar.log | 沙箱/只读家目录下 Car 起不来，且报错是"没监听"而非"家目录不可写" |
| 69 | `Adams.evaluate_exp('prod_info("product")')` 可问产品身份：View → `Adams View`，Car → `Adams Car` | ✅ | 实测 | 可用来确认"开的是不是想要的模块" |
| 70 | 手册给的 `acarBS.cmd → acar.cmd → acarAS.cmd` 搜索顺序：工作目录 → `<安装>\aview` → `$HOME`，同类型**只执行找到的第一个** | 📖 | 手册「Executing Commands at Startup」 | 工作目录里的脚本优先，正是自动化要利用的 |
| 71 | 启动脚本就是两个名字：View → `aviewAS.cmd`，Car → `acarAS.cmd` | 👤 | 用户确认 | `modules.startup` 不加第三个名字 |
| 72 | **Car 打开装配/数据库不用位置参数**，而是启动后执行 `acar open assembly` / `acar open database` 之类的命令 | 👤 | 用户确认 | `adams_open(model=…)` 在 Car 下不能当位置参数透传 |
| 73 | 其它产品（aengine / adriveline / aircraft / ainsight / postprocessor）规律相同，但**当前只实现 Car** | 👤 | 用户确认 | 登记表只放 view/car，其余留作扩展点 |
| 74 | mdi.bat 的参数**允许缩写**，前提是**唯一**、不与其它可能的命令冲突 | 👤 | 用户确认 | `ru-st` 可用，不必一律写 `ru-standard` |
| 75 | Car **没有"打开数据库"这回事**：数据库在 `.acar.cfg` 里注册，能打开的只是库里的 assembly / template | 👤 | 用户确认 | 不需要、也不存在 `acar open database` |
| 76 | 打开装配：`acar files assembly open assembly_name="mdids://…/X.asy" variant=default open_all=no`；打开模板：`acar files template open template_name="mdids://…/X.tpl"` | 👤✅ | 用户确认 + 实测 | `modules.car_model_command` |
| 77 | 这些 `acar …` 命令是 **Car 环境专有**，help 里没有详细记录（Car 是基于模板的产品，与 View 差别很大） | 👤 | 用户确认 | 不能指望 help，只能用户确认或实测 |
| 78 | 路径分隔符写 `/`（例如 `mdids://…`）；**`\` 在 Adams 里是转义符** | 👤 | 用户确认 | 生成命令时不能把 Windows 反斜杠路径直接塞进去 |
| 79 | `mdids://acar_shared/assemblies.tbl/…` 这类 URI 可直接用；打开后模型出现在 `Adams.Models` 里 | ✅ | 实测 | 可用 `Adams.Models` 验证"真的载入"而不只看 `cmd: 0` |
| 80 | Car 有 **standard / template 两种模式**，决定能打开什么 | 👤 | 用户确认 | 是否要把启动模式暴露成参数：待定 |
| 81 | 模式切换命令：`acar interface switch template_builder`（进 template）／`acar interface switch acar`（回 standard） | 👤 | 用户确认 | `mode` 参数 |
| 82 | **mdi.bat 后面不能跟具体的 Adams 命令**（通常执行不了），要执行的命令都走 `<product>AS.cmd` 这类启动文件 | 👤 | 用户确认 | 模式切换写进启动脚本，不是命令行参数 |
| 83 | 把 `acar interface switch template_builder` 放在启动脚本里、位于 `command_server start` **之前**可行：22.0 s 就绪，切换后命令通道仍正常 | ✅ | 实测 | 启动脚本顺序：先切界面，再起服务 |

## 6.7 启动命令行（mdi.bat）

> 来源：`help/adams_configure/command_line.html`（Command-Line Parameters）、
> `help/adams_configure/w9template_based.html`（On Windows / 运行模式）。
> 这是"怎么把 Adams 起起来"的权威表，比快捷方式更完整。

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 84 | 命令行形状：`mdi <产品> <选择码…>`，空格分隔；可用全称或缩写；`-n`/`-none` 表示回车；`ex` 表示退出 | 📖 | command_line.html | `launch_argv` 的参数顺序 |
| 85 | 运行模式三位：`i` 交互、`f` 交互+启动时执行指定文件（`.cmd` 或 `.bin`）、`b` 批处理 | 📖 | command_line.html + w9template_based.html | 带模型必须切 `f` |
| 86 | **把文件接在 `i` 后面不会加载模型**：实测会话能起来、端口能监听，但 `No Model named 'BINPROBE' was found` | ✅ | 实测（对照探针） | 旧实现"看起来成功"其实是静默失效 |
| 87 | 同一文件用 `f` 模式：`aview ru-st f BINPROBE.bin` → 启动后 `Adams.Models` 里就有 `BINPROBE` | ✅ | 实测 18.6 s 就绪 | `model` 参数走 `f` |
| 88 | acar 的 Run 选择码：`ru-acar` / `ru-private` / `ru-site` / `ru-standard` / `ru-solver`；示例 `mdi acar ru-sol i abc.acf ex`——`i` 后面跟的是 `.acf`，不是装配 | 📖 | command_line.html | Car 不能位置参数带装配，与 72 一致 |
| 89 | batch 模式的限制：**很多命令需要图形界面才能执行**，不是所有交互脚本都能在 `b` 下跑 | 📖 | w9template_based.html | 以后要做批处理工具时的前提 |
| 90 | Adams Car Template Builder 要求 `.acar.cfg` 里是 expert 用户模式（本机 `user_mode = 'expert'`）；正常入口是 Welcome Dialog 里选模式 | 📖 | adams_car/start_car.html | 用 `acar interface switch` 绕过弹窗的前提 |
| 91 | Car 打哪个 open 命令**只看文件后缀**：`.asy` → `acar files assembly open`，`.tpl` → `acar files template open`，没有其它类型 | 👤 | 用户确认 | `car_model_command` 按后缀分派 |
| 92 | `variant=` 是**变体**：同一模型大框架相同、细节不同，可另存为变体；`open_all=` 是"是否打开变体内定义的所有子系统"，**没有变体时无意义**，取值只有 `yes` / `no` | 👤 | 用户确认 | 保持 `variant=default open_all=no`，不暴露成工具参数 |
| 93 | `.tpl` 必须在 **template 模式**下打开；standard 模式下应直接拒绝 | 👤 | 用户确认 | `MODE_MISMATCH` 硬校验保留 |

## 6.8 参数值类型（用户逐条确认）

> 这些都是帮助里写得不清楚、或干脆没写类型的地方，靠 👤 确认后写进
> `knowledge/overrides.json` 的 `type_map`，重跑抽取不会丢。

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 95 | `velocity` / `angular_vel` / `angular_velocity` 是**一个值**，不是三个分量 | 👤 | 用户确认 | 归一为 `real`，不查元组个数 |
| 96 | `panel set twindow_function` 的 `component` 取值：`fm`/`fx`/`fy`/`fz`/`tm`/`tx`/`ty`/`tz` | 👤 | 用户确认 | 枚举校验 |
| 97 | `measure create point` 的 `component` 取值：`X_COMPONENT`/`Y_COMPONENT`/`Z_COMPONENT`/`MAG_COMPONENT`/`R_COMPONENT`/`RHO_COMPONENT`/`THETA_COMPONENT`/`PHI_COMPONENT` | 👤 | 用户确认 | 枚举校验 |
| 98 | `exact_coordinates` **只接受一个值**，取自 `x`/`y`/`z`/`psi`/`theta`/`phi`/`none`/`all`；写 `none` 建议用 `(none)`，或干脆不出现这个参数（默认就是 `(none)`）。`x, z, psi` 这种**多值写法不合法** | 👤 | 人工确认（**推翻了此前"6 个坐标"的误读**） | 归一为 `enum`（8 个值），不是 tuple |
| 99 | `animation create` 的 `configuration` 取值：`model_input`/`equilibrium`/`contact`/`forward`/`backward` | 👤 | 用户确认 | 枚举校验 |
| 100 | `df_du_method`（帮助写作 `gse_flag`）**可以取 `user`**，但完整取值未知 | 👤 | 用户确认 | 标 `enum` 但**不设 options**——只查名字，免得误报 |
| 101 | 颜色参数（如 `legend_border_color`）取的是数据库里的颜色名（red、blue…），数量很多 | 👤 | 用户确认 | 按 `object` 处理，不做枚举校验 |

## 6.9 Car 命令的来源（会话内导出）

> Car 的命令在帮助里没有记录（手册自己也这么说），但**宏里有**。
> 结论：Car 命令库从会话里导出，不靠截图、不靠解析二进制。

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 102 | `list_info macro macro_name="*" brief=off file_name="…"` 能把**全部宏**（1874 个）连同 `User Command` 与参数定义注释导出成文本 | ✅ | 实测 Car 2024_1（12.6 MB） | `acar_cmd.json` 的数据来源 |
| 103 | 宏的参数定义写在正文注释里：`! $name:t=type:d=default`，共 12532 条；类型词汇含 `list(yes,no)`、`model`、`position` 等 | ✅ | 实测统计 | Car 参数的名字/类型/枚举/默认值 |
| 104 | 宏里的 `User Command` 共 **1227 条 `acar …`**；第二级关键字：`template_builder` 554、`instance` 297、`analysis` 181、`toolkit` 159、`standard_interface` 134、`files` 127 | ✅ | 实测统计 | 覆盖了原以为拿不到的命令树 |
| 105 | `macro write` 与 `Adams.stoo()` 对**库里的宏**都不起作用（`No Macro named` / 返回 None）；只有 `list_info macro` 能读，且 `macro_name` 只认**短名**（如 `mac_ana_ful_roa_set`） | ✅ | 实测 | 导出只能走 `list_info`，且必须用短名 |
| 106 | Command Navigator 是 Qt 自绘窗口：`PrintWindow` 抓到全黑；设 `QT_ACCESSIBILITY=1` 后 UI Automation 也只看到 4 个 Pane（其中一个是 `QGLWidget`），菜单与命令树不可读 | ✅ | 实测 | 截图/UIA 都不能当数据源 |

## 6.10 命令与模型层级必须匹配（语义前置条件）

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 107 | **悬架级分析必须用在悬架子系统 / testrig 模型上**（如 `.mdi_front_vehicle`）；在**整车装配**上跑 `acar analysis suspension …` 会静平衡失败（`Static Solution failed to converge`，status -995）。整车应走 `full_vehicle` 级分析 | 👤✅ | 用户指正 + 实测两次失败 | `overrides.json` 的 `notes` 给这两族命令挂提示；这类约束**语法校验判不出来**，只能靠语义提示或人 |

## 7. 命令语言通用规则

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 40 | 大小写不敏感 | 📖 | 技能 adams-cmd-syntax | — |
| 41 | 续行用行末 `&`；注释用 `!` | 📖 | 技能 | 生成脚本时用 |
| 42 | **宏和命令文件必须使用完整关键字**，缩写只在命令窗口可用 | 📖 | 技能 | 生成 `.cmd` 时禁止缩写 |
| 43 | 变量类型创建时确定，之后不可变 | 📖 | 技能 | `param_set` 要按类型分派 |
| 44 | `variable create` 用 `variable_name=`；有 real/integer/string/object 值参数 | 📖 | 技能 | 生成命令时按类型选参数 |
| 94 | 枚举/单位取值可用**唯一缩写**：`angle=deg`（degrees）、`time=sec`（second），实测脚本跑通 | ✅👤 | 实测 `MODEL_1.cmd` + 用户确认"缩写须唯一" | 校验器按唯一前缀解析枚举值，不误报 |
| 119 | **数值不写单位时按模型当前单位制解释，角度也一样**。用户给的规则是"角度默认弧度、加 `d` 表示度"；本机实测在 `angle=Degree` 的模型里：`sin(30)=0.5`、`sin(30d)=0.5`、`sin(90d)=1.0`、`sin(1.5707963)=0.0274`。即：**字面值跟随当前角度单位**，`d` 只是显式声明"这是度" | ✅👤 | 用户提供规则 + 本机实测 | 生成命令前先查角度单位；不要假定一定是弧度。要写死度数就加 `d` |
| 120 | 读单位制的正路（用户从单位设置面板宏里给的）：`.system_defaults.<量>` 是索引，`.mdi.<量>_s[索引+1]` 是字符串表；另有 `.system_defaults.units_consistency_factor`。本机 MODEL_1 实测：`Millimeter / Kilogram / Newton / Second / Degree / Hertz`，consistency_factor = 0 | 👤✅ | 用户提供宏 + 本机实测 | 需要单位时查这组表达式，不要靠猜、也不用导 `.adm` |

---

## 6.11 悬架静载（static load）实跑记录（mdi_front_vehicle，17 个工况）

> 场景：`E:\tmp\loadcase_front_17c.xlsx` 的 `Loadcase` 表 17 行 → 17 次 static load，
> 模型 `mdids://acar_shared/assemblies.tbl/mdi_front_vehicle.asy`（2024_1，standard）。

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 108 | `mdi_front_vehicle.asy` 是**悬架装配**（`ASSEMBLY_CLASS=suspension` + `__MDI_SUSPENSION_TESTRIG`），`acar analysis suspension static_load submit` 可直接在其上跑通；17 次全部 `Simulate status=0` | ✅ | 实测 | 不必再切整车/子系统 |
| 109 | 该 submit **不等求解器**：约 1.7 s 返回，此时结果还没落地；下一条命令到达时（≈2 s 后）`Analysis.results` 已有全部通道 | ✅ | 实测×17 | 不能在同一段 `run_python` 里 sleep 轮询（会占住 GUI 定时器）；提交与检查必须分成两条命令 |
| 110 | 分析对象名 = `output_prefix` 的**文件名部分** + `_` + `output_suffix`，如 `case01_static_load`；可用 `Model.Analyses` 直接取 | ✅ | 实测 | 结果定位规则 |
| 111 | 求解文件（`.adm/.msg/.res/.wev`）落在 **Adams 工作目录**（本会话为 `%LOCALAPPDATA%dams-mcp
uns\<session_id>\`），`output_prefix` 里的目录只会生成一个 517 B 的 `.acf` 存根 | ✅ | 实测 | 想收 `.res` 要去工作目录拿，别去 output_prefix 目录找 |
| 112 | `static_load submit` 不是独立求解路径：宏正文里先生成临时 `.lcf`（`acar files loadcase create loadcase=5`），再调 `acar analysis suspension loadcase submit` | 📖 | `list_info macro mac_ana_sus_sta_sub` 正文 | 多工况批量应走 `loadcase submit loadcase_files=…` |
| 113 | `vertical_input=wheel_vertical_force` + 大负值（Max_Rebound，−10665 N）时，试验台 **retract stop 顶死**：轮心行程停在 −199.5 mm，实测轮荷只有 −9844 N，达不到目标值 | ✅ | 实测 | 这类工况不能当自由静平衡用，报告里要标注 |
| 114 | Car 的 `Analysis.results` 键是**带点的扁平字符串**（`testrig.whl_wheel_XFORM` 本身还是 dict，含 X/Y/Z/…）；接头/衬套请求同样是 dict（FX…TZ），**没有** `FMAG` 合成量 | ✅ | 实测 | 取合力要自己按分量算 sqrt(FX²+FY²+FZ²) |
| 115 | **background 提交**：0.97 s 返回，`Model.Analyses` **始终为空**（不是延迟），产物 `.acf/.adm/.msg/.res/.wev/.log` 落在 **`output_prefix` 目录**；而 interactive 的 `.res` 落在会话工作目录 | ✅ | 实测 ×4 | 结果寻址不能只认会话；产物扫描要按模式分 |
| 116 | `output_prefix` 里的 `\` 会被 Adams 当转义符吃掉：`C:\Users\<user>\…` 变成 `C:Users<user>…`，后台求解器随即停在 `Cannot find command file … Enter the name … EXIT` 的提示上 | ✅ | 实测 | 所有注入 Adams 的路径必须转 `/`（与第 78 条同源，但发生在参数值里更容易漏） |
| 117 | 后台求解器读不到 `.cmd/.acf` 时**不报错返回**，而是弹提示等输入，整条 `file command read` 会一直挂到超时 | ✅ | 实测 | 派发要用短超时；"跑得慢"和"挂住了"必须分开 |
| 118 | 同一会话连发 3 个 background 提交都正常产出；但 `.ACAR.variables.RandomString` 全会话恒定（三次读取都是 `6521150`），临时文件名 `xxcarxx_<rand>.sav` 因此相同 | ✅ | 实测 | 真正并发求解是否安全**未验证**；默认按串行设计 |

## 6.12 用户自定义命令（宏 = 命令）

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 121 | Adams cmd 等同于宏的 `execute command`：任何人都可以通过写宏文件的形式为 Adams 创造**新的 cmd**（用户自定义命令，不属于原生帮助/宏词典） | 👤 | 用户确认（2026-11-13） | 命令库需要**用户扩展层**：注册用户实现的 cmd，供检索与校验使用 |
| 122 | **用户宏与原生命令不可能同名**：Adams 不会允许这样的宏文件被读入数据库 | 👤 | 用户确认（2026-11-13） | 用户层若与原生命令路径冲突 = 录入错误：按原生优先处理并警告，不需要冲突选择规则 |
| 123 | 不确定参数可以用与 Car 相同的 `list_info macro` 机制确认：通过宏的参数定义（`! $name:t=type:d=default`）判定 kind/枚举等。**部分宏可看到原始命令正文**（命令实现可见），**部分宏不可见**（只能执行，内部代码不明） | 👤 | 用户确认（2026-11-13） | "修复不确定"的确认环节可半自动化：可见宏直接给出答案；不可见宏只能实测/人工确认 |
| 124 | 用户编写的宏文件采用**标准格式模板**（含 `execute_command` 声明与参数定义注释）；宏语法与宏文件的编写方式是独立领域知识 | 👤 | 用户确认（2026-11-13） | `import_user_macros.py` 可直接解析宏文件；宏文件编写辅助（工具/资源）列入后续计划 |

## 6.13 宏源文件格式（Macro Read 读入格式）

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 125 | 宏源文件是命令文件，顶部特殊注释给 Macro Read 当默认参数：`!USER_ENTERED_COMMAND <命令路径>`（用户执行的命令）、`!HELP_STRING[:] <文本>`；保留字必须大写、紧跟 `!`，值不带等号引号。另有 WRAP_IN_UNDO / HELP_FILE（暂不解析） | 📖✅ | macro11.html + 实测用户文件 | `import_user_macros.py` 的 `--file` 解析器 |
| 126 | 参数定义注释可带**限定词**：`!$name:t=type:c=count:d=default`——`t`=类型、`c`=数量（count）、`d`=默认值；参数块以 `!END_OF_PARAMETERS` 结束。`:c=` 位于 t 与 d 之间（实测值 `1`、`1,0`；双值形式的具体语义待确认）。旧正则不认 `:c=` 会把 `:d=` 吞掉 | ✅👤 | 实测用户文件 + 用户确认 | 抽取/导入正则必须容忍 `:c=`；count 原样存档不解释 |
| 127 | 用户宏文件没有 `macro…endmacro` 包裹；文件名与库内宏名无关（Macro Read 对话框单独填 Macro Name） | 📖✅ | macro11.html + 实测 | 条目溯源记文件名，不把文件名当宏名 |
| 128 | 手册原文证实 #122：命令串必须唯一，"You cannot redefine an existing command"，但**可以在任意层级给现有命令加新关键字**（如 `marker generate`） | 📖 | macro11.html Note | 用户命令可扩展原生命令路径（前缀+新关键字）；校验器靠最长前缀匹配 + 用户层注册自动支持 |

## 6.14 宏参数的完整规格（param_default_changes.html）

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 129 | 参数通用格式 `$'name:q1:q2…'`，四种写法：`$name` / `$'name'` / `$name:q…` / `$'name:q…'`。命名规则：字母开头，后续可字母/数字/下划线，**不分大小写**；要拼接文本必须加单引号（`$'part'_1`，否则被当成参数名 part_1） | 📖 | param_default_changes.html | 宏解析器/未来写宏工具 |
| 130 | 限定词全集：T=类型（可带附加数据如 `t=file(*.dat)`）、Range（`GT=r`/`GE=r`/`LT=r`/`LE=r`，仅数值型）、C=数量、D=常量默认、U=上次输入值默认、A=该类型默认对象。**可任意组合、任意顺序**，只在参数**第一次出现**时生效（含注释里），重复时限定的最后一个生效，大小写不敏感 | 📖 | param_default_changes.html | 解析器必须**顺序无关**地拆限定词——旧正则假定 t→c→d 顺序，遇 `t=integer:ge=3:le=8:d=3` 会丢默认值 |
| 131 | Count 语义：`C=0` = 一个或多个；`C=n` = 恰好 n 个；**`C=n,0` = n 个或更多**；`C=n,m` = n 到 m 个 | 📖 | param_default_changes.html | **解决待确认**：`c=1,0` = 至少 1 个（如 rmarker 至少一个 marker） |
| 132 | 默认值三种：`D=value` 常量（不给值就用它）、`U=value` 上次输入值、`A` 该类型默认对象。**没有默认值时用户必须给值** | 📖 | param_default_changes.html | 未来校验"必填"的依据——之前判不了必填是因为帮助不标，宏注释里其实标了 |
| 133 | 参数特性由**第一次出现**决定：无限定词且紧跟 `=` 时**继承前一条命令参数的**类型/范围/数量/默认；否则默认"一个 string、无默认"。这就是参数定义注释必须写在宏文件头部的原因 | 📖 | param_default_changes.html | 写宏工具的规则来源；解析参数注释应只看文件头部 |
| 134 | 值替换：Adams **不转换单位**、原样替换（单位换算由被调命令自己做）；数据库名替换时**展开成全名**（如 `.mod1.left_wheel`） | 📖 | param_default_changes.html | 生成宏正文时对象引用可写短名 |

## 6.15 官方 KB8014517 示例（宏变量写在注释行）

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 135 | `:u=`（updated 默认值）真实用法：`! $cyl_length:t=real:u=(200.0mm)`——值用**括号包裹、可带单位**（如 `200.0mm`） | ✅ | 实测 KB8014517 官方示例文件 | 解析器已支持；写宏工具生成默认值时可带单位 |
| 136 | 参数定义**可以内联在命令正文的第一次出现处**：`length=$cyl_length:t=real:u=(200.0mm)`（官方示例 cylinder_mac_alternative.cmd，头部注释被删成 `! deleted`）。两种写法都合法（事实 133：首次出现决定特性）；官方推荐写头部注释 | ✅👤 | 实测 KB8014517 文件 + param_default_changes.html 的 Tip + 用户确认（两版仅放置位置不同） | **宏文件解析器必须扫正文**——只扫注释头会漏掉内联定义的参数 |
| 137 | `macro read` 命令语法（实测）：`macro read macro_name=.create_cyl file_name="cylinder_mac.cmd" user_entered_command="cyl_create" wrap_in_undo=yes create_panel=yes`。**user_entered_command 会覆盖文件头的 !USER_ENTERED_COMMAND**（文件写 `cylinder`，实际注册成 `cyl_create`） | ✅ | 实测 KB8014517 setup 文件 | 宏文件里的命令路径只是**默认值**；importer 从文件拿到的路径未必是实际注册路径 |
| 138 | KB8014517 是官方 KB 文章（扫描版 PDF，单页=两版宏文件截图对照）：两版**只差在参数定义的位置**——一版在头部注释定义，一版不在头部定义、而是在命令中使用时才定义。文章论证即此对照（"为什么写在注释行"的答案落在事实 133 的官方 Tip：建议在开头注释里显式定义，避免意外结果） | 👤✅ | 用户确认 PDF 内容 + 实测两版文件 | 写宏工具的规则依据：头部注释定义是推荐写法，内联定义合法但需解析器兜底 |

| 139 | 头部有参数定义但**缺少 `!END_OF_PARAMETERS` 时，Adams 接受并继续扫描整个文档**——标记只是可读性约定，不是读入的硬要求 | 👤 | 用户确认（2026-11-13） | 校验器对"缺标记"保持 warning 仅作惯例提醒，消息如实说明"不影响读入" |

## 6.16 体检裁决（2026-11-14 用户确认）

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 140 | 反三角函数（ASIN/ACOS/ATAN/ATAN2）的返回值**跟随当前角度单位**（不是固定弧度/度） | 👤 | 用户确认 | fn-math 第 4 节定稿："返回弧度/返回度"的旧说法全部作废 |
| 141 | `SIGN(x1,x2)` 在 **x2=0 时返回 ABS(x1)**（即 ≥0 分支） | 👤 | 用户确认 | fn-math 陷阱表定稿（旧"-ABS"说法作废） |
| 142 | Body 313 是 Adams **默认旋转序列**；可用 `defaults units orientation_type = [body123/body231/body312/body132/body213/body321/body121/body131/body212/body232/body313/body323/space123/…/space323]`（共 24 种，body/space 各 12）切换 | 👤 | 用户确认 | fn-modeling 第 4 节定稿 + 新增切换命令 |
| 143 | 界面尺寸经验值（+7px 余量、Tab 头 ~25px、start_commands 执行顺序等）来源为**开发中积累的经验规则**，用户认可效果，未经逐条真机复核 | 👤 | 用户确认来源 | cmd-interface 第 10 节标 👤 而非 ✅（未逐条实测） |
| 144 | `TABLE_GET_CELLS(O_table, Start_row, End_row, Start_col, End_col, Behavior, Ignore_trailing_blanks)` —— 7 参数形式为真，3 参数说法作废 | 👤 | 用户确认 | datatable 版定稿；fn-system 版修正 |
| 145 | Car 的 `acar` 命令在帮助里无记录（#77 不变），但 `adams_car/utility_functions.html` 帮助页**真实存在**，介绍 Car 里使用的一些函数 | 👤 | 用户确认 | fn-car 的来源页名标注确认有效 |
| 146 | `PITCH(Object, Ref)` **返回第二旋转角的负值**（即实际俯仰角的相反数，Body 321 序列约定） | 👤✅ | 用户测试确认（2026-11-14） | fn-modeling 第 3 节定稿 |

## 7.1 事件自定义（Adams Car Event）

> 材料：官方帮助 `car_customizing.10.07.html`（Integrating Custom Events into the Event Browser）、
> 官方示例（swept_steer / NHTSA_fishhook / multi_stepped_steer 三框架变体）、用户研究文档与实战记录。

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 147 | Event 三件套架构：**UI 容器(cont) + Python 类(.py) + 宏(mac_*_sub)**，由 Event Browser 统一管理；标准对话框(dbox_ana_ful/sus_sub)经 `parameters='suffix'` 分发到对应容器 | 📖✅ | 帮助页 + 官方示例 | event skill 的总纲 |
| 148 | readin.cmd 注册链四步：`macro read` → 容器 `file command read`（**先 DB_EXISTS 守卫、存在则删**）→ 菜单 `push_button`（commands=`dialog_box display ... parameters='suffix'`）→ `acar toolkit event register` | ✅ | 官方三个示例 readin.cmd 一致 | 校验器的注册链检查依据 |
| 149 | `acar toolkit event register macro=... python_file=... [class_name=...]`；class_name 缺省时按文件名 CamelCase | ✅👤 | 官方示例 + 用户研究 | 注册语法 |
| 150 | Python 类层次：ChassisEvent → FullVehicleEvent→SDIEvent（**整车**）/ ExerciserEvent→Front/Rear/SteerExerciserEvent（**悬架**）。**选错基类 = 属性污染**：继承 SDIEvent 会带 cruise_control/end_time/gear_position 等整车属性传入悬架宏 → "not a valid parameter"（问题 1） | 👤✅ | 用户实战 + 类层次实测 | skill 基类选择表 |
| 151 | 事件类方法契约：`register()`（addMember 声明基类外属性）、`setSIDefaults()`（默认值）、`instructSolver(G=None)`（整车必须构建 DCF；悬架 loadcase 模式可 `pass`）、`output_suffix()`（决定容器匹配）、`nameShort()`（容器名 cont_+它） | ✅👤 | 官方示例 + 用户研究 | 校验器可查方法存在性 |
| 152 | 命名约定：宏 `mac_ana_ful_<suffix>_sub`（整车）/`mac_ana_sus_<suffix>_sub`（悬架）；容器 `cont_<suffix>` 挂在 `.ACAR.dboxes.dbox_ana_ful/sus_sub` 下；suffix 与 `parameters='suffix'`、`output_suffix()` 三者一致 | ✅👤 | 官方示例 + 用户研究 | 校验器可查三者一致性 |
| 153 | 事件宏必备参数：`$caller:t=list(event,none):d=none`（支持 event 模式）、`$error_variable:t=variable:d=.ACAR.variables.errorFlag`、`$output_suffix:t=string`、`$analysis_mode:t=list(interactive,background,files_only):d=interactive` | 👤✅ | 用户研究 + 官方示例 | 校验器必查项 |
| 154 | loadcase 类型号固定含义：**1=Parallel Travel、2=Opposite Travel、5=Static Load、6=Roll Motion**；每个类型有自己固定的参数名（loadcase=6 用 bump_disp/rebound_disp/stat_vert_pos_r，不是 roll_upr/roll_lwr/vertical_force）——不能凭宏参数名猜 | 👤✅ | 用户实战（问题 8/13） | skill 对照表 |
| 155 | **最深坑（问题 13）**：`acar files loadcase create` 的载荷参数**不直接传给 solver**——`gen_load()` 从**试验台架 testrig 的 actuator 当前值**读；必须先 `acar analysis suspension static_load set_inputs`（写入全部力参数）再 create，否则 ACF 里载荷全 0、仿真静默无变形。集成分析必须追踪完整数据流到 solver | 👤✅ | 用户实战排查记录 | skill 陷阱首位 |
| 156 | 事件删除失败 "depends upon it"：对话框变量 `.ACAR.dboxes.dbox_ana_sus_sub.eventUDE` 持有事件引用——先关对话框或 `variable set ... object=(none)` | 👤✅ | 用户实战（问题 9） | skill 陷阱 |
| 157 | Python 文件名不能与安装目录模块冲突（如 `susp_knc.py` 撞 `mdi/afc/.../susp_knc.py`）→ ImportError 指向安装目录；改唯一名 + 注册时显式 `class_name=` | 👤✅ | 用户实战（问题 5） | skill 陷阱 |
| 158 | `evt.set_radio_box()` 默认按显示标签 choices 匹配；Python 属性是内部值时加 `parameter='value'` | 👤✅ | 用户实战（问题 4） | skill 陷阱 |
| 159 | 容器变量 `compatible_testrigs` 决定装配体下拉过滤：悬架 `"__MDI_SUSPENSION_TESTRIG,__MDI_TASA_TESTRIG"`，整车 `__MDI_SDI_TESTRIG`/`__MDI_SPMM_TESTRIG` | 👤✅ | 用户实战（问题 10） | skill 对照表 |
| 160 | 事件 Python API（会话内直接用，无需 import）：`event_set_manager`（EventSetManager 单例）→ EventSet → Event；`.esf` 文件导入导出（`import_event_sets`/`save`）；`evt.execute(mode)` 模式 Interactive/Background/Files_Only/Event_Only | 👤 | 用户研究文档（2025.1） | skill API 章节 |
| 161 | `chassis_event.py` 位置：`<安装>\python\win64\Lib\site-packages\mdi\afc\chassis\chassis_event.py`；官方示例 `from mdi.afc import chassis`，用户模板 `import chassis_event` 两种写法并存 | ✅ | 本机文件系统 + 官方示例 | 溯源位置 |

## 7.2 afc 框架（mdi 包）

> 材料：用户研究文档 mdi_library_overview（源码行号核对级，含诚实性说明 C1~C4）。

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 162 | afc 一句话定位："**Python 事件类 → .adm/.acf 代码生成器 + A/Car 宏桥接**"。执行双路径：A/Chassis 独立模式（build()→run()：afm 翻译 .adm + instructSolver 生成 .acf + 求解器 subprocess）vs **A/Car 集成模式**（acar_event_flag=True → 发宏 `acar analysis instance event execute` → 参数经桥接变宏参数） | 📖✅ | 用户研究文档 + chassis_event.py 源码行号 | skill 框架章节 |
| 163 | AfcKernel 元对象系统（libafckernelc.pyd + Python 层）：`Class.addMember` 注册的参数自动获得**单位换算、XML 序列化（.esf 事件集）、参数对话框、SI/English 双默认值分派**。Member 类型体系：BoolType/FuncType/Enum/FileType/ViewType/单位类型 | 📖 | 用户研究文档 | skill 元对象章节 |
| 164 | 类层次（chassis_event.py 4127 行，行号已核对）：EventSetBase → ChassisFingerprint(tfc.Fingerprint→vfc.Vfc) → ChassisEvent(tfc.Event) → **FullVehicleEvent→SDIEvent**（整车）/ **ExerciserEvent→Front/Steer/Rear**（试验台）。ChassisEvent 注册约 60 个公共成员 + 内嵌枚举 AnalysisMode/AnalysisStatus/ProductName | 📖✅ | 用户研究文档 | skill 类层次图 |
| 165 | A/Car 桥接细节（runAcarEvent）：宏从 `.EVENT_SETS.<set>.evs_<name>.macro_ref.user_command` 取（形如 `acar analysis full_vehicle <type> submit`）；参数经 `param_exclude`（黑名单）、`truth_map`（bool→yes/no）、`param_map`（改名）、字符串加引号 → `execute_cmd(宏调用)` | 📖 | 用户研究文档 | skill 桥接章节 |
| 166 | .acf 构造积木（instructSolver 里的工具箱）：`add_acf_com`/`set_function`/`modify_gforce`/`activate_element`/`deactivate_element`/`set_array`/`call_consub`/`static_equilibrium`/`static_analysis`/`transient_analysis` | 📖 | 用户研究文档 3.5 | skill .acf 章节 |
| 167 | mdi 包环境：`<安装>\python\win64\Lib\site-packages\mdi`（29 MB、1107 文件）；`adamspy.pth` 一行 `mdi/adamspy`（使 `import Adams` 可用）；内嵌解释器依赖启动脚本注入的 `topdir` 环境变量（外部调用报 KeyError） | ✅ | 本机实测（研究文档记录） | 环境事实 |
| 168 | 框架层诚实性边界（研究文档 C1~C4）：setParams 实现在编译扩展（语义为推断）；setGlobals/deactivateAero 的消费方（.vdb 模型模板）安装目录不可见；output_suffix 的 `$output_suffix=` 默认值写入方不可见；readin.cmd 注册流程**已于 2026-12-07 实测**（#196/#203）：注册有效但**仅当次会话**，跨会话持久化必须走 events.pkl | 📖✅ | 用户研究文档 + 2026-12-07 实测 | 前三项进 skill 时标【推断】；"未经实测"标记作废 |
| 169 | **loadcase 只是悬架试验台众多分析工况中的一种**；自定义事件的求解方式由宏决定，并非都涉及 loadcase（整车层走 build 链生成 .adm/.acf，根本没有 loadcase；悬架层也可走其他分析路径） | 👤 | 用户确认（2026-11-14） | skill 不得把 loadcase 当事件核心——只作为"悬架层 loadcase 方式"的参考章节；校验器的 loadcase 检查本来就是条件触发（有 loadcase create 才查），无需改 |
| 170 | **loadcase 集成是用户在 susp_knc 实现中的路径选择**；相关实战经验与踩坑点（#154/#155）适用于走该路径的场景——用于其它工况或其它实现方式时**可能不适用**，应用前需真机确认 | 👤 | 用户确认（2026-11-14） | 知识卡必须标注"经验基础"（来源场景）；单一路径的经验不跨卡外推 |
| 171 | **Car 启动页（`.gui.new_session`）的关闭命令**：`interface dialog_box undisplay dialog_box_name = .gui.new_session`；写进启动脚本（acarAS.cmd），在 `command_server start` 之前执行，standard / template 两种模式都加 | ✅ | 用户真机确认（2026-11-21） | modules.py 里 Car 的 modes 登记表；启动页关闭无问题 |
| 172 | **多版本差异**：已实现的功能都是基本功能，各版本间没有实质区别；仅新版本对个别 cmd 的参数有增加 | 👤 | 用户确认（2026-11-21） | 真机基线仍是 2024_1；遇到版本相关问题优先怀疑"参数增加"，而非功能缺失 |
| 173 | **Car Python API 帮助页与 2024_1 安装不符**：帮助示例 `from msc.ADAMS.acar.utils import backup_file`，但会话内 `dir(msc.ADAMS.acar.utils)` 只有 `Adams`（View API 再导出）与 `leaf_info`，**backup_file 不存在**；fmu_export 顶层只有 `ExportFMU`（编译类，`__module__` 为空，方法 className/export_general_fmu/export_real_time_fmu/export_vtd_fmu） | ✅ | 会话内实测（2026-11-21，用户真机） | 写 Car Python API 文档/知识卡时以**实际安装为准**，不以帮助页为准 |
| 174 | **会话内取结果的正确写法**：`Adams.getCurrentModel()` 返回的是模型对象，结果应直接经它访问 `m.Analyses['Last_Run'].results`；另一种写法 `Adams.Models['model_1'].Analyses['Last_Run'].results`（`Models` 以模型名为键）。**错误写法**：`Adams.Models[m].Analyses[...]`（把模型对象当键塞进 Models） | 👤 | 用户确认（2026-11-21） | adams-python-api skill 的 results-card 示例以此为准 |
| 175 | **Car 实体命名规范补全**：marker 的前缀是 `ma[lrs]_`（l/r/s=左/右/单）；construction frame 为 `cf[lrs]_`。注意 📖 帮助页 `adams_car/components.html` 的前缀表**未列 marker 行**（cf 在表中），ma 前缀为用户确认 | 👤📖 | 用户确认（2026-11-21）+ components.html 前缀表对照 | Car 模型元素全集清单以"帮助前缀表 ∪ 用户补充"为准；枚举 fallback 按前缀过滤时 marker 用 `ma[lrs]_` |
| 176 | **Adams 启动链依赖"cmd 从当前目录搜索可执行文件"**：宿主环境设 `NoDefaultCurrentDirectoryInExePath=1`（VSCode/Claude Code 的安全加固）时，mdi.bat → menu.exe 生成的 `adamsctl_<rand>.bat`（内容为调 subacar.exe）虽在当前目录，按裸名 `call` 却报 `'is not recognized'`——启动 5 秒内夭折、无 aview 进程、无 acar.log、5002 永不监听，表现为 MCP open 卡到超时。判别特征：`call adamsctl_xxx.bat` 失败而 `call .\adamsctl_xxx.bat` 成功。修复：session.py 启动子进程时经 `_adams_launch_env()` 从 env 剔除该变量（交互会话与 run_batch 两处 Popen）。**坑**：Windows 环境变量不区分大小写而 Python 字典键区分——实测键名是全大写 `NODEFAULTCURRENTDIRECTORYINEXEPATH`，过滤必须 `k.lower()` 比较，精确匹配会静默漏掉 | ✅ | 真机复现（2026-11-21：3 次失败 + 剔除后 Car 完整启动、acar.log 出现、5002 LISTENING；另 1 次验证暴露大小写陷阱） | session.py 启动链；View/Car 共用；曾导致 MCP 在 VSCode 环境下所有 Adams 会话打不开 |
| 177 | **Car 实体是 View 原生实体的 UDE 改造（实现层）**：hardpoint=point、construction_frame=marker、communicator=design variable、mount=part（官方前缀表即写 "mt[lrs]_ Mount part"）。实测（2024.1，mdi_front_vehicle）：ci_/co_ 共 52 个全部出现在 variable 枚举与 DesignVariables 管理器（11+41 精确吻合）；mt_ 出现在 Parts；hp_ 在 ground.DesignPoints；cf_ 以 marker 形态在 ground.Markers。含义：View 层 object_type 枚举对 Car 实体部分可达（variable→communicator、part→mount、marker→cf、point→hardpoint），但 hardpoint/construction_frame/communicator/mount 都不是独立 object_type（ValueError）——**前缀过滤仍是唯一全能路径**；这也解释了 `list_info entity` 按枚举名找不到 communicator | 👤✅ | 用户确认实现原理 + 本机实测（2026-11-21） | Car 模型读取知识卡的元素→载体映射表；读取工具设计依据 |

## 7.4 Car 模型读取（会话内自省）验证

> 场景：2024.1、standard 模式、`mdids://acar_shared/assemblies.tbl/mdi_front_vehicle.asy`（MacPherson 前悬架装配），会话 s99cb9c。

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 178 | **Car 会话内取 Car 级对象的正确姿势**：`Adams.getCurrentModel()` 返回 View 的 `Model`（无 subsystems/subsystem_lookup 等 Car 方法）；必须经 `from msc.ADAMS.acar.model import Assembly, Subsystem; Assembly.open(...)` 包装（对已打开装配返回同 full_name 的新 Assembly 对象）。`msc.ADAMS.acar.utils.backup_file` 不存在（#173 再证） | ✅ | 本机实测（2026-11-21） | 读取工具的第一步永远是 Assembly.open/Subsystem.open 包装 |
| 179 | **装配层 API 行为**：`asm.subsystems()` 返回 [testrig(Testrig), 各子系统(Subsystem)]；`asm.subsystem_lookup(major, minor, allow_any)` 按角色定位（无返回 None；minor="any" 命中任意匹配者）；装配级 `Parts` 只有 ground 与 _cv_part（testrig 件），**子系统 part 在 Subsystem 对象上**；`asm.verify()` 存在（含 solver 验证，未实测执行耗时） | ✅ | 本机实测（2026-11-21） | 装配摘要的子系统清单与角色定位来源 |
| 180 | **Subsystem 属性实测**：major_role/minor_role/variant/file/modified/model_class 正常返回；`active` 返回 None；**num_parts=13 与 Parts 集合实际 25 个（含 ground 与 4 个 mount part）不一致**——num_parts 语义待确认，摘要里部件数用 Parts 集合长度 | ✅ | 本机实测（2026-11-21） | 摘要 schema 的部件数字段来源 |
| 181 | **枚举路径结论**：模块级 `get_immediate_children(full_name, object_type)` 与 Subsystem 方法 `get_immediate_children_names(object_type)` 行为一致——View 类型（part/variable/joint/force/geometry/request/spline/marker）可用；**hardpoint/construction_frame/communicator/mount 一律 ValueError**；`get_descendant_names('all')` 全量枚举（本装配 5786 个后代）；前缀过滤（含 ma[lrs]，#175）是唯一全能路径 | ✅ | 本机实测（2026-11-21） | 枚举工具只实现"全量+前缀归类"，不做 object_type 分派 |
| 182 | **硬点读写**：读 = `Subsystem.Parts['ground'].DesignPoints['hpl_xxx'].location`（返回列表）；改 = `s.set_object_value('.ground.hpl_xxx', 'location', 'x,y,z')`——**必须子系统相对名**（绝对全名报 "does not exist under the subsystem"）；改后读回生效、可还原 | ✅ | 本机实测（2026-11-21） | 改造工具的命名约定；help 示例（.ground.hpl_subframe_rear）与实测一致 |
| 183 | `switch_variant(variant)` 返回 Subsystem 自身（default→default 冒烟通过）；`read_property_files()` 返回 Subsystem 自身、无异常 | ✅ | 本机实测（2026-11-21） | 变体切换与属性文件重读可用 |
| 184 | `Subsystem.exportAdmFile(路径不带扩展名)` 返回 True，写出完整 .adm 求解器数据集（本悬架 93KB：单位段 N/kg/mm/s、`adams_view_name=` 注释、257 条 MARKER/PART/JOINT/BUSHING 实体行） | ✅ | 本机实测（2026-11-21） | 会话态→离线文本桥成立；离线深读与证据存档可用 |
| 185 | **communicator 匹配报告**：`acar files assembly info assembly_name="<无前导点模型名>" communicator_report=yes file_name="..."` 写出文本报告（Matched 段：匹配名/输入方位置/输出方来源；Unmatched input/output 段：Class/Minor Role/Matching Name/In Template），落在 Adams cwd。**assembly_name 带前导点报 "No Model named"**；`list_info entity` 按 Car 枚举名找不到 communicator（#177 的必然结果） | ✅ | 本机实测（2026-11-21） | 匹配状态的正规读取通道 = Car 命令+文件，不是 Python API |
| 186 | `Subsystem.DesignVariables` 管理器 237 个键（含全部 pv_ 与 ci_/co_）；`.value` 返回**列表**（如 [0.0]）；`Subsystem.Constraints` 集合键为 Car 短名（jolsph_lca_balljoint、jklrev_lca…） | ✅ | 本机实测（2026-11-21） | 参数读取与约束枚举的集合入口 |
| 187 | **整车覆盖补验**（MDI_Demo_Vehicle，9 子系统）：wh_/ti_/ar_/gs_/ip_/fr_/sw_/bk_ 等 **19 类前缀全部可枚举**（样例：whl_wheel、til_wheel、gss_steering_assist、swl_ARB_pickup、bkl_top_mount）；两个演示模型都不含 bs/ff/gv/lf/mo/ue/loa（清单覆盖，未实测）。**前缀分类器必须用清单模板**（`css_`=三字母前缀、`wh[lrs]_` 展开为 whl/whr、`gra`+3 字母几何）——统一"两字+可选 l/r/s"正则会漏判（whl 被贪心吞成三字组、css_ 被截成 cs[s]_） | ✅ | 本机实测（2026-11-21） | 读取工具的归类器按台账前缀表实现，不用通用正则 |
| 188 | **质量特性可读**：`Parts[name]` 上有 mass（实测 1.611 kg）、cm（返回 Marker 对象）、ixx/iyy/izz、density、material_type 属性 | ✅ | 本机实测（2026-11-21） | 摘要 schema 的 parts 字段解锁 |
| 189 | **joint 连接关系可读**：`Constraints[name].i_marker_name` / `j_marker_name` 返回两端 marker 的全名（实测指向 gel_upright / gel_lower_control_arm2 上的 jx 系列 marker）；`asm.verify()` 在整车装配上 **2.6 秒**返回 `"1"`（返回值语义待确认，耗时说明可作为工作流内自检常态使用） | ✅ | 本机实测（2026-11-21） | 拓扑摘要（谁连谁）+ 自检步的性价比依据 |
| 190 | **多模型覆盖验证汇总**（6 模型：mdi_front_vehicle / MDI_Demo_Vehicle / leaf_spring_example / MDI_Demo_Vehicle_MachineryMotor / mdi_front_vehicle_MachineryGear / _example_susp_leaf 模板）：共实测 **30+ 前缀类**，包括 lf_(638)/ff_(28)/loa_(20)/af_(7)/re_(8)（板簧）、mo_(4)/bu_(20)/gp_/cp_(48)（MachineryMotor）、pf_(121)/jf_(17)/pt_(28)（MachineryGear）、模板内 hp_(31)/cf_(90)/jm_(6)/va_(6)/ar_(28)/bk_(6) 等。**仍未遇样本：bs/gv/ue/nr/cl/cd/fb/fe/gk/gr**——枚举机制已证（'all' 全量+前缀归类），遇含它们的模型再补一条即可 | ✅ | 本机实测（2026-11-21） | 覆盖矩阵定稿依据；读取工具不因缺样本而改设计 |
| 191 | **模板级读取路径**：template builder 模式下 `Adams.getCurrentModel()` 返回普通 View Model（**无** Car 方法，`Subsystem.open` 对模板报 "not a Subsystem"）；枚举用**模块级** `get_descendants(template_full_name, 'all')`（实测 8677 后代）或 `get_immediate_children(full_name, 'all')`（2504）；模板上 View 集合可用（Parts=131/DesignVariables=184/Constraints=26/Forces=160）。`get_type()` 返回 **View 层类型**（Variable/Part/Spring_Damper_Graphic）——给不了 Car 语义，Car 分类仍靠前缀。模块另有 `get_ancestor`/`get_oldest_ancestor`/`exists`/`stoo` 未测 | ✅ | 本机实测（2026-11-21） | 读取工具对模板/装配/子系统用同一套"模块级函数+前缀"路径；模板摘要不需要 Subsystem 包装 |

## 7.5 第一个案例式改造闭环（toe 角参数改造）

> 场景：mdi_front_vehicle，`pvl_toe_angle` 0→0.5°，static_load 前后对照。闭环遵循元层协议（读→问→改→自检→仿真→L3）。

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 192 | **裸 `acar analysis suspension static_load submit` 静默无效**：命令通道下不带参数返回 CMD_OK，但**无分析对象、无任何求解文件**（磁盘全查证）。必须显式给 `assembly=`（不带前导点）与 `output_prefix=`（正斜杠路径）；#108 的"直接跑通"应为带参/GUI 上下文。判别方法：submit 后查 `Analyses` 键与磁盘产物，**不能信 CMD_OK** | ✅ | 本机实测（2026-11-21，闭环复现） | 元层"执行成功≠物理正确"的又一例证；仿真 submit 必须带显式参数 + 事后查证据 |
| 193 | **Car 宏参数带不带前导点取决于参数声明类型（限定词），不是"model 类参数"的规则**：数据库对象类型参数（如 `:t=variable` 的 `$error_variable`，默认值 `.ACAR.variables.errorFlag`，#153）用带点路径；**字符串类型参数按字面取值**——`acar analysis ... submit assembly=".mdi_front_vehicle"` 报 "No Model named" 是因为带点字符串被**字面当成装配名**去查（该名字的装配不存在），`assembly="mdi_front_vehicle"` 才对（#185 同因：`assembly_name` 也是字符串参数）。判别特征：报错 "No Model named 'X' was found" 即该参数是字符串型按名查模型。实操：调 Car 宏前查参数定义（`adams_search_commands` 的 kind 或宏文件 `!$name:t=` 声明），字符串参数不套 View 路径、对象参数必须带点 | ✅👤 | 本机实测两命令 + 用户确认机制（2026-11-24）；原"model 类参数统一不带点"概括作废 | agent 命名转换规则：先看参数类型再定加点——字符串=字面名、db 对象=带点路径；#182（set_object_value 相对名）是 Python API 层，不属本条 |
| 194 | **DesignVariables 直接赋值不置 modified 标记**：`s.DesignVariables['pvl_toe_angle'].value = 0.5` 读回生效但 `s.modified` 仍 False——modified 的语义待确认；自检不能依赖 modified 标记，要读回数值 | ✅⚠️ | 本机实测（2026-11-21）；modified 语义待确认 | 自检清单用"读回对账"而非 modified 标志 |
| 195 | **结果组件取值**：`Analyses[name].results` 的通道如 `testrig.toe_angle` 是 dict `{left, right, TIME}`，组件对象用 `.values` 取列表。**L3 验证数据**：toe 参数 0→0.5° 后，左轮 toe -0.019°→**+0.481°**（Δ=0.500° 精确吻合）、右轮不变（-0.0192°→-0.0192°，pvl 只作用于左轮）、左轮 camber 微变 -0.0362°→-0.0381°（耦合小、物理合理） | ✅ | 本机实测（2026-11-21，两 run 对照） | 参数改造闭环的 L3 参考基线；结果读取路径写入 skill |

## 7.6 事件注册与持久化内部（events.pkl 实测篇）

> 材料：`E:\Work\code\kcppt\docs\adams_event_registration_internals.md`（2026-12-07 现场实测
> Adams 2025_1_1 + 源码/宏 dump 逐字核对 + kcppt 插件 susp_knc 事件修复证据链）。
> 文中【实测】= 本机验证过；【推断】= 由证据反推未直接看到代码；【存疑】= 未定论。

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 196 | 注册表两层结构：`chassis.event_map` 是**纯会话内存** Python 字典（`{plugin: {macro_basename: class}}`），来源①events.pkl 反序列化（官方 23 条）②运行时注册（官方其余 ~45 条，执行源码未定位【推断】在编译产物内）。读取方 `msc/ADAMS/acar/event/event.py` 的 `get_event_class()`【源码】：flatten(event_map) 按 macro 末段精确匹配 → 回退 `hasattr(chassis, name)` → 都不中 KeyError "No class is registered for macro <macro>"。**register 成功只对当次会话有效**：关会话后新会话注册表空（errorFlag=0、事件创建正常） | ✅ | 本机实测（2026-12-07，2025_1_1） | skill registration 卡；持久化预期的纠正 |
| 197 | `events.pkl` 是唯一跨会话载体：路径 `{topdir}/acar/win64/events.pkl`（`acar_event_utils.pickle_path` 给出）；pickle 格式 `{'acar': {macro_basename: <class>}}`；**官方 23 条**（不含 mac_ana_sus_knc_sub）；1310 字节；**会话从不回写**（register 后正常关会话 mtime/内容均不变）；2025_1/2024_1/2025_1_1 三安装**字节级相同**（原件丢失可从同机其它版本拷贝）；内容纯类引用（反序列化时 pickle 自动 import 类模块） | ✅ | 本机实测（2026-12-07，三版本安装对比） | 构建期合并 pkl 的事实基础 |
| 198 | pkl 加载时机**极早**：`mdi/afc/chassis/__init__.py:170` → import `msc.ADAMS.acar.acar_event_utils` → `acar_event_utils.py:44` pickle.load 逐条 import 官方类模块——早于插件数据目录 `{topdir}/kcppt` 进 sys.path、早于 `__main__` 注入 chassis/EventBrowser/event_set_manager/__ACAR_EB 等全局名 | ✅ | 本机实测（2026-12-07，启动 traceback） | 自定义事件类模块位置硬约束的依据（#199） |
| 199 | ①官方 23 条能加载 ⇒ 官方类模块目录 `{topdir}/python/win64/lib/site-packages/mdi/afc/chassis/<子包>/` 在 pkl 加载时刻已在 sys.path（afc 更早步骤或 .pth 所为）【推断】。②**自定义事件类模块必须放官方事件类同目录**（悬架 `.../chassis/suspension/acar/`、整车 `.../full_vehicle/handling/acar/`）；放 `{topdir}/kcppt` 会在启动时报 ModuleNotFoundError | ✅ | 本机实测教训（2026-12-07，kcppt susp_knc 修复） | skill 安装位置硬约束 |
| 200 | **pkl 条目 import 失败的连锁反应（比丢一条严重得多）**：chassis/__init__ 导入中断 → __main__ 注入全部失败（chassis/EventBrowser/__ACAR_EB/event_set_manager 全 NameError）→ Event Browser 按钮报 `NameError: name '__ACAR_EB' is not defined` → 事件创建/修改/对话框**全线瘫痪（官方事件也受影响）**。含义：往 pkl 塞条目 = 对目标机启动环境有硬约束；卸载残留条目同样致命 | ✅ | 本机实测（2026-12-07，启动 traceback） | 安装器必须备份+卸载还原（#206）；合并条目前先验证可 import |
| 201 | 跨会话持久化三死路一活路：插件加载时注册（数据型插件 .bin+_plg.xml **无加载时执行钩子**）、安装时跑一次 register（只进会话内存，#196）、安装时批处理会话改 pkl（需 license、慢、静默安装脆弱）均不可行；**活路 = 构建期合并 events.pkl 随包发布**（构建机开第二个批处理会话：register 验证 + 读原 pkl 合并自己一条 + 写出，目标机零动作） | ✅ | 本机实测方案对比（2026-12-07） | skill 方案表 |
| 202 | 构建期合并姿势（kcppt 案例）：①合并源 = **原装 pkl 文件**（23 条）+ 自己 1 条；**不要** dump 会话 live event_map（会把 ~45 条运行时注册冻结进 pkl）；②合并前用官方 register 宏走一遍验证（pyd 可导入、类可初始化）；③幂等：重复构建只覆盖同一条目；④pkl 条目是类引用、跨版本字节相同，但事件类 pyd 按 python 版本编译——**须按 Adams 版本分别构建**（2019 之类不含该事件的版本跳过注册） | ✅ | 本机实测（2026-12-07，kcppt 出包） | skill 构建流程 |
| 203 | 注册宏内部语义【源码：list_info dump 逐字核对】：`acar toolkit event register` = `.ACAR.macros.mac_too_evt_reg`，内部调 `mac_too_evt_mre`。reg 参数 `$macro:t=macro`/`$python_file:t=file`/`$convert`/`$plugin:t=string:d=acar`/`$class_name:t=string:d=""`/`$error_variable:t=variable:d=.ACAR.variables.errorFlag`；FILE_EXISTS 检查 python_file；`cdb_input2base()` 对 .pyd 也返回干净模块名（register 可直接吃 .pyd）；class_name 留空按文件名 CamelCase。mre 流程：import（已 import 且 class_name 在 globals 时先 reload）→ 挂 `chassis.<ClassName>`（get_event_class 回退链第 2 步由来）→ `chassis.<ClassName>(None)` 类初始化验证（失败 errorFlag=1）→ 写 event_map → 缺 custom_plot/report_template 自动补默认字典。**整个 register 不写数据库、不写 pkl** | ✅ | 源码 dump 逐字核对 + 实测（2026-12-07） | skill 注册语义；校验器四步链检查不受影响 |
| 204 | 事件创建/修改与"残缺壳"：`acar analysis event create name=xxx` → `.EVENT_SETS.<set>.evs_xxx_<output_suffix>`。**类已注册** → 事件带完整 Attr 子树；**类未注册** → 仍生成事件壳（macro_ref 等有、无 Attr、无 class）**且不报错**，报错推迟到 modify/执行（`"class" is neither a field in nor a child of ...`；UDE_Instance vs Database_Root；模态框 `RESPONSE: Return to Dialog Box`）。删残缺壳用 `entity delete`（`acar analysis event delete` 无效） | ✅ | 本机实测 + dump（2026-12-07） | skill 陷阱：db_children 看 Attr 识别残缺壳 |
| 205 | 标准悬架对话框 dbox_ana_sus_sub 的 OK 流程（execution_commands 语义）：`get_macro_suffix(className)` 从宏 USER_ENTERED_COMMAND 提取 suffix → 查 `.event_sets.active.evs_<output_prefix>_<suffix>` 存在性（Windows 路径 260 限制检查、overwrite 确认）→ 不存在 create（`class=(eval($_topgui.className))`）/存在 modify → `evt_ins.execute(analysis_mode, check_overwrite_flag=True)` → 收尾 `eventUDE object=(none)`。`parameters='sus_knc'` 解析为 `cont_$_1`；官方分支 `anym("$_1" == {"stb","knc","knc_tas","eql"})` 说明还有 knc/knc_tas/eql 特殊处理 | ✅ | dump + 实测（2026-12-07） | skill 附录；#156 删除失败机制的解释 |
| 206 | 安装器实践（Inno Setup）：覆盖 pkl 前备份 `events.pkl.msc_backup`（**已存在不覆盖**，保留首次 MSC 原件）；还原必须放 `CurUninstallStepChanged(usPostUninstall)`（卸载器删除被跟踪文件**之后**）——[UninstallRun] 阶段还原会被卸载器随即删除；备份用 CopyFile（FileCopy 弃用）。**备份凭空消失之谜未定论【存疑】**：两种解释（RenameFile 被登记为跟踪文件、重装时连带删；或只是 unins dat 字符串片段），CopyFile + usPostUninstall 在两种解释下均稳健故采用。审计：unins00X.dat 是 utf-16le 文本+二进制混合，可 grep 文件清单与 Run 条目 | ✅ | 本机实测教训（2026-12-07，一项存疑） | skill 安装器节 |
| 207 | 诊断工具箱：`list_info entity/macro ... file_name=` dump 宏/对话框完整命令；`run_python_code("get_event_class('.ACAR.macros.xxx')")` 单探针查注册状态（KeyError=未注册）；`acar_event_utils.event_map`/`pickle_path` 读注册表/定位 pkl；会话内 `pickle.load(events.pkl)` 验证可回载（等效启动加载）；`pickletools.genops` 只读解析 pkl（standalone 直接 pickle.load 会因 import 官方模块失败）；`db_children(".EVENT_SETS.<set>","all")` 看 Attr 子树；acar.log 是启动错误第一现场（pkl 加载失败 traceback 在日志头部） | ✅ | 本机实测（2026-12-07） | skill 诊断表 |
| 208 | mdi.bat `python` 模式（构建工具链）：`adams<ver> python <script>` 生成 `pythonctl_<RAND>.bat`；**从 Git Bash 直接调 .bat 报 `'pythonctl_XXXX.bat' is not recognized`**（原生 cmd 正常）。绕行：直接调 `{topdir}/python/win64/python.exe` + 手工设 `PYTHONHOME`/`PYTHONPATH`（lib;DLLs;site-packages;site-packages/mdi;PySide6）/`TOPDIR`（消 usercustomize 的 KeyError，纯外观）。**纯 python.exe 无法 import 官方事件模块**——涉及 afc/事件类的脚本必须在 acar 会话内用 run_python_code 跑 | ✅ | 本机实测（2026-12-07） | skill 附录；构建机脚本环境 |

## 7.7 xy_plots 后处理线索（2026-12-19 Claude Code 会话实测）

> 来源：Claude Code 会话 `8bb2d14f`（Adams 2024_1，Car，`MDI_Demo_Vehicle` 的 `pulse_steer_imp_imp`）。
> 原始证据：观察者证据快照 `adams-observer/runs/2026-12-19T13-36-23/calls.jsonl` 中
> `call_00_vvyGWh2YlCFZQPgowRUU5510` 的 `adams_run_python` 返回（stdout 与 messages）；
> 仅单会话实测，2026_2 等其它版本未复测——先作为知识线索，使用前用 validate 校验。

| # | 事实 | 状态 | 来源 | 影响 |
|---|---|---|---|---|
| 209 | **`xy_plots curve create` 用已有结果组件作轴时不要同时给 `curve_name`**：`plot_name=plot_t1 curve_name=curve_t1 vaxis_data=<...>.displacement haxis_data=<...>.TIME` → `Adams.execute_cmd` 返回 1，消息原文 `The parameter 'curve_name' is mutually exclusive with one of the previous parameters. The command was not executed.`；去掉 `curve_name` 的同一命令返回 0（成功、曲线自动命名）。仅 `vaxis_data` 且带 `curve_name` 的另一试探也返回 1 并报同一互斥。 | ✅ 实测（单会话） | 2026-12-19 会话 `8bb2d14f` 的 adams_run_python 实验（`call_00_vvyGWh2YlCFZQPgowRUU5510`） | 后处理 `xy_plots` 知识/参考：已有组件引用轴时省略 `curve_name`；写入 `adams_full_vehicle_simulation/references/postprocessing/xy-plots.md`（2026_2 待复测） |
| 210 | **`xy_plots curve create` 中 `create_page=yes` 时，`display_page`、`page_name` 分别都与前面参数互斥**：`create_page=yes display_page=yes page_name=…` → `CMD_FAILED`（`display_page is mutually exclusive with one of the previous parameters`）；去掉 `display_page` 仍有 `page_name` → `CMD_FAILED`（`page_name is … mutually exclusive`）；去掉两者、保留 `create_page=yes` → `CMD_OK`。三条脚本的 `adams_validate_commands` 当时都是 `errors:0 warnings:0`；失败原因来自 Adams 返回的真实 CMD 错误。 | ✅ 实测（2024_1，单会话） | 2026-12-19 会话 `d7fafe95`（14:54:31 / 14:54:38 / 14:54:48）的 adams_run_commands 实测 | 后处理参考补充互斥组合；validate clean ≠ Adams 接受（2026_2 待复测） |
| 211 | **`acar files assembly open` 的 `assembly_name` 不能给裸模型名**：Adams 2024_1 下 `assembly_name="MDI_Demo_Vehicle"` → messages.log 原文 `The assembly file was not found:    ./MDI_Demo_Vehicle`，随后同一 run 还报 `Unable to re-open file named ...run_<时间戳>.cmd` 与 `one of the commands in the file changed the current working directory`。正确写法见 #76：`assembly_name="mdids://acar_shared/assemblies.tbl/MDI_Demo_Vehicle.asy"`（实测成功）；`template open` 的 `template_name` 同样使用 mdids URI。 | ✅ 实测（2024_1） | 一次失败一次成功的对照实验 | `overrides.json` notes 与 `adams_cmd.json` 该记录补 URI 示例；`cmdcheck` 对 open 的裸模型名报 `BARE_MODEL_NAME` error；skill 写明优先 `adams_open(model=…)`；2026_2 待复测 |
| 212 | **通过 .cmd 文件执行时，命令改变 cwd 会让 Adams 无法重开命令文件并弹 Error 模态；模态未关闭前 messages.log 为空**：单条 `acar files assembly open …` 仍走 `file command read` 触发上述 `Unable to re-open file`，`run_commands` 等 300s 后 `UNEXPECTED_RESPONSE`；`adams_detect_dialogs` 1ms 可见 `Error` 窗口但当时读不到内部文本，`adams_get_messages` 返回 `messages:[], size:0`，用户手动点确认后才有错误内容。阻塞期间再调 `adams_get_model_info` 仍等 66s 才 `PY_NO_RESULT`。修复：单条改 inline `send_cmd`；超时+对话框 → `CHANNEL_BLOCKED` 并记瞬态 blocked 状态，后续通道工具立即失败；`detect_dialogs` 附 `dialog_texts`/`dialog_text_available`/`channel_blocked`。 | ✅ 实测（2024_1，单会话） | 2026-12-19 会话 `d94a7779`：`call_01_BOeGnEVY5PvkIofCTSYo0550`、`call_00_FNCwDpeSM625RiSVhkxV8338`、`call_01_fxHmPnRGssfcEwaZVHGs5361`、`call_02_t1TQ1x952AyD6kmZxZp85282`；观察者快照 2026-12-19T15-55-42 | `session.run_commands` 单条 inline、超时探窗、blocked 短路；`_window_text_parts` 尽力读控件文本、自绘显式不可用；skill/instructions 的门禁；2026_2 待复测 |
| 213 | **`acar analysis full_vehicle impulse_steer submit` 的 `steering_input=torque` 时 `maximum_steer_value` 按模型合力矩单位解释**：MDI_Demo_Vehicle（length mm、force N）下传 10、cycle_length=0.1、end_time=5、500步，校验 clean 且 `Termination status=0`，但结果 angle max 0、steering torque −225.43…0.324 N·mm、yaw max 1.69e-4；首轮 .msg steering demand 显示 `control_values 0.000000 / 0.100000 / 0.010000`（=0.01 N·m=10 N·mm）与 `Setting Steering IC -0.225432 newton-meters`。改 `steering_input=angle, maximum_steer_value=45, start_value=0.5, cycle_length=0.5` 后方向盘角峰值 44.39°、横摆峰值 0.0748 rad/s，求解消息回显 0.785398 rad。 | ✅ 实测（2024_1，单会话） | 2026-12-19 会话 `42ada871`：`call_00_wQCc7wEs2PN7Dw1a2XVx8764` 首次提交；`call_00_TaU5zzlfThYzeaVEsG2e9683` 首轮摘要；`call_00_hM5CBbf5fikOHBDW1DHS6792` / `call_00_rOzY05w0viSVvej0CJwV2171` 第二轮 | 写入 overrides notes（检索时带出）；adams-handling-stability/references/conditions/impulse-steer.md；做 torque 输入前按模型单位换算或在 .msg 核对 control_values；2026_2 待复测 |
| 214 | **`xy_plots` 对象的真实数据库路径与 `DBAccess.find_by_full_name` 返回值**：2024_1 本机 `xy_plots template create create_page=yes page_name=page_swa` 生成的 page 全名是 `.gui.ppt_main.sash1.sash2.gfx.page_swa`，plot 是 `.plot_swa`，曲线是 `.plot_swa.curve_1`（不是 `.gui.xy_plots.page_*` / `.gui.xy_plots.plot_*`）。`DBAccess.find_by_full_name(path)` 返回整数句柄：`.gui.xy_plots -> 0` 表示不存在，`.gui -> 1929379840`、`.MDI_Demo_Vehicle -> 非0`；`Adams.evaluate_exp('db_exists("...")')` 返回 1/0。把 0 句柄当 EXISTS 会假阳性。`interface page display page_name=` 必须给 page 全名，错的 `.gui.xy_plots.page_swa` 报 `No Page was found because 'xy_plots' does not exist beneath '.gui'.` | ✅ 实测（2024_1，单会话） | 2026-12-19 会话 `42ada871`：`call_00_qmyItwtUDHuUhprD24tl0392`、`call_00_KBBKWqCvZ9WKshSZIPbG7703`、`call_00_5nvbYyE1oADD8Cbf5znD8554`、`call_00_wtaWth5p4TH3OuKSObQt6655`、`call_00_1VUnk2KDCov1mPRhYOiC1574`、`call_00_PazKB85A5gBrwIH9OcFw6111` | postprocess.md 写入真实路径与句柄约定；adams-python-api 陷阱；验收用 db_exists 的1/0；2026_2 待复测 |
| 215 | **`simulation single_run abort` 不是合法命令**：2024_1 把它发给 Adams 后 messages.log 原文 `'abort' is not a valid keyword. You may have misspelled the keyword or you may be missing a continuation character(&) on the previous line. The command was not executed.`；离线 `cmdcheck.validate_text` 同串：`UNKNOWN_COMMAND`，建议 `simulation single_run reset`。MCP 的 `adams_job_cancel` 曾把它当 best-effort 中止命令发送并回 `abort:"sent"`；需删除，取消仅标跟踪器，不能停已派发 solver。 | ✅ 实测（2024_1，单会话） | 2026-12-19 会话 `42ada871`：`call_00_ET_i69NGpWmmZvdY7LlkGzq1831` 的 abort:"sent"；`call_01_WueyWTXKXSAckucBVNY06344` 的 messages.log error；离线 cmdcheck | `server.adams_job_cancel` 只做跟踪器标记并返回 abort:not_supported / solver_may_still_run:true；skill 写明不能停求解器 |

| 216 | **`acar analysis full_vehicle impulse_steer submit` 的 `road_data_file` 在本机 2024_1 为宏必填，静态 validate 可能漏报**：缺该参数的多行脚本 `adams_validate_commands` → `clean:true, errors:0, warnings:0`；实际 `adams_submit` → 顶层 `ok:false,state:failed,code:MACRO_PROMPT`，message `Adams 宏因缺必填参数终止：Enter road_data_file (required)（命令已结束，无产物会写出）`、无本次求解产物。补 `road_data_file="mdids://acar_shared/roads.tbl/2d_flat.rdf"` → `Termination status=0`、正常结果。 | ✅实测（2024_1，MDI_Demo_Vehicle，单次） | 2026-12-19 会话 `12019281`：validate `call_00_W39wkG8e4zv3WKZnckCi9102`、failed submit `call_00_Qn5y2cYbTA0XcJbfFsfJ9550`、成功 `call_00_5yL9mgeifIsePI252MsN0250`；离线复现 `cmdcheck.validate_text` 仍 clean | 命令搜索 notes、脉冲转向工况卡明确写必填+示例；`adams_cmd.json`/cmdcheck 暂无 required 检查，F-028 仍 open |
| 217 | **interactive 求解失败仍会写出新的 .msg/.res/.adm/.sdl，fresh artifacts 不等于成功**：2024_1 阶跃转向 qstatic=yes、gear1、100km/h·15°（MDI_Demo_Vehicle）→ `adams_submit` 返回 running + `submit_pending_dialog:["Error"]`；`adams_job_wait` 却 `state=done/code=REPLY_OK/ok:true` 且 `result_artifacts_present:true`；`.msg` 实际 `Termination status=-995`、`Static Solution failed to converge`、`Simulation failed`、sse_diff1 Comp Error427.847。用户手动点 Error 后 job_wait 才返回，故“窗口已关后 detect_dialogs=no modal”不能推出没发生过模态/没人工参与。R-016 修复：interactive 分支解析新鲜 .msg，非零 Termination/明确失败文本→failed/SOLVER_FAILED；pending Error + 无 Termination status=0 成功证据→not done。 | ✅实测（2024_1，MDI_Demo_Vehicle，单次） | 2026-12-19 会话 `160b9982`：首 submit j930b0e `call_00_a4SJSvjmjPpmLXT6hPo00433`、job_wait `call_00_9U4dJ8krqxYVfN5qx6G41711`、read_solver `call_00_aXeaPlO5raLBCIaqm7uw8621`；用户19:14:49确认手点Error；修复+回归见 R-016 | `jobs.py` `_fresh_solver_verdict` + interactive 分支；产物只是存在证据不能当成功；仍需真机复测修复后的 job_wait |
| 218 | **`list_info` 导出大量宏时的 "Information" 窗口是输出展示，不是错误/确认弹窗**：Car 2024_1 会话执行 `list_info macro macro_name="*" brief=off file_name=...`（导出约 1874 个宏）时弹出 Information 窗口并**随逐条输出持续刷新**（关掉又会很快重开）；窗口文本经控件树读不到（自绘），回车与坐标点击都关不掉它；命令回执会因窗口存在而丢失（run_commands 返回 CHANNEL_BLOCKED），但**命令本身继续执行**、`file_name` 指向的外部文件**异步写出**（写期间读取会拿到不完整内容——需等大小稳定再消费）。 | ✅实测 + 👤用户确认（2026-12-20 发布演练，2024_1 Car 会话 `sbb9770`） | 会话 `sbb9770`：list_info 17:02 发出 → 17:02 CHANNEL_BLOCKED（窗口 Information）；17:03 文件 4.2MB 但当时合并只解析到 960 条宏（不完整读），同文件稍后解析 1828 条；用户说明窗口为 list_info 输出展示 | `session.run_commands` 的 CHANNEL_BLOCKED hint 加 list_info 特例（提示"命令可能仍在执行，等产物写完"）；README 3.3 注明"等文件写完再合并" | 
## 待确认（禁止进入实现）

| 问题 | 为什么重要 |
|---|---|
| `command_server start` 能否指定端口？多实例能否并存？ | 决定能否多会话 |
| 会话内 `simulation single_run scripted` 的实际行为与返回 | 决定仿真工具形态 |
| `simulation script create` + `write_acf` 的完整工作流 | 决定是否走 scripted 路线 |
| 结果 key 在 request / measure 类实体下的形状（不只是部件的 `_XFORM`） | 决定 `get_results` 是否需要模糊匹配 |
| 2019/2020 等旧版本是否同样支持 `db_*`、`run_python_code`、`EXECUTE_VIEW_COMMAND` | 决定要不要版本分支 |
