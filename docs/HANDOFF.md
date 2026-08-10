# QQCode LangGraph 最新交接

更新日期：2026-08-10

工作区：`/Volumes/DevExpand/LLM/codeAgent/qqcode-langgraph-cli`

分支：`feature/cli-enhancement`

## 0. 项目定位：后续工作不得偏离

QQCode 的产品目标是**完成用户任务**，不是追求 FastPath 命中率。

FastPath 是简单和中等任务上的机会型优化：适用时减少模型调用和 token；不适用、信心不足
或安全条件不满足时，可以直接进入 FullAgent。以下三条路径只要隐藏 acceptance 通过，
都属于任务完成：

1. 路由器直接选择 FullAgent 并完成；
2. FastPath 直接完成；
3. FastPath 前置阶段未形成终止性成功，FullAgent 兜底完成。

复杂任务允许直接使用 FullAgent；`full_only` 的 FastPath 指标是“不适用”，不是未命中，
更不是失败。最终正确性只由隐藏 acceptance 判定。`agent_success`、`finish_reason`、
`fastpath_success` 和路径字段都不能代替 acceptance。

当前已观察到的主要架构风险仍是假阳性：FastPath 一旦被判定成功便终止运行；如果随后
acceptance 失败，FullAgent 不会获得兜底机会。因此优化优先级必须是最终完成率和安全升级，
而不是把更多任务塞进 FastPath。

## 1. 当前结论

模型任务 benchmark 已停止。v4 任务集整体退役，不再逐题修订、扩样或续跑。它留下的两个
正式尝试分别是 0/57 和 3/57，audit 都是 `incomplete`，不能计算任何效果百分比。

后续目标已经从“修一批题再跑”改为“用密封契约任务做 Automatic vs Forced Full 配对因果
对照”。新方法只在最终完成率不劣、调用成本下降、terminal FastPath 假阳性风险受控三项同时
成立时，才允许写 FastPath 有效。详见
[FastPath 有效性验证方案](FASTPATH_EFFECTIVENESS_TEST_PLAN.md)。

当前实现基线：

- `da4c2808b0d1121df5cd8673e5c2c5eff5cae318`：benchmark 计划、审计、双向预检、
  分层指标和 v3 任务集；
- `10d43c8990f23da3099ec0996fbefdf607c94b7b`：可持久化的 live smoke JSON 收据；
- `9ed84eed1a86e1cd508c3eeb8ffa0d93b9a9eff1`：补审 3 个原有任务并以 runtime-only
  override 将 clean 候选集从 8 扩到 11；
- `43c56c355851df1fee25f6760fe56ad53fd54f7a`：曾以 replacement 修复 7 个 v4 任务；该任务集
  现已退役，这个提交只保留为历史实现边界。

最早 36 条完整模型结果及其全部已有原始收据已经单独冻结，见
[历史完整基线存档](FASTPATH_HISTORICAL_BASELINE.md)。它们不与 v4 中止批次或未来新 suite
合并。

## 2. 四项仪器修复

### 2.1 冻结计划与结构审计

benchmark 在任何网络请求前写入 `plan.json`，冻结：

- HEAD、raw Git status 摘要、`git diff --binary HEAD` 摘要、未跟踪文件路径+内容摘要；
- suite/任务清单、symlink 实际目标内容、derivability 文件哈希；
- provider、model、effort、cycles、mode、max_turns；
- 完整 schedule 和原始 argv。

`runs.json` 每条 trajectory 后原子刷新；`audit.json` 检查 plan digest、缺失/重复/意外 run key、
源码或输入漂移，以及 clean 模型运行缺少 calls/token 的情况。中断批次保留 incomplete 审计，
不会伪装成完整结果。独立审计入口：

```bash
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
  -m benchmarks.qqcode_benchmark_audit benchmarks/results/<batch>
```

### 2.2 双向 fixture 预检，并在模型调用前 fail closed

fixture ready 现在必须同时满足：

1. pinned baseline 的隐藏 acceptance 失败；
2. pinned reference source patch 应用后，同一隐藏 acceptance 通过。

