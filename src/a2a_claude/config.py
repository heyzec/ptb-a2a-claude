"""Settings for running Claude."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ClaudeConfig:
    system_prompt: str | None = None
    project_dir: Path | None = None
    max_turns: int = 10
    max_budget_usd: float = 0.5
    cli_path: str | None = None
