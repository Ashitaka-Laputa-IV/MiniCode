import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver

from minicode.agent import (
    DEFAULT_CHECKPOINT_DB,
    DEFAULT_MODEL,
    OPENCODE_GO_BASE_URL,
    build_agent,
    mode_hint,
    resolve_chat_model,
    resolve_db_path,
    resolve_model,
    resolve_root,
    shell_env,
    shell_hint,
)
from minicode.middleware import NoSubagentsMiddleware
from minicode.policy import PermissionMode


def test_resolve_model_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MINICODE_MODEL", raising=False)
    assert resolve_model() == DEFAULT_MODEL


def test_resolve_model_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINICODE_MODEL", "deepseek:deepseek-reasoner")
    assert resolve_model() == "deepseek:deepseek-reasoner"


def test_resolve_model_explicit_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINICODE_MODEL", "deepseek:deepseek-reasoner")
    assert resolve_model("openai:gpt-5.5") == "openai:gpt-5.5"


def test_resolve_model_empty_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MINICODE_MODEL", raising=False)
    assert resolve_model("") == DEFAULT_MODEL


def test_resolve_model_env_empty_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINICODE_MODEL", "")
    assert resolve_model() == DEFAULT_MODEL


def test_resolve_model_whitespace_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINICODE_MODEL", "   ")
    assert resolve_model() == DEFAULT_MODEL
    assert resolve_model("   ") == DEFAULT_MODEL


