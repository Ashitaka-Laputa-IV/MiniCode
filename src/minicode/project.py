"""Discover project-level subagents and skills.

MiniCode follows the ``.agents`` directory convention:

- ``.agents/skills/`` contains one directory per skill, each with a ``SKILL.md``.
- ``.agents/agents/`` contains Markdown files describing custom subagents.

Both features are optional. Missing directories mean no extra middleware.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path, PurePosixPath
from typing import Any

import yaml
from deepagents import SubAgent

logger = logging.getLogger(__name__)

AGENTS_DIR = Path(".agents") / "agents"
SKILLS_DIR = Path(".agents") / "skills"

_FRONTMATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_NAME = re.compile(r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")


def discover_skill_sources(root: Path) -> list[str]:
    """Return backend paths for project skill directories that exist."""
    path = root / SKILLS_DIR
    if not path.is_dir():
        return []
    return [f"/{SKILLS_DIR.as_posix().lstrip('/')}/"]


def load_project_subagents(root: Path) -> list[SubAgent]:
    """Load custom subagent specs from ``.agents/agents/**/*.md``.

    Invalid files are logged and skipped so one malformed agent does not make
    the whole workspace unusable. When two files declare the same name, the
    first one wins and the later file is skipped.
    """
    directory = root / AGENTS_DIR
    if not directory.is_dir():
        return []

    agents: dict[str, SubAgent] = {}
    for path in sorted(directory.rglob("*.md")):
        if not path.is_file():
            continue
        spec = _load_subagent(path)
        if spec is None:
            continue
        name = spec["name"]
        if name in agents:
            logger.warning("Skipping %s: duplicate subagent name %r", path, name)
            continue
        agents[name] = spec
    return list(agents.values())


def _load_subagent(path: Path) -> SubAgent | None:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        logger.warning("Skipping %s: cannot read file: %s", path, exc)
        return None

    match = _FRONTMATTER.match(text)
    if match is None:
        logger.warning("Skipping %s: missing YAML frontmatter", path)
        return None

    try:
        metadata = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        logger.warning("Skipping %s: invalid YAML frontmatter: %s", path, exc)
        return None
    if not isinstance(metadata, dict):
        logger.warning("Skipping %s: frontmatter is not a mapping", path)
        return None

    name = str(metadata.get("name", "")).strip()
    description = str(metadata.get("description", "")).strip()
    if not name or not description:
        logger.warning("Skipping %s: 'name' and 'description' are required", path)
        return None
    if not _NAME.match(name):
        logger.warning(
            "Skipping %s: name %r must be lowercase alphanumeric with single hyphens or underscores",
            path,
            name,
        )
        return None

    spec: SubAgent = {"name": name, "description": description}
    body = text[match.end() :].strip()
    if body:
        spec["system_prompt"] = body

    model = metadata.get("model")
    if isinstance(model, str) and model.strip():
        spec["model"] = model.strip()
    elif model is not None:
        logger.warning("Ignoring 'model' in %s: expected a string", path)

    skills = _parse_skills(metadata.get("skills"), path)
    if skills is not None:
        spec["skills"] = skills

    return spec


def _parse_skills(raw: Any, path: Path) -> list[str] | None:
    """Parse the optional ``skills`` frontmatter field into backend paths."""
    if raw is None:
        return None
    if isinstance(raw, str):
        values = [part for part in re.split(r"[\s,]+", raw.strip()) if part]
    elif isinstance(raw, list):
        values = [str(part).strip() for part in raw if str(part).strip()]
    else:
        logger.warning("Ignoring 'skills' in %s: expected a string or list", path)
        return None

    normalized: list[str] = []
    for value in values:
        skill_path = _backend_path(value)
        if skill_path is None:
            logger.warning(
                "Ignoring skill path %r in %s: must stay inside the workspace", value, path
            )
            continue
        if skill_path not in normalized:
            normalized.append(skill_path)
    return normalized


def _backend_path(value: str) -> str | None:
    """Normalize a workspace-relative path to a backend path."""
    text = value.strip().replace("\\", "/")
    if not text:
        return None
    path = PurePosixPath(text)
    if any(part == ".." for part in path.parts):
        return None
    if path.is_absolute():
        return path.as_posix()
    return f"/{path.as_posix()}"
