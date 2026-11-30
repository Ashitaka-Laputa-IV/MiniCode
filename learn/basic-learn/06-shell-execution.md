# 第六篇：shell 执行与环境过滤

文件工具只能做四件事。真正让 agent 能做工程任务的，是 shell。

这一篇跟一条命令走一遍：从模型决定"我要跑这个"到结果回到对话里，中间隔了几层，每层各管什么。重点是环境过滤，因为它决定了"为什么你的 key 不会出现在 `env` 里"。

## 三层结构

`PolicyShellBackend.execute()` 是整个链路最窄的关口，代码很短：

```python
def execute(self, command, *, timeout=None):
    decision = self._policy.evaluate_command(command)
    self._emit("policy_decision", tool="execute", command=command, ...)
    if decision.action == DecisionAction.DENY:
        return ExecuteResponse(
            output=f"Blocked by permission policy: {decision.reason}",
            exit_code=126,
            truncated=False,
        )
    return super().execute(command, timeout=timeout)
```

逐层看。

**第一层是模型。** 它决定跑什么命令，命令内容完全由它生成，可能来自你的任务，也可能来自它读到的某个文件里的一句话。这一点要一直记着：命令不是你选的。

**第二层是策略。** `Policy.evaluate_command()` 给出 `ALLOW`、`ASK` 或 `DENY`。`DENY` 在这里直接短路，不会执行。`ALLOW` 和 `ASK` 的批准结果都会继续往下。

**第三层是 `LocalShellBackend`。** 它真正起进程，负责工作目录、环境变量、超时和输出截断。

顺序很重要：策略在执行之前，不是执行之后。所以不存在"先跑了再拦"。

## DENY 长什么样

被拒绝时返回的是一个正常的工具结果，不是异常：

```text
Blocked by permission policy: command matched the hard deny-list
```

`exit_code` 是 126，这是 Unix 里"命令不可执行"的约定值。`truncated` 是 `False`，因为根本没有输出。

模型收到这条结果，会知道命令没跑。它的反应通常是解释限制或换一种做法，而不是疯狂重试——系统提示词里也明确写了被拒后不要重试。

## 环境过滤：为什么 key 不见了

这是本篇最值得记住的部分。

`build_agent()` 构造 backend 时传了两个参数：

```python
env=shell_env(),
inherit_env=False,
```

`inherit_env=False` 意味着子进程不继承父进程的完整环境。`shell_env()` 则从当前环境里挑出白名单变量：

```python
return {k: v for k, v in os.environ.items() if k.upper() in SHELL_ENV_ALLOWLIST}
```

白名单大致分三类：

- 操作系统基础：`PATH`、`HOME`、`TEMP`、`SYSTEMROOT`、`USERPROFILE` 等，Windows 和类 Unix 的都覆盖了。
- 终端与编码：`TERM`、`LANG`、`LC_ALL`、`PYTHONUTF8` 等。
- 工具链：`VIRTUAL_ENV`、`UV_CACHE_DIR`、`UV_PROJECT_ENVIRONMENT` 等。

provider key 一个都不在。所以 agent 跑 `env`、`set`、`printenv`，看不到 `DEEPSEEK_API_KEY`。

这个设计的收益很直接：即使模型被诱导去"把环境变量打印出来"，也拿不到凭据。第四篇说过的另一条路径依然存在——文件工具读 `.env`——但 shell 这条路被堵住了。

## 工作目录与平台差异

shell 命令的工作目录就是 workspace。`--root` 指哪，命令就在哪跑。

所以提示词里要求 shell 用相对路径，而不是绝对路径。这带来两个好处：命令在别的机器上也能用，以及不会无意中写到 workspace 外面去。当然，后者只是约定，不是强制——命令里写 `../` 仍然会出去。

平台差异由 `shell_hint()` 处理。Windows 下提示词会说明 shell 是 `cmd.exe`，要用 `%VAR%` 展开，不能用 POSIX 语法；类 Unix 下说明是 POSIX sh，用 `$VAR`。

这条提示解决的是"模型写了一条在 macOS 上能跑、在 Windows 上直接语法错误"的命令。它不解决所有差异，但能避免最常见的翻车。

## 一条命令的完整旅程

```mermaid
flowchart LR
    M["模型生成命令"] --> T["execute 工具"]
    T --> P{"Policy.evaluate_command"}
    P -->|DENY| D["blocked 结果<br/>exit_code=126"]
    P -->|ALLOW / 已批准| L["LocalShellBackend"]
    L --> E["过滤后的环境<br/>inherit_env=False"]
    E --> X["子进程执行"]
    X --> R["stdout / stderr / exit_code"]
    R --> M
    D --> M
```