def test_resolve_model_opencode_go(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-test-key")
    monkeypatch.setenv("OPENCODE_GO_SESSION", "session-123")

    model = resolve_chat_model("opencode-go:deepseek-v4.1-flash")

    assert isinstance(model, ChatOpenAI)
    assert model.model_name == "deepseek-v4.1-flash"
    assert model.openai_api_base == OPENCODE_GO_BASE_URL
    assert model.default_headers == {
        "x-opencode-session": "session-123",
        "User-Agent": "minicode/0.1.0",
    }
    assert model.stream_usage is True


def test_resolve_model_opencode_go_generates_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-test-key")
    monkeypatch.delenv("OPENCODE_GO_SESSION", raising=False)

    model = resolve_chat_model("opencode-go:deepseek-v4.1-flash")

    assert isinstance(model, ChatOpenAI)
    assert model.default_headers is not None
    assert model.default_headers["x-opencode-session"].startswith("minicode-")


def test_resolve_model_opencode_go_requires_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENCODE_GO_API_KEY", raising=False)

    with pytest.raises(ValueError, match="OPENCODE_GO_API_KEY"):
        resolve_chat_model("opencode-go:deepseek-v4.1-flash")


def test_resolve_model_opencode_go_requires_model_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-test-key")

    with pytest.raises(ValueError, match="model id"):
        resolve_chat_model("opencode-go:")


def test_resolve_root_missing(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(ValueError, match="not a directory"):
        resolve_root(missing)


def test_build_agent_rejects_missing_root(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(ValueError, match="not a directory"):
        build_agent(root=missing)


def test_build_agent_checkpointer_is_optional(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("minicode.agent.create_deep_agent", fake_create)

    build_agent(root=tmp_path, permission_mode="yolo")
    assert captured["checkpointer"] is None

    build_agent(root=tmp_path, checkpoint=True)
    checkpointer = captured["checkpointer"]
    assert isinstance(checkpointer, SqliteSaver)
    assert (tmp_path / DEFAULT_CHECKPOINT_DB).exists()
    checkpointer.conn.close()


def test_build_agent_can_disable_subagents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("minicode.agent.create_deep_agent", fake_create)

    build_agent(root=tmp_path, permission_mode="yolo", subagents=False)
    middleware = captured["middleware"]
    assert len(middleware) == 1
    assert isinstance(middleware[0], NoSubagentsMiddleware)

    build_agent(root=tmp_path, permission_mode="yolo")
    assert captured["middleware"] == []


def test_build_agent_no_subagents_removes_task_tool_and_rejects_calls(
    tmp_path: Path,
) -> None:
    seen_tools: list[str] = []

    class TaskModel(BaseChatModel):
        calls: int = 0

        @property
        def _llm_type(self) -> str:
            return "task-model"

        def bind_tools(self, tools: Any, **kwargs: Any) -> "TaskModel":
            seen_tools.extend(
                tool["name"] if isinstance(tool, dict) else getattr(tool, "name", "")
                for tool in tools
            )
            return self

        def _generate(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            self.calls += 1
            if self.calls == 1:
                message = AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "task",
                            "args": {"description": "inspect"},
                            "id": "call-task",
                        }
                    ],
                )
            else:
                message = AIMessage(content="done")
            return ChatResult(generations=[ChatGeneration(message=message)])

    agent = build_agent(
        model=TaskModel(),
        root=tmp_path,
        permission_mode="yolo",
        subagents=False,
    )
    result = agent.invoke({"messages": [{"role": "user", "content": "inspect"}]})

    assert "task" not in seen_tools
    tool_messages = [message for message in result["messages"] if isinstance(message, ToolMessage)]
    assert tool_messages
    assert tool_messages[-1].name == "task"
    assert tool_messages[-1].status == "error"
    assert "subagents are disabled" in str(tool_messages[-1].content)
    assert result["messages"][-1].content == "done"


def test_build_agent_read_only_has_no_hitl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("minicode.agent.create_deep_agent", fake_create)

    build_agent(root=tmp_path, permission_mode="read-only")

    assert captured["interrupt_on"] is None
    assert captured["checkpointer"] is None


def test_build_agent_ask_enables_hitl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("minicode.agent.create_deep_agent", fake_create)

    build_agent(root=tmp_path, permission_mode="ask", shell_allow_list="git status")

    interrupt_on = captured["interrupt_on"]
    assert {"write_file", "edit_file", "delete", "execute"} <= set(interrupt_on)
    interrupt = interrupt_on["execute"]
    assert interrupt["allowed_decisions"] == ["approve", "reject"]
    assert isinstance(captured["checkpointer"], InMemorySaver)

    when = interrupt["when"]
    assert when(SimpleNamespace(tool_call={"args": {"command": "echo hi"}})) is True
    assert when(SimpleNamespace(tool_call={"args": {"command": "git status"}})) is False


def test_build_agent_yolo_has_no_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("minicode.agent.create_deep_agent", fake_create)

    build_agent(root=tmp_path, permission_mode="yolo")

    assert captured["interrupt_on"] is None
    assert captured["checkpointer"] is None


def test_build_agent_closes_checkpointer_when_create_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeConn:
        closed = False

        def close(self) -> None:
            self.closed = True

    class FakeSaver:
        conn = FakeConn()

    saver = FakeSaver()

    def fake_build_checkpointer(root, db_path=None):
        return saver

    def fake_create(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("minicode.agent.build_checkpointer", fake_build_checkpointer)
    monkeypatch.setattr("minicode.agent.create_deep_agent", fake_create)

    with pytest.raises(RuntimeError, match="boom"):
        build_agent(root=tmp_path, checkpoint=True)

    assert saver.conn.closed


def test_resolve_db_path_default(tmp_path: Path) -> None:
    assert resolve_db_path(tmp_path) == tmp_path / DEFAULT_CHECKPOINT_DB


def test_resolve_db_path_relative_to_root(tmp_path: Path) -> None:
    assert resolve_db_path(tmp_path, "state/agent.sqlite") == (tmp_path / "state/agent.sqlite")


def test_resolve_db_path_absolute(tmp_path: Path) -> None:
    db = tmp_path / "custom.sqlite"
    assert resolve_db_path(tmp_path / "workspace", db) == db


def test_resolve_db_path_rejects_memory(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=":memory:"):
        resolve_db_path(tmp_path, ":memory:")


def test_resolve_root_directory(tmp_path: Path) -> None:
    assert resolve_root(tmp_path) == tmp_path.resolve()


def test_shell_env_excludes_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")
    monkeypatch.setenv("PATH", "bin")
    env = shell_env()
    assert "DEEPSEEK_API_KEY" not in env
    assert any(key.upper() == "PATH" for key in env)


def test_shell_hint_matches_platform() -> None:
    hint = shell_hint()
    if os.name == "nt":
        assert "cmd.exe" in hint
    else:
        assert "POSIX" in hint


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (PermissionMode.READ_ONLY, ("read-only", "Do not modify files", "denied")),
        (PermissionMode.ASK, ("ask", "allow-list", "hard deny-list", "rejected")),
        (PermissionMode.YOLO, ("yolo", "deny-list", "explicitly asks")),
    ],
)
def test_mode_hint_matches_mode(mode: PermissionMode, expected: tuple[str, ...]) -> None:
    hint = mode_hint(mode)
    for text in expected:
        assert text in hint


def test_mode_hint_read_only_does_not_request_changes() -> None:
    hint = mode_hint(PermissionMode.READ_ONLY)
    assert "Make focused changes" not in hint
    assert "Run the project's tests" not in hint


def test_mode_hint_unknown_mode_is_conservative(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(PermissionMode, "parse", staticmethod(lambda value: object()))
    hint = mode_hint("plan")
    assert "not recognized" in hint
    assert "Do not modify files" in hint


def test_build_agent_passes_trace_sink_to_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    class FakeBackend:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("minicode.agent.PolicyShellBackend", FakeBackend)
    monkeypatch.setattr("minicode.agent.create_deep_agent", lambda **kwargs: object())

    def sink(event: str, data: dict) -> None:
        return None

    build_agent(root=tmp_path, permission_mode="yolo", trace_sink=sink)

    assert captured["trace_sink"] is sink


@pytest.mark.parametrize("mode", list(PermissionMode))
def test_build_agent_prompt_matches_permission_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: PermissionMode
) -> None:
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("minicode.agent.create_deep_agent", fake_create)
    build_agent(root=tmp_path, permission_mode=mode)

    prompt = captured["system_prompt"]
    assert mode_hint(mode) in prompt
    assert "{guidance}" not in prompt
    assert "run without confirmation" not in prompt


def test_build_agent_loads_project_agents_and_skills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("minicode.agent.create_deep_agent", fake_create)
    (tmp_path / ".agents" / "skills" / "demo").mkdir(parents=True)
    agents = tmp_path / ".agents" / "agents"
    agents.mkdir(parents=True)
    (agents / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Review changes\n---\nReview only.\n",
        encoding="utf-8",
    )

    build_agent(root=tmp_path, permission_mode="yolo")

    assert captured["skills"] == ["/.agents/skills/"]
    assert captured["subagents"] == [
        {
            "name": "reviewer",
            "description": "Review changes",
            "system_prompt": "Review only.",
            "skills": ["/.agents/skills/"],
        }
    ]


def test_build_agent_can_disable_project_agents_and_skills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("minicode.agent.create_deep_agent", fake_create)
    (tmp_path / ".agents" / "skills" / "demo").mkdir(parents=True)
    agents = tmp_path / ".agents" / "agents"
    agents.mkdir(parents=True)
    (agents / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Review changes\n---\n",
        encoding="utf-8",
    )

    build_agent(root=tmp_path, permission_mode="yolo", load_agents=False, load_skills=False)

    assert captured["skills"] is None
    assert captured["subagents"] is None


def test_build_agent_no_subagents_skips_custom_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("minicode.agent.create_deep_agent", fake_create)
    agents = tmp_path / ".agents" / "agents"
    agents.mkdir(parents=True)
    (agents / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Review changes\n---\n",
        encoding="utf-8",
    )

    build_agent(root=tmp_path, permission_mode="yolo", subagents=False)

    assert captured["subagents"] is None
    assert isinstance(captured["middleware"][0], NoSubagentsMiddleware)


def test_build_agent_resolves_custom_agent_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("minicode.agent.create_deep_agent", fake_create)
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-test-key")
    agents = tmp_path / ".agents" / "agents"
    agents.mkdir(parents=True)
    (agents / "reviewer.md").write_text(
        "---\n"
        "name: reviewer\n"
        "description: Review changes\n"
        "model: opencode-go:deepseek-v4.1-flash\n"
        "---\n",
        encoding="utf-8",
    )

    build_agent(root=tmp_path, permission_mode="yolo")

    [spec] = captured["subagents"]
    assert isinstance(spec["model"], ChatOpenAI)
    assert spec["model"].model_name == "deepseek-v4.1-flash"


def test_build_agent_loads_project_skill_into_prompt(tmp_path: Path) -> None:
    skill = tmp_path / ".agents" / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo skill for integration tests.\n---\nUse the demo.\n",
        encoding="utf-8",
    )

    class PromptModel(BaseChatModel):
        seen: list[list[BaseMessage]] = []

        @property
        def _llm_type(self) -> str:
            return "prompt-model"

        def bind_tools(self, tools: Any, **kwargs: Any) -> "PromptModel":
            return self

        def _generate(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            self.seen.append(messages)
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="done"))])

    model = PromptModel()
    agent = build_agent(model=model, root=tmp_path, permission_mode="yolo")

    result = agent.invoke({"messages": [{"role": "user", "content": "hi"}]})

    assert result["messages"][-1].content == "done"
    system = next(message for message in model.seen[0] if message.type == "system")
    assert "Demo skill for integration tests." in str(system.content)


