# CLI Enhancement Plan

此分支用于实现 CLI 交互优化，**不影响核心路由/agent 逻辑**。
`qqcode/orchestrator.py`、`routing/`、`agents/`、`models/billing.py`、
`memory/trace.py` 均未改动。

## 四项需求

### 1. 改入口命令为 `qqcodecli` ✅ 已完成

`pyproject.toml` 的 `[project.scripts]` 改为 `qqcodecli = "qqcode.cli:main"`。
原因：部分机器上已有另一个 `qqcode` 占用该名字，同名会让实际执行哪个二进制
取决于 PATH 顺序。

重装并验证：`.venv/bin/qqcodecli --help` 正常，旧的 `qqcode` 脚本已消失。
同时改掉了会被用户复制粘贴的字符串：`repl.py` 的 `Resume with:` 提示、会话
头部、`cli.py` 的 docstring 与 typer app 名。

未改：`README.md`、`PROJECT_LEDGER.md` 里的散文示例，以及 `config.py:13`
的注释（`config.py` 不在本分支允许改动的范围内）。

### 2. `--repo` 默认当前目录 ✅ 无需改动

`cli.py` 的 `--repo` 默认值本来就是 `Path(".")`，`cd` 到任意目录裸跑即生效。

前提是全局配置已存在：目标目录没有 `.env` 时会回落到
`~/.config/qqcode/env`（`config.py:100-117` 的查找顺序），否则报
`No API key found`。这一点已写进 `cli.py` 的 docstring。

### 3. 交互式模型配置 ✅ 已完成

新增 `qqcode/splash.py`，`--chat` 启动时显示启动页，按 `m` 进入菜单，
选完写入 `~/.config/qqcode/env`。

实现中真正花时间的是**来源标注**，不是菜单本身：

- 一个设置可能来自四个地方，优先级依次为 shell 变量 > 项目 `.env` >
  全局 `~/.config/qqcode/env` > adapter 的 per-tier 默认值。
- `Config._load_dotenv` 只写入 `os.environ` 中尚不存在的 key，所以
  `export` 过的变量会压过两个文件。只显示生效值而不显示来源，用户会去改
  那个「赢了的」文件却看不到任何变化。
- 来源判定需要 dotenv 加载**之前**的 `os.environ` 快照，因为那次调用会
  改写它，之后 shell 值与文件值无法区分。`cli.py` 在模块顶层就抓下快照。

只写全局文件。项目 `.env` 优先级更高且通常在版本控制里，从一个「设个人默认值」
的菜单去改它，会改掉整个仓库的行为。写入是 read-modify-write、权限 0600，
保留所有未管理的 key（那个文件里也放 API key）。重复 key 折叠为第一个，
与 `_load_dotenv` 实际认哪一个保持一致。

菜单只列 2026-08-09 实测可用的模型。`gpt-5.6` 网关返回 404、`o1` 持续 503,
两者都不列——列一个答不了的模型比列表短更糟。

启动页只在 `--chat` 出现，且显式传了 `--provider`/`--model` 或 stdin 不是
TTY 时跳过：一次性运行里弹提示会让流水线卡在等按键上。

配套 `tests/test_splash.py`。

### 4. 流式输出 — 做了 A 级，真流式仍推迟

**已做（A 级，零风险）**：新增 `qqcode/progress.py`，从 `repl.py` 抽出渲染器
并扩展到 graph 已经在发的事件上。

原渲染器只画 `tool_end`，所以从发出模型调用到第一个工具结果之间是空白，
时长等于模型思考时间。慢的 provider 上就是几十秒的「像卡住了」。现在
`turn_start` 显示轮数与上限，spinner 覆盖模型调用间隙，`finish` 直接点名
`max_turns` 与 `stuck`——这两种结局都意味着这一轮即将被报成失败。

一个必须处理的细节：spinner 得在 `confirm` 里退掉，不能只靠调用方的
`finally`。`confirm` 是在 `run_task` 执行期间被调的，spinner 还活着就会
盖掉正要给用户看的 diff；也不能依赖 `finish` 事件——graph 只在
`max_turns` 和 `explicit` 时发它，两条 `stuck` 路径
（`consecutive_empty >= 2`、`error_streak >= 3`）都是直接返回，不发事件。
所以 `make_confirm` 增加 `before_render` 钩子，循环把当轮渲染器放在一个
单槽 list 里；`finally` 作为异常、Ctrl-C、以及从未提出改动这三种路径的兜底。

轮次报告现在在失败时也说明消耗，不只成功时：失败那轮花了多少轮、多少次
工具调用，正是判断该重试还是该换个说法的依据。

token 数不进渲染器：没有任何事件携带 usage，`run_task` 返回后才能读 ledger，
所以它加在轮末那一行。

配套 `tests/test_progress.py`。

**仍推迟（真 token 级流式）**：`models/protocol.py` 的 `ModelClient` 协议只有
`invoke(...) -> Completion`，没有任何流式接口；`BilledClient` 的重试与
ledger 记账都建立在「拿到完整 Completion 才能 `add(completion.usage)`」之上。
真做要同时改 `protocol.py` + 两个 adapter + `billing.py`，其中计费最麻烦：
流式 usage 通常只在最后一个 chunk 给，中途断掉统计不到；重试语义要重新定义；
路由 L1 用的结构化输出本身不支持流式。单独立项作为 v1.1，先写设计文档。

## 测试

| | |
|---|---|
| 基线 | 671 passed, 2 xfailed |
| 现在 | 738 passed, 2 xfailed |
| 新增 | 67（`test_splash.py` + `test_progress.py`） |
| ruff / mypy | 均通过 |

现有测试基本不受影响：它们直接调 `run_task()`，绕过 CLI 层。唯一被改到的
公开函数是 `repl.make_confirm`（新增可选参数）与被删掉的
`repl.make_event_renderer`（grep 确认无任何引用）。

## 当前状态

- ✅ 分支 `feature/cli-enhancement`
- ✅ 三项已实现并提交（`283dcc0`、`f0ab0a5`、`69f5f72`）
- ✅ 全套测试在 benchmark 结束后跑过，738 passed
- ⏳ 未推送到远程
- ⏳ 真流式待立项

## 备注：本目录是 linked worktree

`.git` 是文件，指向 `../qqcode-langgraph/.git/worktrees/qqcode-langgraph-cli`,
与原仓库共享 git 元数据。原仓库跑 benchmark 期间跑全套测试会有 20 个失败，
全部集中在执行 `git worktree add` 的测试上（`test_workspace`、`test_prefetch`、
`test_orchestrator`、`test_locate`、`test_repl`），是并发写
`.git/worktrees/` 的冲突，不是代码问题。benchmark 已结束，遗留的孤儿 shadow
worktree 也已清理，全套测试现在可以正常跑。
