# CLI Enhancement Plan

此分支用于实现 CLI 交互优化，**不影响核心路由/agent逻辑**。

## 四项需求

### 1. 改入口命令为 `qqcodecli` ✅ 简单
- 修改 `pyproject.toml` 第 28 行：`qqcodecli = "qqcode.cli:main"`
- 重装后全局命令变更

### 2. `--repo` 默认当前目录 ✅ 已实现
- `cli.py` 第 39 行已是 `Path(".")`
- 无需改动

### 3. 交互式模型配置 📋 待实现
- 启动页显示当前配置
- 按 `m` 进入配置菜单
- 修改写入 `~/.config/qqcode/env`
- 不碰项目 `.env`

### 4. 流式输出 ⏸️ 推迟到 v1.1
- 需改 `ModelClient` 增加 `stream()` 方法
- 需统一 Anthropic/OpenAI 的 chunk 格式
- 估计 ~400 行 + 测试
- 风险：两家 API 的流式细节有差异

## 实施顺序

1. **Phase 1（立即）**: 改入口名 `qqcodecli`
2. **Phase 2（1-2小时）**: 启动页 + 配置菜单
3. **Phase 3（v1.1）**: 流式输出

## 测试策略

- Phase 1-2 只改 `cli.py`、`repl.py`、新增 `splash.py`
- 核心测试（671 passed）不受影响
- 新增 `tests/test_splash.py`

## 当前状态

- ✅ 分支已创建：`feature/cli-enhancement`
- ✅ worktree 已建：`/Volumes/DevExpand/LLM/codeAgent/qqcode-langgraph-cli`
- ✅ venv 已就绪
- ⏳ 等待推送到远程
