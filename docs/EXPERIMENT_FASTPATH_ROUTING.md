# FastPath 路由与任务完成实验

更新日期：2026-08-10
状态：历史效果结果冻结；新 v4 全量模型实验尚未运行。2026-08-10 已完成
`anthropic / claude-sonnet-5` live smoke 和 18-task 双向 fixture 预检。

## 1. 实验要回答什么

本实验首先衡量“任务最终有没有完成”，其次才观察任务走了哪条路径。
FastPath 命中率不是产品目标，也不要求简单或中等任务全部进入 FastPath。

在 `automatic` 模式下，以下三条都是有效的完成路径：

1. 路由器直接选择 FullAgent，FullAgent 完成任务；
2. FastPath 命中并直接完成任务；
3. FastPath 未完成前置阶段，升级到 FullAgent 后完成任务。

复杂任务可以直接使用 `full_only`。这类运行的 FastPath 指标应记为“不适用”，不能记成未命中或失败。

最终正确性只由隐藏 acceptance 判定。路由字段、`agent_success`、`finish_reason` 和 FastPath 命中均不能替代 acceptance。

## 2. 指标口径

| 指标 | 定义 |
| --- | --- |
| FastPath 命中 | 最终 `mode_used=fastpath`；只描述路径，不代表任务正确 |
| FastPath 完成 | FastPath 命中后隐藏 acceptance 通过 |
| 直接 FullAgent 完成 | `automatic` 直接路由到 FullAgent，且 acceptance 通过 |
| FullAgent 兜底完成 | FastPath 前置阶段未形成终止性命中，随后 FullAgent 完成且 acceptance 通过 |
| 观察到的总体完成率 | 所有运行都保留在分母，包括已裁定的 API/模型事故 |
| Agent 能力完成率 | 从分母中排除已单独裁定、Agent 根本没有获得有效路由决策的 API/模型事故 |

一个重要边界：FastPath 一旦被系统判定成功，就会终止运行，不再给 FullAgent
兜底机会。因此“FastPath 命中但 acceptance 失败”是假阳性，不是兜底失败。

## 3. 历史正式样本与源码边界

本轮正式样本只包含 2 个 fixture（`saferepr`、`skipif`）和 2 个模型，均为简单或中等任务，共 36 条 `automatic` 运行。

批次记录的源码指纹：

- Git HEAD：`69ffc8bf80e02cc7dd1d746b2e81e4a9b7358bd0`
- status hash：`62d6dd1f35106f2d7a4722d48824c23a9b435bf22d8dee9c44039141bc865f52`
- binary diff hash：`7887e5a546102366450e8395829ddfdca5f6cb972c024cd262c77567b4e96351`

原始收据：

- [sol / saferepr，2 条](../benchmarks/results/qqcode-automatic-20260810-064034/runs.json)
- [terra / saferepr，2 条](../benchmarks/results/qqcode-automatic-20260810-065221/runs.json)
- [sol / skipif，16 条](../benchmarks/results/qqcode-automatic-20260810-065447/runs.json)
- [terra / skipif，16 条](../benchmarks/results/qqcode-automatic-20260810-075724/runs.json)

这些收据是冻结证据。收据生成后又发生了报告、分类、duration 和结构化输出仪器修改，
所以不能把这 36 条运行描述成当前源码的精确代码结果，也不能改写原始 JSON 来匹配后续裁定。

两个环境前置检查分别确认 `skipif` 和 `saferepr` 的未修改基线都会失败：
`qqcode-verify-20260810-063530`、`qqcode-verify-20260810-063602`。
较早的 2 条 smoke 运行因后续源码/报告修复而没有合并到正式分母。

### 3.1 新 v4 输入与仪器边界

新的默认 suite 仍有 20 个任务：简单 8、中等 7、复杂 5。v4 以新 ID 替换 7 个有题面、
字面断言或整文件 acceptance 缺陷的旧定义，而不是把同一问题重复加入分母。修复后有 19 个
derivable fixture；`click-borrowed-pager-stdout` 仍在 Python 3.9 + `toml==0.10.2` 的测试
启动阶段崩溃，因此当前模型候选是 18 个：简单 7、中等 6、复杂 5。

这些难度数字沿用旧任务标签；本轮只修测量有效性，没有完成独立难度复审。两个被继承为
`full_only` 的 repaired 任务不能仅凭标签证明其本身具有复杂任务代表性。

