# 第二篇：装好，跑起来

第 2 篇 / 共 10 篇 · 约 10 分钟 · [返回系列目录](01-what-is-minicode.md)

这一篇的目标很具体：十分钟内，完成一次单次任务和一次交互式会话，并且知道屏幕上每一类输出是什么意思。

装环境这件事最容易劝退人。所以这里不追求穷尽所有平台细节，只把"必须先对"的几件事讲清楚，剩下的问题放进最后一张排错表。

## 前置条件

需要三样东西。

第一，Python 3.13。仓库用 `.python-version` 固定版本，`pyproject.toml` 里也写了 `requires-python = ">=3.13"`。

第二，[uv](https://docs.astral.sh/uv/)。这个仓库全程用 uv 管理虚拟环境和依赖，不用 `pip`，也不用全局 Python。`.venv/` 由 uv 维护，已经在 `.gitignore` 里。

第三，一个模型 provider 的 API key。默认模型是 `deepseek:deepseek-flash`，所以默认情况下需要 `DEEPSEEK_API_KEY`。

把仓库拿到本地后，第一件事是同步依赖：

```bash
uv sync
```

这一步会按 `uv.lock` 建好 `.venv/` 并装齐依赖。如果你之后看到"某某包找不到"，先回到这一步，而不是手动 `pip install`。

## 配置 key

仓库里有一个 `.env.example`，它列出了支持的变量。复制一份：

```bash
cp .env.example .env
```

PowerShell：

```powershell
Copy-Item .env.example .env
```

然后把 `DEEPSEEK_API_KEY` 换成你自己的。`.env` 已经被 git 忽略，仓库里只会提交示例文件。不要把真实 key 写进版本库，这是底线。

关于 `.env` 的加载方式，有三条规则值得记住，因为它们会解释很多"我明明写了为什么不生效"。

**第一，只应用白名单里的变量。** `src/minicode/cli.py` 里的 `ENV_ALLOWLIST` 只包含各 provider 的 key、`MINICODE_MODEL`，以及 `OPENCODE_GO_SESSION`。像 `OPENAI_BASE_URL` 这种 endpoint 类变量会被忽略。这是故意的：防止工作区里一个 `.env` 把模型请求悄悄导到别的地方。

**第二，shell 里已有的变量优先。** 加载用的是 `os.environ.setdefault()`，不会覆盖你已经 `export` 的值。所以临时换 key 可以直接在命令行里设置，不用改文件。

**第三，Azure 的两个变量要写在 shell 里。** `AZURE_OPENAI_ENDPOINT` 和 `AZURE_OPENAI_API_VERSION` 不在白名单里，需要你在 shell 中设置。

也可以完全不用 `.env`，直接导出：

```bash
export DEEPSEEK_API_KEY="..."
```

## 第一次单次任务

最小的一次运行是这样：

```bash
uv run minicode "explain the repository structure"
```

也可以用模块入口，效果一样：

```bash
uv run python -m minicode "summarize AGENTS.md"
```

单次任务的语义是：跑一轮，打印最终回答，退出。它不会把对话存进 SQLite，所以下次启动是全新上下文。

如果你想让它操作别的目录，用 `--root`：

```bash
uv run minicode --root ../other-project "fix the failing tests"
```

`--root` 决定两件事：文件工具眼里的 `/` 指向哪里，以及 shell 命令的工作目录在哪里。

## 屏幕上会出现什么

第一次运行时，输出看起来可能有点乱。其实只有三类东西。

**第一类是思考块。** 如果模型返回了 reasoning，MiniCode 会在工具调用和最终回答之前，用 dim 样式在 stderr 打印一个 `thinking` 块。它只是让你看到模型在想什么，不参与最终回答。不想要就加 `--no-thinking`。

**第二类是工具行。** 调用工具时有一行 `->`，带工具名和参数预览；工具返回时有一行 `<-`，带结果的前两百个字符。你可以从这两行看出 agent 在读哪个文件、跑哪条命令、结果是否报错。

**第三类是最终回答。** 它走 stdout。在交互式终端里按 Markdown 渲染，被重定向或管道时输出纯文本。

这个分流很重要：过程信息在 stderr，答案在 stdout。所以 `uv run minicode "..." > answer.md` 只会拿到答案，不会混进工具日志。

## 第一次交互式会话

```bash
uv run minicode -i
```

进入后会看到 `Interactive mode` 提示和 `minicode>` 提示符。里面只有四个命令：`/help` 看帮助，`/reset` 清空当前上下文，`/exit` 和 `/quit` 退出。

REPL 和单次任务最大的区别是上下文持续存在，并且默认持久化到 `<workspace>/.minicode/checkpoints.sqlite`。想换数据库或换会话：

```bash
uv run minicode -i --thread work --db .minicode/work.sqlite
```

`--thread` 是会话标识，默认 `default`；`--db` 是数据库文件，默认在工作区下的 `.minicode/`。这两个参数只能和交互模式一起用，单次任务带它们会被拒绝。

同一个工作区里并行跑多个 REPL 时，一定要给不同的 `--thread` 和 `--db`。否则会共享同一份 checkpoint，轻则上下文串台，重则报 `database is locked`。

还有一条容易忽略的规则：`/reset`、某一轮失败、以及 Ctrl-C 中断，都只清空当前 thread 的上下文，不会删除你工作区里的任何文件。删除的只是对话状态。

## 一件必须提醒的事

REPL 的 SQLite 数据库里存着对话和工具输出。也就是说，agent 读过的文件内容、跑过的命令结果，都可能在里面。`.minicode/` 和 `*.sqlite*` 已经在 `.gitignore` 里，但"没被追踪"不等于"不敏感"。

尤其注意：如果你把 provider key 放进了工作区的 `.env`，而某次对话里 agent 读了 `.env`，那么 key 会作为工具结果进入对话，进而写进 checkpoint。分享或提交 `.minicode/` 之前，按凭据泄露处理。第四、第五篇会把这条路径讲完整。

## 跑通之后先做三件事

第一次成功之后，别急着上难度。先花两分钟确认三件事，后面会少走很多弯路。

**第一，看一次 `--help`。** 参数不多，但每个都影响行为：

```bash
uv run minicode --help
```

重点看 `--root`、`--permission-mode`、`--shell-allow-list` 和 `--model`。这四个决定了"在哪里干活、能干什么、用哪个模型"。

**第二，加 `--debug` 跑一次。** 它会在 stderr 打印 workspace、model、thread，以及找到的 `.env` 路径（如果有）。如果你不确定 `--root` 有没有生效、模型名解析成了什么，这几行就是答案。

**第三，确认 `.minicode/` 出现在哪。** REPL 跑完一次后，去 workspace 下看有没有 `.minicode/checkpoints.sqlite`。它的位置取决于 `--root`，不取决于你当前在哪个目录。

## 把 MiniCode 指向你的项目

默认情况下 workspace 就是当前目录。但你经常会在一个地方启动、想让它操作另一个目录：

```bash
cd ~/work
uv run --project ~/code/MiniCode minicode --root ~/work/my-app "explain this codebase"
```

这里的 `--project` 是 uv 的参数，告诉它去哪找依赖；`--root` 是 MiniCode 的参数，告诉它去哪干活。两者不要混淆。

一个更省事的做法是给 shell 配一个别名，指向 MiniCode 的入口：

```bash
alias mc='uv run --project "$HOME/code/MiniCode" minicode'
mc --root ~/work/my-app "explain this codebase"
```

（Windows PowerShell 用 `function mc { uv run --project C:\code\MiniCode minicode @args }`。）

不管用哪种方式，`--root` 必须是一个存在的目录，否则 `resolve_root()` 会直接报错，而不是退回到当前目录。这是刻意的：静默回退最容易让人在错误的目录里改了半天。

## 一次完整的 REPL 会话

REPL 的价值在于多轮。举一个典型的排查过程：

```text
minicode> 这个仓库的测试怎么跑？
（agent 读 pyproject.toml、README，给出命令）
minicode> 帮我跑一下，看看有没有失败的
（agent 发起命令，ask 模式下停下来问是否批准）
minicode> /reset
minicode> 好，现在只看 eval 相关的测试
```

第三轮之前用 `/reset` 是有意的：前面那轮的上下文已经很长，而且包含了大量无关输出。清掉之后，模型不会带着旧结论继续推理。

这也是 REPL 和单次任务的分工：一次性的、结果明确的活，用单次任务更干净；需要来回追问、逐步缩小范围的活，用 REPL。

还有一个实用细节：REPL 的输入支持空行跳过，Ctrl-C 会中断当前轮并清空上下文，Ctrl-D（或 EOF）直接退出。误按 Ctrl-C 之后不要慌，重新描述任务就行。

## 排错表

第一次运行失败的绝大多数情况是下面几种。

| 现象 | 大概率原因 | 怎么办 |
| --- | --- | --- |
| 提示 provider API key 缺失或无效 | 没设 key，或 key 设在了被忽略的变量名上 | 检查 `.env` 或环境变量，确认变量名在 `ENV_ALLOWLIST` 里 |
| 提示找不到模型 | `--model` 写错，或对应 provider 包没装 | 换回默认模型验证，再检查是否需要 `uv add` 对应集成包 |
| 需要审批的动作直接被拒绝 | 当前不是 TTY，`ask` 模式自动拒绝 | 用 `--permission-mode yolo`，或把该命令加入 `--shell-allow-list` |
| shell 命令语法报错 | 平台 shell 不同 | Windows 下是 `cmd.exe`，用 `%VAR%`；类 Unix 下是 POSIX sh，用 `$VAR` |
| 交互模式报 `database is locked` | 多个 REPL 共用同一个数据库 | 换 `--db` 或 `--thread` |

这张表不完整，但它覆盖了新手期九成的问题。遇到表外的情况，加 `--debug` 通常能看到更多信息。

## 小结

安装只有三步：`uv sync`、复制 `.env` 填 key、跑第一条命令。`.env` 只应用白名单变量，shell 优先。输出分三路：思考块和工具行在 stderr，最终回答在 stdout。

REPL 会持久化对话，`/reset` 只清上下文不删文件。并行会话要分开 `--thread` 和 `--db`。

## 自检

1. 为什么 `OPENAI_BASE_URL` 写进 `.env` 不会生效？这是好事还是坏事？
2. `uv run minicode "..." > out.txt` 之后，`out.txt` 里会有工具调用日志吗？
3. 同一工作区开两个 REPL，最省事的隔离方式是什么？

## 下一篇

下一篇是[《一次 turn 的生命周期》](03-turn-lifecycle.md)：跟着一次 turn 走完全程，从你按下回车，到模型发起工具调用，再到最终回答打印出来。那一篇之后，你就能看懂第二篇里那些 `->` 和 `<-` 是从哪来的。
