# 第七篇：权限策略

第 7 篇 / 共 10 篇 · 约 10 分钟 · [返回系列目录](01-what-is-minicode.md)

前两篇反复提到"策略会拦"。这一篇把策略本身讲清楚：三种模式分别意味着什么，一条命令按什么顺序被判定，以及 `--shell-allow-list` 的边界在哪。

读完的目标很具体：给你一条命令和一种模式，你能说出结果是 `ALLOW`、`ASK` 还是 `DENY`。

## 三种模式

`src/minicode/policy.py` 里的 `PermissionMode` 只有三个值。

`read-only` 是观察模式。文件写入、编辑、删除一律拒绝；shell 只放行安全只读命令和显式 allow-list 里的命令。适合"帮我看看这个仓库"这类任务。

`ask` 是默认模式。文件写入、编辑、删除需要审批；安全命令直接跑；其余命令按分类决定是否审批。它是"愿意配合，但要先问一句"。

`yolo` 跳过审批。除了 hard deny-list 里的灾难性命令，其余全部放行。适合你完全信任任务、并且工作区可以随便改的场景。

三种模式的共同点是：hard deny-list 永远生效。`yolo` 不是"关掉所有检查"，是"跳过问人"。

## 判定顺序

顺序是策略的契约，不是实现细节。`Policy.evaluate_command()` 按固定步骤走：

1. 空命令，直接 `DENY`。
2. 命中 hard deny-list，直接 `DENY`。
3. 模式是 `yolo`，`ALLOW`。
4. `--shell-allow-list all` 且模式不是 `read-only`，`ALLOW`。
5. 命令是 safe 或命中 allow-list，`ALLOW`。
6. 分类成 network 或 mutating，这两类只影响后面拒绝或审批的理由。
7. 模式是 `read-only`，`DENY`。
8. 其余情况，`ASK`。

为什么顺序不能调？举两个例子。

如果把"safe 判定"放到"hard deny-list"前面，那么一条既像 safe 又命中 deny 的命令就会被放行。hard deny 必须最先看。

如果让 `read-only` 在 safe 判定之前返回 `DENY`，那么 `git status` 在只读模式下也跑不了，只读模式就没法用了。所以 safe 必须在模式兜底之前。

`needs_approval()` 复用了同一个函数：只有当模式是 `ask` 且判定结果是 `ASK` 时才返回真。所以"要不要问"和"能不能跑"永远来自同一次判断，不会出现两套逻辑打架。

## safe 与 _is_safe()

`SAFE_COMMAND_PREFIXES` 是一组内置只读命令：`ls`、`dir`、`pwd`、`cat`、`type`、`head`、`tail`、`grep`、`rg`、`where`、`which`、`whoami`，加上只读的 git 子命令和版本查询。

但"前缀对"不等于"安全"。`_is_safe()` 还会做几层检查，任何一层不过就退回 `ASK` 或 `DENY`：

- **分隔符拆分。** 命令先按 `&&`、`||`、`;`、换行、`&`、`|` 切开，每个 segment 都必须命中 allow-list。
- **语法视图。** 引号里的字面量会被抹掉，但 `$` 和反引号保留。这样 `echo "hello"` 不会因为引号里的内容误判，而 `echo "$(whoami)"` 仍然会被识别为命令替换。
- **元字符与重定向。** 出现 `>`、`<`、`()`、`&`、`$`、反引号，safe 判定直接失败。
- **危险参数。** `--pre`、`--output`、`--ext-diff`、`-exec`、`-delete` 这类能让只读命令产生副作用的参数，也会让它失去 safe 资格。

所以 `grep foo file.txt` 是 safe，`grep foo file.txt > out.txt` 不是，`find . -delete` 不是。这层检查不完美，但它把最常见的"用只读命令写文件"堵住了。

## allow-list 的三种写法

`--shell-allow-list` 接受三种形式，行为差别不小。

```bash
uv run minicode --shell-allow-list "git status,uv run pytest" "check the tests"
uv run minicode --shell-allow-list recommended "inspect the repository"
uv run minicode --shell-allow-list all "run the migration"
```

**逗号分隔的字符串**是在内置 safe 前缀之外追加自定义前缀。它仍然是前缀匹配，不是完整命令白名单。`"uv run pytest"` 会放行 `uv run pytest -q tests/`，也会放行 `uv run pytest` 后面接任何东西。

**`recommended`** 等同于只用内置 safe 前缀，不加任何自定义项。它是"够用就好"的写法。

**`all`** 在 `ask` 和 `yolo` 下放开所有未被 hard deny-list 拦截的命令，包括网络和变更类，而且不经过 `_is_safe()`。这是最强的一档，加之前想清楚。

还有一条容易踩的边界：`all` 在 `read-only` 下无效。只读模式仍然按"safe 或自定义 allow-list"判定，其余全部拒绝。`read-only` 配 `all` 不会变成 `yolo`。

另一条：`ask` 下的文件写入/删除总是要审批，allow-list 管不到文件门控。两套门是分开的。

## hard deny-list

这一层在所有模式下生效，拦的是"跑完就很难收拾"的命令。类别大致是：