def test_custom_subagent_is_callable_through_task_tool(tmp_path: Path) -> None:
    agents = tmp_path / ".agents" / "agents"
    agents.mkdir(parents=True)
    (agents / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Review changes\n---\nReturn a short review.\n",
        encoding="utf-8",
    )

    class TaskModel(BaseChatModel):
        calls: int = 0

        @property
        def _llm_type(self) -> str:
            return "custom-task-model"

        def bind_tools(self, tools: Any, **kwargs: Any) -> "TaskModel":
            return self

        def _generate(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            self.calls += 1
            if self.calls == 1:
                message = AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "task",
                            "args": {"description": "review this", "subagent_type": "reviewer"},
                            "id": "call-reviewer",
                        }
                    ],
                )
            elif self.calls == 2:
                message = AIMessage(content="review done")
            else:
                message = AIMessage(content="done")
            return ChatResult(generations=[ChatGeneration(message=message)])

    agent = build_agent(model=TaskModel(), root=tmp_path, permission_mode="yolo")
    result = agent.invoke({"messages": [{"role": "user", "content": "review"}]})

    tool_messages = [message for message in result["messages"] if isinstance(message, ToolMessage)]
    assert any("review done" in str(message.content) for message in tool_messages)
    assert result["messages"][-1].content == "done"
