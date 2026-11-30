# 第一篇：MiniCode 是什么，以及这个系列怎么读

第 1 篇 / 共 10 篇 · 约 10 分钟 · 本篇是系列索引

这一篇解决一个问题：在你敲下第一条命令之前，先在脑子里搭一张地图。

地图不需要精确到每个函数。你只需要知道这个东西由几层组成、每层负责什么、哪些事情它刻意不做。有了这张地图，后面九篇里的每个细节才有地方安放。

## 一句话与三层结构

MiniCode 是一个跑在你本地的 coding agent。你给它一句话，它读文件、改文件、跑命令，然后把结果告诉你。

它不是一个从零写起的 agent。它建立在 Deep Agents 这个 harness 之上，自己只做三件事：装配、约束、观测。把它拆开看是三层。

**第一层是入口。** `src/minicode/cli.py` 负责解析参数、读 `.env`、决定这次是单次任务还是进入 REPL、把模型输出的过程信息打到 stderr、把最终回答打到 stdout。你在终端里看到的一切都来自这一层。

**第二层是 agent 图。** `src/minicode/agent.py` 里的 `build_agent()` 把模型、workspace、权限模式、backend 和 checkpointer 接在一起，交给 Deep Agents 的 `create_deep_agent()`。规划、子代理、工具选择这些循环由 harness 提供，MiniCode 不自己实现。

**第三层是执行边界。** `src/minicode/backends.py` 里的 `PolicyShellBackend` 包住了 Deep Agents 的 `LocalShellBackend`。所有文件写入、编辑、删除和 shell 执行，最后都要经过它。权限策略在 `src/minicode/policy.py` 里做判断，在这一层落地。

这个分层解释了后面很多设计。比如"为什么提示词改了也不算安全"，因为真正的拒绝发生在第三层，不在第一层和第二层的文字里。

## 五个先记住的词

后面会反复用到这五个词，先给一句话定义，不要求记住，混个脸熟就行。

| 词 | 在这里指什么 |
| --- | --- |
| workspace | agent 能操作的目录，由 `--root` 指定；文件工具眼里的 `/` 就是它 |
| turn | 你输入一次、agent 跑到给出回答的一轮 |
| tool call | 模型请求执行的一次工具动作，比如读文件或跑命令 |
| checkpoint | 图状态的持久化记录，REPL 会把它写进 SQLite |
| provider | 提供模型 API 的服务，比如 DeepSeek、OpenAI |

## 三个入口

MiniCode 有三个用法，共享同一套装配。

单次任务是最简单的形态。给一句话，跑一轮，退出：

```bash
uv run minicode "explain the repository structure"
```

交互式 REPL 会保留上下文，把对话存进 SQLite：

```bash
uv run minicode -i
```

在 TTY 下不带 prompt 启动，也会自动进入 REPL。进去以后用 `/help`、`/reset`、`/exit` 或 `/quit`。

评测是一个独立入口，但和 agent 共用装配代码：

```bash
uv run minicode eval --baseline full --json evals/results/smoke-full.json
```

`main()` 在进入普通参数解析之前就拦下了 `eval`，交给 `src/minicode/evals/cli.py`。评测不是"再跑一次 CLI"，它会复制 fixture、起 worker 子进程、再起独立的 verify 子进程，这部分留到第十篇。

## 它刻意不做什么

先说清楚边界，能省掉很多误解。

**它不是 sandbox。** 权限模式是执行前的 guardrail，用来减少误操作和灾难性命令，不是用来关住恶意代码的。agent 以你的用户身份运行，不可信的任务应该放进容器或虚拟机。这一点 `SECURITY.md` 写得很直白，值得单独读一遍。

**它不是通用 benchmark。** 仓库里那套 smoke 评测只有二十个自己挑的小任务，数字用来跟踪回归，不是拿来和别人比排名的。

**它不是插件框架。** 没有第三方工具注册表，没有配置驱动的扩展点。要加能力，改代码。

**它不隐藏 provider key。** key 不会进入 agent 的 shell 环境，但文件工具能读到工作区里的 `.env`。这是设计取舍：agent 需要能读项目文件，而项目文件里可能就有密钥。第五篇会展开。

## 目录地图

读代码时按这张表找位置，比从头 grep 快得多。

| 位置 | 职责 |
| --- | --- |
| `src/minicode/cli.py` | 参数解析、单次任务与 REPL、审批交互、输出分流 |
| `src/minicode/agent.py` | `build_agent()`、系统提示词、checkpointer 生命周期 |
| `src/minicode/policy.py` | 权限模式、命令分类、allow-list、hard deny-list |
| `src/minicode/backends.py` | `PolicyShellBackend`，把策略落到文件与 shell 操作 |
| `src/minicode/middleware.py` | `NoSubagentsMiddleware`，评测里用来关掉子代理 |
| `src/minicode/evals/` | fixture 评测、worker、verify、报告与退出码 |
| `tests/` | 策略、backend、HITL、CLI、SQLite、评测的回归测试 |
| `docs/` | 架构、权限、安全、评测结果 |

`tests/` 值得单独说一句。这个仓库的测试不是覆盖率凑数，`tests/test_policy.py` 和 `tests/test_hitl.py` 基本等于行为规格书。读到不确定的地方，先看对应测试。

## 三个设计取舍

任何架构图都能画出十几个框，真正有意思的是"为什么这样切"。MiniCode 有三个取舍值得单独说，它们解释了后面九篇里大部分看起来奇怪的地方。

**第一个取舍：不自己实现 agent loop。**

从零写一个 agent，最直觉的做法是写一个 while 循环：调模型、看有没有 tool call、执行工具、把结果塞回去、再调模型。二十行就能跑起来。

