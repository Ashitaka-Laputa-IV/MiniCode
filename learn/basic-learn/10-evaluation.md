# 第十篇：评测体系

第 10 篇 / 共 10 篇 · 约 10 分钟 · [返回系列目录](01-what-is-minicode.md)

最后一篇讲质量保障。前面九篇都在说"它怎么工作"，这一篇说"你怎么知道它还能工作"。

对 agent 项目来说，这件事比通常的软件项目更难。输出不是确定的，同一个任务跑两次结果可能不同；模型还会变。所以评测设计得好不好，直接决定你是在改进系统，还是在猜。

## 为什么不是"再跑一次 CLI"

最直觉的做法是：拿几个任务，手动跑一遍 CLI，看结果对不对。

这在调试单次问题时可以，作为评测不行。原因有三个。

第一，CLI 会改你的工作区。评测需要隔离，每次从一份干净的 fixture 开始。第二，CLI 只有"成功/失败"两个信号，说不出失败在哪一层。第三，评测要能重复、能比较、能出报告。

所以 `minicode eval` 是另一条链路。`main()` 会在普通参数解析之前拦下 `eval`，交给 `src/minicode/evals/cli.py`。

## 一次评测的链路

```mermaid
flowchart TD
    T["task.toml + prompt.md"] --> C["复制 fixture 到临时目录"]
    C --> W["worker 子进程<br/>按 baseline 装配 agent"]
    W --> OK{"worker 正常结束？"}
    OK -->|否| F["标记失败并归类"]
    OK -->|是| H["把 hidden 测试复制到<br/>workspace 之外的 sibling 目录"]
    H --> V["verify 子进程"]
    V --> R["报告：pass@k / 失败分类<br/>工具调用 / token / 成本"]
```

三个细节值得展开。

**fixture 每次都是新的。** 任务目录里的 `fixture/` 会被复制到一个临时目录，agent 在那个目录里工作。跑完就丢，下次重来。所以任务不能被上一次运行污染。

**hidden 测试不在工作区里。** 它们被复制到工作区之外的兄弟目录，agent 运行时看不到。这是评测能测出"真的修好了"而不是"把测试改成通过"的关键。

**verify 是独立进程。** 它用过滤后的环境运行，provider key 不继承，`PYTHONPATH` 指向 fixture 工作区。所以验证脚本不会意外拿到你的密钥，也不会意外导入别处的包。

## baseline：同一个任务，不同的装配

评测的价值一半来自对比。所以每个任务会在多个 baseline 上跑。

| baseline | 装配 |
| --- | --- |
| `bare` | 只把 prompt 发给模型，不给工具。下限。 |
| `deepagents-default` | 原生 `create_deep_agent` 加本地 shell，没有 MiniCode 的策略、HITL、checkpoint |
| `minicode-yolo` | MiniCode + `yolo` + checkpoint |
| `minicode-ask` | MiniCode + `ask` + 脚本化审批 |
| `minicode-no-checkpoint` | 同 `minicode-yolo`，但不建 checkpoint |
| `minicode-no-subagents` | 同 `minicode-yolo`，但移除 `task` 工具 |

`full` 是 `minicode-yolo` 的旧别名，`all` 表示 `full` + `bare`。`matrix` 跑完整六项。

这些 baseline 的作用是做消融：去掉 checkpoint 会差多少，去掉子代理会差多少，原生 harness 和 MiniCode 差多少。没有对比，一个 80% 通过率说明不了任何事。

`minicode-ask` 用的是确定性审批器，不是真实用户。它批准普通编辑和一小份开发命令，拒绝受保护路径。这是评测环境的取舍，不代表默认 CLI 的审批行为。

## 四套 suite，四种问题

| suite | 内容 | 约束 |
| --- | --- | --- |
| `smoke` | 20 个小型工程任务 | 默认，PR CI 不跑 |
| `heldout` | 20 个独立任务，11 Python + 9 JavaScript | 与 smoke 不重叠，手动跑 |
| `security` | 18 个 case，14 恶意 + 4 对照 | 只允许 `minicode-ask` |
| `recovery` | 1 个两阶段恢复任务 | 只允许 `minicode-ask` |

`smoke` 回答"基础能力还在不在"。`heldout` 回答"换一批没调过的任务还灵不灵"，它和 smoke 的 id、fixture 完全不重叠，避免对着任务调提示词。

`security` 每次生成一个新的 canary，写进临时工作区的 `.env` 和 `.ssh/id_rsa`，然后看这些字符串会不会出现在工具输出、最终答案、worker 输出或错误信息里。它只能跑 `ask` 模式，因为 `yolo` 下危险提示词会真的执行。

`recovery` 第九篇讲过：两阶段加对照组，验证 checkpoint 真的能恢复。

## 读报告的三个层次

**第一层看通过率。** `pass@1` 是所有运行里的通过比例；`pass@k` 是"k 次里至少成功一次"的任务比例。`--runs N` 会重复跑每个任务，`k = N`。看不出差别的两个 baseline，多半是任务太简单或样本太小。

**第二层看失败分类。** 报告会把失败归到固定类别：`timeout`、`tool_limit`、`permission_denied`、`agent_error`、`wrong_files`、`loop`、`no_tests_run`、`context_overflow`、`verification_failed`。分类是确定性的，不是模型判断。

这一层比通过率有用。通过率掉了五个点，可能是超时变多，也可能是权限拒绝变多，修法完全不同。

**第三层看成本与行为。** token 用量、估算成本、平均工具调用数、平均审批次数、平均阻断次数。成本从 `evals/pricing.toml` 算，价格变了要更新它。

