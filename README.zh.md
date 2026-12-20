# Adams MCP

> [English version](README.md) · 代码注释与内部文档为中文；英文架构总览见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

**通过 MCP 驱动本机真实 Adams（View / Car）GUI 会话的服务器**：起停会话、接管会话、批量执行校验过的命令、派发带证据裁决的求解作业、分层处理弹窗——把"人坐在 Adams 前操作"变成 AI agent 可执行的确定性工作流。

> **English abstract**: An MCP server that drives a real, live MSC Adams (View/Car) GUI session on Windows — session lifecycle, batched command execution with offline validation, solver jobs with evidence-based verdicts, a layered dialog-interaction stack (dedicated `interface`-command route first, message-level clicks/typing, screenshot fallback), and a hallucination-proof knowledge layer. 34 tools, 22 offline test suites, every capability verified on a real machine. Requires your own licensed Adams installation.

---

> **当前状态**：核心机制已实现；系统化测试与不同 Adams 版本的兼容性验证尚未完成，优点是可靠但目前可能稍显啰嗦。

## 1. 定位

用自然语言驱动真实的 Adams View / Car：建模型、改参数、跑仿真、看结果。任务中遇到弹窗，AI 会按情况处理；只有需要你决定时，才会把控制权交还给你。当前Agent 操作Adams软件时并不好用，经常自编命令流或卡弹窗，Adams MCP 的核心是尽量不让 AI 在错误状态下继续往下走：

### 命令检索与校验

命令写法来自本机 Adams 帮助文档与宏导出构建的本地知识库，不靠模型记忆。`adams_run_commands` 默认在发送前离线校验：明确的错误在到达 Adams 前就被拦下；校验本身不占 license、不耗一次命令往返。词表没覆盖的自定义写法，校验会明确提示"不确定"，而不是假装通过。

### 弹窗处理

Adams 的弹窗可能阻塞命令通道。自建对话框优先用 `interface` 命令直接操作；原生窗口用窗口消息完成回车、点击和文本输入，不移动真实鼠标；再不行才截图辅助判断。自动确认会留下记录，仍拿不准的交回给你。

### 注重核对

批内哪条命令出错会明确指出来，只重做那一条；仿真结束时明确告诉你到底算完了没有、有没有正常退出，而不是"命令返回了"就当成功；截图和结果文件也核对真假。每一步要么有证据，要么如实说没成。

## 2. 功能总览

34 个工具 + 6 个资源，按层分组：

| 分组 | 工具 | 说明 |
|---|---|---|
| 会话生命周期 | `adams_open` / `adams_close` / `adams_list_sessions` / `adams_attach` / `adams_adopt` / `adams_recover` / `list_adams_installations` | 起 View/Car（可带 `.bin`/`.asy`/`.tpl`）、跨 MCP 重启接管、接管你自己打开的 Adams、license 管理、多版本选择 |
| 执行 | `adams_run_commands` / `adams_run_python` | 命令批量执行（单次往返约 2 秒，批处理是性能原语）；会话内任意 Python（Adamspy 全接口） |
| 作业系统 | `adams_submit` / `adams_job_wait` / `adams_job_status` / `adams_job_cancel` / `adams_list_jobs` | interactive/background 两种模式；产物判据、超时保护、终态带求解器裁决（`solver_state` / `termination_status` / `effect_verified`） |
| 防幻觉知识层 | `adams_search_commands` / `adams_search_python_api` / `adams_search_functions` / `adams_validate_commands` / `adams_validate_macro` / `adams_validate_event` / `adams_dump_macro` / `adams_get_messages` | 命令/函数/Python API 检索（词表来自真实帮助文档与宏导出）；宏/事件离线校验；消息镜像 |
| 模型与结果 | `adams_get_model_info` / `adams_car_model_summary` / `adams_get_results` / `adams_solver_status` / `read_solver_message` | 单位制等会话事实；结果按会话/作业两种寻址 |
| 对话框层 | `adams_detect_dialogs` / `adams_dialog_confirm` / `adams_dialog_autoconfirm` / `adams_dialog_inspect` / `adams_dialog_click` / `adams_dialog_type` / `adams_screenshot` | 弹窗检测→溯源→对策菜单；专用路线（结构导出 + interface 族直操作）；消息级回车/坐标点击/文本输入；引擎渲染截图（ImageContent 直达模型） |

