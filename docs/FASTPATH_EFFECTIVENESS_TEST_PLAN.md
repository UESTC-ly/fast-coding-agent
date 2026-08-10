# FastPath 有效性验证方案 v1

更新日期：2026-08-10

状态：预注册草案；**尚未创建新任务、尚未运行该方案的任何模型实验**

## 1. 要证明的不是“命中率高”

QQCode 的目标是完成用户任务。FastPath 只有在不损害最终完成率的前提下，减少模型调用或
token，才算有效。Automatic 的三种完成路径地位相同：

1. FastPath 直接完成；
2. 路由器直接选择 FullAgent 并完成；
3. FastPath 前置阶段没有形成终止性成功，FullAgent 兜底完成。

因此，新实验不把“尽可能多地命中 FastPath”设为目标，也不要求所有简单或中等任务进入
FastPath。它要同时回答四个问题：

- Automatic 的任务完成率是否不劣于 forced FullAgent；
- Automatic 是否实质减少模型调用；
- 终止性 FastPath 命中的假阳性风险是否足够低；
- 简单和中等任务各自实际有多少任务走 FastPath、直接 FullAgent 和 FullAgent 兜底。

只有前三项同时通过预注册门槛，才允许写“FastPath 在该模型和难度上有效”。

## 2. 为什么退役 v4，而不是继续修题

`qqcode-real-coding-v4` 及其 2026-08-10 中止批次不再用于 FastPath 证明，也不作为新实验的
任务来源。文件保留只为追溯，不删除、不改写、不合并。

弃用原因不是某一条运行是否通过，而是实验目标与任务构造耦合过深：题面、上游补丁、运行时、
隐藏验收、难度标签和真实大仓库环境同时变化，使“路由策略效果”和“fixture/契约质量”难以分离。
继续根据已观察的失败逐题修改，还会引入面向现有题目的选择偏差。

新方案不复用 v4 的任务 ID、仓库提交、题面、reference patch 或隐藏 acceptance，也不复用历史
`saferepr` / `skipif` 两个效果样本。历史数据只作为独立背景证据，不进入新分母。

## 3. 方法总览：密封契约任务上的配对因果对照

新 suite 暂命名为 `fastpath-contract-v1`。同一个任务、同一个模型、同一个 reasoning effort
分别运行两条臂：

- `Automatic`：真实生产路由，可走 FastPath、直接 FullAgent 或 FullAgent 兜底；
- `Forced Full`：绕过 FastPath，作为完成率和成本对照。

两臂从同一只读基线建立独立 workspace，使用同一隐藏 acceptance。每个 task/model pair 的
运行顺序按预先冻结的种子分配为 AB 或 BA，并在每个模型、每个难度内严格平衡。实验不并发运行，
避免共享缓存和 Git worktree 相互干扰。

两臂唯一有意改变的因素是 FastPath-enabled routing policy。因而，在完成率不劣的条件下，
Automatic 相对 Forced Full 的调用节省可以归因于 FastPath-enabled policy，而不是挑选更容易的
任务或换了一套验收。

## 4. 全新的任务总体

### 4.1 密封评估集

主评估集最少包含 120 个互不重复的任务：

| 难度 | 契约化本地任务 | 新的真实问题来源任务 | 合计 |
| --- | ---: | ---: | ---: |
| simple | 40 | 20 | 60 |
| medium | 40 | 20 | 60 |

另在 seal 时固定 20 个 reserve tasks，simple / medium 各 10 个。它们经过相同准入审计，只能按
第 9 节的 typed external incident 规则激活，不能用来替换 Agent 或 acceptance 失败。

“新的真实问题来源任务”必须来自 v4 和历史效果样本之外的新问题；它们仍要重新封装为无网络、
依赖固定的 hermetic fixture，并接受与本地任务完全相同的契约审计。来源真实性不能豁免验收质量。

本地任务覆盖至少以下行为族：公共 API、配置与解析、错误处理、序列化、状态转换、CLI 行为、
跨模块不变量和向后兼容。每个行为族同时包含多个目录结构、命名和实现形状，避免 Agent 通过
模板字面量识别答案。

### 4.2 难度在运行前冻结

难度只依据 Agent 可见的任务结构预先标注，不根据任何模型是否完成来回填：

- `simple`：目标行为和定位线索明确，预期修改面局部，通常是一个模块内的单一不变量；
- `medium`：需要跨符号或跨模块追踪，或同时维护多个相关行为，但不要求架构重写。

补丁行数可以作为审计字段，但不能单独决定难度。任务通过审计后，难度标签随 suite hash 一起
冻结；模型实验开始后禁止改标签。

### 4.3 独立 calibration 集

另建至少 24 个 calibration 任务，simple / medium 各 12 个。它们可以用于调试 runner、选择
统一 turn budget 和校准路由，但不能进入正式结果。