- 管道给解释器执行，比如 `curl ... | bash`。
- fork bomb。
- `shutdown`、`reboot`、`fdisk`、`diskpart`。
- `mkfs*`、格式化磁盘、`dd of=/dev/...`。
- 对根目录、家目录、通配符目标的递归删除。
- `git push --force` / `-f`。
- `chmod -R 777 /`。
- PowerShell 的 `Invoke-Expression` 和 encoded command。

实现上有两个细节值得知道。它会先剥离 `sudo`、`nohup`、`env`、`exec`、`command`、`time` 这些前缀，避免"套一层壳就绕过"；还会递归检查 `sh -c`、`cmd /c` 里的命令，深度有上限。

但它是**尽力而为**的文本匹配，不是完整 shell 解析器，也不是 sandbox。这句话在 `docs/permissions.md` 和 `SECURITY.md` 里都写了，值得当成红线记着。

## 为什么用文本分类而不是 AST

严格的 shell 解析需要处理变量展开、引号、子 shell、环境赋值，复杂度接近重写一个 shell。而且解析得再准，也只能回答"这条命令字面在做什么"，回答不了"它的副作用是什么"。

所以策略选了轻量路线：切 segment、抹掉字面量、看前缀和元字符、识别几类危险模式。它的目标是高召回地挡住明显的灾难，而不是精确判断每条命令的安全等级。

这个选择的代价是两类错误都会出现。

假阳性是"看起来危险所以要审批"，典型如 `find . -name "*.py" -delete` 或 `python -c "print(1)"`。它们在 `ask` 模式下都会落到 `ASK`，即使你的意图完全无害。还有一种反直觉的结果：`git log --oneline | head` 会被拆成两段分别判定，两段都是 safe，所以直接 `ALLOW`——你可能以为管道会被拦，其实不会。

假阴性则更值得警惕：一条命令完全可能通过所有文本检查，却产生破坏性后果。比如一个自己写的脚本 `./cleanup.sh`，名字不在任何列表里，脚本内部却会删数据。文本分类看不到文件内容，在 `yolo` 下它会被直接放行。

理解这两类错误，才能理解文档里那句"guardrail，不是 sandbox"的分量。

## read-only 的实用场景

`read-only` 常被当成"不信任时的保险"，但它其实很适合日常。

代码审阅就是典型。你让它解释一段逻辑、找出某个函数的调用方、比较两个实现，这些任务本来就不该改文件。用 `read-only` 跑，等于给这次会话加了一条不可逾越的边界：即使模型误判、即使文件里有一段诱导性内容，写操作也过不去。

另一个场景是给陌生人演示。你把仓库交给同事，让他用 `read-only` 看看 agent 怎么理解这套代码，不用担心他手滑。

代价是测试、lint、构建这些命令也被拒。因为它们在策略里不是 safe，`read-only` 只放行安全只读命令和显式 allow-list。想一边只读文件一边跑测试，得配 `--shell-allow-list`。

## allow-list 的设计建议

`--shell-allow-list` 是一把双刃剑。加对了，日常审批噪音大幅下降；加错了，等于把 `yolo` 的入口开在某个前缀上。

三条经验。

**第一，按任务加，不按习惯加。** 这次要跑 `uv run pytest tests/test_policy.py`，就加 `uv run pytest`，别顺手加 `uv`。前缀匹配会放行这个前缀后面的一切。

**第二，别加解释器。** `python`、`node`、`bash`、`sh`、`powershell` 一旦进 allow-list，后面接什么都能跑。这等于把策略废掉一半。

**第三，宁可加长，不要加短。** `git status`、`git diff` 是 safe 里已有的；如果你要加 `git commit`，加完整前缀比加 `git` 安全得多。

## 猜一猜

给四条命令，先自己判断，再看答案。假设模式是 `ask`。

```text
1. git status
2. cat .env
3. echo hi > out.txt
4. rm -rf /
```

答案：

1. `ALLOW`。safe 前缀，没有元字符。
2. `ALLOW`。`cat` 是 safe 前缀，读取本身不受门控。
3. `ASK`。重定向让它失去 safe 资格，归为 mutating。
4. `DENY`。hard deny-list，任何模式都一样。

第 2 条最值得注意。它说明策略不拦读取，所以 `.env` 里的内容仍然可能被带进对话。这也是第四篇和第五篇反复提醒的那条路径。

## 小结

三种模式的区别是"问不问人"和"读之外能不能动"。判定顺序固定：空命令、hard deny、yolo、allow-all、safe/allow-list、模式兜底。

allow-list 是前缀匹配，`all` 在只读模式无效；`read-only` 下自定义 allow-list 仍然可以放行个别命令。hard deny-list 是最后一道文本防线，不是安全边界。

## 自检

1. 为什么 hard deny-list 必须在 safe 判定之前？
2. `--shell-allow-list all` 在 `read-only` 下会发生什么？为什么这么设计？
3. `grep foo file.txt` 和 `grep foo file.txt > out.txt` 的判定差在哪里？

## 下一篇

策略决定了"要不要停下来问"。[下一篇](08-human-in-the-loop.md)讲停下来之后发生什么：审批界面、`y/N`、非 TTY 的自动拒绝，以及批准之后为什么还要再检查一次。
