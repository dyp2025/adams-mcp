# 设计决定记录

> 只记录**已经定下来**的决定，以及当时的理由。翻案可以，但要在下面留痕。

---

## D1. 工具面只做交互式，不做批处理

**决定**：v1 不实现 `adams_run_batch`。所有能力都围绕"一个活着的交互式 Adams 会话"。

**理由**：批处理是"跑完就走、无会话可附着"，与交互式的失败语义、状态管理完全不同。
两件事一起做会让工具面混乱。等交互式稳定后再单独设计。

**日期**：2026-11-05

---

## D2. 不使用 mock 模式

**决定**：删除 `ADAMS_MCP_MOCK` 这条路径。测试靠 fixtures 和假服务端，不靠"假装成功"。

**理由**：mock 会静默把真实调用伪装成成功。曾经因为忘了关开关，
对着假日志分析过半天。这是最危险的一类工具设计。

**日期**：2026-11-05

---

## D3. 弃用 `query` 通道（TCP 层的表达式求值）

**决定**：不再通过 command server 的 `query` 报文求值。所有表达式求值放进入 Python，
用 `Adams.evaluate_exp()` + try/except。

**理由**：`query` 引用无法解析的对象时**不回响应、永久卡死会话**（实测 ×3）。
而 `evaluate_exp()` 失败只抛 `ValueError`，可捕获，会话存活（实测）。

**代价**：每次求值多一次 Python 脚本往返；换来的是彻底消除卡死风险。

**日期**：2026-11-06

---

## D4. 离线 `.res` 解析不进入 MCP

**决定**：`.res` 的 XML 解析不做成 MCP 工具，保持为独立的库/CLI；
以后可能以独立 package 发布，由 agent 直接 import 调用。

**理由**：它跟 Adams 没有关系——不需要 Adams、不需要 license，纯粹是 XML 数据处理。
塞进 MCP 只是多加一层协议开销，还让 server 耦合 XML 细节。

**边界**：
* 交互式（会话活着）→ 用 Adamspy 直接读 `model.Analyses[...].results`，进 MCP。
* 离线（只有文件）→ 独立库，不进 MCP。
* 两者**必须共用同一个返回结构**，这样将来要合并成本最低。

**日期**：2026-11-06

---

## D5. 命名规则：工具名指向结果，不指向协议

**决定**：`adams_` + 动词 + 用户视角的宾语。禁止 `cmd` / `query` / `payload` 这类协议词。
两个易混工具的参数签名必须互不相交。

**理由**：模型只靠名字、参数、描述选工具。名字有歧义 = 调用错工具。
详见 [`tool-naming.md`](tool-naming.md)。

**日期**：2026-11-05

---

## D6. Adams 语义必须先有来源才能进实现

**决定**：见 [`../AGENTS.md`](../AGENTS.md)。事实台账在 [`adams-facts.md`](adams-facts.md)。

**理由**：开发过程中在 Adams 语义上连错五次，每次都改变了技术路线；
而 MCP 协议层一次都没错。缺的是领域知识，不是协议知识。

**日期**：2026-11-06

---

## D7. 所有工具统一返回信封

**决定**：工具返回值统一为

```
{ok, code, message?, hint?, tool, duration_ms, ...工具原有字段...}
```

由 `envelope.wrap()` 在**注册处**统一套上（`server.py` 的 `_tool` 装饰器：
`mcp.tool()(envelope.wrap(fn.__name__)(fn))`），工具体内部不再各自拼错误结构。

**理由**：此前存在四种返回形状（bridge 的、session 的、results 的、cmdcheck 的），
调用方要写四套判断；而 `ok` 的语义不统一，在后台作业里会直接骗人
（"已受理"和"算完了"是两件事）。

**边界**：

* **只增不删**——原有字段全部保留在原位，老调用方不用改；
* 信封**不占用 `warnings`**——`adams_validate_commands` 已把它用作计数（int），
  将来要统一得单独翻案；