`--execute` 会先对所有选中任务重新做这两步；任一任务未就绪就写
`fixture_preflight.json` 并在 **0 次模型调用**时退出。upstream commit 的完整 diff 仍用于哈希
校验，但参考验证只应用 `allowed_paths` 中的源码 diff，避免隐藏测试被重复应用。

### 2.3 明确 all / clean / measurable 三个分母

`routing_by_difficulty` 对简单、中等、复杂分别输出：

- `all`：所有计划运行；
- `clean`：排除 provider/network/environment/test-conflict 事故；
- `measurable`：clean 且隐藏断言可由题面推出。

每个 cohort 都拆分 FastPath、直接 FullAgent、FullAgent 兜底、routing error、总体完成和
forced FullAgent。Markdown 的 headline 使用 measurable clean cohort，同时保留 all cohort
作端到端诊断，不能只挑更好看的分母。

### 2.4 可配置 live smoke

smoke 不再硬编码模型，必须显式给出 `--provider` 和 `--model`，并把同一 model 固定到所有
tier。任何 recovered `structured_output_errors` 都会使 smoke 失败。可选 `--output` 会原子
写入不含 credential 的 JSON，记录 checks、ledger、时间和前后源码指纹；运行期间源码变化
也会使 gate 失败。

## 3. v4 任务集：已退役

`benchmarks/tasks/qqcode_suite_v4.json` 仍是当前代码里的旧默认入口，但它已经失去运行授权。
在新的 suite 和 execute guard 完成前，不得用默认参数启动模型测试。逐题历史见
[v4 任务集退役报告](TASKSET_REPORT.md)。

必须区分两个事实：

- 退役前曾有 18 个 fixture 完成 baseline-fail / reference-pass 双向预检；
- v4 从未形成完整模型批次，因此没有可报告的效果结果。

停止时本地保留两个 sol / medium 批次：

| 批次 | Preflight | 计划 / 已保存 | Audit | 结论 |
| --- | --- | ---: | --- | --- |
| `qqcode-abba-20260810-150812-056856` | ready 1/18 | 57 / 0 | incomplete，57 issues | PATH 事故；无 trajectory |
| `qqcode-abba-20260810-150932-590657` | ready 18/18 | 57 / 3 | incomplete，54 issues | 用户中止；仅诊断 |

第二个批次三条结果是 acceptance 失败、失败、通过；不能据此计算百分比或解释 FullAgent 能力。
terra 没有启动正式 v4 批次。两个批次都不得与历史 36 条或未来新 suite 合并。

退役是实验边界，不是删除历史：suite、replacement、预检和本地收据继续保留，
`real_tasks_v2.json` symlink 继续只读；但不再修题、不再续跑、不再作为任务来源。

## 4. 停止前的 API smoke 实测

| Provider / model | Checks | Calls | Retry | Structured errors | Tokens |
| --- | ---: | ---: | ---: | ---: | ---: |
| anthropic / claude-sonnet-5 | 5/5 | 4 | 0 | 0 | 7,092 |
| openai / gpt-5.6-sol | 5/5 | 4 | 0 | 0 | 23,133 |
| openai / gpt-5.6-terra | 5/5 | 4 | 0 | 0 | 14,097 |

对应本地 JSON 是 `qqcode-smoke-20260810-131319.json`、
`qqcode-smoke-20260810-gpt-5.6-sol-medium.json` 和
`qqcode-smoke-20260810-gpt-5.6-terra-medium.json`。它们只证明各指定组合在当时的基本 API、
structured output、tool call 和 routing 链路可用，不覆盖 repo provisioning、candidate patch 或
隐藏 acceptance。停止指令后没有再发起模型调用。

## 5. 冻结的历史完整结果

历史正式窄样本仍是 2 个 fixture、2 个模型、36 条简单/中等 `automatic` 运行：

| 难度 | FastPath 命中 | FastPath 完成 | 直接 FullAgent 完成 | FullAgent 兜底完成 | API/模型事故 | 总体完成 | 排除事故后的 Agent 完成 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 简单 | 3/4（75.0%） | 3/3 | 1/1 | 0 | 0 | 4/4（100%） | 4/4（100%） |
| 中等 | 23/32（71.9%） | 22/23 | 0 | 4/4 | 5 | 26/32（81.3%） | 26/27（96.3%） |
| 合计 | 26/36（72.2%） | 25/26（96.2%） | 1/1 | 4/4 | 5 | 30/36（83.3%） | 30/31（96.8%） |
| 复杂 | 未测 | 不适用 | 未测 | 未测 | 未测 | 未测 | 未测 |

