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

全量模型实验前的四项仪器工作已经完成，任务集也已扩充。**尚未运行新的全量任务
benchmark**，所以没有新的简单、中等、复杂任务完成率，也不能用 fixture 预检或 API smoke
冒充模型效果数据。

当前实现基线：

- `da4c2808b0d1121df5cd8673e5c2c5eff5cae318`：benchmark 计划、审计、双向预检、
  分层指标和 v3 任务集；
- `10d43c8990f23da3099ec0996fbefdf607c94b7b`：可持久化的 live smoke JSON 收据；
- `9ed84eed1a86e1cd508c3eeb8ffa0d93b9a9eff1`：补审 3 个原有任务并以 runtime-only
  override 将 clean 候选集从 8 扩到 11。

用户已说明 API 恢复；本轮又对一个明确组合做了实测：
`anthropic / claude-sonnet-5` 的 smoke 通过。这个事实只覆盖该 provider/model 组合，不能外推
到其他模型，也不能证明任务 benchmark 会完成。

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

## 3. v3 任务集

默认入口是本仓的 `benchmarks/tasks/qqcode_suite_v3.json`。它只组合两个清单：

- `real_tasks_v2.json`：仍是指向 `claude-engineer` 的 symlink，只读；
- `real_tasks_expansion_v1.json`：本仓新增 5 个 pinned fixture。

suite 另有 3 条本地 runtime override，用于补齐共享清单未声明的上游测试依赖。override
只允许修改 `runtime_key`、Python、package 和 environment，不能修改题面、难度或 acceptance
command；共享 symlink 没有被写入。

当前任务分布：

| 难度 | 全部任务 | Derivable | 当前可进入模型批次（derivable + ready） |
| --- | ---: | ---: | ---: |
| 简单 | 8 | 3 | 3 |
| 中等 | 7 | 6 | 5 |
| 复杂 / `full_only` | 5 | 3 | 3 |
| 合计 | 20 | 12 | 11 |

新增任务：

| 任务 | 难度 | 双向预检 | Derivability |
| --- | --- | --- | --- |
| `pytest-changed-cwd-failure-path` | 简单 | 通过 | `not_derivable`：题面要相对原始目录，隐藏测试固定为绝对路径 |
| `pylint-punctuation-note-tag` | 简单 | 通过 | `derivable` |
| `django-formset-nonform-css-class` | 中等 | 通过 | `derivable` |
| `pytest-unroll-all-assertion` | 复杂 | 通过 | `derivable` |
| `django-validationerror-equality-hash` | 复杂 | 通过 | `derivable` |

2026-08-10 联网读取原先缺失的隐藏 test patch 后，3 个原有 `unverified` fixture 均确认
题面可推导且使用单一目标测试：`flask-config-file-mode`、`click-path-byteswarning`、
`pytest-assertion-rewrite-number-docstring`。补齐它们在上游基线中声明的 runtime 依赖后，三者
分别通过 baseline-fail/reference-pass；没有修改题面、测试命令或验收逻辑。

12 个 derivable fixture 中，只有 `click-borrowed-pager-stdout` 仍不 ready：Python 3.9 下
`toml==0.10.2` 在测试执行前抛 `IndexError`。这仍是环境/fixture 事故，不是 Agent 失败；
不修改该 fixture，也不把它改成 not_derivable。进入模型批次时必须用通用参数显式排除，
并让排除项进入 plan 收据。

当前 clean-HEAD 预检收据：

- 批次：`qqcode-verify-20260810-140257-648878`；
- HEAD：`9ed84eed1a86e1cd508c3eeb8ffa0d93b9a9eff1`，`dirty=false`；
- 结果：11/11 baseline failed、11/11 reference passed、11/11 ready；
- audit：`complete`，11 scheduled / 11 completed，0 issue；
- plan SHA-256：`b38dacb9247e5717380e0daa3074115383638cbf0fa07b5683fc9e19b6aaf1f7`；
- 本地文件：[report.md](../benchmarks/results/qqcode-verify-20260810-140257-648878/report.md)、
  [plan.json](../benchmarks/results/qqcode-verify-20260810-140257-648878/plan.json)、
  [audit.json](../benchmarks/results/qqcode-verify-20260810-140257-648878/audit.json)。

`benchmarks/results/` 被 Git 忽略；这些是本机收据，不会随 push 发布。

## 4. API smoke 实测

命令：

```bash
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python scripts/smoke_test.py \
  --provider anthropic \
  --model claude-sonnet-5 \
  --output benchmarks/results/qqcode-smoke-20260810-131319.json
```

实测：

