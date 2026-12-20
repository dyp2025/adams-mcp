# Adams 命令知识库

> **数据文件不进仓库**（帮助文档与宏导出的抽取内容属于 MSC，本仓库不携带）。
> 首次使用先按下面步骤生成，再回来看文件结构说明。

## 自生成步骤

以下命令都在 `adams-mcp/` 目录跑：

```bash
# ① 命令库中间产物：帮助文档抽取（1105 页 help）——--out 必写：不给就只出统计、不写文件
python tools/extract_help_commands.py --help-dir "<Adams安装>/help/adams_view_cmd" --out knowledge/adams_view_cmd.json
# ② 函数库：帮助文档抽取（--help-dir 指到**含** adams_view_fn 的 help 根目录，不要再带 adams_view_fn）
python tools/extract_help_functions.py --help-dir "<Adams安装>/help"
```

③ 宏命令补充（帮助里没有记录，只能从会话导出）：开一个 Car 会话，在会话里执行
`list_info macro macro_name="*" brief=off file_name="C:/path/macros_all.txt"`
（经 MCP 的 `adams_run_commands` 发送即可，`file_name` 直接写文件）。
**等文件写完**（大小不再增长）再合并；View 会话导出的宏可同样 `--dump` 补充插件命令：

```bash
python tools/build_command_kb.py --view-kb knowledge/adams_view_cmd.json --dump C:/path/macros_all.txt --out knowledge/adams_cmd.json
```

④ Python API 索引（可选）：设 `ADAMS_HOME` 指向 Adams 安装后运行
（Car 侧补充需先在 Car 会话跑 `tools/dump_car_api_in_session.py`）：

```bash
python tools/extract_python_api.py
```

生成结果与开发仓库一致；质量报告见 [EXTRACTION_REPORT.md](EXTRACTION_REPORT.md)、
来源台账见 [PROVENANCE.json](PROVENANCE.json)。

---

**一份文件：`adams_cmd.json`**，2958 条命令、19083 个参数（4.2 MB）。
`acar` 与 `aview` 的 cmd 本质是同一种语言，所以不按来源拆文件；出处写在每条记录里。

另有 **`adamspy_api.json`**（`adams_search_python_api` 的索引）：Adams Python
接口的类/函数/方法（1509 条），两个产品：

- View 侧 Adamspy：签名与 docstring 来自 VSCode 扩展的类型存根（手维护、
  目标 2023.1 接口），类页 URL（`doc_ref`）指向 2024_1 的 Doxygen 帮助；
- Car 侧 `msc.ADAMS.acar.*`（`product=car`）：签名与 docstring 来自内嵌
  Python site-packages 里的 **.py 源码** + 会话内导出（
  `tools/dump_car_api_in_session.py`，覆盖 .pyc-only 的 utils / fmu_export /
  adams_car_api，已合并）；类页 `doc_ref` 指向 `acar/python_api/help`。
  注意帮助页与实际安装有出入（backup_file 不存在，见事实 #173）。

生成器：`tools/extract_python_api.py`。

| 组成 | 条数 | 来源 | 带什么 |
|---|---|---|---|
| View 核心命令 | 1077 | 本机帮助 `help/adams_view_cmd/*.html` | 参数 + 类型 + 枚举 + **示例**（`example`/`format_raw`） |
| Car 与插件命令 | 1881（含 1228 条 `acar`） | 会话里 `list_info macro macro_name="*" brief=off` 导出的宏 | 参数 + 类型 + 枚举 + 默认值，**无示例** |
| 两边都有 | 5 | 帮助与宏互补 | 参数取并集，示例用帮助的 |

`source` 字段说明这条来自哪里：

```jsonc
{ "source": { "kind": "help", "page": "par_cre_rig_nam.html" } }   // 帮助
{ "source": { "kind": "macro" }, "macros": [".ACAR.macros.…"] }    // 宏
```

> Car 的命令在帮助里没有记录——手册自己都这么写。但它以宏的形式存在于会话中：
> 每个宏都有 `User Command:`（对应命令）和参数定义注释。这份数据是**从会话里导出的文本**，
> 不是截图、不是 OCR、不是从二进制猜的。宏正文没有进仓库，只保留结构。
>
> View 侧反过来：核心命令是原生的、帮助里有；宏只补了插件命令（`vpg_tire`、`mdi acontrols` 等）
> 和帮助漏掉的个别参数（如 `plot_slice create` 的 `overlay_curves`）。

这份数据只描述**命令长什么样**，不描述"先建模型再建部件"这类流程。流程是模型自己决定的，工具只负责"这么写对不对"。

