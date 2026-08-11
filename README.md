# QQCode

**一个统一的、仓库感知的 CLI Coding Agent。**

启动 `qqcodecli` 后，聊天、技术问答、代码解释和开发任务都使用同一个输入框。QQCode
根据请求选择直接回答、调用 Full Agent 工具，或在边界清晰时使用 FastPath。

FastPath 是机会型快速路径，不追求覆盖所有任务。它只处理上下文有限、局部修改、低风险且
能够用项目现有检查验证的工作；需要探索、运行反馈或多轮修复时，任务会交给 Full Agent。

## 快速开始

需要 Python 3.11 或更高版本：

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .

qqcodecli
```

首次启动后使用 `/login` 配置 OpenAI-compatible 或 Anthropic-compatible Provider，再使用
`/model` 选择模型。欢迎页后的第一个 `›` 就是统一 Agent 输入框。

也可以进行一次性调用：

```bash
qqcodecli --task "把 src/config.py 的默认超时从 30 改为 45" --repo ./myproject
```

执行模式：

```bash
qqcodecli --task "..." --repo ./p --mode auto  # 默认：自动路由
qqcodecli --task "..." --repo ./p --mode fast  # 只尝试 FastPath，不升级
qqcodecli --task "..." --repo ./p --mode full  # 直接使用 Full Agent
```

## 两条开发路径

```text
用户输入
   |
   v
L0 静态规则 -> L1 结构化分类 -> L2 安全门控
   |                                  |
   | 边界明确且可验证                 | 需要探索、迭代或风险较高
   v                                  v
FastPath                           Full Agent
一次生成局部补丁                   读取、搜索、修改、运行命令
   |                                  ^
   v                                  |
shadow workspace 中运行项目检查 -----+
   |
   v
用户查看 diff 并确认
```

FastPath 的补丁生成阶段只有一次模型调用。本地检查由确定性代码执行，不会再调用模型，也不会
向 FastPath 开放任意工具循环。Automatic 模式通常还包含一次 L1 路由调用。

## FastPath 适合的日常任务

FastPath 判断的是任务形状，不是编程语言。一个合适的请求通常同时满足：

- 明确指出目标文件或可以无歧义定位的文件；
- 修改范围为 1 至 3 个文件；
- 预期行为、文本或返回值明确；
- 不需要调查根因、运行命令后再决定下一步或跨模块理解；
- 源码修改存在适用的项目检查，或者修改仅涉及文档。

典型场景：

1. **修改常量或默认值**
   - `把 src/config.py 中 DEFAULT_TIMEOUT 从 30 改为 45。`
2. **修正明确的判断条件**
   - `在 parser.py 的 parse_name 中将空字符串也视为无效输入。`
3. **替换错误提示或界面文案**
   - `把 cli.py 中的 "Model missing" 改为 "No model selected"。`
4. **修复已经定位的小 Bug**
   - `utils/path.py 的 normalize_path 没有处理尾部斜杠，请在该函数中补上。`
5. **增加简单的输入校验**
   - `在 settings.py 的 set_timeout 中拒绝负数并抛出 ValueError。`
6. **在少量已知文件中同步字段**
   - `在 models.py 添加 enabled 字段，并在 serializer.py 输出该字段。`
7. **创建内容明确的新文件**
   - `新建 qqcode/constants.py，定义以下三个状态常量：...`
8. **调整明确的项目配置**
   - `在 pyproject.toml 的 Ruff 配置中增加 UP 规则。`
9. **用户明确要求的测试修改**
   - `在 tests/test_parser.py 现有参数化测试中增加空字符串用例。`
10. **文档更新**
    - `在 docs/cli.md 中把默认超时更新为 45 秒。`

以下请求会直接进入或升级到 Full Agent：

- 开放式重构、根因调查、性能优化；
- 依赖升级、迁移或跨模块修改；
- `运行测试，哪里失败就继续修` 一类依赖多轮反馈的任务；
- 没有明确位置，需要先搜索和理解仓库的 Bug；
- 没有可靠检查可以验证的源码、配置或脚本修改。

## 安全的局部编辑

FastPath 优先返回结构化局部操作：

| 操作 | 约束 |
|---|---|
| `replace_exact` | `old_string` 必须在目标文件中恰好出现一次 |
| `create_file` | 目标文件必须不存在 |
| `full_replace` | 只用于新文件或不超过 4,000 字符的小文件 |

单次补丁最多 20 个操作、总写入最多 40 KB。任意操作校验失败时，整个候选都会失败，不会留下
部分写入。FastPath 不支持删除文件、正则替换、模糊匹配或模型提供 shell patch。

以下目标始终被拒绝：

- 绝对路径、`..` 路径穿越和工作区外路径；
- `.git`、`.env*`；
- `.qqcode/checks.toml`；
- credential 文件和 `.netrc`；
- 同一批操作中重复修改同一个文件。

模型声明的文件列表不作为最终事实。QQCode 会在 shadow workspace 中重新计算真实 diff，并
检查改动是否超出路由预期范围。

## 项目检查

日常 FastPath 使用项目已有检查验证候选。命令来源优先级：

1. 项目显式配置 `.qqcode/checks.toml`；
2. 保守识别 `pyproject.toml` 中已有的 pytest `testpaths`；
3. 没有可靠检查时，源码候选不能被标记为 verified。

显式配置使用结构化 argv，不接受 shell 字符串：

```toml
version = 1

