# FastPath 历史完整基线存档

存档日期：2026-08-10

状态：冻结；只读；不与后续实验合并

## 1. 存档边界

本存档保存用户指定的“最开始的完整测试结果”，不是 2026-08-10 后来启动又中止的 v4 批次。
效果分母由 4 个完整 `automatic` 批次组成，共 36 条运行；另保存两个对应的 fixture baseline
验证批次。

历史效果批次的源码指纹为：

- Git HEAD：`69ffc8bf80e02cc7dd1d746b2e81e4a9b7358bd0`；
- status hash：`62d6dd1f35106f2d7a4722d48824c23a9b435bf22d8dee9c44039141bc865f52`；
- binary diff hash：`7887e5a546102366450e8395829ddfdca5f6cb972c024cd262c77567b4e96351`。

原始 JSON 不作任何回填或重分类。后续对事故和 acceptance 的解释只存在于派生文档。

## 2. 冻结结果

| 难度 | Automatic | FastPath 命中 | FastPath 完成 | 直接 FullAgent 完成 | FullAgent 兜底完成 | API/模型事故 | 总体完成 | Clean Agent 完成 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| simple | 4 | 3（75.0%） | 3/3 | 1/1 | 0 | 0 | 4/4（100%） | 4/4（100%） |
| medium | 32 | 23（71.9%） | 22/23 | 0 | 4/4 | 5 | 26/32（81.3%） | 26/27（96.3%） |
| 合计 | 36 | 26（72.2%） | 25/26（96.2%） | 1/1 | 4/4 | 5 | 30/36（83.3%） | 30/31（96.8%） |

FastPath 的 1 条未完成是 terminal FastPath 命中后的 acceptance 假阳性，没有进入 FullAgent
兜底。4 条 FullAgent 兜底完成是另外 4 条运行。

该基线只有两个 fixture 和两个模型，不能代表一般任务总体，也不能回答复杂任务表现。完整解释
见 [FastPath 路由与任务完成实验](EXPERIMENT_FASTPATH_ROUTING.md)。

## 3. 原始批次

Fixture baseline 验证：

- `qqcode-verify-20260810-063530`：1 条记录；
- `qqcode-verify-20260810-063602`：1 条记录。

正式效果结果：

- [sol / saferepr，2 条](../benchmarks/results/qqcode-automatic-20260810-064034/runs.json)；
- [terra / saferepr，2 条](../benchmarks/results/qqcode-automatic-20260810-065221/runs.json)；
- [sol / skipif，16 条](../benchmarks/results/qqcode-automatic-20260810-065447/runs.json)；
- [terra / skipif，16 条](../benchmarks/results/qqcode-automatic-20260810-075724/runs.json)。

Git 存档包括每个批次已有的 `runs.json`、`report.json`、`report.md`，以及全部 31 个已有
`trace.db`。合计 49 个文件、429,920 bytes。5 条历史运行没有生成 `trace.db`；它们仍完整保留在
`runs.json` 分母中。

完整 repo workspaces 和依赖缓存是可重建的执行副产物，没有纳入 Git；存档没有从中挑选或重建
新的运行结果。所有已纳入文件的逐文件 SHA-256 见
[校验清单](../benchmarks/archive/fastpath-historical-baseline-v1.sha256)。

## 4. 完整性验证

归档前对 49 个文件逐字节计算 SHA-256。对 JSON、Markdown 和 SQLite 原始 bytes 做了四类
credential 形态的启发式扫描（Authorization header、API key、Bearer token、`sk-` 前缀），
未发现匹配。该扫描是存档前检查，不等同于通用秘密扫描器的安全保证。

验证命令：

```bash
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python - <<'PY'
from hashlib import sha256
from pathlib import Path

manifest = Path("benchmarks/archive/fastpath-historical-baseline-v1.sha256")
for line in manifest.read_text().splitlines():
    if not line or line.startswith("#"):
        continue
    expected, raw_path = line.split("  ", 1)
    path = Path(raw_path)
    actual = sha256(path.read_bytes()).hexdigest()
    assert actual == expected, path
print("historical baseline: 49/49 artifacts verified")
PY
```

## 5. 与中止 v4 批次的隔离

以下批次不是本存档的一部分：

- `qqcode-abba-20260810-150812-056856`：计划 57，正式结果 0，审计 `incomplete`；
- `qqcode-abba-20260810-150932-590657`：计划 57，保存 3 条，审计 `incomplete`。

它们不得进入历史 36 条分母，也不得进入新的 `fastpath-contract-v1` 分母。
