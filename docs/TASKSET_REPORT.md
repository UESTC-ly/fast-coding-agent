# QQCode v4 任务集退役报告

报告日期：2026-08-10

实现中的旧默认任务集：[qqcode_suite_v4.json](../benchmarks/tasks/qqcode_suite_v4.json)

可推导性审计：[derivability.json](../benchmarks/tasks/derivability.json)

任务集版本：`qqcode-real-coding-v4`

生命周期：**retired；禁止新的模型运行**

## 1. 结论

v4 任务集共有 20 个真实代码修改任务。其中 19 个任务曾被审计为隐藏验收可从 Agent 可见题面
推导，18 个任务曾通过双向 fixture 预检。这些是历史构造和预检事实，不再构成运行授权。

这 18 个候选的构成为：

- 简单任务 7 个；
- 中等任务 6 个；
- 复杂 / `full_only` 任务 5 个。

用户已决定彻底放弃这套任务集，不再逐题修订、扩样或继续 57-run 矩阵。原因是它不足以把
FastPath 路由效果与题面、hidden acceptance、runtime 和真实大仓库 fixture 风险可靠分离；继续
在已观察结果后改题还会增加选择偏差。

2026-08-10 的正式尝试只留下一个 0/57 批次和一个 3/57 批次，两者 audit 都是
`incomplete`。因此 v4 不存在可报告的完成率、FastPath 命中率或 AB 差异。历史窄样本另行冻结，
也不能外推到 v4。

新的实验设计见 [FastPath 有效性验证方案](FASTPATH_EFFECTIVENESS_TEST_PLAN.md)，不会复用本页
任何任务、题面、reference patch 或 acceptance。

## 2. 退役时的任务集规模

| 指标 | 数量 | 说明 |
| --- | ---: | --- |
| 全部任务 | 20 | 完整任务集分母，不因不利状态而删除任务 |
| 可推导任务 | 19 | 隐藏验收直接来自 Agent 可见题面 |
| 不可推导任务 | 1 | `pytest-decorator-source-output` |
| 已确认 Ready | 18 | baseline 失败且 pinned reference 通过 |
| 环境 Not ready | 1 | `click-borrowed-pager-stdout` |
| v4 修复任务 | 7 | 使用新 ID 替换有测量缺陷的旧定义 |
| 退役前 Automatic 候选 | 13 | 7 个简单任务 + 6 个中等任务 |
| 退役前 `full_only` 候选 | 5 | 原计划直接运行 FullAgent |

### 2.1 难度分布

| 难度 | 全部 | 可推导 | 退役前 Ready |
| --- | ---: | ---: | ---: |
| 简单 | 8 | 7 | 7 |
| 中等 | 7 | 7 | 6 |
| 复杂 / `full_only` | 5 | 5 | 5 |
| 合计 | 20 | 19 | 18 |

难度和可推导性是两条不同轴线。难度描述任务需要的推理范围；可推导性描述隐藏验收是否能从
可见题面得出。v4 修复任务沿用旧任务的难度标签，没有借修验收的机会重新分类。尤其两个沿用
`full_only` 的修复任务，尚不能仅凭标签证明其代表整个复杂任务分布。

### 2.2 来源分布

| 维度 | 分布 |
| --- | --- |
| Fixture 来源 | SWE-bench Lite 18 个；上游固定提交 2 个 |
| 上游仓库 | pytest 14 个；Click 2 个；Django 2 个；Flask 1 个；Pylint 1 个 |
| 本地清单来源 | 共享 `real_tasks_v2.json` 15 个；本仓 `real_tasks_expansion_v1.json` 5 个 |

`real_tasks_v2.json` 是指向 `claude-engineer` 项目的 symlink，v4 保持它只读。所有修订都通过
本仓 suite 的 replacement 层完成，没有回写共享任务清单。

## 3. 退役任务完整清单

表中的“实验路径”只表示退役前的计划路径，不是预测结果，也不是新的运行授权。当时 Automatic
任务可以命中 FastPath 或直接路由到 FullAgent；`full_only` 不参与 FastPath 命中率分母。

