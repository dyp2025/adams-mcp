# 帮助侧抽取报告（Adams 2024.1）

> 对外只有一份命令库 [`adams_cmd.json`](adams_cmd.json)（2958 条，帮助 + 宏合并）。
> 本文件只记录**帮助那一路**的抽取质量；宏那一路见 [`PROVENANCE.json`](PROVENANCE.json)。

## 一、数字

| 项 | 值 | 说明 |
|---|---|---|
| 帮助页 | 1105 | `help/adams_view_cmd/*.html` |
| 记录 | **1077** | 28 组重复页已按关键字路径合并 |
| 参数总数 | **6560** | Format 6164 + 仅示例 396 |
| 有 Format 的页 | 959 | 118 页没有可解析的 Format |
| 完全没有参数 | 92 | 多为无参命令或非命令页 |
| 类型未归一 | **741（11.3%）** | 已应用 17 条用户确认的类型映射；其余保留 `unknown`，不猜 |
| 仅示例里出现的参数 | 396（分布在 158 条记录） | `planar` 就是典型：Format 漏写 |

类型分布：`object` 2048、`real` 1001、`string` 873、`unknown` 741、`integer` 596、`enum` 505、`bool` 394、`tuple` 201、`expression` 112、`literal` 89。

## 二、抽对了的证据

`part create rigid_body name_and_position`（帮助 Format 里**没有** `planar`）：

```
part_name              object   [format]  a new part
ground_part            bool     [format]  boolean          opts=[yes,no]  ← 词典补充
location               tuple    [format]  location         arity=3
relative_to            object   [format]  an existing model, part or marker
exact_coordinates      unknown  [format]  exact_coordinates
planar                 bool     [example] yes               ← 只在示例里
```

`simulation single_run transient`：

```
type          enum     [format] DYNAMIC/ KINEMATIC/ STATIC/ AUTO_SELECT   ← 手册内联枚举
initial_static bool    [format] boolean                                   ← 词典补 yes/no
forever        literal [format] true                opts=[true]
number_of_steps integer / step_size real / end_time real / duration real
model_name     object  [format] existing model name
```

## 三、已知问题（都不影响"能查、能校验"，但要知道）

1. **118 页没有可解析的 Format**：集中在 `interface`(23)、`undo`(6)、`executive_control`(5) 等，
   多为非命令页或帮助本身缺段落；这些记录仍可用（有示例），但校验只能查关键字路径。
2. **92 条记录没有任何参数**：如 `continue`、`animation record stop`——本来就是无参命令或页面缺 Format。
3. **883 个参数类型是 `unknown`**：长尾里的高频项是 `velocity`(40)、`angular_vel`(26)、
   `all_components`(13)。它们是"像三元组但没把握"的类型，**故意没映射**——宁可少校验，不可误报。
4. **帮助自身有笔误**：`ana_col.html` 的 Format 把 `analysis_name` 拼成 `analyis_name`，
   示例里拼写正确。抽取器把两个都保留了（fail-open），需要在 `overrides.json` 里裁决。
5. **示例不是规范**：`xy_plots template delete subtitle` 的示例实际写的是另一条命令
   （`xy_plots template delete plot ...`）。所以示例只用来**补参数名**和**猜 value 形态**，
   从不用来确定枚举取值域。

## 四、下一步（M2 校验器）

验收标准已定：拿工作区里跑通过的 `MODEL_1.cmd`（292 行、125 处 `&` 续行）做金标准，
**必须零 error、零 warning**；再人为注入 `simulate`、`cm=`、`write_to_terminal=yes`
这类错误，要求逐条报出。

## 五、重跑

```powershell
.\.venv\Scripts\python.exe tools\extract_help_commands.py --census
.\.venv\Scripts\python.exe tools\extract_help_commands.py --out knowledge\adams_view_cmd_2024_1.json
```

手工修正写在 [`overrides.json`](overrides.json)，抽取后叠加，不会被覆盖。