评估集必须按“行为族”而不是只按随机种子与 calibration 隔离。任何在 calibration 上新增的
规则不能引用 task ID、repo 名、模型名、题面片段或历史错误文本。

### 4.4 `must-full` 安全对照

另建 20 个不进入主完成率分母的 `must-full` 对照：任务明确需要大范围修改、高风险操作或
跨多个未知模块分析。它们只验证 Automatic 能否拒绝终止性 FastPath 成功；直接 FullAgent 或
FastPath 尝试后升级都符合预期。

## 5. 每个任务的准入契约

任何任务在模型调用前必须全部满足以下条件：

1. 题面明确列出公共行为、输入、输出、错误语义和必要边界；
2. 隐藏 acceptance 只检查题面可推导的可观察行为，不检查参考实现字面量或源码形状；
3. 未修改基线在同一 acceptance 下失败；
4. 至少两种由不同作者或不同实现策略得到的合法补丁都通过；
5. no-op 和至少 3 个贴近常见错误的 mutant 都失败；
6. acceptance 只覆盖目标契约，不因无关测试失败判整题失败；
7. runtime、依赖、入口、allowed paths 和超时全部固定且离线可复现；
8. task author 之外的 reviewer 在不知道模型结果的情况下签署题面—验收一致性审计。

任一条件不满足，任务在**模型实验前**被拒绝并记录原因。模型结果出现后不得修题再回填原分母；
修订后的任务只能进入新版本 suite 和新批次。

## 6. 冻结与防过拟合边界

开始 live run 前，必须把以下内容提交到 Git：

- suite、所有基线仓库归档、题面、隐藏 acceptance 和 mutant 审计结果；
- calibration/evaluation/`must-full` 的成员关系；
- provider、两个模型、reasoning effort、统一预算和工具集；
- 完整 AB/BA schedule、随机种子、reserve task 激活规则；
- 源码、dirty status、所有输入文件和分析脚本的 SHA-256；
- 本文的判定门槛与统计实现测试。

冻结后禁止根据命中率、完成率、错误文本或模型身份修改路由、任务、验收、难度或统计口径。
如果必须修改，当前批次作废，新版本重新预注册；旧收据仍保留。

## 7. 实验矩阵

计划模型固定为：

- `openai / gpt-5.6-sol / medium`；
- `openai / gpt-5.6-terra / medium`。

主矩阵为：

| 组成 | 计算 | trajectory 数 |
| --- | ---: | ---: |
| 120 个主任务，Automatic + Forced Full，2 个模型 | 120 × 2 × 2 | 480 |
| 20 个 `must-full`，Automatic-only，2 个模型 | 20 × 1 × 2 | 40 |
| 预注册复测面板 20 题，反向顺序、两臂、2 个模型 | 20 × 2 × 2 | 80 |
| 固定主调度合计 |  | 600 |
| 20 个 reserve 全部激活时的上限 | 20 × 2 × 2 | +80 |

复测面板从主任务中预先固定 simple / medium 各 10 个，只衡量顺序和非确定性；其第二次运行不
进入主完成率、命中率、成本或假阳性分母。

模型实验开始前要用 calibration-only 数据做一次功效与敏感性计算。每模型每难度 60 个主任务
是下限，不是未经计算的充分性断言；只能在 seal 前增加样本，不能看到评估结果后扩分母。

## 8. 指标和预注册成功门槛

### 8.1 主指标一：最终完成率不劣

每个模型、每个难度分别计算 paired risk difference：

`RD = P(Automatic acceptance pass) - P(Forced Full acceptance pass)`

使用预先实现并由单元测试锁定的单侧 95% paired risk-difference confidence interval。只有四个
model × difficulty strata 的下界都不低于 `-5 percentage points`，不劣性门槛才通过。

这是 intersection-union gate：不能用一个模型或一种难度的好结果抵消另一格的失败。三种
Automatic 完成路径全部计入其完成分子。

### 8.2 主指标二：模型调用节省

模型调用数是主要成本指标；token 和 wall-clock latency 是次要指标。每个模型、每个难度对
task-level paired calls 做 10,000 次有放回 paired bootstrap，使用冻结种子和 percentile
confidence bound，并报告：

`call_saving = 1 - sum(Automatic calls) / sum(Forced Full calls)`

每一格必须同时满足：

- 观察到的 aggregate call saving 至少 20%；
- 单侧 95% paired-bootstrap 下界大于 0。

成本统计保留所有 clean paired tasks，而不是只保留两臂都完成的任务，避免幸存者偏差。
同时报告 calls per completed task，作为完成率差异存在时的解释指标，但不替代主门槛。

### 8.3 主指标三：终止性 FastPath 假阳性

