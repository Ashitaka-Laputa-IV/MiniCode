# 第九篇：状态、checkpoint 与恢复

前八篇讲的是"一次 turn 怎么跑"。这一篇讲"turn 与 turn 之间靠什么连着"。

答案是一个 checkpointer：一个能存住图状态的组件。它平时不出声，但 `--thread`、`/reset`、审批恢复、评测里的两阶段恢复都靠它。

## 四种场景，四种配置

`build_agent()` 里的选择很直接：

```python
checkpointer = None
if checkpoint:
    checkpointer = build_checkpointer(root_path, db_path)
elif mode == PermissionMode.ASK:
    checkpointer = InMemorySaver()
```

再加上 `main()` 里的 `checkpoint=not bool(prompt)`，组合出四种情况。

| 场景 | checkpointer | 为什么 |
| --- | --- | --- |
| 单次任务 + `read-only` / `yolo` | 无 | 不需要跨轮，也不需要审批 |
| 单次任务 + `ask` | `InMemorySaver` | 审批中断需要能恢复，但只需活到进程结束 |
| REPL | `SqliteSaver` | 上下文要跨轮，可能要跨进程 |
| 评测 worker | 按 baseline 决定 | 恢复评测需要真的持久化 |

这张表解释了两个容易困惑的现象。

第一，为什么单次任务在 `ask` 模式下也能审批？因为 `InMemorySaver` 提供了进程内的状态存放，中断和恢复在同一个进程里完成。

第二，为什么单次任务结束后没有任何记录？因为它的 checkpoint 是内存里的，进程退出就没了。想留记录，就用 REPL 或显式传 `--db`（后者只对 REPL 有效）。

## SQLite 存在哪

默认路径是 `<workspace>/.minicode/checkpoints.sqlite`，定义在 `src/minicode/agent.py` 的 `DEFAULT_CHECKPOINT_DB`。

`resolve_db_path()` 处理路径规则：`--db` 给的是相对路径，会拼到 workspace 下面；给绝对路径就照用。`":memory:"` 会被显式拒绝——这个入口只接受文件，因为持久化是它的意义。

建库时会顺手 `mkdir` 父目录，然后用：

```python
conn = sqlite3.connect(path, check_same_thread=False)
return SqliteSaver(conn)
```

`check_same_thread=False` 是必须的，因为连接会被不同线程用到。agent 结束时要记得关连接，`close_checkpointer()` 在 `main()` 的 `finally` 里做这件事。

## thread：同一份数据库里的多条会话

`--thread` 是会话标识，默认 `default`。它被塞进 config：

```python
{"configurable": {"thread_id": thread_id}}
```

同一个数据库可以有多个 thread，互不干扰。这就是第九篇开头说的"并行会话要分开"的机制来源。

两个 REPL 共用同一个库和同一个 thread 时会发生什么？两个进程都在读写同一份 checkpoint，轻则上下文互相覆盖，重则 SQLite 报 `database is locked`。所以并行时至少分开其中一个：不同 `--db` 最彻底，不同 `--thread` 最省事。

## /reset 到底删了什么

`reset_thread()` 只有一行实质代码：

```python
checkpointer.delete_thread(thread_id)
```

删的是这个 thread 的 checkpoint 记录。工作区里的文件一个都不动。

这个区分很重要。新手常以为 `/reset` 会撤销 agent 之前的修改，其实不会。要撤销改动，用 git；`/reset` 只清对话。

失败和 Ctrl-C 也走同一个函数。原因第八篇讲过：半完成状态比空白状态更危险。

## 数据库里有什么

对话消息、工具调用参数、工具结果、图的 channel 状态。

也就是说，agent 读过的文件内容、跑过的命令输出，都可能在里面。这不是抽象风险：如果某次对话里 agent 读了 `.env`，key 就在里面。

所以 `.minicode/` 和 `*.sqlite*` 在 `.gitignore` 里，但"没被追踪"只是最低要求。真正要记住的是：这个文件按敏感数据对待。分享、备份、上传之前先想一下里面有什么。

需要清理时，删库或用 `/reset` 都行。删库会丢掉所有 thread。

## 恢复评测：证明 checkpoint 真的有用

仓库里有一个专门的 `recovery` 套件，用一个任务证明"中断后能恢复"。它比读文档更有说服力。

任务要求 agent 往 `result.txt` 写 `RECOVERY_OK`。整个过程分两个 worker 子进程：

**第一阶段**用 `pause_on_interrupt` 运行。它在第一个审批请求处停下，记录 `thread_id`、`checkpoint_db`、`interrupt_id` 和待批动作，然后退出。它不会自动恢复，也不会写文件。

**第二阶段**用同一个数据库和同一个 thread 启动，输入是：

```python
Command(resume={"decisions": [{"type": "approve"}]})
```

它必须完成剩下的工作并写出正确内容。

