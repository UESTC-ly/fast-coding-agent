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

## 1. 当前执行边界

用户先前因 API/模型侧异常叫停在线实验；最新指令是先修复仪器，并明确要求不要针对
现有任务做特殊优化。因此当前授权边界是：

- 可以修改仪器，并运行不调用模型的单元测试、静态检查和完整离线测试；
- 不运行 benchmark，不发起任何模型调用，也不运行可选在线实验；
- 本轮没有重新探测 API/模型可用性，不能声称它已经恢复，也不能把旧事故外推为当前实时状态。

当前工作树的完整离线测试已经重新运行并通过，实测结果见 §4。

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

### 3.6 结构化输出异常已在共享契约层统一记录

所有带 `OutputSpec` 的调用现在都由 `BilledClient` 按调用方提供的 schema 递归校验。
缺少必填字段、根/嵌套类型错误、枚举或数值范围错误会产生非重试型
`StructuredOutputError`，并增加 `structured_output_errors`。该计数已贯通 ledger、trace、
benchmark JSON 和 Markdown 报告。

若 provider 已经返回响应和 usage、但 adapter 在本地解析结构化正文时失败（OpenAI 路径），
typed error 会携带该 usage，ledger 仍记录真实 token；上游没有提供 usage 时只记录调用和异常，
不会猜测 token。

这不是对 `decision`、`skipif`、特定模型或现有 fixture 的特殊判断：生产代码只读取
`OutputSpec`，回归测试还明确验证普通的 `KeyError("decision")` 不会因此被归类为 provider
事故。L1 结构化响应失效时沿用路由器原有 fallback；FastPath 结构化响应失效时沿用原有
FullAgent 升级路径。被成功恢复的运行仍按最终 acceptance 计入任务完成分母，同时在仪器中
保留异常计数。

## 4. 已完成的验证与当前缺口

以下命令均在当前未提交仪器改动上使用 `.venv/bin/python`，并实际读取了输出：

| 检查 | 最近记录 | 适用边界 |
| --- | --- | --- |
| 全套 pytest | 774 passed / 2 xfailed | 当前工作树的完整离线测试 |
| `tests/test_billing.py` | 32 passed | schema 校验、计数、usage、非重试与反误判 |
| `tests/test_routing.py` | 19 passed | 四个 L1 必填字段分别缺失时均走既有 fallback |
| `tests/test_benchmark_evaluator.py` | 25 passed | typed incident 与报告输出 |
| `tests/test_memory.py` | 40 passed | trace 往返与旧库迁移 |
| `tests/test_orchestrator.py` | 32 passed | ledger 到 trace 的最终写入 |
| `tests/test_adapters.py` | 45 passed | 两个 provider adapter 的既有契约 |
| `tests/test_cost_ledger.py` | 7 passed | summary 新字段契约 |
| Ruff | `ruff check .` 通过 | 当前工作树 |
| mypy | 48 source files 通过 | `qqcode` 与 benchmark 脚本 |

另有一次探索性的 `ruff format --check` 报告 9 个文件“would be reformatted”；
它不是当前配置的质量门禁，也没有执行批量格式化。

CLI 的 22% 定向覆盖率（237 statements，184 missing）是较早的实测记录，本轮没有重测
coverage；完整 pytest 通过不等于 CLI 达到完整覆盖。本轮没有运行 benchmark 或模型调用，
因此没有新增在线效果数据。

## 5. 当前工作树与改动边界

当前 HEAD 是 `7da18f78620edecd4297fe162640077822d52cbc`，分支相对 upstream ahead 5。
先前 acceptance、trace、CLI 测试、报告与文档整理已经存档在该 HEAD；本次结构化输出仪器
修复尚未提交、尚未推送。当前 dirty 改动集中在：

- `benchmarks/qqcode_benchmark.py`
- `qqcode/memory/trace.py`
- `qqcode/models/billing.py`
- `qqcode/models/errors.py`
- `qqcode/models/openai_adapter.py`
- `qqcode/models/protocol.py`
- `qqcode/orchestrator.py`
- `tests/test_benchmark_evaluator.py`
- `tests/test_billing.py`
- `tests/test_cost_ledger.py`
- `tests/test_memory.py`
- `tests/test_orchestrator.py`
- `tests/test_routing.py`
- 本文件与 `docs/EXPERIMENT_FASTPATH_ROUTING.md`

不要触碰原仓库中处于 `M` 状态的 `README.md` 和未跟踪的 `timeline.md`。
`benchmarks/tasks/real_tasks_v2.json` 是指向另一个项目的 symlink，禁止写入。

## 6. 未完成事项

按优先级保留：

1. API/模型可用性得到单独确认且用户授权在线测试后，设计更广的简单、中等、复杂任务抽样；
   当前 2-fixture 样本不足以给出总体估计。
2. 评估 FastPath 假阳性的安全升级机制。当前 1/26 假阳性没有 FullAgent 兜底，
   这是完成率风险；不要把任务改写成单纯提高命中率。
3. 可选的 `opus-5 + skipif --mode full --max-turns 50` 尚未运行，在线实验暂停期间不要执行。

“路由响应缺少 `decision`”的未来仪器链路已关闭：它由通用 schema 契约识别、计数并
使用既有 fallback。历史 `mode_used=error` JSON 仍是冻结收据，只能在派生报告说明裁定，
不能回写成新格式。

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
2. 区分离线验证与在线实验：当前允许前者，benchmark/模型调用仍暂停。
3. 先检查 Git 状态和源码指纹，不把旧收据说成当前树结果。
4. 报告完成率时同时给出三条成功路径；复杂任务的 FastPath 写“不适用”。
5. 每个数字保留分母、事故数和来源；无法验证的内容标为计划或假设。
6. 引用文件行号前重新读取对应行。
