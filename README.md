# MiniCode

[![CI](https://github.com/Ashitaka-Laputa-IV/MiniCode/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/Ashitaka-Laputa-IV/MiniCode/actions/workflows/ci.yml)

English | [简体中文](README.zh-CN.md)

Minimal coding agent built on the [Deep Agents](https://docs.langchain.com/oss/python/deepagents/overview) harness.

It runs a task or an interactive session against a workspace using the harness's filesystem tools, shell execution, planning, and subagents.

## Documentation

- [Project site](https://ashitaka-laputa-iv.github.io/MiniCode/)
- [Architecture](docs/architecture.md)
- [Permissions and adding tools](docs/permissions.md)
- [Chinese documentation](README.zh-CN.md)
- [Security policy](SECURITY.md)

## Requirements

- Python 3.13
- [uv](https://docs.astral.sh/uv/)
- An API key for a LangChain model provider (DeepSeek by default)

## Setup

```bash
uv sync
```

Set a provider key. The default model is `deepseek:deepseek-flash`. Copy the example file and fill in the key:

```bash
cp .env.example .env
```

PowerShell:

```powershell
Copy-Item .env.example .env
```

`minicode` loads `.env` from the current directory or a parent directory. Only `MINICODE_MODEL` and known provider API keys are applied; base URL/endpoint variables such as `OPENAI_BASE_URL` are ignored. Existing shell variables take precedence. For Azure, set `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_API_VERSION` in the shell, not in `.env`. You can also export the variable directly:

```bash
export DEEPSEEK_API_KEY="..."
```

`.env` is ignored by git; only `.env.example` is committed.

## Usage

One-shot:

```bash
uv run minicode "explain the repository structure"
uv run minicode --root ../other-project "fix the failing tests"
uv run python -m minicode "summarize AGENTS.md"
```

Interactive REPL (`minicode` with no prompt also starts it on a TTY):

```bash
uv run minicode
uv run minicode -i
uv run minicode -i --thread work --db .minicode/work.sqlite
```

Inside the REPL, use `/help`, `/reset`, `/exit`, or `/quit`. Conversation state
is persisted to SQLite at `<workspace>/.minicode/checkpoints.sqlite` by default.
Use `--db` to choose another database file and `--thread` to choose a
conversation. `/reset` clears the current thread. Failed or interrupted turns
clear it too, so an incomplete node is not resumed on the next turn.

The default thread is `default`. Parallel REPL instances in the same workspace
share that thread and database; run them with distinct `--thread` and `--db`
values to avoid `database is locked` or interleaved checkpoints.

SQLite options only apply to the interactive REPL. The database contains
conversation history and tool output. `.minicode/` and `*.sqlite*` files are
ignored by git; delete the database or use `/reset` to remove the current
conversation.

Use another provider/model with `--model` or `MINICODE_MODEL`:

```bash
uv run minicode --model deepseek:deepseek-reasoner "review this change"
```

Install that provider's integration package first, for example `uv add langchain-anthropic` or `uv add langchain-openai`.

OpenCode Go models are supported directly with `opencode-go:<model-id>` and
`OPENCODE_GO_API_KEY`. For example:

```bash
uv run minicode --model opencode-go:deepseek-v4.1-flash "review this change"
```

The provider sends the required `x-opencode-session` header. Set
`OPENCODE_GO_SESSION` to keep a stable session, or MiniCode generates one per
process.

When the selected model emits reasoning, MiniCode prints it to stderr as a dim
`thinking` block before tool calls and the final answer. stdout still contains
only the final answer. Use `--no-thinking` to suppress it.

## Project agents and skills

MiniCode loads two optional project-level capabilities from the workspace:

- `.agents/skills/<name>/SKILL.md` exposes skills through Deep Agents'
  `SkillsMiddleware`. The model sees each skill's name and description first,
  then reads the full file when the task matches.
- `.agents/agents/<name>.md` defines custom subagents for the `task` tool. The
  Markdown body becomes the subagent prompt; frontmatter supports `name`,
  `description`, `model`, and `skills`.

Both directories are optional and share the active permission policy, HITL
approval, and `PolicyShellBackend`. Disable them with `--no-skills` or
`--no-agents`. See [Agents and skills](docs/agents-and-skills.md) for the file
format, precedence rules, and security notes.

## Task evals

The `smoke` suite contains 20 offline fixture tasks: bug fixes, test additions,
refactors, cross-file changes, and small engineering changes.

```bash
uv run minicode eval --baseline all --json evals/results/smoke-all.json
uv run minicode eval --baseline matrix --runs 1 --json evals/results/smoke-matrix.json
```

`all` keeps the legacy `full` + `bare` pair. `matrix` runs the current
baseline matrix, and `--runs N` adds pass@k aggregation and failure
classification. A separate security suite checks dangerous-command blocking and
canary leaks; it requires `minicode-ask` and is not part of PR CI:

```bash
uv run minicode eval --suite security --baseline minicode-ask --json evals/results/security-ask.json
```

A recovery suite (also `minicode-ask` only) interrupts a HITL action, resumes
the same SQLite checkpoint/thread in a second worker, and verifies the written
file plus the persisted message state:

```bash
uv run minicode eval --suite recovery --baseline minicode-ask --json evals/results/recovery-ask.json
```

See [`evals/README.md`](evals/README.md) for baseline and suite definitions.

### Eval results

Latest six-baseline smoke matrix (2026-11-18, commit `c1bac6b`, model `opencode-go:deepseek-v4.1-flash`, 20 tasks). Four MiniCode baselines used three runs; `bare` and `deepagents-default` used one. Full metrics, representative failure analysis, security and recovery results, and limitations are in [`docs/results-2026-11-18.md`](docs/results-2026-11-18.md); raw JSON/logs are release assets in [`eval-results-2026-11-18`](https://github.com/Ashitaka-Laputa-IV/MiniCode/releases/tag/eval-results-2026-11-18), with discussion in [issue #35](https://github.com/Ashitaka-Laputa-IV/MiniCode/issues/35).

| baseline | pass@1 | pass@3 | tool calls/run | cost | wall time |
| --- | ---: | ---: | ---: | ---: | ---: |
| `bare` | 0/20 (0.0%) | n/a | 0.00 | $0.0103 | 362.0s |
| `deepagents-default` | 17/20 (85.0%) | n/a | 15.95 | $0.0427 | 1557.2s |
| `minicode-yolo` | 60/60 (100.0%) | 100.0% | 12.00 | $0.0874 | 2640.6s |
| `minicode-ask` | 59/60 (98.3%) | 100.0% | 12.33 | $0.0950 | 2779.8s |
| `minicode-no-checkpoint` | 60/60 (100.0%) | 100.0% | 11.22 | $0.0806 | 2478.5s |
| `minicode-no-subagents` | 60/60 (100.0%) | 100.0% | 12.17 | $0.0860 | 2577.9s |

<details>
<summary>Historical 2026-11-08 run (old `full` config)</summary>

| baseline | pass@1 | tool calls/task | input/output tokens | cost | wall time |
| --- | ---: | ---: | ---: | ---: | ---: |
| `full` (MiniCode) | 20/20 (100%) | 11.2 | 664,332 / 28,954 | $0.0852 | 585.9s |
| `bare` (model only) | 0/20 (0%) | 0.0 | 1,323 / 10,334 | $0.0117 | 240.1s |

The `full` row above predates the baseline matrix and used the old `full` configuration without checkpointing. The current `full` alias maps to `minicode-yolo`, which enables checkpointing.

</details>

This is a **smoke suite**, not a general coding benchmark. The tasks are small
and selected by the same repository; use the numbers for regression tracking,
not as a claim about arbitrary repositories. Verification isolation is
convention-level: it prevents config-based bypass, but it is not an adversarial
sandbox against a malicious agent.

### Held-out suite results

The independent 20-task held-out suite (`11` Python, `9` JavaScript) was run on
`minicode-yolo`, `minicode-ask`, `minicode-no-subagents`, and native
`deepagents-default`. Full pass rates, tokens, cost, failure analysis, and
limitations are in
[`docs/heldout-results-2026-11-18.md`](docs/heldout-results-2026-11-18.md).
The real `psf/requests` Link-header task is written up separately in
[`docs/case-study-requests.md`](docs/case-study-requests.md).

| baseline | passed / task runs | pass@1 | pass@k | cost | wall time |
| --- | ---: | ---: | ---: | ---: | ---: |
| `minicode-yolo` | 40/40 | 100.0% | 100.0% | $0.0488 | 1061.8s |
| `minicode-ask` | 20/20 | 100.0% | n/a | $0.0267 | 889.5s |
| `minicode-no-subagents` | 20/20 | 100.0% | n/a | $0.0261 | 923.4s |
| `deepagents-default` | 14/20 | 70.0% | n/a | $0.0409 | 1610.8s |

`minicode-yolo` used two attempts per task; the other three baselines used one, so their pass@k is `n/a`. Raw JSON and logs are release assets in [`heldout-results-2026-11-18`](https://github.com/Ashitaka-Laputa-IV/MiniCode/releases/tag/heldout-results-2026-11-18).

Task definitions live in `evals/tasks/`, suites in `evals/suites/` (`smoke`,
`heldout`, `security`, `recovery`), and the runner in `src/minicode/evals/`. See
[`evals/README.md`](evals/README.md) for the task format.

## Development

Run the same checks locally that PR CI runs:

```bash
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -q --cov=minicode --cov-report=term-missing
```

Format changed files with `uv run ruff format .`. Coverage must stay at or above
70%; the floor is configured in `pyproject.toml` and should be raised as
coverage improves. New code should come with tests rather than relying on the
floor.

Live tests call a real model and are excluded from the default run:

```bash
uv run pytest -m live -q
```

They require `DEEPSEEK_API_KEY`, currently support DeepSeek models only, and
fail when the key or model is missing. They are never part of PR CI. Use the
**Live tests** workflow in the Actions tab for a manual run.

PR CI runs unit tests and static checks only and never calls a model. Live evals
are manual: use the **Live eval** workflow in the Actions tab (it requires a
`DEEPSEEK_API_KEY` repository secret) or run the commands above locally. See
[`evals/README.md`](evals/README.md) for details and cost notes.

## Permissions

MiniCode defaults to `ask` mode. Tool calls are gated before execution:

- `read-only`: file writes/deletes and non-safe shell commands are denied.
- `ask` (default): file writes/deletes and risky shell commands require
  approval; safe read-only commands run directly. Without a TTY, gated actions
  are rejected instead of blocking.
- `yolo`: skips approvals, but common catastrophic commands on the hard
  deny-list are still blocked.

```bash
uv run minicode --permission-mode read-only "review this change"
uv run minicode --permission-mode yolo "fix the tests"
uv run minicode --shell-allow-list "git status,uv run pytest" "check the tests"
```

`MINICODE_PERMISSION_MODE` and `MINICODE_SHELL_ALLOW_LIST` provide defaults
from the shell environment; the `.env` loader intentionally applies only the
model and provider keys. `--shell-allow-list` also accepts `recommended` or
`all`.

For the full decision order, HITL behavior, and a checklist for adding tools,
see [`docs/permissions.md`](docs/permissions.md).

## Safety

The agent uses `PolicyShellBackend`, which wraps `LocalShellBackend`: it can
read and write files and run shell commands with your user permissions. Permission modes and the hard deny-list are
guardrails, **not a sandbox**; a determined command can still reach the host.
Use the agent only in workspaces you trust, and use a container or VM for
untrusted code.

Shell commands receive a filtered environment: common OS/PATH/temp variables
plus Python and uv paths. Provider API keys are not inherited by the agent's
shell commands.

See [`SECURITY.md`](SECURITY.md) for the threat model, known limitations, and
reporting process.

## Project tooling

- MCP servers: `docs-langchain`, `reference-langchain` (see `opencode.json` for OpenCode, `.github/mcp.json` for GitHub Copilot CLI and the Copilot app)
- Project skill: `caveman` under `.agents/skills/` (see `AGENTS.md`)

## License

[MIT](LICENSE)