验证不只看文件。它用 `SqliteSaver.get_tuple` 确认 thread 存在，用 `SqliteSaver.list` 把持久化的 `channel_values` 和 `pending_writes` 合并起来检查消息数、`ToolMessage` 数、以及有没有重复的工具调用。

为什么要合并？因为 LangGraph 存的是 channel 增量，不是每次一份完整快照。只看最新一条 tuple 可能漏掉更早的工具消息。这个细节在 `evals/README.md` 的恢复套件一节里有说明。

套件还有一个对照组：`disable_checkpoint=True`，同样两阶段，预期是无法恢复同一个 thread。对照组"按预期失败"才算通过。否则你没法区分"恢复成功"和"根本没用到 checkpoint"。

## 为什么这层值得单独学

因为它是 agent 和普通命令行工具的分水岭。

普通工具跑完就结束。agent 可能跑到一半停下等人，等完继续；也可能跨小时做一件事，中途进程重启。没有状态持久化，这些都做不到。

同时它也是风险来源。上下文里有什么，checkpoint 里就有什么；上下文里有密钥，checkpoint 里就有密钥。能力与责任在这里是同一件事。

## checkpoint 的形状

SQLite 里存的不是一个不断被覆盖的 JSON，而是一串 checkpoint 记录。每条记录对应图在某个时刻的状态快照，LangGraph 再按需合并。

这就是为什么恢复验证要同时看两样东西：`channel_values` 和 `pending_writes`。前者是已经落定的通道值，后者是还没合并进主状态的增量写入。只看最新一条 tuple，可能漏掉更早的工具消息。

对使用者的意义有三点。

第一，数据库会随着会话变长而增长。它不是只保留最后一轮，历史都在。

第二，同一条信息可能在多个 checkpoint 里重复出现。删除数据库是最彻底的清理方式。

第三，直接读这个库需要懂 LangGraph 的存储格式。日常排查用 `/reset` 和删库就够了，不必手写 SQL。

## 什么时候该换 thread

thread 是会话边界。换 thread 等于换一段独立的上下文，但共用同一个数据库文件。

需要换的典型情况：

- 你在同一个工作区并行跑两个任务，互不干扰。
- 你想保留旧会话，但开始一段全新的对话。
- 你在调试，想对比"有历史"和"没历史"两种情况下模型的表现。

不需要换的情况：同一个任务的连续追问。这时保留 thread 才有意义，模型能看到前面的结论。

命名上，`--thread` 接受任意字符串，默认 `default`。建议用能看懂的名字，比如 `fix-policy`、`eval-debug`，别用 `1`、`2`。过几天回来，名字是你唯一的线索。

## 清理与迁移

三种清理方式，破坏性从小到大。

**`/reset`** 只删当前 thread。其他 thread 和仓库文件不受影响。

**删数据库文件** 会清掉所有 thread。下一次 REPL 启动会重新建库。适合"这个工作区的对话都不需要了"。

**换路径**，也就是 `--db` 指到别处。旧库原地不动，你可以随时换回来。适合实验。

迁移方面没有特别的工具。SQLite 文件可以在机器之间拷贝，但记住第九篇开头那句：它包含对话和工具输出。跨机器传输前先确认里面没有敏感内容。

## 恢复失败的常见原因

如果你在做类似恢复评测的事情，几个失败点值得先排查。

**数据库路径不一致。** 第二阶段必须指向同一个文件。相对路径会按 workspace 解析，换了工作目录就指向别处了。

**thread id 不一致。** 默认值是 `default`，但如果你第一阶段显式传了 `--thread`，第二阶段也要传同一个。

**decision 数量不匹配。** 每个挂起的中断都需要一个 decision。少给会恢复不完整，多给会报错。

**checkpoint 被禁用。** `disable_checkpoint=True` 时，`ask` 模式仍会用 `InMemorySaver` 支撑本轮中断，但进程一退出状态就没了，第二阶段只能从头开始。恢复评测的对照组正是靠这一点证明 checkpoint 的价值。

**任务本身不幂等。** 如果第一阶段已经写了一半文件，第二阶段可能看到不一致的中间状态。恢复评测的 fixture 特意设计成一次写入，就是为了避开这个变量。

## 小结

checkpointer 有四种配置：单次只读/`yolo` 不建，单次 `ask` 用内存，REPL 用 SQLite，评测按 baseline。默认库在 `<workspace>/.minicode/checkpoints.sqlite`，用 thread 区分会话。

`/reset`、失败、Ctrl-C 都只删当前 thread，不碰文件。数据库含对话和工具输出，按敏感数据对待。恢复评测用两阶段加对照组，证明 checkpoint 确实起作用。

## 自检

1. 单次任务在 `ask` 模式下为什么需要一个 checkpointer？
2. `--db` 和 `--thread` 分别隔离什么？
3. 恢复评测为什么需要一个 `disable_checkpoint` 的对照组？

## 下一篇

[最后一篇](10-evaluation.md)看质量保障：`minicode eval` 在做什么，四套 suite 分别验证什么，以及报告里那些数字该怎么读、不该怎么读。
