"""Project defaults for CLI commands, read from the working directory only."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from toolism.errors import ToolismError

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


class Level(str, Enum):
    safe = "safe"
    annotations = "annotations"


@dataclass(frozen=True)
class Config:
    level: Level = Level.safe
    enable: list[str] | None = None
    disable: list[str] | None = None
    option: list[str] | None = None
    tokenizer: str | None = None


def read_config() -> Config:
    """Treat a missing file or table as empty. Never search parents or input paths."""
    path = Path("pyproject.toml")
    try:
        with path.open("rb") as stream:
            project = tomllib.load(stream)
    except FileNotFoundError:
        return Config()
    except (OSError, ValueError, RecursionError) as exc:
        raise ToolismError(f"cannot read {path}: {exc}") from None

    tool = project.get("tool")
    if not isinstance(tool, dict) or "toolism" not in tool:
        return Config()
    settings = tool["toolism"]
    where = f"{path} [tool.toolism]"
    if not isinstance(settings, dict):
        raise ToolismError(f"{where} must be a table")
    for name, value in settings.items():
        if name == "level":
            try:
                settings[name] = Level(value)
            except ValueError:
                raise ToolismError(f"{where}: level must be 'safe' or 'annotations'") from None
        elif name == "tokenizer":
            if not isinstance(value, str) or not value.strip():
                raise ToolismError(f"{where}: tokenizer must be a non-empty string")
        elif name in ("enable", "disable", "option"):
            if not isinstance(value, list) or not all(
                isinstance(item, str) and item.strip() for item in value
            ):
                raise ToolismError(f"{where}: {name} must be an array of non-empty strings")
        else:
            raise ToolismError(f"{where}: unknown key {name!r}")
    return Config(**settings)