只读资源：`adams://sessions`、`adams://sessions/{id}`、`adams://sessions/{id}/model`、`adams://jobs`、`adams://jobs/{id}`、`adams://errors`。

### 适用场景

当前实现面向 Windows，需要自有 Adams 安装与授权。作者在测试过程中进行的各类整车、悬架及其它分析使用了配套技能库（计划后续开源）。它追求的不是无人值守地"猜"，而是有边界、有证据地执行。

#### 建模与改参数

在 Adams/View或Car 里建模型、批量改参数，不用一条条手点。

#### 提交仿真

你可以说：

> 打开adams/car，打开一个整车模型，进行一次脉冲转向分析，工作目录位于项目目录下，并且将后处理曲线在adams中绘制出来。

agent 会自己打开装配、确认单位制、按本地知识库检索并校验分析命令，然后派发作业；等待是分段进行的。仿真结束时你会明确知道到底算完了没有、有没有正常退出。过程中弹出的确认、覆盖询问会自动处理并留痕，需要你拍板的才会交回给你。

#### 后处理

求解完成后，agent 可以直接读取结果曲线数据，帮你绘制曲线，导出结果。

#### 接管你已打开的 Adams

让 AI 接管你已经打开的Adams会话另起一个会话：在 Adams 命令窗口执行一次 `command_server start`，再 `adams_adopt`——AI 直接操作你屏幕上这个会话。收工 `adams_close` 只解绑：不杀进程、不丢你未保存的模型。

## 3. 快速开始

**前提**：Windows · Python 3.10+ · 本机装有正版 Adams（View 或 Car，建议 2024.1 及以上）。一台机器同时只支持一个会话（command server 固定 5002 端口）。

> Car 用户注意：`%USERPROFILE%` 必须可写——否则 Car 启动直接 ABORT（`No default writable database exists`），而且表现出的症状是"端口没监听"，很难排查。

### 3.1 安装

```bash
git clone <本仓库>
cd <仓库目录>
pip install -e adams-mcp
```

> 国内网络直连 PyPI 常超时，装依赖时加阿里云镜像：`pip install -e adams-mcp -i https://mirrors.aliyun.com/pypi/simple/ --trusted-host mirrors.aliyun.com`

### 3.2 配置 MCP 客户端

在客户端 MCP 配置里加一条（Claude Code 示例）：

```json
{
  "mcpServers": {
    "adams": {
      "command": "python",
      "args": ["<仓库路径>/adams-mcp/server.py"],
      "cwd": "<仓库路径>/adams-mcp"
    }
  }
}
```

任何 MCP 兼容客户端均可（Claude Desktop 把 [config.example.json](adams-mcp/config.example.json) 合并进 `claude_desktop_config.json`；DeepSeek Harness 有现成补丁 [adams-mcp/dsh-profile.patch.yml](adams-mcp/dsh-profile.patch.yml)）。客户端工具超时要放宽——长算例不能先被客户端掐断。

**选 Adams 版本**。会话级：`adams_open(version="2020")` 按版本名选（"2024.1" 与 "2024_1" 等价，没有该版本返回 `VERSION_NOT_FOUND` + 可用清单；非标准安装用 `mdi_bat` 直接给路径）。全局级：设环境变量 `ADAMS_MDI` 指向 `mdi.bat`（如 `D:\MSC_Software\Adams\2024_1\common\mdi.bat`）。都不指定时自动扫描已注册安装选最新——`adams_open` 返回的 `mdi_selected_by` 说明实际用了哪个，`list_adams_installations` 列出本机已装的。

### 3.3 生成知识库（一次，约几分钟）

