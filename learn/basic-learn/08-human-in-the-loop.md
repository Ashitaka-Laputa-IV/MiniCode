# 第八篇：人工审批 HITL

第七篇说 `ask` 模式下有些动作会 `ASK`。这一篇讲 `ASK` 之后发生了什么。

这套机制在术语上叫 HITL，human-in-the-loop，人参与回路。名字听起来很重，实现其实很轻：agent 停在一个断点上，把想做的事展示给你，你说行或不行，它继续。

## 谁会被打断

打断规则在 `build_agent()` 里组装，而且只在 `ask` 模式下组装：

```python
interrupt_on = {
    "write_file": file_gate,
    "edit_file": file_gate,
    "delete": file_gate,
    "execute": InterruptOnConfig(
        allowed_decisions=["approve", "reject"],
        description="Shell command requires approval",
        when=needs_shell_approval,
    ),
}
```

两类规则，行为不同。

**文件门控是无条件的。** 写、编辑、删除，不管路径是什么、内容是什么，都会停下来问。`allowed_decisions` 只有批准和拒绝两种，没有"改一下再执行"。

**命令门控是条件式的。** `when=needs_shell_approval`，这个函数从工具调用参数里取出 `command`，交给 `Policy.needs_approval()`。只有策略判定为 `ASK` 才打断。所以 `git status` 不会问，`rm build/` 会问。

这个分工解释了一个常见疑问："为什么我只是让它改个注释也要确认？"因为文件门控故意不看内容。判断"这个编辑安不安全"需要理解语义，而策略层只做文本分类，做不到可靠判断。与其猜，不如一律问。

`read-only` 和 `yolo` 没有 `interrupt_on`。前者靠 backend 直接拒绝，后者靠 backend 直接放行。两种极端都不需要人参与。

## 审批界面

断点出现后，CLI 的 `ask_approval()` 负责展示。对每个待批动作，它打印三样东西：

- 工具名，比如 `execute` 或 `write_file`。
- `description`，如果没有就用工具名加参数预览兜底。
- 参数预览，用 `short_json()` 截断到一百六十字符。

然后是提示符 `approve? [y/N]`。输入 `y` 或 `yes` 批准，其他任何输入都算拒绝。

拒绝不是崩溃。它返回一个带消息的 decision：

```text
User rejected this action. Do not retry it.
```

模型看到这条消息，会停止尝试这条路。系统提示词也要求它被拒后不要重试。

## 非 TTY 时自动拒绝

这是整套机制里最关键的一条安全设计。

```python
interactive = sys.stdin.isatty()
if not interactive:
    decisions.append({"type": "reject", "message": "Approval is required, but stdin is not a TTY. ..."})
```

也就是说，当 MiniCode 跑在管道、CI、cron、或者被别的程序调用时，需要审批的动作直接失败，不会挂在那里等一个永远不会来的输入。

这叫 fail closed。反过来做——没有 TTY 就默认批准——会让所有自动化场景变成 `yolo`，那 `ask` 模式就名存实亡了。

所以如果你在脚本里用 MiniCode，看到"approval is required, but stdin is not a TTY"，正确的解法是显式加 `--permission-mode yolo` 或者配 `--shell-allow-list`，而不是想办法伪造一个 TTY。

## 恢复：Command(resume=...)

批准之后怎么继续？靠 LangGraph 的 resume 机制。

单个中断：

```python
return Command(resume={"decisions": ask_approval(interrupts[0], progress)})
```

多个中断同时挂着时，按 interrupt id 分开：

```python
return Command(
    resume={
        interrupt.id: {"decisions": ask_approval(interrupt, progress)}
        for interrupt in interrupts
    }
)
```

第三篇讲过，`run_turn()` 在遇到 `__interrupt__` 时不结束循环，而是把这些中断攒起来，等这一轮 stream 走完，再用 resume 命令开第二轮。所以审批不是一个独立的阻塞调用，而是同一次 turn 的第二次 stream。

这也解释了为什么 `ask` 模式即使不持久化也需要一个 checkpointer：中断发生时，图的状态必须有地方存着，否则没法从断点继续。单次任务用的是 `InMemorySaver`，进程内有效，结束就没了。

## 批准不等于放行

这一点必须说清楚，否则容易产生错误的安全感。

批准只表示"可以继续尝试这个动作"。动作真正执行前，仍然要过 `PolicyShellBackend`。如果 backend 那一层判定 `DENY`，比如 `read-only` 模式（虽然这种模式下根本不会组装 `interrupt_on`），或者命令命中 hard deny-list，那么即使你按了 `y`，动作还是会失败。

换句话说，HITL 决定"停不停下来问人"，不决定"这个动作合不合规"。两层判断是独立的，一层在 `cli.py`，一层在 `backends.py`。

这个分层在文档里叫"HITL 不是执行边界"。它的实际意义是：不要以为注册了审批就安全了，没注册的工具会直接执行。

## 两类中断不要混

第八篇和第三篇都提到"中断"，但它们是两件事。