| # | 任务 ID | 难度 | 仓库 | Fixture 来源 | 可推导性 | Fixture 预检 | 实验路径 | v4 修复 |
| ---: | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `flask-config-file-mode` | simple | Flask | SWE-bench Lite | derivable | Ready | Automatic | 否 |
| 2 | `pytest-safe-tmp-user-name-repaired-v1` | simple | pytest | SWE-bench Lite | derivable | Ready | Automatic | 是 |
| 3 | `pytest-decorator-source-output` | simple | pytest | SWE-bench Lite | not_derivable | 未纳入 | 不进入正式实验 | 否 |
| 4 | `pytest-dynamic-xfail-runtest` | medium | pytest | SWE-bench Lite | derivable | Ready | Automatic | 否 |
| 5 | `click-borrowed-pager-stdout` | medium | Click | 上游固定提交 | derivable | Not ready | 暂不进入正式实验 | 否 |
| 6 | `click-path-byteswarning` | medium | Click | 上游固定提交 | derivable | Ready | Automatic | 否 |
| 7 | `pytest-saferepr-broken-repr` | simple | pytest | SWE-bench Lite | derivable | Ready | Automatic | 否 |
| 8 | `pytest-excinfo-str-repr-repaired-v1` | simple | pytest | SWE-bench Lite | derivable | Ready | Automatic | 是 |
| 9 | `pytest-junitxml-hostname-timestamp-repaired-v1` | simple | pytest | SWE-bench Lite | derivable | Ready | Automatic | 是 |
| 10 | `pytest-skipif-string-condition-caching` | medium | pytest | SWE-bench Lite | derivable | Ready | Automatic | 否 |
| 11 | `pytest-xfail-skip-mark-location-repaired-v1` | medium | pytest | SWE-bench Lite | derivable | Ready | Automatic | 是 |
| 12 | `pytest-assertion-rewrite-number-docstring` | medium | pytest | SWE-bench Lite | derivable | Ready | Automatic | 否 |
| 13 | `pytest-importlib-double-import-fix` | full_only | pytest | SWE-bench Lite | derivable | Ready | FullAgent | 否 |
| 14 | `pytest-fixture-scope-display-repaired-v1` | full_only | pytest | SWE-bench Lite | derivable | Ready | FullAgent | 是 |
| 15 | `pytest-module-skip-message-repaired-v1` | full_only | pytest | SWE-bench Lite | derivable | Ready | FullAgent | 是 |
| 16 | `pytest-changed-cwd-failure-path-repaired-v1` | simple | pytest | SWE-bench Lite | derivable | Ready | Automatic | 是 |
| 17 | `django-formset-nonform-css-class` | medium | Django | SWE-bench Lite | derivable | Ready | Automatic | 否 |
| 18 | `pytest-unroll-all-assertion` | full_only | pytest | SWE-bench Lite | derivable | Ready | FullAgent | 否 |
| 19 | `django-validationerror-equality-hash` | full_only | Django | SWE-bench Lite | derivable | Ready | FullAgent | 否 |
| 20 | `pylint-punctuation-note-tag` | simple | Pylint | SWE-bench Lite | derivable | Ready | Automatic | 否 |

## 4. 七个修复任务

修复目标不是让参考答案更容易通过，而是让题面、隐藏验收和计分粒度一致。replacement 继承
原任务的 repository、base commit、source patch、allowed paths、runtime 和 difficulty，只允许
修改题面、聚焦 acceptance command，以及声明本地语义 test patch 的来源信息。

| 修复任务 | 原测量缺陷 | v4 处理 | 双向预检 |
| --- | --- | --- | --- |
| `pytest-safe-tmp-user-name-repaired-v1` | 隐藏测试要求参考实现特有的 `pytest-of-unknown` 字面量 | 只验证非法用户名仍能得到可用临时目录 | Ready |
| `pytest-excinfo-str-repr-repaired-v1` | 隐藏测试要求题面未给出的 `tblen=4` 魔数 | 题面和验收统一为 `str(excinfo) == repr(excinfo)` | Ready |
| `pytest-xfail-skip-mark-location-repaired-v1` | 隐藏测试固定具体行号和输出形状 | 同时验证正常与 `--runxfail` 模式，行号使用通配 | Ready |
| `pytest-junitxml-hostname-timestamp-repaired-v1` | 整个 JUnit XML 文件中的无关失败会影响计分 | 收窄到 hostname、timestamp 两个目标节点 | Ready |
| `pytest-fixture-scope-display-repaired-v1` | 整个 fixtures 测试文件中的无关失败会影响计分 | 收窄到 normal、verbose 两个目标节点 | Ready |
| `pytest-module-skip-message-repaired-v1` | 题面参数名错误，且验收覆盖整个 skipping 文件 | 修正为 `allow_module_level`，收窄到单个消息测试 | Ready |
| `pytest-changed-cwd-failure-path-repaired-v1` | 隐藏测试只接受绝对路径，排斥同样正确的原目录相对路径 | 接受绝对路径或原调用目录相对路径，拒绝改变后 cwd 相对路径 | Ready |

其中 4 个任务使用本地语义 test patch，另外 3 个复用上游 test patch、只收窄 acceptance command。
本地 patch 必须满足以下通用约束：