---

## 一条记录怎么读

```jsonc
{
  "keywords": ["part", "create", "rigid_body", "name_and_position"],
  "params": [
    { "name": "part_name",  "kind": "object",  "raw": "a new part",  "from": "format" },
    { "name": "ground_part","kind": "bool",    "raw": "boolean",     "from": "format",
      "options": ["yes", "no"], "options_source": "dictionary" },
    { "name": "planar",     "kind": "bool",    "raw": "yes",         "from": "example" }
  ],
  "example": "part create rigid_body name_and_position & part_name = part__1 & …",
  "format_raw": "part_name = a new part ground_part = boolean …",
  "source": { "kind": "help", "page": "par_cre_rig_nam.html" },
  "version": "2024_1",
  "has_format": true
}
```

| 字段 | 含义 | 不能拿它当什么 |
|---|---|---|
| `keywords` | 命令身份：有序关键字路径，校验时按最长前缀匹配 | 不是标签集合，顺序有意义 |
| `params[].name` | `参数名=` 里那个标识符（统一小写，Adams 大小写不敏感） | — |
| `params[].kind` | 归一后的值类型：`integer`/`real`/`string`/`object`/`bool`/`enum`/`tuple`/`expression`/`literal`/`unknown` | 不是业务含义 |
| `params[].raw` | 帮助里的原话（`a new part`、`existing marker`…），用于回查 | — |
| `params[].from` | `format` = 帮助的 Format 段；`example` = 只在示例里出现（说明 Format 漏写） | 不表示必填 |
| `params[].options` | 枚举取值域 | **空数组/缺失 = 没有证据，不是"随便填"** |
| `params[].options_source` | `dictionary`（扩展词典）/`format`（手册内联）/`format+dictionary`/`override` | 来源不同，置信度不同 |
| `params[].arity` | `tuple` 的元素个数（`location`/`orientation` 是 3） | — |
| `example` | 帮助里的示例原文（`&` 续行保留） | 示例也可能有笔误 |
| `format_raw` | Format 段原文，审计用 | — |
| `source` | 出处：帮助页 / 教程 / 实测 | 不同出处的可信度不同 |
| `has_format` | 该页没有可解析的 Format 段（占 132/1105） | — |

**已知边界**（都是实测出来的，不是推测）：

1. **`Format` 不是完整的参数表**：`part create rigid_body name_and_position` 的 `planar` 只出现在 Example 里。
2. **不标必填/可选**，所以校验器**不会**报"缺参数"。
3. **样例文本属于 MSC 帮助内容**，随仓库分发前需自行确认授权。
4. 只覆盖 **2024_1**；版本间参数会变，换版本必须重新抽取。

---

## 手工修正：`overrides.json`

抽取产物整份覆盖是安全的，**手改请写在这里**，重跑抽取会叠加、不会丢。
文件分两段：

* `type_map`：按**帮助里的原始类型说法**全局归一。同一个说法会出现在很多命令里
  （`velocity` 出现 40 次），逐条改不现实，所以单独一层。
* `commands`：针对**某一条命令**的修正（补参数、改枚举、删参数）。

```jsonc
{
  "type_map": {
    // 帮助写 "velocity"，实际是一个值（👤确认），不是三个分量
    "velocity": { "kind": "real" },
    // 帮助没给取值表的地方，按用户给的写全
    "display_frame": { "kind": "enum",
                       "options": ["model_input","equilibrium","contact","forward","backward"] },
    // 只确认"是枚举"、完整取值未知 → 不写 options，就只查名字
    "gse_flag": { "kind": "enum" },
    // 只接受单个值；多值写法（x, z, psi）非法
    "exact_coordinates": { "kind": "enum",
                           "options": ["x","y","z","psi","theta","phi","none","all"] }
  },
  "commands": [
    { "keywords": ["part","create","rigid_body","name_and_position"],
      "add_param": { "name": "planar", "kind": "bool" },
      "note": "2024_1 帮助 Format 漏写，Example 里有（用户确认）" },

    { "keywords": ["simulation","single_run","transient"],
      "set_options": { "type": ["dynamic","kinematic","static","auto_select"] } },

    { "keywords": ["..."], "drop_param": ["obsolete_param"] }
  ]
}
```

规则：
* `type_map` 的键是**帮助原文的类型说法**（小写比较），不是参数名；
* `commands[].keywords` 必须与记录里的完全一致（小写、空格分隔）；
* 每条尽量写 `note`——下一个人要知道它凭什么存在；
* `add_param` / `set_options` / `drop_param` 可单用也可组合；
* 旧格式（顶层直接是数组）仍然兼容，等价于只有 `commands`。

