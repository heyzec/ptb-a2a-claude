"""Events a Claude turn yields."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Listed in the order they happen.


@dataclass(frozen=True)
class Thinking:
    text: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    id: str
    name: str
    output: str
    is_error: bool


@dataclass(frozen=True)
class Text:
    text: str


@dataclass(frozen=True)
class Done:
    session_id: str
    result: str


Event = Thinking | ToolCall | ToolResult | Text | Done
