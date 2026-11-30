# 第四篇：模型与 provider

这一篇解决三个问题：模型名从哪来，`opencode-go` 为什么特殊，以及 key 在这套系统里能到哪、不能到哪。

第三篇里 `build_agent()` 拿到的 `model` 参数，看起来只是一个字符串。实际上它经历了两级解析，其中一级还会把字符串换成一个真正的模型对象。

## 第一级：决定用哪个名字

`src/minicode/agent.py` 里的 `resolve_model()` 只有一行逻辑，但顺序很重要：

```python
return (model or "").strip() or os.getenv("MINICODE_MODEL", "").strip() or DEFAULT_MODEL
```

优先级是：命令行的 `--model`，然后环境变量 `MINICODE_MODEL`，最后默认值 `deepseek:deepseek-flash`。

空字符串按"没给"处理。所以 `--model ""` 不会让程序崩溃，它会往下掉到环境变量。这个细节在脚本里拼参数时有用。

`.env` 里的 `MINICODE_MODEL` 会生效，因为它在 `ENV_ALLOWLIST` 里。但 `.env` 加载用的是 `setdefault`，shell 里已有的值优先。所以临时切换用环境变量最省事：

```bash
MINICODE_MODEL=deepseek:deepseek-reasoner uv run minicode "review this change"
```

## 第二级：决定怎么连

拿到名字后，`resolve_chat_model()` 按第一个冒号切成前缀和模型 id。

大多数情况它什么都不做，直接把字符串原样返回。`create_deep_agent()` 拿到字符串后会交给 LangChain 去解析，LangChain 再根据前缀找到对应的 provider 集成包。默认的 `deepseek:` 前缀需要 `langchain-deepseek`，这个包已经在依赖里，所以开箱可用。

换成别的 provider，通常要自己装集成包：

```bash
uv add langchain-anthropic
uv run minicode --model anthropic:claude-sonnet-4-5 "review this change"
```

包没装时报错通常很隐晦，表现为"找不到模型"或导入失败。先确认包在不在，再怀疑模型名。

`opencode-go` 是唯一一个不走上面这条路的前缀。为什么？因为它需要一个额外的请求头 `x-opencode-session`，而通用解析路径没有地方塞这个头。所以 `resolve_chat_model()` 给它开了一个分支，直接构造 `ChatOpenAI`：

```python
return ChatOpenAI(
    model=model_id,
    base_url=OPENCODE_GO_BASE_URL,
    api_key=SecretStr(api_key),
    default_headers={
        "x-opencode-session": session,
        "User-Agent": OPENCODE_GO_USER_AGENT,
    },
    stream_usage=True,
)
```

几个要点。模型 id 不能为空，`opencode-go:` 后面必须跟东西。`OPENCODE_GO_API_KEY` 必须设置，缺了会直接抛错而不是回退到别的 provider。session 默认是每个进程一个新 uuid，想固定就设 `OPENCODE_GO_SESSION`。`stream_usage=True` 让流式响应也带上用量统计。

```bash
uv run minicode --model opencode-go:deepseek-v4.1-flash "review this change"
```

## key 的三处边界

这是本篇最重要的部分。key 的处理分散在三个地方，每个地方管一件事，混在一起就容易得出错误结论。

**第一处是 `.env` 加载器。** 它只把白名单里的变量写进环境：各 provider 的 key、`MINICODE_MODEL`、`OPENCODE_GO_SESSION`。工作区里一个 `.env` 不能随便注入 `OPENAI_BASE_URL` 之类的变量，也就不能把请求悄悄导到别的地址。

**第二处是 shell 环境过滤。** agent 执行 shell 命令时，只继承 `SHELL_ENV_ALLOWLIST` 里的变量：常见的 OS、PATH、temp 变量，加上 Python 和 uv 相关路径。provider key 不在里面。所以 agent 跑 `env` 或 `set` 看不到你的 key。

**第三处是 checkpoint。** 这里要说得准确一点：checkpoint 不保存 provider 配置，但会保存对话和工具输出。这两件事不是一回事。

关键在"工具输出"。文件工具能读工作区里的任何文件，包括 `.env`。如果某次对话里 agent 读了 `.env`，那么 key 会作为工具结果进入消息历史，然后被写进 SQLite。所以"key 不进 shell 环境"是真的，"key 不进 checkpoint"是假的。

实践上的结论很简单：不要在工作区里放不想被模型读到的密钥；分享或提交 `.minicode/` 之前，按凭据泄露处理。

## 报错对照

换模型时的报错通常指向三个不同层次，分清能省很多时间。

| 报错或现象 | 层次 | 排查方向 |
| --- | --- | --- |
| provider API key 缺失或无效 | 鉴权 | 变量名是否在白名单，值是否过期 |
| 找不到模型 / 模型不存在 | 名称 | `--model` 拼写，模型 id 是否该 provider 支持 |
| 导入或初始化失败 | 依赖 | 对应 `langchain-*` 集成包是否装了 |
| 请求超时或连不上 | 网络 | base URL、代理、区域端点 |

注意 `print_error()` 对第一类做了识别：只要异常文本里出现 `api key`、`authentication`、`unauthorized` 之类的词，就会打印一句更友好的提示，而不是把原始堆栈甩给你。