replacement 继承 pinned repository、base commit、source patch、allowed paths、runtime 和难度。
它只允许修订题面、聚焦 acceptance command，以及本地语义 test patch 的 provenance。
4 个本地 test patch 都同时校验固定 SWE-bench test patch SHA 和本地 SHA，并进入 plan 输入
收据；不能越出 suite 目录或使用 symlink。该机制不包含 task id、模型名或参考输出专用的
成功分支。

这 18 个候选在 clean HEAD `43c56c355851df1fee25f6760fe56ad53fd54f7a` 上完成双向预检：
baseline 18/18 失败、pinned reference 18/18 通过；批次生成时写入 `report.json` 的 receipt
audit 为 18/18 complete、0 issue。
plan SHA-256 为 `efeba8a191be75c375e7d559e952a4d214ac1e615eb59eabb73e1f19b5d8cee9`，收据为
[plan.json](../benchmarks/results/qqcode-verify-20260810-144500-324295/plan.json)、
[audit.json](../benchmarks/results/qqcode-verify-20260810-144500-324295/audit.json) 和
[report.md](../benchmarks/results/qqcode-verify-20260810-144500-324295/report.md)。
较新的文档 HEAD 上重跑独立 auditor 后，当前本地 `audit.json` 已被覆盖为
`incomplete / source_drift`；这是 plan 固定的代码 HEAD 与审计时 HEAD 不同的收据状态，不是
fixture 预检结果。运行当时的完整审计快照仍在 `report.json.receipt_audit`。

此前 clean HEAD `10d43c8990f23da3099ec0996fbefdf607c94b7b` 上的 live smoke 通过：
5/5 checks、4 calls、0 retry、
0 structured-output error，见
[JSON 收据](../benchmarks/results/qqcode-smoke-20260810-131319.json)。

这些只证明实验输入和指定 provider/model 的基本链路可用，**不是任务完成数据**。
新的 18-task 模型实验仍未启动。

## 4. 历史窄样本结果：按难度统计

| 难度 | automatic 总数 | FastPath 命中 | FastPath 完成 | 直接 FullAgent 完成 | FullAgent 兜底完成 | API/模型事故 | 观察到的总体完成 | 排除事故后的 Agent 完成 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 简单 | 4 | 3（75.0%） | 3/3（100%） | 1/1 | 0 | 0 | 4/4（100%） | 4/4（100%） |
| 中等 | 32 | 23（71.9%） | 22/23（95.7%） | 0 | 4/4 | 5 | 26/32（81.3%） | 26/27（96.3%） |
| 简单 + 中等 | 36 | 26（72.2%） | 25/26（96.2%） | 1/1 | 4/4 | 5 | 30/36（83.3%） | 30/31（96.8%） |
| 复杂 | 当前无正式样本 | 不适用 | 不适用 | 未测 | 未测 | 未测 | 未测 | 未测 |

完成路径合计为：FastPath 直接完成 25 条、直接 FullAgent 完成 1 条、
FullAgent 兜底完成 4 条，共 30 条。

因此，本轮支持的结论是：在这个窄样本中，简单和中等任务能够有效进入 FastPath，
同时系统也允许直接走 FullAgent 或在前置阶段后升级到 FullAgent。它不支持“所有简单/中等任务都应命中 FastPath”。

### 4.1 那 1 条 FastPath 未完成是否兜底了

没有。

该运行已经记录为 `mode_used=fastpath`、`fastpath_success=true`，随后隐藏 acceptance
发现生成的 Markdown fence 导致 `SyntaxError`。因为 FastPath 成功会终止流程，
FullAgent 没有获得兜底机会。这是 1/26 的 FastPath 假阳性（3.8%）。
旧收据的早期分类器把它标成 `incident_type=environment`；错误栈实际指向候选新增的
Markdown fence，后续差分基线分类因此按候选导致的产品失败处理。原始收据仍保持不变。

表中的 4 条 FullAgent 兜底是另外 4 条运行；它们全部完成（4/4）。

### 4.2 5 条 API/模型事故如何处理

terra / `skipif` 批次最后 5 条路由响应缺少必需的 `decision` 字段，原始收据因此记录为
`mode_used=error`。按当前事故裁定，这是 API/模型侧问题，不是 Agent 执行失败：
Agent 没有获得可执行的路由结果，也没有进入 FastPath 或 FullAgent。