[[checks]]
name = "python-tests"
paths = ["qqcode/**/*.py", "tests/**/*.py"]
command = ["python", "-m", "pytest", "-q"]
timeout = 120
```

检查命令直接通过 `Workspace.run_command` 和 `CommandGuard` 执行，不使用 `shell=True`、
`bash -c`、管道、重定向或命令拼接。执行环境会移除 Provider 密钥；源仓库存在 `.venv`
时，其解释器会被放到受控 `PATH` 首位。

检查结果分为：

| 状态 | 含义 |
|---|---|
| `verified` | 所有适用项目检查通过 |
| `review_only` | 仅文档类低风险修改，未做行为验证 |
| `failed` | 检查成功启动，但代码未通过 |
| `verification_error` | 配置错误、超时、命令不存在或被安全规则拒绝 |
| `verification_unavailable` | 没有可靠检查适用于该源码候选 |

失败诊断会裁剪并脱敏，再交给 Full Agent。Full Agent 从干净基线重新处理，不会继承失败的
FastPath 候选。

## 完成与隔离语义

所有修改首先发生在临时 Git worktree。FastPath 通过检查后仍会展示真实 diff 并等待用户确认；
只有确认后才写回真实仓库。检查失败、用户拒绝或进程中断都不会修改真实仓库。

REPL 会明确显示：

- `Verified and applied`：项目检查通过后应用；
- `Applied after review`：仅文档的 review-only 修改经用户确认后应用；
- `Escalated to Full Agent`：FastPath 在生成、范围或检查阶段失败；
- `Verification unavailable · Full Agent applied`：缺少可靠检查，随后由 Full Agent 完成。

## Full Agent

Full Agent 是通用开发 Agent，可以：

- 读取和搜索仓库；
- 修改多个相关文件；
- 运行受安全边界约束的命令；
- 根据工具和测试结果继续迭代；
- 对闲聊、问答和代码解释直接返回文本。

FastPath 不是 Full Agent 的简化替代品。只要任务需要开放式探索或多轮反馈，选择 Full Agent
就是预期行为，而不是 FastPath 失败。

## 安全边界

| 边界 | 作用 |
|---|---|
| `PathGuard` | 阻止路径穿越、危险路径和 symlink 逃逸 |
| `CommandGuard` | 拒绝显式网络工具、shell 和高风险命令 |
| `WriteQuota` | 限制文件数、行数和写入字节 |
| shadow workspace | 候选通过检查和人工确认前不触碰真实仓库 |

库调用方仍可提供隐藏 `AcceptanceHarness`。该组件执行调用方提供的测试代码，信任级别等同于
调用方本身；它不应被当作日常项目检查器，也不得接受不可信来源的命令。

## 成本和 Trace

`CostLedger` 统一记录路由、FastPath、Provider 重试、Full Agent 和子代理的调用与 token。
每次运行会向 `.qqcode/trace.db` 写入路由、结果和分阶段成本，供离线分析使用。

## 架构

```text
qqcode/
├── models/        Provider 适配层
├── routing/       L0/L1/L2 路由与 FastPath
├── verification/  日常项目检查
├── agents/        Full Agent 与子代理
├── workspace/     Shadow workspace
├── safety/        路径、命令和写入配额
├── acceptance/    调用方提供的隐藏验收
├── memory/        Trace、会话和项目记忆
├── tools/         Full Agent 工具
└── skills/        任务相关技能
```

Provider adapter 将 Anthropic 与 OpenAI 的工具调用、结构化输出和 usage 归一到统一协议。

## 开发

```bash
pip install -e ".[dev]"

PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -q
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m ruff check qqcode tests
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m mypy qqcode
```

测试中的 Provider 全部使用 fake adapter 或 mock，不需要真实 API key。

## License

MIT
