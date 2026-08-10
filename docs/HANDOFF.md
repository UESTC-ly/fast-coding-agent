# QQCode LangGraph 最新交接

更新日期：2026-08-10
工作区：`/Volumes/DevExpand/LLM/codeAgent/qqcode-langgraph-cli`
分支：`feature/cli-enhancement`

## 0. 项目定位：后续工作不得偏离

QQCode 的目标是**完成用户任务**，不是追求 FastPath 命中率。

FastPath 是简单/中等任务上的机会型优化：在适用时减少模型调用与 token；
它不是必须经过的前置关卡，也不是独立的产品成功指标。以下三种路径只要隐藏 acceptance
通过，都属于任务完成：

1. 路由器直接选择 FullAgent 并完成；
2. FastPath 直接完成；
3. FastPath 前置阶段没有形成终止性命中，FullAgent 兜底完成。

复杂任务允许直接路由到 FullAgent；`full_only` 的 FastPath 指标是“不适用”，不是失败。
评价系统时必须先报告总体任务完成率，再按路径拆分完成来源。不能为了提高 FastPath
命中率牺牲完成率，也不能拿 `agent_success`、`finish_reason` 或路径字段代替隐藏 acceptance。

当前已观察到的主要架构风险是假阳性：FastPath 一旦被判定成功便终止流程；如果随后
acceptance 失败，FullAgent 不会自动获得兜底机会。优化方向应围绕最终正确性和安全升级，
而不是“尽可能多命中”。

## 1. 当前停止条件

用户已明确要求停止测试：当前 API 有问题，事故裁定为模型/API 侧，不是 Agent 问题。
在用户重新授权前：

- 不运行 benchmark；
- 不发起任何模型调用；
- 不运行单测、全套测试或可选实验；
- 只允许文档整理和只读核验。

最后一次全套测试已被叫停，没有结果。不要把中止的运行写成通过或失败。

## 2. 当前实验结论

完整口径、原始收据和限制见
[FastPath 路由与任务完成实验](EXPERIMENT_FASTPATH_ROUTING.md)。当前正式窄样本为
2 个 fixture、2 个模型、36 条简单/中等 `automatic` 运行：

| 难度 | FastPath 命中 | FastPath 完成 | 直接 FullAgent 完成 | FullAgent 兜底完成 | API/模型事故 | 总体完成 | 排除事故后的 Agent 完成 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 简单 | 3/4（75.0%） | 3/3 | 1/1 | 0 | 0 | 4/4（100%） | 4/4（100%） |
| 中等 | 23/32（71.9%） | 22/23 | 0 | 4/4 | 5 | 26/32（81.3%） | 26/27（96.3%） |
| 合计 | 26/36（72.2%） | 25/26（96.2%） | 1/1 | 4/4 | 5 | 30/36（83.3%） | 30/31（96.8%） |
| 复杂 | 当前未测 | 不适用 | 未测 | 未测 | 未测 | 未测 | 未测 |

必须保留的解释：FastPath 的 1 条未完成没有进入 FullAgent 兜底；它是终止性命中后的
acceptance 假阳性。4 条 FullAgent 兜底是另外的运行，并且 4/4 完成。

本组样本很窄，不能把 72.2% 当作一般任务分布的 FastPath 命中率，也不能据此估计复杂任务。

## 3. 本轮实现状态

### 3.1 acceptance 已改为观察 FullAgent 候选 shadow

旧实现只在 `agent_success=True` 后运行 acceptance。FullAgent 失败时没有 finalize，
候选 shadow 会被丢弃，因此旧数据中 21 条候选从未接受隐藏测试，且已无法恢复。

当前实现由 orchestrator 在 finalize/discard 前暴露候选 shadow，benchmark 在回调中运行
acceptance。这样 `max_turns`、stuck 或 error 结束的候选也会被观察。acceptance/observer
耗时从 Agent duration 中扣除，避免把测试时间记成推理时间。

差分 acceptance 还会复查未修改基线，用来区分候选导致的回归与 fixture/环境本身不可执行。

### 3.2 `agent_success` / `finish_reason` 的“20 条矛盾”已证伪

没有修改 `qqcode/agents/` 的生产逻辑。重新读取原始 `runs.json` 得到：

- 指定的 5 个串行目录：85 条运行，29 条 `max_turns`，其中
  `agent_success=True` 为 0 条；
- 当前两个 results 根目录：52 个 `runs.json`、915 条运行、57 条 `max_turns`，
  同类矛盾仍为 0 条。

当前 FullAgent 的定义仍是 `success = finish_reason == "explicit"`。因此“20 条同时满足”
不是可复现事实，不能据此修改 FastPath 或 FullAgent。已增加不变量回归测试，防止未来出现该组合。

### 3.3 subagent token 仪器已补齐未来链路

trace schema、写入、读取、summary 和 replay 成本合计已加入 `tokens_subagent`。
迁移会为旧数据库补列，但历史上缺失的 606,917 token 阶段归因无法从现有 trace 重建，
旧行只能记 0；不得声称已经回填历史数据。

### 3.4 CLI 接线已有定向测试

新增 CLI 测试覆盖：

- 显式 `--provider` / `--model` 时跳过交互菜单；
- 非 TTY 时跳过启动页和菜单；
- 菜单选择改变后用新 config 构造 orchestrator；
- shell 环境注入。

CLI 文件的定向覆盖率由旧记录的 0% 提升到 22%（237 statements，184 missing）。
这说明关键接线已有覆盖，不代表 CLI 已达到完整覆盖。

### 3.5 benchmark 报告按难度和完成路径拆分