文档同时保留两个分母：

- 30/36 是用户实际观察到的端到端结果，事故仍在分母中；
- 30/31 是排除这 5 条外部事故后的 Agent 能力结果。

二者回答不同问题，不能只保留较高的一个。

当前仪器已经在共享 `BilledClient` 边界按任意调用方提供的 `OutputSpec` 校验结构化响应，
并通过 `structured_output_errors` 单独计数；实现不匹配 `decision` 字段、任务 id、fixture、
模型名或历史异常文本。若响应已带 usage、但 adapter 本地解析失败，真实 token 仍会进入
ledger。L1 契约失效会使用既有路由 fallback；如果后续路径完成，运行仍按最终 acceptance
留在完成率分母中，同时保留异常计数。这个未来行为不会回填或改写上面 5 条历史收据。

## 5. 历史配对成本实验（不同源码/批次，不与上表合并）

历史 `skipif` 三模型配对实验中，两条路径的正确性相同：FastPath 与对应 FullAgent
运行均为 12/12 acceptance 通过。

| 路径 | token 合计 | 模型调用合计 |
| --- | ---: | ---: |
| FastPath | 61,691 | 12 |
| FullAgent | 729,920 | 135 |
| FullAgent / FastPath | 11.8x | 11.2x |

解释边界：

- 11.8x 是合计比，不是单次任务的期望值；单次 token 比离散度为 2.7x–20.5x。
- 调用数比 token 比更可信：FastPath 在这组配对中恒为 2 次调用，而历史 trace
  缺少 subagent 阶段列，阶段成本存在系统性漏归因。
- 相关 51 条历史运行的 `retried_calls` 全为 0，因此这里的 `model_calls` 没有被重试污染。
- 历史 clean automatic 样本中，10 条升级运行的 FastPath 前置开销为 34,891 token，
  占升级运行 3.4%、全部 clean automatic 3.2%；FullAgent 历史救回率为 6/10（60%）。

这些数据证明 FastPath 在适用任务上可能显著节省调用，但不能证明更高命中率必然带来更高任务完成率。

## 6. 复杂任务目前能回答到哪里

历史正式 36 条样本没有复杂任务，因此不存在可报告的复杂任务完成率或 FastPath 命中率。

v4 已准备 5 个通过双向预检的复杂 fixture，但还没有模型 trajectory；预检通过不能写成
FullAgent 完成。因此复杂任务完成率仍是“未测”，FastPath 仍应标为“不适用”。

一个不同指纹的历史 `importlib` 小样本是 FullAgent 0/3。每个模型只有 1 条运行，
只能作为失败案例保留，不能外推为复杂任务总体完成率，也不能与当前简单/中等样本合并。

## 7. 已知限制与不可恢复数据

- 历史正式样本只有 2 个 fixture、2 个模型，且包含重复运行；它不是任务总体的代表性抽样。
- 旧 acceptance 门控曾使 21 条失败候选在 shadow 被丢弃前没有接受隐藏测试；旧候选已不存在，无法追测。
- 新仪器已为未来 trace 增加 `tokens_subagent`，但历史 606,917 token 的阶段归因缺口无法可靠回填；旧迁移行只能默认为 0。
- 新仪器已为未来结构化响应异常增加 typed error 和 trace/report 计数，但历史收据没有该字段，不能可靠回填。
- 当前没有正式复杂任务模型批次。
- 当前实现的完整离线测试实测为 804 passed / 2 xfailed；这只证明离线代码检查。
- live smoke 只验证 `anthropic / claude-sonnet-5` 的 adapter、billing、structured output、
  tool call 和 routing；不覆盖 repo provisioning 或隐藏 acceptance。
- 新 v4 批次必须显式排除尚未 ready 的 `click-borrowed-pager-stdout`，同时让排除项进入
  `plan.json`；不能通过修改 derivability 隐藏环境问题。

## 8. 本文不作出的结论

- 不声称 FastPath 命中率越高越好。
- 不声称简单或中等任务必须全部进入 FastPath。
- 不把 FastPath 命中当作任务完成。
- 不把 API/模型事故静默删除，也不把它们算成 Agent 执行失败。
- 不根据 2 个 fixture 推断复杂任务表现或总体生产完成率。
- 不把不同源码指纹、不同实验设计的样本拼成一个更大的分母。