- 路径必须相对 suite 文件，且不能越出 suite 目录；
- 不能使用 symlink；
- 同时校验固定的上游 test patch SHA 和本地 patch SHA；
- patch 文件作为独立输入写入 `plan.json`；
- 不存在针对 task ID、模型名或历史错误字符串的特殊成功分支。

## 5. 退役前未进入模型实验的两个任务

### 5.1 `pytest-decorator-source-output`

状态：`not_derivable`。

题面要求修复“多打印一行 decorator”的行为，语义上指向删除 decorator 行；上游修复和隐藏
测试却要求输出中出现 `@foo`。遵循题面的合法实现可能稳定得到 0 分，因此它不能进入能力完成率
分母。退役前没有改写该任务，因为当时没有建立同时忠实于原问题和隐藏行为的可靠验收契约。

### 5.2 `click-borrowed-pager-stdout`

状态：`derivable`，但 fixture `Not ready`。

该任务的题面和隐藏验收一致，但 Python 3.9 环境中的 `toml==0.10.2` 会在补丁执行前抛出
`IndexError`。这是环境 / fixture 事故，不是 Agent 失败，也不是不可推导。v4 退役前曾计划用
通用 exclusion 记录它；该计划现已作废，不再运行。

## 6. 双向 fixture 预检证据

冻结批次：`qqcode-verify-20260810-144500-324295`

| 收据字段 | 实测值 |
| --- | --- |
| 代码 HEAD | `43c56c355851df1fee25f6760fe56ad53fd54f7a` |
| 工作树 | `dirty=false` |
| 调度 / 完成 | 18 / 18 |
| Baseline | 18/18 按要求失败 |
| Pinned reference | 18/18 通过 |
| Ready | 18/18 |
| 批次内嵌 receipt audit | `complete`，0 issue |
| Plan SHA-256 | `efeba8a191be75c375e7d559e952a4d214ac1e615eb59eabb73e1f19b5d8cee9` |
| 冻结输入 | v4 suite、两个任务清单、4 个本地 test patch，共 7 个 |

本地收据：

- [report.md](../benchmarks/results/qqcode-verify-20260810-144500-324295/report.md)
- [plan.json](../benchmarks/results/qqcode-verify-20260810-144500-324295/plan.json)
- [audit.json](../benchmarks/results/qqcode-verify-20260810-144500-324295/audit.json)

`benchmarks/results/` 被 Git 忽略。批次生成时的完整审计快照保存在
`report.json.receipt_audit`。后续从只增加文档提交的较新 HEAD 重跑独立 auditor 后，当前本地
`audit.json` 已记录为 `incomplete / source_drift`；这表示当前 HEAD 不再等于 plan 冻结 HEAD，
不表示 fixture 预检退化。

双向预检只证明两件事：未修改基线会失败，固定参考补丁会通过。它不证明 Agent 能完成任务，
也不能生成 FastPath 命中或模型任务完成数据。`verify_fixtures` 报告中的 readiness 字段是本节
唯一应被解释的效果指标。

## 7. 中止批次

| 批次 | 模型 / effort | 计划 | 已保存正式结果 | 审计 | 用途 |
| --- | --- | ---: | ---: | --- | --- |
| `qqcode-abba-20260810-150812-056856` | sol / medium | 57 | 0 | incomplete，57 issues | PATH 事故诊断 |
| `qqcode-abba-20260810-150932-590657` | sol / medium | 57 | 3 | incomplete，54 issues | 中止边界诊断 |

第一个批次 preflight 只 ready 1/18；第二个批次 preflight ready 18/18，三条已保存结果中两条
acceptance 失败、一条通过。这个 3/57 不构成抽样结果，不计算任何百分比，也不与其他批次合并。
terra 没有启动正式任务批次。

不存在“下一轮 v4 矩阵”。旧命令和 57-run 计划全部作废。

## 8. 退役后的证据边界

退役前最后记录的离线验证：

- pytest：`804 passed, 2 xfailed`；
- Ruff：`All checks passed!`；
- mypy：`Success: no issues found in 48 source files`；
- repaired fixture：7/7 双向 Ready；
- 模型候选集：18/18 双向 Ready。

必须保留的限制：

- v4 没有完整模型实验，三档任务的命中率和完成率均为“无有效结果”；
- `pytest-decorator-source-output` 仍因题面与隐藏验收方向冲突而排除；
- `click-borrowed-pager-stdout` 仍因环境启动事故而排除；
- 两个沿用 `full_only` 的 repaired fixture 尚未做独立难度代表性审计；
- FastPath 终止性假阳性后的安全升级机制尚未设计或实现；
- 本任务集只保留 provenance，任何后续效果报告都不得引用它作为新分母。
