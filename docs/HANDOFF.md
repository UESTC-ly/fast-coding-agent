# QQCode LangGraph 最新交接

更新日期：2026-08-11

工作区：`/Volumes/DevExpand/LLM/codeAgent/qqcode-langgraph-cli`

稳定发布：`main` / `v1.3.0`（由 `feature/cli-enhancement` 快进合并）

## 0. 项目定位：后续工作不得偏离

QQCode 是一个**通用的、仓库感知的 CLI Agent**。裸命令 `qqcodecli` 进入统一交互页；
用户不需要先选择“聊天模式”或“任务模式”。同一个输入可以是闲聊、知识问答、代码解释
或仓库修改请求，由 LLM 根据请求自行选择直接返回文本，还是调用工具读取、修改和验证仓库。
工具是 Agent 的可用动作，不是每轮成功的必要条件。

统一完成语义如下：

1. 没有工具调用但有非空文本：`direct_response`，该轮成功；
2. 有工具调用：执行工具并继续 ReAct 循环；若产生代码修改，再经过 acceptance、人工确认
   和 finalize 等适用门；
3. 没有工具调用且没有非空文本：才累计 empty；连续两次真正空响应后判为 `stuck`。

`--task` 只是面向脚本的一次性输入入口，不代表另一种 Agent；`--chat` 只保留为隐藏的兼容
别名。交互和一次性调用最终都进入同一个 `run_task` 编排链。

启动页是只读 dashboard，展示当前 provider、model/effort、路由模式、仓库、已配置适配器，
并把重复的配置来源合并成一行；它不读取 stdin。因此欢迎页（含橘猫字符元素）后的第一个
`›` 就是 Agent 输入，第一条消息不会再被模型配置菜单吞掉。所有本地控制都保留在 `/`
命令空间内，普通文本（包括裸 `quit`）仍会发送给 LLM：

- `/login`：用上下箭头选择 OpenAI-compatible 或 Anthropic-compatible，交互输入 base URL
  和可见、可粘贴的 API key，原子写入权限为 `0600` 的 `~/.config/qqcode/env`，并立即切换当前 session；保存
  过程不调用 Provider，连接只会在下一条真实请求时验证；切换 Provider 会清除旧 Provider
  的 model/effort pin，保持同一 Provider 则保留；切换后必须先用 `/model` 选择模型；
- `/model [model]`：无参数时打开方向键选择器；上下切模型，左右切 effort；
  `Enter` 保存为默认，`s` 仅用于当前 session，`Esc` 取消；
- `/effort <default|low|medium|high|xhigh>`：修改当前 Provider 的 effort。OpenAI 使用
  `reasoning_effort`；Anthropic 使用 `output_config.effort`，普通调用同时启用 adaptive thinking；
- `/sessions`、`/resume [id]`、`/fork`：列出、切换或复制会话历史。fork 生成新 session id，
  但仓库工作树仍是同一个；resume/fork 后会清空仅存在于当前进程的 undo 栈；
- `/status`、`/undo`、`/help`、`/quit`：查看状态、撤销、帮助和退出。

model/effort pin 属于 Provider 作用域：高优先级项目配置选择 Anthropic 时，不会继承低优先级
全局 OpenAI 的 model/effort。**没有显式 model pin 时，REPL 和 `run_task` 都在创建 client 前
拒绝请求并提示 `/model` 或 `--model`；不得回落到 adapter 内置 tier 模型。** 低层 adapter
仍保留 tier map 用于独立调用和测试，但产品编排链始终通过 `uniform_tiers()` 使用用户配置模型。

QQCode 的产品目标是**完成用户请求**，不是追求 FastPath 命中率。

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

`v1.3.0` 稳定快照纳入统一 Agent 交互：`graph.py` 接受非空文本为 `direct_response`，
`full_agent.py` 使用通用 Agent prompt，`orchestrator.py` 区分直接回答与仓库变更，
`cli.py`/`repl.py` 将裸命令作为统一入口，`router.py` 将问答和信息请求交给通用 Full Agent，
并让 L1 确认 L0 的 FastPath 候选。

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

- 统一 Agent 改动后的离线 pytest：
  `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest
  --ignore=tests/test_paired_statistics.py -q` → `955 passed, 2 xfailed in 15.56s`；本地
  paired-statistics 草案未纳入 `v1.3.0`，因此没有混入分母；
- `/login`、配置、欢迎页、CLI、REPL、model selector 聚焦测试：`141 passed`；
- 稳定发布范围 Ruff：`All checks passed!`；
- mypy 以当前 `.venv` 的 Python 3.13 语义检查 `qqcode`：
  `Success: no issues found in 49 source files`。按 `pyproject.toml` 的 Python 3.11 目标直接运行时，
  本地环境仍会先在未跟踪统计草案安装的 NumPy 2.5.2 stub 中遇到 Python 3.12
  `type` 语法并停止，尚未进入项目代码；`v1.3.0` 已不再声明 NumPy/SciPy
  运行时依赖；
- `qqcodecli --help` 已验证裸命令入口可用，公开参数中没有 `--chat`；
- v4 repaired fixture：7/7 双向 ready（历史；任务集现已退役）；
- v4 候选集：18/18 双向 ready（历史；不是能力结果）；
- 三个 live smoke：均 5/5 checks（只证明当时链路）。

稳定发布必须让远端 `main` 与 `v1.3.0` 指向同一提交。提交和推送使用 `.venv` PATH，
禁止 `--no-verify`。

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
- 统一 Agent 改动涉及 `qqcode/routing/router.py`、`qqcode/agents/graph.py` 和
  `qqcode/agents/full_agent.py`；后续不得按旧交接误判为无改动并回退。

## 9. 仍未完成

- `fastpath-contract-v1` 尚未实现或密封，任何新命中率和完成率都还是“未测”。
- FastPath 假阳性后的安全升级机制尚未设计或实现。
- 新 sealed task suite 及可审计的 paired statistics 尚未完成，因此不能开始新的证明性全量测试。
- 本地未跟踪的 paired-statistics 草案有已知失败契约，不属于 `v1.3.0`，不得混入稳定版本。
- `/login` 已能写 base URL/API key，但不会产生额外计费请求来探测远端；“配置已保存”不能
  表述为“API 已验证”。shell 或项目 `.env` 中的同名值仍高于全局文件，启动页会提示 shell
  override，项目缺失的凭据可由全局配置补齐；但一个 Provider 的 API key 与 base URL 只从
  同一来源组装，仓库级 `.env` 不能把全局 key 重定向到仓库指定的 endpoint。