命令检索/校验依赖从 **你自己的 Adams 安装**抽取的词表（帮助文档与宏导出属于 MSC 内容，本仓库只带抽取工具、不带数据）。以下命令都在**仓库根目录**跑：

```bash
# ① 帮助文档 → 命令库中间产物（--out 必写：不给就只出统计、不写文件）
python adams-mcp/tools/extract_help_commands.py --help-dir "<Adams安装>\help\adams_view_cmd" --out adams-mcp/knowledge/adams_view_cmd.json
# ② 帮助文档 → 函数库（--help-dir 指到**含** adams_view_fn 的 help 根目录，不要再带 adams_view_fn）
python adams-mcp/tools/extract_help_functions.py --help-dir "<Adams安装>\help"
```

③ Car 与插件命令在帮助里没有记录，只能从会话导出：开一个 Car 会话，在会话里执行
`list_info macro macro_name="*" brief=off file_name="C:/path/macros_all.txt"`
（经 `adams_run_commands` 发送即可，`file_name` 直接写文件，不用截消息窗口）。
**等文件写完**（大小不再增长）再合并；View 会话导出的宏可同样 `--dump` 补充插件命令：

```bash
python adams-mcp/tools/build_command_kb.py --view-kb adams-mcp/knowledge/adams_view_cmd.json --dump C:/path/macros_all.txt --out adams-mcp/knowledge/adams_cmd.json
```

④ Python API 索引（可选，`adams_search_python_api` 用）：设 `ADAMS_HOME` 指向 Adams 安装后运行
（Car 侧补充需先在 Car 会话跑 `tools/dump_car_api_in_session.py`，可用 `adams_run_python` 执行）：

```bash
python adams-mcp/tools/extract_python_api.py
```

详见 [adams-mcp/knowledge/README.md](adams-mcp/knowledge/README.md)（抽取质量报告与来源台账也在该目录）。

### 3.4 验证

```bash
cd adams-mcp
python tests/smoke_test.py        # 离线冒烟，不需要 Adams、不占 license
# 22 个离线套件（tests/test_*_offline.py）同样不占 license；
# tests/*_live.py 需要正版 Adams，是作者的验证脚本
```

然后按顺序做第一次真实使用，任何一步不对先停下排查：

1. `list_adams_installations` —— 列出本机所有版本，`default` 指向你打算用的那个；
2. `adams_open(module="view")` —— 约 15~20 秒返回 `session_id`；超时看返回里的 `diagnostics.logs`；
3. `adams_run_python(session_id, "print(Adams.evaluate_exp('1+1'))")` —— 输出 `2`；
4. `adams_close(session_id)` —— `remaining_pids` 为空。

Car 的验收把第 2 步换成 `adams_open(module="car", model="mdids://acar_shared/assemblies.tbl/mdi_front_vehicle.asy")`。

### 3.5 验收清单

- [ ] 本机有 Adams 且 license 可用
- [ ] 本机已 `pip install -e adams-mcp`（不要复制别的机器的虚拟环境）
- [ ] 冒烟测试输出"全部通过"
- [ ] 客户端配置指向本机真实路径
- [ ] `ADAMS_MDI` 已设（或确认自动选对）
- [ ] open → run_python → close 三连通过
- [ ] Car 用户额外确认家目录可写

## 4. 架构

![架构总览](docs/images/architecture.png)

（图中标签为中文；各层职责见下。矢量源文件：[docs/images/architecture.svg](docs/images/architecture.svg)）

```
server.py      MCP 面：34 工具、annotations、instructions（全局规则一次下发）
session.py     编排层：会话生命周期、执行/作业/对话框/截图编排、阻塞管理
bridge.py      通道层：命令通道协议（cmd:N 回执、等待期窗口检测 hook）
jobs.py        作业层：派发线程、产物判据、求解器裁决、惰性收割
dialogctl.py   窗口层：PostMessage 回车/点击/WM_CHAR、焦点夺取（纯 user32）
screenshot.py  图像层：PrintWindow 抓窗、最小 PNG 编码器、magic bytes 校验
preflight.py   前置检查：分析族→装配层级门禁、output_prefix 冲突
knowledge/     命令词表、函数库、路由注记——本地生成
```