注意最后两条箭头都指回模型。无论执行还是拒绝，结果都是一条工具消息，模型据此决定下一步。这就是 agent 循环的基本形状。

## 哪些命令默认要审批

一个容易让人意外的细节：`python`、`node`、`bash`、`powershell` 这些解释器在 `MUTATING_COMMANDS` 里。也就是说，在 `ask` 模式下跑 `python anything.py` 需要审批，因为解释器可以执行任意代码。

`uv run pytest` 也一样：它不在 safe 前缀里，所以默认落到 `ASK`。`python` 更直接，它本身就在 `MUTATING_COMMANDS` 里，所以 `python script.py` 会被归为变更类。第七篇会讲怎么用 allow-list 放行这类命令。

这不是过度谨慎，而是分类上的诚实：策略只能看文本，看不懂 `python -c "..."` 里那坨字符串到底做什么。既然看不懂，就按"可能改变系统"处理。

## 超时与输出

`execute()` 接受 `timeout` 参数，超时后进程会被终止，结果里会体现出来。模型看到超时，通常会缩小命令范围或换个做法。

输出可能被截断。一次 `cat` 大文件、一次跑全量测试，输出都可能很长。截断是必要的，否则上下文会被一条命令吃光。代价是模型可能只看到前半段，需要再跑一次更精确的命令。

## 为什么环境过滤比命令过滤更根本

命令过滤是"看字符串猜意图"，理论上不可能穷尽。`python -c`、`node -e`、`sh -c` 都能把任意逻辑藏进参数里，策略只能把它们当"可能改变系统"处理。

环境过滤不一样。它不是猜，而是不给：子进程的 environ 里根本没有那几把钥匙。即使模型成功执行了任意代码，代码也读不到 `DEEPSEEK_API_KEY`。

这就是纵深防御的实际形态。策略负责"少做危险动作"，环境过滤负责"即使做了也拿不到凭据"。两层都不完美，但叠起来比任何一层都强。

顺带一个推论：如果你把自己的密钥放进一个会被 shell 读到的文件，比如 `~/.netrc` 或项目里的 `.env`，环境过滤就帮不上忙了。它只管环境变量。

## shell 与文件工具怎么选

同一个目标往往两条路都能走。选哪条，看你要什么。

**要精确、可审阅、可回滚的改动，用文件工具。** 读一个函数、替换一段实现、加一行 import。工具调用会显示在 `->` 行里，参数可读，审批界面也能展示清楚。

**要跑现成工具、处理大量文件、看真实退出码，用 shell。** 跑测试、`grep` 整个仓库、`git diff`、`uv sync`。这些事用文件工具做既慢又容易漏。

还有一个现实约束：shell 命令在 `ask` 模式下经常要审批，文件写入也要审批。如果你只是想知道某个文件里有什么，先 `grep`（safe，直接跑）再决定读哪一段，比直接读全文更省审批次数，也更省 token。

## 长命令与超时

agent 跑测试、装依赖、构建项目时，命令可能很久。`execute()` 支持 `timeout`，超时后进程被终止，结果里会带上超时信号。

模型拿到超时后一般会做两件事之一：缩小范围（只跑一个测试文件），或者换个更快的命令。偶尔它也会直接告诉你"这个命令超时了"，把决定权交回给你。

你自己的经验在这里有用：如果知道某个命令要跑十分钟，就别让它一次跑全量。告诉它"只跑 tests/test_policy.py"，比让它自己撞超时更高效。

## 结果怎么回到模型

`execute()` 返回的是 `ExecuteResponse`，里面有输出、退出码、是否截断。它被包装成 tool 消息，进入对话。

模型看到的不只是 stdout，还有退出码。这很重要：`pytest` 失败时输出里可能只有一行 `1 failed`，但退出码非零告诉模型"这次不算成功"。如果只看文本，它可能以为测试通过了。

也因此，写自定义工具时不要丢掉退出码。把非零退出码压成一段"出错了"的文字，模型就失去了判断依据。

## 小结

shell 执行是三层：模型生成命令，策略决定放不放，backend 在过滤后的环境里执行。`DENY` 在策略层短路，返回 `exit_code=126` 的 blocked 结果；其余情况真正起进程。

环境不继承父进程全集，只保留 OS、终端、工具链三类变量。provider key 因此不会出现在 agent 的 shell 里。

## 自检

1. `DENY` 为什么返回工具结果而不是抛异常？
2. `inherit_env=False` 和 `shell_env()` 各解决什么问题？只留一个行不行？
3. 为什么 `python` 和 `uv run pytest` 在 `ask` 模式下默认要审批？

## 下一篇

[下一篇](07-permission-policy.md)正面讲策略：三种模式、判定顺序、safe 前缀、allow-list 和 hard deny-list。读完你应该能对一条命令预测结果。
