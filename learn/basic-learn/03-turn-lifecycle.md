# 第三篇：一次 turn 的生命周期

第 3 篇 / 共 10 篇 · 约 10 分钟 · [返回系列目录](01-what-is-minicode.md)

这一篇跟着一次请求走完全程。读完你应该能不看代码，用一段话说清"从回车到答案"之间发生了什么。

第二篇里那些 `->` 和 `<-`，那些 `thinking` 块，还有偶尔出现的"approval required"，都来自这条链。看懂它，后面的权限和状态才有落点。

## 起点：main() 做了什么

入口在 `src/minicode/cli.py` 的 `main()`。它按顺序做几件事。

先看第一个参数是不是 `eval`。是的话直接转给 `src/minicode/evals/cli.py`，后面所有流程都不走。这是评测和普通运行互不干扰的原因。

然后解析参数、加载 `.env`、准备两个 `Console`：一个写 stderr 叫 `progress`，专门放过程信息；一个写 stdout 叫 `output`，只放最终回答。

接着决定这次是哪种模式。有 prompt 就是单次任务；没有 prompt 但带 `-i` 就进 REPL；两者都没有且 stdin 不是终端时，会把 stdin 读成 prompt。如果 prompt 和 `--interactive` 同时出现，或者单次任务带了 `--db`/`--thread`，会直接报参数错误。

模式定下来后，构造 agent：

```python
agent = build_agent(
    model=args.model,
    root=args.root,
    checkpoint=not bool(prompt),
    permission_mode=args.permission_mode,
    shell_allow_list=args.shell_allow_list,
)
```

注意 `checkpoint=not bool(prompt)`。单次任务不建持久化 checkpoint，REPL 才建。但 `ask` 模式是个例外：即使没有持久化，`build_agent()` 也会挂一个 `InMemorySaver`，因为审批中断需要一个能恢复的内存状态。这个细节第九篇会展开。

最后构造 config，里面只有一个东西：`thread_id`。

```python
config = make_config(thread_id)  # {"configurable": {"thread_id": ...}}
```

## 核心：run_turn()

一次用户输入对应一次 `run_turn()`。它是整个流程的心脏，值得逐行看。

```python
stream_input = {"messages": [{"role": "user", "content": prompt}]}
while True:
    pending = []
    for update in agent.stream(stream_input, config=config, stream_mode="updates"):
        if isinstance(update, dict) and "__interrupt__" in update:
            pending.extend(update["__interrupt__"])
            continue
        message = print_update(update, progress, ...)
        if message is not None:
            final_message = message
    if not pending:
        break
    stream_input = resume_command(pending, progress)
```

三件事值得单独说。

**第一，`stream_mode="updates"`。** 它不是等整个 turn 结束才返回，而是每完成一个图节点就吐一块更新。所以你能实时看到工具调用，而不是干等半分钟。

**第二，`__interrupt__` 被单独挑出来。** 遇到中断时，`run_turn()` 不会结束，也不会把中断当成错误。它把中断收集进 `pending`，继续把这一轮流消费完，然后在 while 循环末尾构造一个 resume 命令，再开一轮 stream。

**第三，最终回答是"最后一个 AI 消息"。** `print_update()` 每处理一个节点更新，如果里面有 AI 消息就把它记下来。循环结束时留下的那个就是答案。

## 一条 update 里有什么

`agent.stream()` 每次吐出的 `update` 是一个字典，形状大致是：

```text
{
  "节点名": {
    "messages": [ ... ],
    ...
  }
}
```

`print_update()` 只关心 `messages`。它遍历每个节点更新里的消息列表，按消息类型分支处理。没有 `messages` 的节点会被跳过，所以你不会看到"图内部状态"这种噪音。

这个结构解释了一件事：为什么有些工具调用会连续出现两行 `->`，然后才出现 `<-`。因为模型可以一次返回多个 `tool_calls`，这些调用被并行或顺序执行，结果再各自作为 tool 消息回来。

也解释了为什么"最终回答"可能为空。`run_turn()` 返回的是最后一个 AI 消息，但某些情况下最后一条更新里只有 tool 消息，没有 AI 消息。这时 `final_message` 是 `None`，`main()` 就不会调用 `print_final()`，终端上只留下工具行。

遇到这种情况不要以为是程序卡住了。它可能只是模型在最后一轮只发了工具调用，没有收尾文字。加 `--debug` 或者换一种问法，通常能看到完整过程。

## print_update()：把图更新翻译成人话

Deep Agents 的图更新是结构化的：一个字典，键是节点名，值里带 `messages` 列表。`print_update()` 的职责就是把它变成终端里那三行。

对每条消息它做判断：

- 如果消息是 AI 且带 reasoning，就在 `progress`（stderr）上打印 dim 的 `thinking` 块。
- 如果消息带 `tool_calls`，每个调用打印一行 `->`，内容是工具名加参数预览。
- 如果消息本身是 tool 类型，打印一行 `<-`，内容是结果前两百个字符，把换行压成空格。
- 如果消息是 AI 且没有工具调用，它就是候选的最终回答。

参数预览用了 `short_json()`，超过一百六十字符就截断加省略号。工具结果也截断。这是为了避免一次 `cat` 大文件把终端刷爆，完整内容仍然在工具消息里，模型看得到，你只是看不全。

