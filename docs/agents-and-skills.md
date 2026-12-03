# Agents 与 Skills

MiniCode 默认从 workspace 的 `.agents/` 目录加载两类项目级能力：

| 目录 | 作用 | 接入方式 |
| --- | --- | --- |
| `.agents/skills/` | 可复用技能，每个子目录一个 `SKILL.md` | Deep Agents `SkillsMiddleware` |
| `.agents/agents/` | 自定义子代理，每个 Markdown 文件一个 | Deep Agents `SubAgentMiddleware` |

目录不存在时不会创建 middleware，也不会在系统提示词里增加空章节。用
`--no-skills` / `--no-agents` 分别关闭；`--permission-mode`、allow-list、
HITL 和 `PolicyShellBackend` 的检查保持不变。

## Skills

结构遵循 [Agent Skills 规范](https://agentskills.io/specification)：

```text
<workspace>/.agents/skills/
└── pdf/
    ├── SKILL.md          # 必需
    ├── scripts/          # 可选
    └── references/       # 可选
```

`SKILL.md` 以 YAML frontmatter 开头，`name` 和 `description` 必需：

```markdown
---
name: pdf
description: Extract tables from PDFs and fill forms. Use for PDF tasks.
---

# PDF workflow

1. Inspect the PDF with ...
```

`SkillsMiddleware` 只把 `name` 和 `description` 放进系统提示词；模型判断任务
匹配后，再用 `read_file` 读取完整 `SKILL.md`。支撑文件只在指令要求时读取。
技能加载一次后缓存在 thread 状态中；修改技能后要新开 thread（或清空当前
thread）才会重新扫描。

技能来源按顺序覆盖，后加载的同名技能优先。目前 MiniCode 只自动注册
`/.agents/skills/` 一个来源；需要更多来源时，在 `build_agent()` 里扩展
`discover_skill_sources()` 并保持“后者覆盖前者”的顺序。

技能里的 `allowed-tools` 只是说明，不是权限系统；技能不能让模型绕过
`Policy`。技能中的脚本仍要通过 `execute` 和当前权限模式。

## Agents

`.agents/agents/` 下任意层级的 `*.md` 都会被扫描，每个文件定义一个子代理：

```markdown
---
name: reviewer
description: Review a change for correctness and missing tests.
model: deepseek:deepseek-reasoner
skills: .agents/skills
---

You review code changes. Report concrete findings with file paths.
```

支持的 frontmatter：

| 字段 | 必需 | 说明 |
| --- | --- | --- |
| `name` | 是 | 子代理名；小写字母、数字、`-` 或 `_` |
| `description` | 是 | 主代理用它决定何时调用 `task` |
| `model` | 否 | `provider:model`；`opencode-go:` 也会经过 MiniCode 的模型解析 |
| `skills` | 否 | 技能来源目录，不是单个技能目录；默认继承项目 `.agents/skills` |

正文就是子代理的 `system_prompt`。未指定 `tools` 时子代理继承主代理的工具
集合；`interrupt_on` 也会从主代理继承。自定义子代理与主代理共用同一个
`PolicyShellBackend`，所以在 `read-only` 下同样不能写文件，在 `ask` 下同样
需要审批。

约束：

- 同名子代理只保留排序后的第一个文件，后续文件记录 warning 并跳过。
- 缺少 frontmatter、缺少 `name`/`description`、YAML 或名字不合法时，整个文件
  被跳过，不影响其他子代理。
- `--no-agents` 关闭自定义子代理；评测里的 `subagents=False` 也会同时跳过
  `.agents/agents/`，并继续移除 `task` 工具。

## 安全边界

`.agents/` 里的内容会进入模型上下文，属于**可信输入**。不要在不信任的仓库里
让 MiniCode 自动加载这些文件；恶意 `SKILL.md` 或子代理提示词可以尝试改变模型
行为。权限策略仍然约束最终的文件和 shell 操作，但提示词注入本身不在
`Policy` 的防护范围内。完整威胁模型见 [`SECURITY.md`](../SECURITY.md)。

## 验证

```bash
uv run pytest tests/test_project.py tests/test_agent.py tests/test_cli.py -q
```

`tests/test_project.py` 覆盖目录发现、frontmatter 解析、坏文件跳过和路径逃逸；
`tests/test_agent.py` 覆盖 `build_agent()` 把 agents/skills 传给 Deep Agents 以及
关闭开关。