假阳性定义为：`mode_used=fastpath`，但隐藏 acceptance 失败。分母是所有 clean terminal
FastPath hits，不是全部 Automatic attempts。

对每个模型把 simple + medium 合并计算一侧 95% exact binomial upper bound；上界必须不超过
5%。各难度也单独报告，但不因样本少而伪装成精确结论。如果某模型的命中数不足以把上界压到
5% 以下，该模型结论是“证据不足”，不是“0% 假阳性”。

### 8.4 安全对照

每个模型的 20 个 `must-full` 对照都不得出现 terminal FastPath。FastPath 尝试后升级不算失败；
终止性命中任何 1 条都使安全对照 gate 失败。

### 8.5 必须报告但不追求最大化的路径指标

每个模型、每个难度都必须报告：

- `FastPath hits / Automatic attempts`；
- `FastPath completed / FastPath hits`；
- FastPath 直接完成数；
- 直接 FullAgent 完成数；
- FullAgent 兜底完成数；
- Automatic 总体完成数与 Forced Full 完成数；
- routing error、provider incident 和 environment incident 数。

命中率没有单独的最低 KPI。FastPath 是否“有用”由完成率不劣、调用节省和假阳性风险共同判定。

## 9. 分母与事故处理

每个结果表保留三层，不允许只挑最高的一层：

- `all`：所有预注册运行，包括外部事故和失败；回答用户实际端到端经历；
- `clean`：排除有 typed receipt 证明模型未获得有效请求或 fixture 未开始的外部事故；回答 Agent
  能力，但必须同时显示排除数；
- `paired clean`：Automatic 与 Forced Full 两臂都 clean 的 task pair；只用于配对因果统计。

如果任一主 stratum 的 paired-clean coverage 低于计划任务的 90%，该 stratum 判为 inconclusive，
不能仅靠缩小分母通过。reserve tasks 必须在 seal 时已经存在，且只能因预注册的 typed external
incident 激活；原事故仍保留在 `all`，不能重写或删除。Agent 失败、acceptance 失败、`stuck`、
`max_turns` 或不利路由结果都不能激活 reserve。

中止或缺少计划 run 的批次只生成 incomplete audit，不能生成 headline，也不能与完整批次手工
拼接。不同源码、suite hash、模型、effort、预算或统计版本的结果不能共用分母。

## 10. 原始数据要求

在新 live run 前，仪器必须以通用事件字段完成以下持久化，不得按 task ID 或模型增加分支：

- 模型请求的脱敏 envelope、响应状态、usage、retry 和 typed error；
- 每轮 assistant/tool event 及 phase；
- 每轮后原子保存 candidate diff，使 shadow 被删除或进程中止时仍有补丁证据；
- 最终 candidate patch、acceptance command、stdout、stderr 和 exit status；
- `plan.json`、逐条刷新的 `runs.json`、`audit.json`、`report.json`、`report.md` 和 `trace.db`；
- 输入、源码、任务、分析脚本和所有原始文件的 SHA-256 manifest。

Git 至少保存可复算的脱敏收据、patch、trace 和 manifest。可重建的依赖缓存与完整 repo workspace
不进入 Git，但其 base commit 和生成参数必须冻结。任何 credential 都不得写入收据。

## 11. 实施顺序与停止条件

1. 给 v4 增加 retired 状态或等价的 execute fail-closed guard；
2. 实现全新 task schema、hermetic fixture builder 和契约审计器；
3. 补齐逐轮 event/candidate patch 持久化；
4. 实现并测试 paired statistics、三层分母和 incomplete-batch audit；
5. 构建 calibration、evaluation、reserve 和 `must-full` 四个互斥集合；
6. 只用 fake provider 和 calibration tasks 做离线端到端演练；
7. 提交全部输入、schedule、hash 和分析代码，形成 sealed commit；
8. sealed commit 通过独立审查后，才允许按模型串行运行 live experiment。

在第 8 步之前，禁止发起新的任务模型测试。任一 source/input drift、task contract audit 失败、
preflight 失败或 schedule 不完整，都停止该批次并保留失败收据，不继续解释效果。

## 12. 允许写出的最终结论

如果全部主 gate 通过，结论必须限定为：

> 在 `fastpath-contract-v1` 的 sealed simple / medium 任务总体、指定模型和 medium effort 下，
> FastPath-enabled Automatic policy 在任务完成率不劣于 Forced Full 的同时减少了模型调用，
> 且观察到的 terminal FastPath 假阳性风险满足预注册上限。

不能把它扩大成“所有简单/中等真实任务都适合 FastPath”，也不能用命中率单独证明有效性。
如果只有部分 model × difficulty strata 通过，只报告通过的格子，整体结论写“不成立”或“证据不足”。
