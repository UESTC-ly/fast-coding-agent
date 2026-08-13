# Fake Provider 三路径校准报告（v4）

日期：2026-08-13

分支：`feature/cli-enhancement`

配置哈希：`40a82209759032b9`

收据目录：`benchmarks/results/fake-independent-calibration-20260813-v4`

## 目的与结论

本次校准只验证 Automatic 路由产品链是否能正确记录并区分三条合法路径：
Terminal FastPath、路由器直接选择 FullAgent、FastPath 公开检查失败后升级
FullAgent。实验使用无网络实现的 `provider=fake`，没有调用任何真实模型，成本为
零。

三条路径均按预期出现且最终 hidden acceptance 全部通过；三条 Forced Full
对照臂也全部通过。JSONL、plan、preflight、候选 checkpoint 和 analyze-only
重算链路均可用。

这不是三门槛的正式判决。任务数只有 3，suite 未密封且显式
`allow_unsealed=true`，因此分析器正确地将所有 gate 标为 `INVALID`。
此外，`provider=fake` 在协议层永久不具备 formal eligibility；即使未来给
fake suite 添加批准 seal，也不能产生正式 PASS。

## 路径结果

| 任务 | 难度 / 顺序 | Automatic 路径 | Automatic 结果 | Forced Full 结果 | 模型调用 A / F |
| --- | --- | --- | --- | --- | ---: |
| `fake-fastpath` | simple / AB | Terminal FastPath | PASS；`fastpath_ok` | PASS | 2 / 2 |
| `fake-direct-full` | medium / AB | Direct FullAgent | PASS；未尝试 FastPath | PASS | 3 / 2 |
| `fake-check-fail` | medium / BA | Fallback FullAgent | PASS；FastPath=`verification_failed` | PASS | 4 / 2 |
| 合计 | 1 simple + 2 medium | terminal=1，direct=1，fallback=1 | 3/3 PASS | 3/3 PASS | 9 / 6 |

fallback 题的 FastPath 候选只实现“空格替换为连字符”，能满足该题 hidden
行为，但不能满足公开检查要求的“小写化”。因此升级确实由公开产品检查触发，
不是由 hidden acceptance 或空 patch 触发。FullAgent 随后从干净 baseline 写入
完整实现并通过 hidden acceptance。

## Fixture 独立性

| 任务 | 源码 | 公开检查 | hidden acceptance |
| --- | --- | --- | --- |
| `fake-fastpath` | `terminal_slug.py` | `test_terminal_public.py` | `test_terminal_hidden.py` |
| `fake-direct-full` | `direct_identifier.py` | `test_direct_public.py` | `test_direct_hidden.py` |
| `fake-check-fail` | `fallback_label.py` | `test_fallback_public.py` | `test_fallback_hidden.py` |

每题的四格审计均为：baseline=`public FAIL / hidden FAIL`，reference=`PASS /
PASS`，public-only mutant=`PASS / FAIL`，hidden-only mutant=`FAIL / PASS`。
baseline Git 仓库只有一个 commit；`git fsck --unreachable --no-reflogs` 无输出，
hidden test 和 reference patch 不在任何可达或悬空 Git object 中。plan 收据冻结了
suite 和六个独立 patch artifact 的 SHA-256。

## 三门槛输出（仅诊断）

| 门槛 | 样本输出 | 有效性 |
| --- | --- | --- |
| 完成率非劣效性 | Automatic 100%，Forced Full 100%，RD=0pp，单侧下界=-16.7pp | INVALID：未密封且 n=3 |
| 成本节省 | Automatic 9 calls，Forced Full 6 calls，saving=-50% | INVALID：Fake Provider 脚本调用结构不代表真实成本 |
| Terminal 假阳性率 | 1 次 terminal，0 次假阳性，上界=95% | INVALID：n=1 无法证明 ≤5% |

这里的负成本节省不是 FastPath 产品退化：Fake Provider 每次调用固定且 FullAgent
只需 edit+finish 两次，而 Automatic 额外包含路由及 FastPath 尝试。它只证明调用
计数和配对统计能正确处理三条路径。

## 收据校验

| 文件 | SHA-256 |
| --- | --- |
| `analysis.json` | `aacb18b5519cd43962e9f6df160af25a192a5aedd0cda861b6c064012fc2c316` |
| `config.json` | `ff510d5ce583e387f8f8f74b8b5196909bfac938bc5025506dd42648bd6672da` |
| `plan.json` | `11ed820856eddc352ac9b987b1f7b0084d4104c0a0d18a76f6022e6bb0012915` |
| `paired_runs.jsonl` | `790d72ed1122a807386ecf0136045dcbd342b52149fc01c9d92e6d4fe0105a6f` |
| `preflight_receipts.jsonl` | `2ea0dc73bc81fa7c1816d61fc334642657cffea25caca90b743f8eee0b7f4235` |
| `fixture_audit.json` | `5c2d8d80084f117fb3ffac18d132ca649c37bb3ec010927ef28a719018a26301` |

analyze-only 使用保存配置重载 3 个 pair，并得到相同的分析文件。输出目录采用
fresh-only 语义，旧 v1/v2/v3 收据未被覆盖。

## 真实模型前的剩余阻断

外部 patch 已从 baseline Git 历史中移除，但尚未获得 OS 级文件隔离。同一用户下
运行的真实模型 shell 理论上可以访问 evaluator artifact。因此当前实现将
`local_artifact` 严格限制为 `provider=fake`；paired runner 在 provider 初始化前
拒绝 OpenAI/Anthropic，legacy live benchmark 也在执行前拒绝。

下一步不是直接把这三题切换到 `gpt-5.6-terra`，而是先实现 evaluator artifact
的 OS 级隔离并加入越界读取回归。完成后，再运行少量 Terra L1-only/Automatic
canary；正式三门槛仍需密封任务集和足够样本量。
