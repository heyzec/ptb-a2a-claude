"""Progress events that AgentClient.progress() yields to AgentReplier."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Started:
    """First event from the server; server has accepted the message."""


@dataclass(frozen=True)
class ContextAssigned:
    """When the server assigns a contextId."""

    context_id: str


@dataclass(frozen=True)
class Step:
    """A tool step from the tool-progress extension."""

    payload: dict[str, Any]


@dataclass(frozen=True)
class Line:
    """Plain progress text from a status update that doesn't carry the extension."""

    text: str


@dataclass(frozen=True)
class Answer:
    """The final answer text, always the last item from progress()."""

    text: str


AgentEvent = Started | ContextAssigned | Step | Line | Answer