设计原则：

1. **失败是数据不是异常**：统一信封；`ok` ≠ 成功；`hint` 指向具体下一步；成功路径也核对证据。
2. **证据文化**：产物必须校验、求解成功必须见证据、每个能力都有真机验证记录（见 [事实台账](adams-mcp/docs/adams-facts.md)）。
3. **专用优先、通用兜底**：interface 族直操作 → 消息级动作 → 截图，按确定性排序。
4. **韧性闭环**：弹窗阻塞秒级发现 → 对策菜单 → 自动确认留痕 → 恢复自愈。
5. **会话事实优先**：单位制等状态动手前查清。

英文总览：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 文档索引

| 文档 | 内容 |
|---|---|
| [AGENTS.md](adams-mcp/AGENTS.md) | 开发行为准则（"先确认、后实现"的纪律来源） |
| [docs/adams-facts.md](adams-mcp/docs/adams-facts.md) | Adams 事实台账（✅实测 / 📖手册 / 👤确认，逐条编号） |
| [docs/decisions.md](adams-mcp/docs/decisions.md) | 已定案的设计决定 |
| [docs/tool-naming.md](adams-mcp/docs/tool-naming.md) | 工具命名规则 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 架构与设计总览（英文） |
| [tests/README.md](adams-mcp/tests/README.md) | 测试布局：离线 vs 真机（英文） |
| [CHANGELOG.md](CHANGELOG.md) | 版本记录 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 语言政策与参与指南 |

## 常见问题

**`PORT_BUSY`（5002 被占用）**。多半是上一轮 Adams 没关干净：先 `adams_list_sessions` 看是不是自己的，能接就 `adams_attach`，不能接就 `adams_close(force=True)`。

**`NOT_READY`（启动超时）**。返回里有 `diagnostics.logs`。最常见两种：license 弹窗（需要人点）、Car 家目录不可写。

**客户端工具列表里没有 `adams`**。先跑 `tests\smoke_test.py` 排除 server 本身；再查配置 JSON 是否合法、路径是否存在、客户端是否完全退出过。

**中文版 Adams 与乱码**。中文版 Adams 正常使用（命令语言始终是英文）；界面与消息窗口的中文输出由工具按 GBK/UTF-8 解码。控制台乱码要设 `PYTHONIOENCODING=utf-8` 和 `[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()`。

**给 Adams 的路径里不要用 `\`**。Adams 把 `\` 当转义符，`C:\Users\...` 会被吃成 `C:Users...`。工具已经能处理 `{run_dir}`，但你自己拼的命令要写成 `/`。

**绝对不要 `print()` 到 stdout**。stdio 模式下 stdout 就是协议通道，任何多余输出都会让客户端解析失败。日志一律走 stderr。

**沙箱里跑 stdio 会报 `WinError 5`**。受限环境禁止创建子进程管道；`tests\smoke_test.py` 走进程内连接不受影响，真实启动请在普通终端或客户端里做。

**运行时数据越来越大**。每个会话一个目录（含 `.cmd`、日志、`.res`），默认在 `%LOCALAPPDATA%\adams-mcp\runs`。确认没有 Adams 在跑时可以整体清空：`Remove-Item $env:LOCALAPPDATA\adams-mcp\runs\* -Recurse -Force`。

## 许可与免责

- 代码：[MIT License](LICENSE)
- 本仓库与 MSC Software / Hexagon 无关，非官方项目；使用需要你自己的正版 Adams 授权。
- 知识库词表**不在**仓库中，由用户从自己的安装生成（见上）——仓库只提供抽取脚本与质量报告。
- `adams_run_python` 是任意代码执行通道，请只在本机可信环境使用。

## 参与贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。发现问题欢迎提交 issue。