报告现在区分 `fastpath`、直接 `fullagent`、兜底 `fullagent` 和 routing error，
并按简单/中等/复杂汇总。`full_only` 复杂任务明确标记 FastPath 不适用。

## 4. 已完成的验证与当前缺口

以下是已经产生并读过输出的记录，不在本次文档整理中重跑：

| 检查 | 最近记录 | 适用边界 |
| --- | --- | --- |
| 全套 pytest | 754 passed / 2 xfailed | 在最后两处 duration 回归修改之前完成；不是当前树的完整证明 |
| `tests/test_benchmark_evaluator.py` | 22 passed | 在最终 duration 修改之后 |
| `tests/test_orchestrator.py` | 31 passed | 在最终 duration 修改之后 |
| `tests/test_cli.py` | 4 passed | CLI 定向测试 |
| `tests/test_memory.py` | 38 passed | 最终 duration 修改之前；该修改不涉及 memory |
| `tests/test_full_agent.py` | 32 passed | 生产 Agent 未修改 |
| Ruff | `ruff check .` 通过 | 在最终 duration 修改之后 |
| mypy | 48 source files 通过 | 在最终 duration 修改之后 |
| CLI 定向覆盖 | 22% | 237 statements，184 missing |

另有一次探索性的 `ruff format --check` 报告 9 个文件“would be reformatted”；
它不是当前配置的质量门禁，也没有执行批量格式化。

用户叫停后的最终全套 pytest 只运行约 5.6 秒即被终止，没有可报告结果。
恢复工作后，只有在用户重新授权测试的前提下，才可补做当前工作树的全套验证。

## 5. 当前工作树与改动边界

本轮实现尚未提交、尚未推送。实现/测试改动集中在：

- `benchmarks/qqcode_benchmark.py`
- `qqcode/orchestrator.py`
- `qqcode/memory/trace.py`
- `qqcode/memory/replay.py`
- `tests/test_benchmark_evaluator.py`
- `tests/test_orchestrator.py`
- `tests/test_memory.py`
- `tests/test_full_agent.py`
- `tests/test_cli.py`

本次文档整理：

- 原位重写 `docs/EXPERIMENT_FASTPATH_ROUTING.md`；
- 新增本文件；
- 删除被当前证据取代的 `docs/MVP_REPORT.md`。

不要触碰原仓库中处于 `M` 状态的 `README.md` 和未跟踪的 `timeline.md`。
`benchmarks/tasks/real_tasks_v2.json` 是指向另一个项目的 symlink，禁止写入。

## 6. 未完成事项

按优先级保留，但当前全部暂停：

1. 用户重新授权后，补跑当前工作树全套测试；在此之前不能宣称全套通过。
2. API/模型恢复后，设计更广的简单、中等、复杂任务抽样；当前 2-fixture 样本不足以给出总体估计。
3. 决定是否把“路由响应缺少 `decision`”编码成结构化 external incident。
   在此之前保留原始 `mode_used=error` 收据，并在报告层明确裁定，不能改写历史 JSON。
4. 评估 FastPath 假阳性的安全升级机制。当前 1/26 假阳性没有 FullAgent 兜底，
   这是完成率风险；不要把任务改写成单纯提高命中率。
5. 可选的 `opus-5 + skipif --mode full --max-turns 50` 尚未运行。

不可恢复事项：旧门控下 21 条已丢弃 shadow 的 acceptance、历史 subagent token 阶段归因。

## 7. 操作护栏

- 一律使用 `.venv/bin/python`。
- 测试或推送必须带 `PATH="$PWD/.venv/bin:$PATH"`，否则 pre-push hook 会用系统 pytest。
- 禁止 `--no-verify`；macOS 没有 GNU `timeout`。
- 不并发跑多个 benchmark：它们共享无锁的 `benchmarks/.cache/venvs/`。
- 原仓库跑 benchmark 时，不要在 linked CLI worktree 并发跑全套测试；Git worktree 名称会冲突。
- 不混合不同 HEAD、dirty hash、fixture、模型、实验模式或事故口径的分母。
- 原始收据是冻结证据；分类修正写入派生报告，不回写历史运行。
- `qqcode/routing/`、`qqcode/agents/` 目前没有已证实需要修改的问题；没有新回归证据时不要改。
- 提交时遵守仓库 Lore commit protocol；没有明确请求不要 push。

## 8. 已结案，不要重开

- `saferepr` 路由抖动：L1 模型输出非确定性；temperature 已为 0，Anthropic 不支持 seed。
- `click` + `toml==0.10.2`：fixture 解码器在 Python 3.9 下于补丁执行前崩溃；20/20 为环境事故。
- 旧 `importlib` 样本：历史 0/3，只能保留为小样本失败，不能包装成总体复杂任务结果。
- 旧模型可用性：`gpt-5.6` 网关 404，`o1` 与当时并发批次的 `luna` 为 provider 503；不要重试这些已关闭批次。
- billing 退避曾加宽，但相关 51 条运行 `retried_calls` 全为 0，不能把本批结果归因于重试策略。

## 9. 下一位接手者的最短检查表

1. 先读本文件 §0，再读实验文档的指标口径和限制。
2. 先确认用户是否已解除“停止测试”指令；未解除就只做只读工作。
3. 先检查 Git 状态和源码指纹，不把旧收据说成当前树结果。
4. 报告完成率时同时给出三条成功路径；复杂任务的 FastPath 写“不适用”。
5. 每个数字保留分母、事故数和来源；无法验证的内容标为计划或假设。
6. 引用文件行号前重新读取对应行。
