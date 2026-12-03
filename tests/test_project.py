from __future__ import annotations

from pathlib import Path

from minicode.project import discover_skill_sources, load_project_subagents


def test_discover_skill_sources_without_directory(tmp_path: Path) -> None:
    assert discover_skill_sources(tmp_path) == []


def test_discover_skill_sources_returns_backend_path(tmp_path: Path) -> None:
    (tmp_path / ".agents" / "skills" / "caveman").mkdir(parents=True)

    assert discover_skill_sources(tmp_path) == ["/.agents/skills/"]


def test_load_project_subagents_without_directory(tmp_path: Path) -> None:
    assert load_project_subagents(tmp_path) == []


def test_load_project_subagents_parses_frontmatter(tmp_path: Path) -> None:
    directory = tmp_path / ".agents" / "agents"
    directory.mkdir(parents=True)
    (directory / "reviewer.md").write_text(
        """---
name: reviewer
description: Review a change for correctness.
model: deepseek:deepseek-reasoner
skills: .agents/skills, .minicode/skills
---

You review changes. Report findings only.
""",
        encoding="utf-8",
    )

    assert load_project_subagents(tmp_path) == [
        {
            "name": "reviewer",
            "description": "Review a change for correctness.",
            "model": "deepseek:deepseek-reasoner",
            "skills": ["/.agents/skills", "/.minicode/skills"],
            "system_prompt": "You review changes. Report findings only.",
        }
    ]


def test_load_project_subagents_accepts_skill_list(tmp_path: Path) -> None:
    directory = tmp_path / ".agents" / "agents"
    directory.mkdir(parents=True)
    (directory / "researcher.md").write_text(
        """---
name: researcher
description: Research a topic.
skills:
  - .agents/skills
  - .agents/skills
---

Research carefully.
""",
        encoding="utf-8",
    )

    [spec] = load_project_subagents(tmp_path)
    assert spec["skills"] == ["/.agents/skills"]


def test_load_project_subagents_skips_invalid_files(tmp_path: Path) -> None:
    directory = tmp_path / ".agents" / "agents"
    directory.mkdir(parents=True)
    (directory / "no-frontmatter.md").write_text("Just text.", encoding="utf-8")
    (directory / "missing-description.md").write_text(
        "---\nname: broken\n---\n",
        encoding="utf-8",
    )
    (directory / "bad-name.md").write_text(
        "---\nname: Not Valid\ndescription: broken\n---\n",
        encoding="utf-8",
    )
    (directory / "valid.md").write_text(
        "---\nname: valid\ndescription: works\n---\n",
        encoding="utf-8",
    )
    (directory / "ignored.txt").write_text("not markdown", encoding="utf-8")

    assert [spec["name"] for spec in load_project_subagents(tmp_path)] == ["valid"]


def test_load_project_subagents_first_duplicate_wins(tmp_path: Path) -> None:
    directory = tmp_path / ".agents" / "agents"
    directory.mkdir(parents=True)
    (directory / "a.md").write_text(
        "---\nname: same\ndescription: first\n---\nFirst",
        encoding="utf-8",
    )
    (directory / "b.md").write_text(
        "---\nname: same\ndescription: second\n---\nSecond",
        encoding="utf-8",
    )

    [spec] = load_project_subagents(tmp_path)
    assert spec["description"] == "first"
    assert spec["system_prompt"] == "First"


def test_load_project_subagents_rejects_escaping_skill_path(tmp_path: Path) -> None:
    directory = tmp_path / ".agents" / "agents"
    directory.mkdir(parents=True)
    (directory / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: review\nskills: ../outside\n---\n",
        encoding="utf-8",
    )

    [spec] = load_project_subagents(tmp_path)
    assert spec["skills"] == []