---

## 重建

```powershell
.\.venv\Scripts\python.exe tools\extract_help_commands.py --census   # 只看统计
.\.venv\Scripts\python.exe tools\extract_help_commands.py --out knowledge\adams_view_cmd_2024_1.json
```

抽取器只读帮助目录，不启动 Adams。换版本时改 `DEFAULT_HELP` 与 `VERSION`，产物另存文件名。

---

## 校验器：`cmdcheck.py`

```powershell
.\.venv\Scripts\python.exe cmdcheck.py <script.cmd>     # 打印 JSON，有 error 时退出码非 0
```

返回 `{ok, clean, errors, warnings, issues[]}`：`ok` 表示没有 error（可以拿去跑），`clean` 表示一条意见都没有。

**判级原则**：能从文本自身证明的 → `error`；依赖词表/知识的 → `warning`。
因为命令词表来自帮助、而帮助已知不完整，所以"不在词表里"不能当成"不存在"。

| 检查 | 级别 | 代码 |
|---|---|---|
| 括号不配平、字符串没闭合 | error | `UNBALANCED_PAREN` / `UNTERMINATED_STRING` |
| `if/for/while` 没有 `end`、孤立 `end`/`else` | error | `UNCLOSED_BLOCK` / `STRAY_END` / `STRAY_BRANCH` |
| 结尾悬空 `&`、整条没有关键字 | error | `DANGLING_CONTINUATION` / `NO_KEYWORD` |
| 同一参数重复、参数空值 | error | `DUPLICATE_PARAM` / `EMPTY_VALUE` |
| 命令拼错（与已知命令很接近） | error | `UNKNOWN_COMMAND` + 建议 |
| 命令表里查不到、也不接近 | warning | `UNKNOWN_COMMAND`（可能是 Car/自定义命令） |
| 未知参数名 | **warning** | `UNKNOWN_PARAM` + 建议（`cm` → `center_of_mass_marker`） |
| 手册内联枚举越界 | error | `BAD_OPTION` |
| 词典来源的枚举越界 / 布尔值可疑 | warning | `BAD_OPTION` / `BAD_BOOL` |
| `location`/`orientation` 分量数不对 | warning | `TUPLE_ARITY` |
| 命令用了缩写（命令文件应写全称） | warning | `ABBREVIATED` |
| 缩写能展开成多条命令（缩写不唯一） | warning | `AMBIGUOUS_ABBREVIATION` |
| 枚举值写了唯一缩写（`deg`→`degrees`、`dyna`→`DYNAMIC`） | 不报 | 缩写唯一即合法 |

不判的东西：**必填/可选**（帮助不标）、命令之间先后依赖、对象是否真实存在（那需要会话）。


---

## 用户层：`user_cmds.json`

原生词典（`adams_cmd.json`）是抽取产物，**不要手改**。用户自己的东西全在
`user_cmds.json`（加载时叠加，见 `kbload.py`）：

| 段 | 用途 | 谁写 |
|---|---|---|
| `patch` | 修复既有命令里不确定的参数（按命令路径定位，覆盖参数规格） | 手写（每条带来源标记） |
| `commands` | 用户宏实现的新命令（事实 121：cmd = 宏的 execute command） | `tools/import_user_macros.py` 生成 |

导入新宏：

```powershell
# 路线一：宏源文件直读（事实 125~127，不需要 Adams 会话）
.\.venv\Scripts\python.exe tools\import_user_macros.py --file E:\plugin\macro\mac_foo.cmd
.\.venv\Scripts\python.exe tools\import_user_macros.py --dir E:\plugin\macro

# 路线二：会话导出（宏只在 Adams 数据库里、没有源文件时，事实 102）
.\.venv\Scripts\python.exe tools\import_user_macros.py `
  --dump runs\<id>\macros_all.txt --macro <宏短名> [--macro ...]

# 删除
.\.venv\Scripts\python.exe tools\import_user_macros.py --remove "<command path>"
```

生效无需重启：检索/校验的词表缓存按文件 mtime 失效。

**信任阶梯**：`format`/`override` → error；`dictionary`/`user` → warning。
用户层条目的取值域校验**永不判 error**——误录的最坏后果是噪音。

**冲突**：用户宏与原生命令不可能同名（事实 122，Adams 拒绝读入），
加载时检测到同路径即警告 + 跳过（原生优先）。