**HITL 审批中断**是设计好的流程。它由 `interrupt_on` 触发，由 `Command(resume=...)` 继续，thread 保留，上下文完整。你批准之后，agent 知道刚才做到哪。

**Ctrl-C、本轮异常、`/reset`** 是另一回事。在 `interactive_loop()` 里，这三种情况都会调用 `reset_thread()`，删掉当前 thread 的 checkpoint。下一轮是干净的开始，之前半完成的工具调用不会留下。

为什么失败时要清空？因为一轮异常时，图可能停在一个自相矛盾的状态：工具调用已经发出但结果没回来，或者审批悬着没人答。带着这种状态继续，模型会看到不完整的上下文。清掉重来更便宜。

所以看到"Interrupted. Context reset."时，不要指望接着说"继续刚才的"——刚才的已经没了。

## 一次审批的完整路径

```mermaid
sequenceDiagram
    participant A as 图
    participant R as run_turn
    participant C as CLI
    participant U as 用户

    A-->>R: __interrupt__ (action_requests)
    R->>R: pending.extend
    R->>C: resume_command(pending)
    C->>U: 工具名 + 参数 + y/N
    U-->>C: y 或 N
    C-->>R: Command(resume={"decisions": [...]})
    R->>A: 第二次 stream
    A->>A: 被批准则继续执行，被拒则收尾
```

## 一次中断里有多个动作

模型可以在一轮里发起多个工具调用。如果其中好几个都需要审批，中断里会带一组 `action_requests`，而不是一个。

`ask_approval()` 会逐个展示：工具名、描述、参数预览、然后问一次 `y/N`。全部问完，才把整组 decisions 一起送回去。

`resume_command()` 对单个和多个中断的处理不同：

- 只有一个中断时，`Command(resume={"decisions": [...]})`。
- 有多个中断时，按 interrupt id 分组，每个 id 对应自己的 decisions。

这个区别在写自动化脚本时很重要。恢复评测里用的是单中断形态，因为它的 fixture 只有一次需要审批的写入。如果任务里有多个同时挂起的中断，少给一个 decision，恢复就会不完整。

## 脚本化审批

CLI 里是人按 `y`。评测里没有 TTY，所以 `minicode-ask` 基线用了一个确定性审批器（`src/minicode/evals/approval.py`）。

它按规则批准或拒绝：普通工作区编辑放行，受保护路径（`.git/`、`.env`）拒绝，一小份开发命令放行，其余拒绝。它还会处理 Windows 的短文件名、尾点、备用数据流这些变体拼写。

为什么评测需要它？因为要比较"有审批"和"没审批"的差别。如果 `minicode-ask` 在评测里因为没 TTY 全部拒绝，那它测的就不是审批流程，而是"什么都做不了"。

要注意：这个审批器是评测专用的确定性用户，不代表默认 CLI 的行为。文档里专门写了这句话，避免有人拿它当安全承诺。

## 什么时候该用 yolo

`yolo` 不是"高级模式"，是一个明确的取舍：你相信这次任务、这个工作区可以随便改，并且愿意用速度换审查。

适合的场景：跑一次性重构、在临时分支上试一个想法、跑已经验证过的评测任务。这些情况下，每次写文件都停下来问，纯属浪费注意力。

不适合的场景：工作区里有未提交的重要改动、任务来自不可信来源、你不确定 agent 会碰哪些文件。hard deny-list 仍然生效，但它挡不住"删掉一个不在 deny 列表里的目录"。

一个折中做法是 `ask` 加 `--shell-allow-list`。文件写入仍然逐个确认（这是最危险的部分），但读类命令和测试命令直接跑。这样审批噪音主要落在真正重要的动作上。

## 审批之外的可观测性

审批界面只在你面前出现一次。事后想回答"它到底被批准了什么"，靠的是 trace。

`PolicyShellBackend` 支持一个可选的 `trace_sink`，每次策略判定都会发一条事件：工具名、命令或路径、ALLOW/DENY、原因。评测用这个算 `avg_approvals` 和 `avg_blocked`。

CLI 默认不写 trace。但如果你在排查"为什么这条命令被拦了"，在代码里接一个简单的 sink 打印出来，比翻日志快。

## 小结

`ask` 模式下，文件写、编辑、删除无条件打断；shell 命令按 `needs_approval()` 条件打断。审批展示工具名、描述和参数，`y` 批准，其余拒绝。没有 TTY 时一律拒绝，不阻塞。

批准只决定继续，不决定合规；最终执行仍要过 backend。HITL 中断保留上下文，Ctrl-C、异常和 `/reset` 清空上下文。

## 自检

1. 为什么文件门控不看内容，而命令门控要看策略？
2. 没有 TTY 时为什么必须拒绝而不是等待？
3. 批准了一个 `read-only` 模式下的写入，会成功吗？为什么？

## 下一篇

审批和恢复都依赖同一个东西：能存住状态的 checkpointer。[下一篇](09-state-and-recovery.md)讲它存在哪、`/reset` 删了什么、以及怎么从一次中断里恢复。