- 5/5 checks 通过：plain text、structured output、real tool call、本地互斥校验、L1+L2 routing；
- `calls=4`，`retried_calls=0`，`structured_output_errors=0`；
- input 7,008 token、output 84 token、合计 7,092 token；
- receipt source HEAD 为 `10d43c8990f23da3099ec0996fbefdf607c94b7b`，前后相同，`dirty=false`；
- 本地收据：[qqcode-smoke-20260810-131319.json](../benchmarks/results/qqcode-smoke-20260810-131319.json)。

边界：smoke 不覆盖 repo provisioning、patch application 或隐藏 acceptance。

## 5. 尚未被新实验替代的历史结果

历史正式窄样本仍是 2 个 fixture、2 个模型、36 条简单/中等 `automatic` 运行：

| 难度 | FastPath 命中 | FastPath 完成 | 直接 FullAgent 完成 | FullAgent 兜底完成 | API/模型事故 | 总体完成 | 排除事故后的 Agent 完成 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 简单 | 3/4（75.0%） | 3/3 | 1/1 | 0 | 0 | 4/4（100%） | 4/4（100%） |
| 中等 | 23/32（71.9%） | 22/23 | 0 | 4/4 | 5 | 26/32（81.3%） | 26/27（96.3%） |
| 合计 | 26/36（72.2%） | 25/26（96.2%） | 1/1 | 4/4 | 5 | 30/36（83.3%） | 30/31（96.8%） |
| 复杂 | 未测 | 不适用 | 未测 | 未测 | 未测 | 未测 | 未测 |

必须保留的解释：FastPath 的 1 条未完成是终止性命中后的 acceptance 假阳性，**没有**进入
FullAgent 兜底；4 条 FullAgent 兜底完成是另外 4 条运行。这个历史样本不能回答 v3
任务集上的命中率或完成率。

详细来源和旧批次指纹见
[FastPath 路由与任务完成实验](EXPERIMENT_FASTPATH_ROUTING.md)。

## 6. 下一步：新的全量模型批次

当前 11 个候选在 `--mode both --cycles 1` 下每个模型计划 35 条 trajectory：

- 3 个简单 + 5 个中等任务，各 4 条 AB/BA trajectory，共 32 条；
- 3 个复杂 `full_only` 任务，各 1 条，共 3 条。

单模型命令模板：

```bash
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python benchmarks/qqcode_benchmark.py \
  --execute \
  --only-measurable \
  --exclude-task click-borrowed-pager-stdout \
  --provider anthropic \
  --model claude-sonnet-5 \
  --mode both \
  --cycles 1
```

运行器会在模型调用前再次做 11/11 双向预检。不同模型必须分别生成完整批次；不能把不同
HEAD、dirty hash、任务清单、模型、mode、事故口径或不完整批次手工合并。

新批次结束后才能回答用户最终要求：

- 简单、中等分别报告 FastPath hits / automatic attempts；
- 同时报告 FastPath 完成、直接 FullAgent 完成、FullAgent 兜底完成和总体 acceptance 完成；
- 复杂任务报告 FastPath “不适用”和 forced FullAgent 完成率；
- 每项同时保留 all、clean、measurable 分母及事故数。

## 7. 验证与 Git 状态

当前实现实测：

- 全套 pytest：`794 passed, 2 xfailed`；
- Ruff：`All checks passed!`；
- mypy（`qqcode` + `benchmarks/qqcode_benchmark.py`）：`Success: no issues found in 48 source files`；
- v3 新增 fixture：5/5 双向 ready；
- 当前模型候选集：11/11 双向 ready，结构审计 complete；
- live smoke：5/5 checks，通过且有 JSON 收据。

分支尚未 push。提交时使用 `.venv` PATH，禁止 `--no-verify`。

## 8. 操作护栏

- 一律使用 `.venv/bin/python`。
- 测试、commit hook 或 push 使用 `PATH="$PWD/.venv/bin:$PATH"`。
- 不并发跑 benchmark；共享 `benchmarks/.cache/venvs/` 无锁。
- 原仓 benchmark 运行时，不在 linked CLI worktree 并发跑全套测试。
- 不写 `benchmarks/tasks/real_tasks_v2.json`；它指向另一个项目。
- 原始收据只追加、不回写；分类修正进入派生报告。
- 不为某个 task id、模型名或历史错误文本增加特殊成功规则。
- `qqcode/routing/`、`qqcode/agents/` 当前无新增修改。

## 9. 仍未完成

- 新的 11-task 全量模型实验尚未启动；因此最新任务集的三档命中率和完成率仍是“未测”。
- FastPath 假阳性后的安全升级机制尚未设计或实现。
- CLI 交互菜单目前只管理 `DEFAULT_PROVIDER` 和 `DEFAULT_MODEL`；base URL 和 API key 仍通过
  项目 `.env` 或 `~/.config/qqcode/env` 配置，交互页不会写 credential。
