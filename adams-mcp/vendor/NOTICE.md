# 第三方数据与代码来源声明

本项目在 `vendor/` 下包含来自 **MSC Adams VS Code 扩展**（`savvyanalyst.msc-adams`）的数据文件。

## 上游信息

| 项 | 值 |
|---|---|
| 扩展名 | `savvyanalyst.msc-adams`（显示名 MSC Adams） |
| 作者 | Ben Thornton |
| 仓库 | https://github.com/bthornton191/adams_vscode |
| 许可证 | **MIT** |
| 版权 | Copyright (c) 2023 Ben Thornton |
| 许可证原文 | [`MSC-ADAMS-VSCODE-LICENSE.txt`](MSC-ADAMS-VSCODE-LICENSE.txt)（按字节原样复制） |

## 引入了什么

| 文件 | 原始路径 | 用途 |
|---|---|---|
| `adams_view_commands/structured.json` | `resources/adams_view_commands/structured.json` | Adams View 命令 → 参数名映射，用作命令合法性校验与 `help` 查询 |
| `adams_view_commands/argument_options.json` | `resources/adams_view_commands/argument_options.json` | 命令参数的候选值 |

**没有**引入该扩展的任何代码（`.js` / `.ts`）。`bridge.py` 是针对 Adams View Command Server 的独立实现，仅以该扩展作为**协议行为的参考**，未复制其源码。

## 合规约定

1. 上述数据文件**按字节原样复制，不做任何修改**。若上游更新，重新运行 `tools/vendor_from_vscode.py` 覆盖，禁止手工编辑。
2. MIT 许可证原文与版权声明完整保留在 `vendor/MSC-ADAMS-VSCODE-LICENSE.txt`。
3. `vendor/PROVENANCE.json` 记录每次复制的来源路径、插件版本、SHA256 与时间，可随时核对文件是否仍与上游一致。
4. 若本项目将来以任何形式分发，必须同时分发上述许可证原文与版权声明。

## 为什么复制而不是原地读取

插件目录 `%USERPROFILE%\.vscode\extensions\savvyanalyst.msc-adams-*` 会随插件升级、降级、卸载而消失或改名。项目不能在运行期依赖一个会被外部工具改动的目录，因此把需要的部分固定到仓库内并记录来源。

## 如何刷新

用你**自己的** PowerShell / cmd 跑一次（需要对项目目录有写权限）：

```powershell
cd E:\adams_mcp\adams-mcp
.\.venv\Scripts\python.exe tools\vendor_from_vscode.py
```

脚本会在源文件缺失时直接失败，不做部分复制；复制后逐文件校验 SHA256 与上游一致。