必须保留的解释：FastPath 的 1 条未完成是终止性命中后的 acceptance 假阳性，**没有**进入
FullAgent 兜底；4 条 FullAgent 兜底完成是另外 4 条运行。这个历史样本不能回答新任务总体的
命中率或完成率。

这 36 条的全部已有 `runs.json`、report 和 31 个 `trace.db` 已原样纳入 Git，逐文件 hash 和边界见
[历史完整基线存档](FASTPATH_HISTORICAL_BASELINE.md)。详细解释仍见
[FastPath 路由与任务完成实验](EXPERIMENT_FASTPATH_ROUTING.md)。

## 6. 下一步：先实现新方法，不运行模型

新方案是完全独立的 `fastpath-contract-v1`：

- 60 个 sealed simple + 60 个 sealed medium 主任务；
- 每个 task/model 配对运行 Automatic 和 Forced Full，AB/BA 顺序在运行前冻结；
- `gpt-5.6-sol`、`gpt-5.6-terra` 都固定 medium effort；
- 另有 20 个 `must-full` 安全对照和 20 题复测面板；
- 主证明同时要求完成率不劣、调用节省和 terminal FastPath 假阳性上界通过。

任务必须在模型调用前通过 baseline fail、两种合法实现 pass、no-op 与至少 3 个 mutant fail、
独立题面—验收审计。calibration 与 evaluation 按行为族隔离，不复用 v4 或历史两题。

在 task schema、逐轮 candidate patch 持久化、paired statistics、retired-suite execute guard 和
sealed commit 完成独立审查前，禁止 live model run。完整实施和停止条件见
[新实验方案](FASTPATH_EFFECTIVENESS_TEST_PLAN.md)。

## 7. 验证与 Git 状态

最近一次源代码完整验证记录：

- 全套 pytest：`804 passed, 2 xfailed`；
- Ruff：`All checks passed!`；
- mypy（`qqcode` + `benchmarks/qqcode_benchmark.py`）：`Success: no issues found in 48 source files`；
- v4 repaired fixture：7/7 双向 ready（历史；任务集现已退役）；
- v4 候选集：18/18 双向 ready（历史；不是能力结果）；
- 三个 live smoke：均 5/5 checks（只证明当时链路）。

分支尚未 push。提交时使用 `.venv` PATH，禁止 `--no-verify`。

## 8. 操作护栏

- 一律使用 `.venv/bin/python`。
- 测试、commit hook 或 push 使用 `PATH="$PWD/.venv/bin:$PATH"`。
- 不并发跑 benchmark；共享 `benchmarks/.cache/venvs/` 无锁。
- 当前明确禁止任何 v4 live benchmark；旧默认 suite 不等于运行授权。
- 原仓 benchmark 运行时，不在 linked CLI worktree 并发跑全套测试。
- 不写 `benchmarks/tasks/real_tasks_v2.json`；它指向另一个项目。
- 原始收据只追加、不回写；分类修正进入派生报告。
- 历史 36 条 Git 存档不得改写；hash 不一致时先停止并调查。
- 不为某个 task id、模型名或历史错误文本增加特殊成功规则。
- `qqcode/routing/`、`qqcode/agents/` 当前无新增修改。

## 9. 仍未完成

- `fastpath-contract-v1` 尚未实现或密封，任何新命中率和完成率都还是“未测”。
- v4 execute fail-closed guard 尚未实现；在此之前必须遵守本交接的人工禁跑护栏。
- 新仪器还缺逐轮 assistant/tool event 和 candidate patch 的通用持久化。
- FastPath 假阳性后的安全升级机制尚未设计或实现。
- CLI 交互菜单目前只管理 `DEFAULT_PROVIDER` 和 `DEFAULT_MODEL`；base URL 和 API key 仍通过
  项目 `.env` 或 `~/.config/qqcode/env` 配置，交互页不会写 credential。