## 关于模型对象

`resolve_chat_model()` 的返回类型是 `str | BaseChatModel`。这个设计让 `build_agent()` 同时支持两种用法。

传字符串是最常见的：配置文件、命令行、环境变量都是字符串。传对象是给程序化调用准备的：你在自己的脚本里构造好一个模型实例，直接塞进 `build_agent(model=my_model, ...)`，跳过解析。

评测代码用的仍是字符串，但它显式走了一遍解析：`src/minicode/evals/worker.py` 里的 `deepagents-default` 基线调用 `create_deep_agent(model=resolve_chat_model(model))`，把字符串（或者在 `opencode-go` 情况下构造好的对象）直接交给 harness。这样评测可以精确指定模型，而不依赖环境变量。

## 名字里没有冒号会怎样

`resolve_chat_model()` 用 `partition(":")` 切名字。如果没有冒号，`separator` 是空字符串，`opencode-go` 分支不会进入，函数把原字符串返回。

所以 `--model deepseek-flash` 不会报"缺少前缀"，它会一路传到 LangChain，然后在解析 provider 时失败。报错信息通常和"找不到模型"或"未知 provider"有关，不会提醒你少写了 `deepseek:`。

这是一个小而常见的坑。规则很简单：**自定义模型名一定带 `provider:` 前缀。** 默认值 `deepseek:deepseek-flash` 就是完整形态。

## 什么时候该换模型

同一个 provider 下，模型之间的差别通常在三件事上：推理能力、延迟、价格。

写代码、跨文件重构、读长文件这类任务，推理能力更重要，慢一点贵一点值得。改注释、跑格式化、总结一段输出这类任务，快模型就够，没必要上最贵的。

评测里能看到这个取舍的量化版本：不同 baseline 用同一个模型跑，token 和成本差别明显；同一个 baseline 换模型，通过率会变。`docs/results-2026-11-18.md` 里有当时的数字。

一个实用建议：先用默认模型把流程跑通，确认任务本身没问题，再换更强或更便宜的模型做对比。否则你分不清"任务太难"和"模型不行"。

## key 的日常管理

三种设置方式，优先级从高到低：

1. 当前 shell 的环境变量。
2. 工作区（或祖先目录）的 `.env`。
3. 什么都没有，然后报错。

`.env` 加载器会向上找最近的 `.env`，用的是 `find_dotenv(usecwd=True)`。所以你在子目录里启动，也能找到仓库根目录的 `.env`。

值只应用一次：`os.environ.setdefault()`。这意味着已经存在的变量不会被覆盖。想临时换 key：

```bash
DEEPSEEK_API_KEY=sk-other uv run minicode "compare two approaches"
```

团队协作时，`.env.example` 是唯一该提交的文件。真实 key 走各自的环境或密钥管理器。如果某次不小心把 key 提交了，换 key 比改历史更实际——历史可能已经被克隆、被缓存。

## 模型输出的三种形态

同一个模型可能返回三种东西，MiniCode 对它们的处理不一样。

**普通文本。** 直接作为 AI 消息的内容，最终打印成回答。

**工具调用。** 结构化的 `tool_calls`，由 harness 执行，结果作为 tool 消息回到对话。CLI 会把它们打印成 `->` 和 `<-`。

**推理内容。** 有些模型会带 reasoning 或 thinking 块。`reasoning_text()` 会从 `content_blocks` 里提取，也兼容 `additional_kwargs.reasoning_content` 这种较老的形状。提取出来的内容只在 stderr 打印，不进入最终回答。

这个分层解释了一个常见疑问："为什么模型说了半天，最后答案只有两行？"因为推理块和答案分开处理，你看到的思考不一定被写进回答。

## 关于重试

MiniCode 没有自己实现重试逻辑。网络错误、限流、超时怎么处理，取决于 LangChain 的 provider 客户端。

这意味着两件事。第一，偶发的连接失败可能直接表现为一次 turn 失败，而不是自动重试三次。第二，provider 自己的重试策略会生效，你可能在日志里看到重复请求。

如果是网络环境问题，优先检查 `base_url` 和代理。第四篇说过，base URL 类变量会被 `.env` 加载器忽略，必须写在 shell 里。这也是为什么有些"配置明明写了却不生效"的问题，最后发现是加载器故意不认。

## 小结

模型名按"参数 → 环境变量 → 默认值"解析。大多数前缀原样交给 LangChain；`opencode-go` 单独构造 `ChatOpenAI`，因为要带 session 头。

key 有三处边界：`.env` 白名单、shell 环境过滤、checkpoint。前两处保护得不错，第三处不保护工具输出，所以工作区里的 `.env` 仍可能泄露。

## 自检

1. `--model ""` 会发生什么？为什么这么设计？
2. `opencode-go` 为什么不能走通用解析路径？
3. 如果 agent 在工作区跑了 `cat .env`，key 会不会进 SQLite？为什么？

## 下一篇

模型接好之后，第一个遇到的是文件工具。[下一篇](05-file-tools.md)讲模型眼里的路径为什么和你在终端里看到的不是一回事。
