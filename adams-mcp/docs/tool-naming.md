# 工具命名对照表

> 这份表是**接口契约的一部分**。模型只通过名字、参数、描述来选工具，
> 所以名字的歧义会被直接放大成"调用错工具"。
> 改动任何一个名字，必须同时改这里、装饰器和描述三处。

## 一、对外暴露的工具

| 名字 | 拆解 | 中文 | 具体干什么 | 前提 | 主要返回 |
|---|---|---|---|---|---|
| `adams_open` | adams + **open** | 打开会话 | 启动一个可交互的 Adams 产品进程（`module=`：`view` 或 `car`；`mode=`：Car 的 `standard`/`template`），等 command server 就绪后返回句柄 | 无 | `session_id`、`module`、`product`、`mode`、`process_pid`、`port`、`workspace` |
| `adams_run_commands` | adams + **run** + **commands** | 在会话里执行命令 | 把一批 Adams 命令提交给**已打开的**会话，执行完返回结果；失败时指明是第几条 | **必须先 `adams_open`** | `ok`、`failed_index`、`rejected`、`error` |
| `adams_run_batch` | adams + **run** + **batch** | 后台跑一个脚本 | 独立运行一个 `.cmd` 文件直到结束：不开窗口、不建会话、跑完自动退出 | 无 | `run_id`、`exit_code`、`duration_s`、`log_tail` |
| `adams_close` | adams + **close** | 关闭会话 | 关掉会话、杀掉该进程、释放 license | `session_id` | `stopped`、资源释放确认 |
| `adams_search_commands` | adams + **search** + **commands** | 查命令写法 | 按意图检索本版本帮助里的命令：关键字路径、参数与值类型、枚举、真实示例 | 无（离线） | `results[{command, params, example, source}]` |
| `adams_search_python_api` | adams + **search** + **python_api** | 查 Adamspy API | 按意图检索 Adamspy 的类/函数：模块、签名、简介；写 `adams_run_python` 代码前用 | 无（离线） | `results[{name, qualified, module, kind, signature, brief, doc?}]` |
| `adams_validate_commands` | adams + **validate** + **commands** | 校验脚本 | 校验一段命令脚本：结构、命令、参数名、取值域；分级报 issue | 无（离线） | `ok`、`clean`、`issues[]` |

> `adams_search_commands` 与 `adams_validate_commands` 都是**只读离线**的：不建会话、不占 license、不改 Adams 状态。真正执行仍然只有 `adams_run_commands` 一个出口。
>
> `adams_search_commands` 收 `query`，`adams_validate_commands` 收 `script`——两者签名不相交，也不与 `adams_run_commands`（要 `session_id`）相交。

## 二、每个词的含义（以及它不能用来表达什么）

| 词 | 含义 | 不能用它表达 |
|---|---|---|
| `adams_` | 这些工具都属于 Adams 这个 server，不是通用命令执行 | 不能用在跟 Adams 无关的通用操作上 |
| `open` | **建立一个可反复使用的环境**（有进程、有端口、有状态） | 不等于"启动一次就完"，那是 batch |
| `run` | **执行并等结果**（不是发出去就不管） | 不等于 `send`（只发不等） |
| `commands` | 一批**已经写好的** Adams 命令文本 | 不承诺帮你生成命令；也不区分"一条"还是"一百条" |
| `batch` | **非交互、一次性**：跑完就结束，没有会话可附着 | 不是"隐藏窗口的会话"——后台模式压根没有 5002 服务 |
| `close` | **结束并释放资源** | 不等于 `stop`（只停服务，进程还在） |

## 三、最容易混的一对：commands vs batch

|  | `adams_run_commands` | `adams_run_batch` |
|---|---|---|
| 有窗口吗 | 有（交互） | 没有 |
| 有会话吗 | 有，可反复用 | 没有，一次性 |
| 要 `session_id` 吗 | **要** | **不要** |
| 能连续发几次 | 任意次 | 1 次 |
| 典型场景 | 探索、改模型、边看边调 | 定稿仿真、过夜跑、批量任务 |

**参数签名故意不相交**：一个有 `session_id`、一个没有。模型看参数就能判断该先 `open` 还是直接跑，不用去猜名字里的 commands/batch。

## 四、内部函数（模型看不见，只给代码看）

| 名字 | 含义 | 对应协议动作 |
|---|---|---|
| `send_command` | 发**一条**命令，等回执 | `cmd <文本>` → `cmd: 0/1` |
| `send_command_file` | 发**一个** `.cmd` 文件（一次往返执行整批） | `file command read file_name="…"` |
| `evaluate_expression` | 读一个值回来 | `query <表达式>` → 描述 → `OK` → 数据 |
| `probe` | 探一次，看服务是否应答 | `query 1+1` |
| `wait_ready` | 反复探测直到就绪或超时 | 循环 `probe` |

内部名用英文动词开头即可，因为它们不出现在工具清单里，不会影响模型的选择。

## 五、三条命名规则

1. **`adams_` + 动词 + 宾语**，宾语必须是**用户视角的东西**（会话、命令、脚本），
   不能是协议里的东西（cmd、query、socket、payload）。
2. **参数签名要能自证**：两个容易混的工具，必填参数应当互不相交。
3. **描述必须写"什么时候别用我"**，并指向正确的那一个。

**已知例外**：`read_solver_message`（历史名，无 `adams_` 前缀）——改名会
破坏既有客户端的兼容性，保留原名并在工具描述里注明。新工具一律遵守三条规则。

## 六、为什么不用 `adams_cmd`

`cmd` 在 Adams 语境里有**两个**意思：命令语言，和 `.cmd` 文件格式。
拿它当名字，模型无法判断是"发一条"、"发一个文件"还是"cmd 模式"。
歧义来自名字本身，不是模型理解力。

同理，将来若要暴露"读一个值"，应叫 `adams_read_value` 而不是 `adams_query`：
`query` 会让模型以为这是个安全的数据库查询，而它实际是**一错就把会话打死**的危险操作。
**名字不该把危险的东西描述得安全。**