* `ok` 只表示"这次调用本身成功"，计算/作业的结果看 `code` 与后续 `state`；
* 工具体内任何未捕获异常 → `INTERNAL_ERROR`，不冒成 MCP 协议错误；
* `stdout` 上限 64 KB，超出截断并标记 `stdout_truncated` / `stdout_bytes`。

**日期**：2026-11-06

---

## D8. 作业层的锚点是 `run_dir`，不是 `session_id`

**决定**：`adams_submit` 返回轻量句柄，一个作业 = 一个 `run_dir`；
`session_id` 降级为"启动者/可视者"，可以为空、可以比作业先消失。

**理由**：background 提交时命令 0.97 秒就回、求解器是另一个进程、
**GUI 里连 Analysis 对象都不生成**（实测）。以会话为锚的话，作业的产出无处可寻。

**完成判据只有两种**：

* `reply`——命令回执即完成（interactive）；
* `file`——产物出现 + 内容命中 + 大小稳定（background）。

**边界**：

* 作业记录落 `run_dir/job.json`，`adams_job_status` 不依赖内存，MCP 重启后照样能查；
* `{run_dir}` 占位符替换成**正斜杠**路径（Adams 把 `\` 当转义符，见事实 78）；
* 不做调度器、配额、进度条、停滞检测——Adams 算例是小时级，不是 FE 级；
* 派发用短超时（120 秒），求解等待用作业时限，两者分开；
* D1 不变：仍然不做 `run_batch`（background 已经覆盖"无会话长跑"的大部分需求）。

**日期**：2026-11-06

---

## D9. 作业结果按 `job_id` 寻址，MCP 仍然不解析 `.res`

**决定**：`adams_get_results(job_id=…)` 只返回 `results_file` / `msg_file` /
`artifacts` / `reader`，**不返回任何数值**，解析交给独立库（沿用 D4）。

**理由**：D4 的边界是对的——解析是纯 XML 处理，不该耦合进 server。
作业寻址要解决的是"结果在哪"，不是"结果是什么"。

**代价**：纯 MCP 客户端读不到后台作业的数值，必须由 agent 侧调库。
这是明确接受的代价，不是遗漏。

**日期**：2026-11-06

---

## D10. 用 MCP 的协议特性，而不是把所有东西塞进工具

**决定**：

1. **annotations**：17 个工具全部带 `read_only / destructive / idempotent / open_world`
   提示，集中登记在 `server.TOOL_ANNOTATIONS`。漏登记的由
   `tests/test_mcp_surface_offline.py` 直接判失败。
2. **instructions**：全局规则（会话模型、2 秒节拍、两种提交模式的取舍、返回值约定）
   放 server `instructions`，只加载一次；工具描述只讲自己那件事。
   描述总量 6841 → 5949 字符。
3. **resources**：会话、作业、错误码做成只读资源
   （`adams://sessions`、`adams://sessions/{id}`、`adams://jobs`、
   `adams://jobs/{id}`、`adams://errors`）。
4. **错误码**：`envelope.ERROR_CODES` 是公开契约，`adams://errors` 直接读它。

**理由**：这些是协议层现成的机制。客户端要靠 annotations 决定要不要弹审批
（`adams_run_python` 能删文件）、靠 resources 浏览状态、靠 code 表分支。
塞进工具参数里，等于让每个客户端自己猜。

**边界**：

* 不用 `notifications/progress` 与 `notifications/cancelled`：客户端支持度不齐，
  而且后台求解器本来就没有 pid 可杀，做了也是假取消；
* 不用 `outputSchema`：信封是动态字段（不同工具带不同业务字段），
  硬造 schema 会把它锁死成固定形状，得不偿失；
* resources 只读、不订阅：没有 `notifications/resources/updated`。

**日期**：2026-11-06

---

## D11. 接管用户自己打开的 Adams（`adams_adopt`）

**决定**：新增 `adams_adopt(port)`：不启动任何东西，也不依赖 `session.json`，
靠"谁在监听端口"现场认领。接管来的会话 `adopted=true`，行为有两处不同：

* `adams_close` 默认**只解除认领**（`DETACHED`），不杀进程、不停 command server；
* `adams_recover` 直接拒绝（`ADOPTED_SESSION`）——那等于杀掉用户正在用的 Adams。

