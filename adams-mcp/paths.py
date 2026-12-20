# -*- coding: utf-8 -*-
"""Shared runtime paths: session workspaces and job records.
共享路径:运行时数据目录(会话工作区、作业记录)。

默认位置在用户数据目录,而不是仓库目录:
    Windows : %LOCALAPPDATA%\\adams-mcp\\runs
    其它    : ~/.adams-mcp/runs
可用环境变量 ADAMS_MCP_RUNS_DIR 覆盖(测试用)。
"""
from __future__ import annotations

import os
from pathlib import Path


def default_runs_dir() -> Path:
    env = os.environ.get("ADAMS_MCP_RUNS_DIR")
    if env:
        return Path(env)
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "adams-mcp" / "runs"
    return Path.home() / ".adams-mcp" / "runs"
