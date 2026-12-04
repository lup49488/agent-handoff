# agent-handoff

[English README](README.md) · [项目设计说明](docs/design.md) · [MIT 许可证](LICENSE)

**Coding Agent 的故障接力层。** 当编码 Agent 遇到额度耗尽、限流、崩溃或长时间无响应时，保留已经完成的有效工作，并将任务交给下一 Agent，而不是从头开始。

> Agent 负责工作，Handoff Layer 负责记住工作。

## 目录

- [项目状态](#项目状态)
- [它能做什么，不能做什么](#它能做什么不能做什么)
- [安装](#安装)
- [快速开始](#快速开始)
- [常用命令](#常用命令)
- [故障转移与检查点](#故障转移与检查点)
- [配置 Agent 链](#配置-agent-链)
- [可靠性、健康状态与会话读取](#可靠性健康状态与会话读取)
- [保存的内容](#保存的内容)
- [添加 Agent](#添加-agent)
- [在 Agent 中使用](#在-agent-中使用)
- [开发](#开发)

## 项目状态

当前实现覆盖：

- 手动交接与受监管自动故障转移；
- Git 状态、diff、命令、日志和测试结果的确定性状态采集；
- `state.md` 语义检查点与新鲜度提示；
- Codex、Claude Code、Gemini、OpenCode、Pi 及配置式自定义 Agent；
- 双向、有序的 fallback 链；
- 原子写入、单写入者锁、中断恢复和交接包完整性校验；
- 用户级 Agent 健康状态与支持会话日志的有限错误/重置时间读取。

已验证：

- 自动化测试覆盖状态采集、故障转移、检查点、配置、锁、恢复、健康选择和会话读取；
- Codex → Claude Code，以及 Claude Code → Codex 的额度耗尽交接已在真实环境人工验证；
- 重复故障演练会注入 20 次故障转移、被截断一半的日志行、未完成写入留下的临时文件、持有者已退出的锁和静默卡住的 Agent，每次都检查工作没有丢失、下一 Agent 只在交接包有效时启动；
- Codex 和 Claude Code 的内置启动命令已在本机核对。Gemini、OpenCode、Pi 仍应在您的环境中先做小任务验证。

本项目明确不做 Multi-Agent 协作平台、规划器、Web 仪表板、远程状态服务或共享长期记忆。

## 它能做什么，不能做什么

这个工具的作用是让一次中断不至于丢掉工作：改动、测试结果和 Agent 自己的笔记都留在仓库里，任务交给下一个 Agent 继续，而不是就此停下。

就目前的测量而言，它不会让下一个 Agent 快多少。两次用 Codex 做的实验专门找过这种效果。在[恢复试点](docs/recovery-pilot-findings.md)的短任务里，接手者先验证交接包再采信——这是对的——于是第一次检查就重新得出了包里的内容，接手交接包的开销比它省下的还多。在[长任务测试](docs/long-task-value-test.md)里，Agent 几分钟就完成了任务，交接包来不及积累可省的东西：当故障必须靠实验找出时，它用一个短脚本一次跑完了所有实验。

所以应该期待的是连续性，而不是速度：对于结论容易重新得出的本地任务，交接包告诉能干的接手者的，大多是它一分钟内自己也能发现的东西。结论代价高昂、难以重复时——长时间构建、部署、外部系统、需要问人才能得到的答案——它可能省得更多，但这一点尚未测试。

## 安装

```bash
pip install .
```

如果 Windows 中因为项目路径含非 ASCII 字符导致 editable install 失败，可以直接从源码运行：

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m agent_handoff --help
```

## 快速开始

在 Agent 开始工作前初始化任务，再使用受监管模式启动主 Agent：

```bash
handoff init "修复认证刷新问题" --from codex --to claude
handoff run
```

主 Agent 发生可识别故障时，工具会采集仓库状态、生成 `HANDOFF.md`，并启动下一个可用 Agent。非零退出或配置的静默超时会触发故障转移。正常退出不会被直接当作完成，因为 Agent 可能在没做完的情况下以退出码 0 结束：配置了 `done_check`（或使用 `--done-check`）时会运行这条检查，通过才标记为完成，不通过就交给下一个 Agent 继续；如果检查本身无法运行（找不到命令，或超过一小时的超时），则以“已退出、未验证”结束，不会把一条谁都无法通过的检查沿着链条交下去；没有配置时，只有最近记录的测试结果在当前代码上通过才算完成，否则标记为“已退出、未验证”。静默指没有任何工作迹象：没有输出、工作区和检查点没有变化、进程也不占用 CPU；只是不输出、但在改文件或等待长时间测试的 Agent 不算卡住。

手动切换：

```bash
handoff switch --to claude --reason quota_exhausted
```

`--no-launch` 只准备交接包，不启动下一 Agent；`--dry-run` 只显示即将执行的命令，不改写状态。

## 常用命令

| 命令 | 用途 |
| --- | --- |
| `handoff resume` | 接手：一步完成交接包校验，并按当前代码输出交接内容（只读）。 |
| `handoff status` | 查看任务、检查点、测试结果与最近事件。 |
| `handoff checkpoint --next "..."` | 在里程碑记录进度、决策、问题与下一步。 |
| `handoff tests "pytest -q" --exit-code 0` | 将最新测试结果写入交接包，并记下它是在哪份代码上跑的，交接包据此标明结果是否仍然有效。 |
| `handoff pack --to claude` | 不启动 Agent，仅重新生成 `HANDOFF.md`。 |
| `handoff agents -v` | 查看已安装 Agent 和实际启动命令。 |
| `handoff config --init` | 创建项目级 fallback 链配置。 |
| `handoff health` | 查看用户级 Agent 冷却状态；`--refresh` 更新支持的会话日志信息。 |
| `handoff sessions` | 查看从本地会话中提取的有限故障和重置信息。 |
| `handoff verify` / `handoff recover` | 检查或恢复中断留下的状态。 |

## 故障转移与检查点

`handoff run` 会保存 stdout/stderr，并在非零退出时识别下列情形：额度耗尽、限流、上下文耗尽、Provider 错误、网络错误、进程崩溃和 Agent 静默超时。

这些失败模式是对照 Codex CLI 和 Claude Code 发行版二进制中的字符串、以及两次真实额度耗尽核对过的。这一步很关键：最初按听起来合理的描述写成的版本，把一半以上的真实消息分错了类，因为真实错误往往以标识符出现（`rate_limit_error`、`QuotaExceeded`），而且 Codex 说 "usage limit"，Claude Code 说 "session limit"。

完整路径——识别额度耗尽、交接任务、接手未提交的工作和检查点、通过完成检查——已经端到端跑过：Codex 在任务中途停下，由 Claude Code 接手，见[故障演练](docs/failover-drill.md)。

检查点只在有意义的里程碑写入，而不是每次工具调用后写入。第一个检查点在第一次改动之前写，否则 Agent 在那时停下，只会交出 diff，而不会交出它查到了什么。它应说明：当前目标、已完成内容、关键决策、当前问题和建议下一步。这样下一 Agent 能理解“为什么”，而 Git diff 和日志则提供“发生了什么”。

## 配置 Agent 链

在 `.agent-handoff/config.toml` 或项目根目录的 `handoff.toml` 中配置：

```toml
primary = "codex"
fallback = ["claude-code", "pi"]

# 让工作中的 Agent 在有意义的里程碑更新 state.md。
checkpoint_protocol = true

# 超过此时长既无输出、也无文件变化、进程也不占用 CPU，才视为卡住；0 表示无限等待。
stall_timeout_seconds = 900

# 正常退出后必须通过的检查命令；不通过时由下一个 Agent 继续。
# done_check = "python -m pytest -q"

# 最近发生额度/限流故障的 Agent 会后置，但不会永久移除。
health = true

[agents.my-agent]
executable = "my-agent"
exec = ["--non-interactive", "{prompt}"]
interactive = ["{prompt}"]
```

链路可以双向配置。例如 Claude Code → Codex：

```toml
primary = "claude-code"
fallback = ["codex"]
```

Agent 是数据而不是代码：一个配置表就是完整的适配器，同样的表也可以修正与您所用版本参数不同的内置 Agent。每个 Agent 声明两条命令行，因为受监管运行会接管 stdio，而驱动终端界面的 CLI 在这种情况下拒绝启动。

## 可靠性、健康状态与会话读取

- 状态文件采用“写入 → flush → fsync → 原子替换”，避免半写入覆盖已存在状态。
- JSONL 日志可跳过进程被杀死留下的最后一条半行记录，下一次追加会另起一行，而不是接在半行后面。
- 写操作会串行化；受监管运行期间，Agent 仍可以写入检查点。
- 只有 `HANDOFF.md` 通过完整性校验，才会启动 fallback Agent。
- 健康状态是用户级数据：冷却中的 Agent 会移到链尾，但不会永久禁止，以免估计错误导致任务无 Agent 可用。
- 会话读取只提取当前项目的失败消息和限流遥测；不会复制对话、命令或 diff。Codex 和 Claude Code 都会给出真实的重置时间，比本工具能估计的任何冷却时间都准。可用 `read_agent_sessions = false` 关闭。

## 保存的内容

```text
.agent-handoff/
├── task.json           任务与交接状态
├── git.json            分支、提交、变更与 diffstat
├── events.jsonl        追加式事件日志
├── commands.jsonl      已记录的命令与退出码
├── tests.json          最近一次测试结果
├── state.md            可选的语义检查点
├── checkpoints.jsonl   检查点新鲜度信息
├── logs/               受监管 Agent 的 stdout/stderr
├── lock, run.lock      短写入锁与受监管会话锁
└── config.toml         可选项目配置
```

`HANDOFF.md` 生成在项目根目录。运行状态、日志、构建产物和 `HANDOFF.md` 本身均由 `.gitignore` 排除，不会进入源代码提交。

## 添加 Agent

通常不需要写代码：在配置中添加一个 `[agents.<名称>]` 表即可。若要随工具一起发布，在 `src/agent_handoff/adapters/builtins.py` 的 `BUILTIN_SPECS` 中添加一个 `AgentSpec`——一条记录，不需要类。

只有命令行表达不了的行为才需要写适配器类：继承 `AgentAdapter`，实现 `resume_argv()`；如果通用错误模式对该 Provider 判断有误，再覆盖 `detect_failure`。

要读取新 Agent 的会话日志，在 `src/agent_handoff/sessions.py` 的 `READERS` 中添加一个 `SessionReader`——但只能对照真实的失败会话来写。凭猜测写格式，正是失败分类器第一次把一半输入判错的原因。

## 在 Agent 中使用

CLI 本身就是完整的工具，但 Agent 还需要知道*何时*该用它。`skills/agent-handoff/`
下的 Skill 承载这份判断：对仓库的任何改动都启用跟踪，每个任务只用寥寥几条命令；
得出结论时写检查点；未经用户明确授权不启动其他 Agent。

**Claude Code** — 在桌面端或 CLI 中把本仓库作为插件安装：

```text
/plugin marketplace add lup49488/agent-handoff
/plugin install agent-handoff@agent-handoff
```

也可以直接复制：`~/.claude/skills/` 对所有项目生效，项目内的 `.claude/skills/`
只对该项目生效。

```bash
cp -r skills/agent-handoff ~/.claude/skills/agent-handoff
```

**Codex** — 把同一个目录复制到 `~/.codex/skills/`。Codex 读取相同的
`SKILL.md`；`agents/openai.yaml` 提供它界面上显示的名称、简介和默认提示词。

```bash
cp -r skills/agent-handoff ~/.codex/skills/agent-handoff
```

两种方式都假定 `handoff` 已在 `PATH` 上；若不在，Skill 会按[安装](#安装)一节
所述从源码目录运行模块。

如果某个已安装的 Agent 没有装 Skill，或者（`handoff` 从源码目录运行时）装的版本比源码里的旧，
`handoff agents` 和 `handoff init` 都会提示；`handoff agents -v` 会显示每个 Agent 的 Skill 装在哪里。
没有 Skill 时，直接使用的 Agent 不会写检查点，它留下的交接包里只有 diff；在 `handoff run`
监督下，监督程序会自己把检查点规则告诉它。

## 开发

```bash
python -m pytest -q
```

测试配置会从 `PATH` 隐藏真实 Coding Agent CLI，因此测试不会意外消耗额度或启动真实 Agent。Python 3.10 没有 `tomllib`，所有配置都由内置的 TOML 读取器加载；在有参考实现的环境中，它会与参考实现对照检查。

## 许可证

本项目采用 [MIT License](LICENSE)，版权所有者为 Pinjia Lu。