**理由**：手动打开的 Adams 没有磁盘记录，`attach` 接不回来；但那是**用户的**进程，
里面有他没保存的模型。工具没资格替人家关窗口、停服务、丢改动。

**前提**：那个 Adams 必须先启动 command server（`command_server start`）。
本工具自己启动的会话之所以能用，是因为 `%LOCALAPPDATA%dams-mcpuns\<id>carAS.cmd` 里写了这一句；
手动双击打开的不会执行这个脚本，端口上没人监听，`adopt` 会返回
`PORT_NOT_LISTENING` 并提示怎么做。

**边界**：

* 不新起进程，不占新 license；
* 同一端口已有记录（pid 对得上）就复用，不造重复记录；
* 握手失败（读不到 `prod_info`）也照样接管，`module` 记 `unknown` 并给 `warning`；
* 关掉之后记录仍在磁盘（`status=detached`），可以再次 `adopt` 回来。

**日期**：2026-11-06

---

## D12. 会话事实靠"现查"，不靠文档写死

**决定**：新增 `adams_get_model_info(session_id)` 与资源
`adams://sessions/{id}/model`，一次读出：模型名、**单位制**、零件、分析、是否接管、cwd。

**理由**：单位是**会话事实**，不是工具规则——同一个会话换个模型，长度可能是 mm 也可能是 m，
角度可能是 Degree 也可能是 rad。写进 instructions 或工具描述，第一次换模型就是错的。
唯一安全的方式是每次需要时问一次（一次往返，约 2 秒）。

**单位怎么读**（用户从单位设置面板宏里给的，实测可用）：

```
.system_defaults.<量>            # 索引
.mdi.<量>_s[.system_defaults.<量>+1]   # 字符串表
.system_defaults.units_consistency_factor
```

**边界**：

* 只读：不会改模型设置；
* `parts` 最多回 50 个、`analyses` 最多回最近 50 个（大模型不刷屏）；
* 失败给 `MODEL_INFO_FAILED`（脚本没回数据 / 解析失败），不静默；
* instructions 只写"建模前先查单位"这条**动作**，不写具体单位值。

**日期**：2026-11-06

---

## D13. 版本选择信息在返回里显式暴露：确定性默认 + 显式歧义

**决定**：`adams_open` 的返回增加 `version`（实际选中的版本名）、`mdi_bat`、
`available_versions`（本机可选清单，从新到旧）；`list_adams_installations` 的
`default` 改为与 `adams_open` 共用 `_resolve_mdi` 同一个函数，并增加
`effective_source`。**默认解析顺序不变**（mdi_bat > version > env ADAMS_MDI >
preferred 2024_1 > 最新版兜底）。

**理由**：MCP 工具不能"向用户提问"，提示用户是客户端模型的事。服务端能做的
全部是：把"实际发生了什么"和"有哪些可选"结构化返回，让模型不问用户时行为
确定、问用户时有完整材料。此前 open 的返回只有 `mdi_selected_by`，连版本号
都没有，模型开了会话也答不上"开的是哪个版本"；两处版本解析逻辑各自维护，
存在漂移（设了指向非标准路径的 ADAMS_MDI 时，list 的 default 会错报 newest）。

**日期**：2026-12-07

---

## D14. 默认版本选择只认"已注册"的安装

**决定**：安装扫描按注册表 Uninstall 的 `InstallLocation` 判定 `registered`。
默认偏好（preferred）与最新版兜底只从已注册安装里选；`available_versions` 和
`VERSION_NOT_FOUND` 的清单同样过滤。显式 `version=` / `mdi_bat=` 不受限。
注册表读不了或没有任何注册信息时不过滤（退回全量）——只有拿到肯定性清单才过滤。

**理由**：系统重装后，旧版本的安装目录仍在盘上（扫描得到），但注册表、授权
配置全没了，实际起不来。把它们列进"可用版本"会误导调用方去选一个死的安装。
判定依据：重装前实测本机 19 个扫描目录里只有 4 个有注册项，与用户所述
"重装后仅重装过 4 个版本"一致。

**日期**：2026-12-07