MiniCode 没这么做。它把循环交给 Deep Agents，自己只提供"装配参数"。好处是规划、子代理、工具选择、上下文压缩这些复杂逻辑由上游维护；坏处是想改循环行为时，得顺着 harness 的接口走，不能直接改那二十行。

这个取舍的痕迹在代码里很明显：`src/minicode/` 没有一个 while 循环在处理模型响应。`run_turn()` 里的 while 只在处理审批中断，不是在实现 agent 循环。

**第二个取舍：把约束放到执行层，而不是提示词层。**

很多 agent 项目靠提示词约束行为："不要删除文件"、"不要执行危险命令"。这类约束读起来很舒服，但它只是模型看到的文字。

MiniCode 的做法是把同样的约束写进 `PolicyShellBackend`。提示词也会说当前模式是什么，但那只是为了让模型少走弯路，不是安全保证。真正的拒绝发生在 `write()`、`edit()`、`delete()`、`execute()` 这四个方法里。

代价是每加一个能产生副作用的工具，都要记得接到这一层。`docs/permissions.md` 里那份接入清单就是为这件事准备的。

**第三个取舍：先做窄，再做深。**

整个仓库只有五个模块文件加一个评测子包。没有插件系统，没有多 agent 编排，没有工具市场。它把"一个小而完整的 coding agent"做透：权限、审批、持久化、评测各有一条清晰的链路。

窄的代价是扩展性有限。要加一个全新的工具类别，得改代码。收益是每一层都能被读懂、被测试、被替换。这个系列之所以能十篇讲完，也是因为这个取舍。

## 一次运行长什么样

抽象讲完，给一段真实的观感。

你输入：

```bash
uv run minicode "find the function that parses permission modes and tell me what values it accepts"
```

终端可能先出现几行 dim 的 `thinking`，然后（下面这段是示意，工具名和参数以实际输出为准）：

```text
-> grep {"pattern": "class PermissionMode", "path": "/src"}
<- grep src/minicode/policy.py:11:class PermissionMode(str, Enum):
-> read_file {"file_path": "/src/minicode/policy.py"}
<- read_file    1: """Permission modes and shell command policy for MiniCode."""
...
```

最后是一段 Markdown 回答，说明 `PermissionMode` 接受 `read-only`、`ask`、`yolo`，以及 `parse()` 如何处理非法值。

整个过程里，你做的只有一件事：输入那句话。其余都是模型在选择工具、读结果、决定下一步。你能看到的 `->` 和 `<-` 就是它思考过程的外化。

这也是为什么第三篇要专门讲一次 turn 的生命周期：看懂这些行，你就知道它现在卡在哪、为什么卡。

## 十章路线

十篇分成四段，每段解决一类问题。建议按顺序读，每篇大约十分钟。

| 篇 | 标题 | 解决的问题 |
| --- | --- | --- |
| 01 | MiniCode 是什么，以及这个系列怎么读（本篇） | 建立整体地图 |
| 02 | [装好，跑起来](02-getting-started.md) | 完成第一次成功运行 |
| 03 | [一次 turn 的生命周期](03-turn-lifecycle.md) | 看懂输入到输出的全过程 |
| 04 | [模型与 provider](04-models-and-providers.md) | 换模型、换供应商、管好 key |
| 05 | [文件工具与虚拟文件系统](05-file-tools.md) | 理解模型眼里的路径 |
| 06 | [shell 执行与环境过滤](06-shell-execution.md) | 理解命令真正跑在哪 |
| 07 | [权限策略](07-permission-policy.md) | 预测一条命令会不会被拦 |
| 08 | [人工审批 HITL](08-human-in-the-loop.md) | 理解"停下来问你"的机制 |
| 09 | [状态、checkpoint 与恢复](09-state-and-recovery.md) | 理解对话存在哪、怎么恢复 |
| 10 | [评测体系](10-evaluation.md) | 看懂评测在测什么 |

第一段（01–03）只关心"能用起来、能看懂流程"。第二段（04–06）拆执行层。第三段（07–09）拆约束与状态。第四段（10）看质量保障。

## 阅读约定

这个系列有几条固定约定，先说明，后面不再重复。

第一，引用代码用仓库相对路径加符号名，比如 `src/minicode/policy.py` 里的 `Policy.evaluate_command()`，不写死行号。行号会随提交漂移，符号名不会。

第二，代码片段只放关键几行，完整逻辑去读源文件。文档的价值是告诉你该看哪里、为什么这么设计，不是替代源码。

第三，每篇都假设你只读过它前面的篇目。遇到前面讲过的概念，会用一两句话复述，并给出回指链接。所以任何一篇单独拿出来也能读，只是会稍微啰嗦一点。

第四，示例命令只用仓库已经支持的参数。如果你在文章里看到一个命令跑不通，那多半是文档旧了，以 `--help` 和源码为准。

## 小结

MiniCode 是 Deep Agents 之上的一层装配：入口在 `cli.py`，装配在 `agent.py`，执行边界在 `backends.py`，策略在 `policy.py`。它把复杂度留给了 harness，把约束放在了真正执行的那一层。

它不是 sandbox，不是 benchmark，也不是插件框架。记住这三个"不是"，后面读到权限、评测、扩展的部分就不会产生错误期待。

## 自检

1. 不看目录，说出 MiniCode 的三层分别对应哪个文件。
2. 为什么"在系统提示词里写不要删文件"不算安全保证？
3. 单次任务和 REPL 在持久化上的区别是什么？（不确定就带着这个问题读第二篇和第九篇。）

## 下一篇

第二篇把环境装好，跑通第一次单次任务和第一次 REPL。那一篇结束时，你应该能独立判断"这次失败是 key 的问题、模型名的问题，还是权限的问题"。