那个 `thinking` 块来自 `reasoning_text()`：它从消息的 `content_blocks` 里取 reasoning，也兼容 `additional_kwargs.reasoning_content` 这种较老的形状。取出来的内容只走 stderr，不会混进最终回答。

## 一张时序图

把上面这些串起来，一次带审批的 turn 长这样：

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户
    participant CLI as CLI / REPL
    participant A as Deep Agents 图
    participant B as PolicyShellBackend
    participant H as 审批交互

    U->>CLI: 输入任务
    CLI->>A: messages
    loop 每个图更新
        A->>B: 工具调用
        B-->>A: 工具结果
        A-->>CLI: update
        CLI->>U: stderr 工具行
    end
    alt 需要审批
        A-->>CLI: __interrupt__
        CLI->>H: 展示工具名与参数
        H-->>CLI: approve / reject
        CLI->>A: Command(resume=...)
        A->>B: 执行已批准的动作
    end
    A-->>CLI: 最终 AI 消息
    CLI->>U: stdout 最终回答
```

注意图中"需要审批"这一段和"每个图更新"是同一个 stream 的不同阶段，不是两条独立通道。中断发生在 stream 中途，恢复之后 stream 继续。

## 为什么输出要分流

`progress` 写 stderr，`output` 写 stdout。这个约定看似细节，实际影响很大。

管道和重定向只接 stdout。所以：

```bash
uv run minicode "list the TODO comments" > todos.md
```

得到的是一份干净的答案，不掺杂 `-> grep` 这样的过程行。把过程信息也塞进 stdout 的话，这个命令就没法用了。

反过来，如果只想看过程、不要最终答案，可以把 stdout 丢掉，stderr 留着。调试时很实用。

## 失败与中断不是一回事

REPL 里有两类"停下来"的情况，行为完全不同。

**第一类是 HITL 审批中断。** 它由 `interrupt_on` 触发，走 `Command(resume=...)` 继续，thread 保留，上下文不丢。这是正常流程的一部分。

**第二类是 Ctrl-C、本轮异常、以及 `/reset`。** 在 `interactive_loop()` 里，Ctrl-C 和异常都会调用 `reset_thread()`，也就是删掉当前 thread 的 checkpoint，然后给一句提示，继续下一轮。`/reset` 也是同一个动作。

为什么要清空？因为一轮失败时，图里可能停在一个半完成的状态：工具调用发出去但结果没回来，或者审批悬着没答。带着这种状态进下一轮，模型会看到一份自相矛盾的上下文。清掉重来，代价是多说一句话，收益是不会有幽灵状态。

单次任务没有这个问题：一次失败直接退出，下次是全新进程。

## 为什么用 stream 而不是 invoke

LangGraph 支持 `invoke()`，一次返回最终状态。用起来更简单，但会失去两样东西。

第一是实时性。`invoke()` 要等整个 turn 结束，长任务可能等几十秒，期间终端一片空白。你不知道它是在读文件、等模型，还是已经卡死。

第二是可观测性。`stream_mode="updates"` 让你看到每一次工具调用和结果。排查"它为什么改了那个文件"时，这条时间线比最终答案有用得多。

代价是实现更复杂：要处理多种 update 形状、要处理中断、要在流结束后判断哪个是最终消息。这部分复杂度都收在 `cli.py` 里，不污染 agent 装配。

## 多轮之间的上下文

REPL 里第二轮的输入不是"重新开始"，而是追加到同一个 thread 的消息历史后面。

这意味着两件事。第一，模型能看到前几轮的工具结果，所以你可以说"把刚才那个函数改成异步"。第二，上下文会越来越长，token 成本和延迟都会涨。

什么时候该 `/reset`？一个实用的判断标准：当你想问的问题和前面几轮无关时。比如你刚让 agent 排查完权限 bug，接着想问评测怎么跑，这时清掉上下文更省事，也更少干扰。

单次任务没有这个问题，因为每次都是新进程、新上下文。

## 调试这条链的三个抓手

第一，`--debug`。它会让异常直接抛出，而不是被 `print_error()` 收成一行友好提示。看堆栈时用它。

第二，`--no-thinking`。有时候 reasoning 块很长，把工具行淹没了。关掉之后时间线更清楚。

第三，重定向分流。`uv run minicode "..." 1>answer.md 2>trace.log` 把答案和过程分开存，事后对照着看。

## 小结

一次 turn 可以压缩成六步：解析参数并装配 agent、构造带 `thread_id` 的 config、把用户消息送进 `agent.stream()`、逐块打印工具行、遇到中断就收集并用 `Command(resume=...)` 继续、打印最后一个 AI 消息。

过程信息走 stderr，答案走 stdout。审批中断保留上下文，异常和 Ctrl-C 清空上下文。

## 自检

1. 为什么 `run_turn()` 在遇到 `__interrupt__` 时不让循环结束？
2. `stream_mode="updates"` 换成一次性返回，会失去什么？
3. REPL 里 Ctrl-C 之后说"继续刚才的任务"，会发生什么？为什么？

## 下一篇

下一篇是[《模型与 provider》](04-models-and-providers.md)：这次 turn 里的模型从哪来，`--model` 怎么解析，provider 怎么选，key 怎么进入请求又不进入 shell。