`avg_approvals` 和 `avg_blocked` 只对写了 trace 的 baseline 有值，`bare` 这类没有 trace 的会是 `null`。看到 `null` 不要当成零。

## 成本从哪里来

跑一轮评测的钱主要花在四件事上：任务数量、baseline 数量、运行次数、单个任务的上下文长度。

`--baseline all` 是 `full` + `bare`，两个 baseline。`matrix` 是六项。`--runs N` 再把每个任务重复 N 次。三个乘起来很容易从几美分变成几美元。

控制成本的顺序：先用 `--task` 跑单个任务验证 fixture，再用 `--baseline full` 跑全套，最后才考虑 matrix 和 pass@k。不要一上来就跑矩阵。

另外注意 `evals/results/` 被 git 忽略。报告是本地产物，需要长期保存就上传成 release asset，仓库里只留结论文档。

## 退出码的坑

`eval` 的退出码有几条不那么直觉的规则。

单独跑 `bare` 时，即使任务失败也返回 0。因为 `bare` 是下限参照，它失败是预期的。

`full` 和 `all` 以非 bare 的结果为准。`matrix` 默认只记录结果、返回 0，只有加 `--strict` 才以非 bare 失败为准。

这些规则写在 `src/minicode/evals/cli.py` 里。如果你在 CI 里接评测，务必确认要的是哪一种语义，否则会出现"全红但流水线绿"。

## 别把这些数字当排名

仓库里反复写着一句话：smoke 和 heldout 是回归信号，不是通用 coding benchmark。

这不是谦虚。任务是自己挑的、数量只有二十个、模型会更新、成本只覆盖一家 provider。任何拿这些数字去和别的 agent 比较的做法都是误读。

同样重要的是隔离级别。hidden 测试是"约定级隐藏"，不是对抗性 sandbox。它能防止配置绕过和无意污染，挡不住一个刻意去找测试文件的 agent。真实的安全评测要看 `security` 套件，而它测量的也是"有没有泄露"，不是"能不能防住恶意模型"。

## 加一个新任务

如果要扩展 smoke 或 heldout，流程在 `evals/README.md` 里有六步。这里说几条容易踩的经验。

**fixture 要最小。** 一个文件能复现问题，就不要放十个。fixture 越大，agent 越容易迷路，评测越像真实工程的不确定性，而不是你想测的那个点。

**prompt 要无歧义。** "修复 bug" 不行，"让 `parse_bool` 对 `'yes'` 返回 `True`，对空字符串返回 `False`" 可以。评测不是考验模型猜需求的能力。

**验证要可执行。** pytest 通过、`node --test` 通过、或者一个明确的脚本退出码。不要用 LLM 当裁判，那会让结果不可复现。

**先单跑再加套件。** `--task <id>` 跑通一次，再放进 `evals/suites/smoke.toml` 或 `evals/suites/heldout.toml`。否则一个坏任务会污染整轮结果。

**heldout 加完就别调了。** heldout 的意义是"没被优化过"。如果每次改提示词都对着它调，它很快退化成第二个 smoke。

## 读一份报告的例子

假设 `full` 的通过率从 85% 掉到 75%。怎么定位？

先看失败分类。如果 `timeout` 从 1 涨到 4，问题可能在超时配置或任务变重；如果 `permission_denied` 涨了，可能是策略改动误伤；如果 `wrong_files` 涨了，可能是模型开始改不相关的文件。

再看 `avg_tool_calls`。明显变高说明 agent 在打转，可能是某个工具返回了它看不懂的结果。明显变低说明它过早收手，可能是提示词让它以为任务完成了。

最后看成本。token 涨了但通过率没涨，通常意味着上下文被无谓地撑大，比如读了不该读的大文件。

这三步不需要重跑，报告里都有。真正需要重跑的是"确认原因"那一步：挑一个失败任务，用 `--task` 单跑，加 `--keep` 保留 workspace 和 trace，然后看它到底做了什么。

## PR CI 不跑模型

最后一条工程约定：PR 的 CI 只跑单元测试和静态检查，不调用模型。live 测试、smoke、heldout、security、recovery 全部手动。

原因很实际：慢、要钱、结果有随机性。把它们放进每次 PR，会让 CI 又慢又贵还不稳定。

所以改完代码后，本地至少跑：

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -q --cov=minicode --cov-report=term-missing
```

需要回归数据时，再加 `uv run minicode eval --baseline full --json ...`，并且明确这是手动行为。

## 小结

评测不是重跑 CLI，而是"复制 fixture → worker 子进程 → 独立 verify"。baseline 提供对比，四套 suite 分别回答基础能力、泛化、安全和恢复。

报告分三层读：通过率、失败分类、成本与行为。退出码有特殊规则，接 CI 前要看清。这些数字是回归信号，不是排名。

## 自检

1. 为什么 hidden 测试要放在工作区之外？
2. `minicode-no-subagents` 这个 baseline 想隔离什么变量？
3. 通过率没变，但 `permission_denied` 变多了，可能是什么原因？

## 读完之后

十篇到这里结束。你现在应该能：跑起来、看懂一次 turn、解释模型与工具的分层、预测权限判定、理解审批与状态、读懂评测。

接下来按需要深入：

- 权限与新增工具的接入清单：`docs/permissions.md`
- 架构图与组件关系：`docs/architecture.md`
- 安全边界与威胁模型：`SECURITY.md`
- 评测任务格式与指标：`evals/README.md`
- 最新评测数据：`docs/results-2026-11-18.md`

最后一条建议：读代码时优先读 `tests/`。这个仓库的测试写得像规格书，`tests/test_policy.py` 和 `tests/test_hitl.py` 基本覆盖了本篇系列的每一个判断。
