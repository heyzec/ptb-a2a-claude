"""ClaudeRunner: runs Claude turns, either streamed as events or collected into one Turn."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    ResultMessage,
    SessionStore,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    tool,
)

from ..config import ClaudeConfig
from .events import Done, Event, Text, Thinking, ToolCall, ToolResult

logger = logging.getLogger(__name__)


def _summary(message: Any) -> str:
    """A short description of an SDK message, for debug logs."""
    if isinstance(message, AssistantMessage):
        return "blocks=" + ",".join(type(b).__name__ for b in message.content)
    if isinstance(message, ResultMessage):
        return (
            f"subtype={getattr(message, 'subtype', None)} "
            f"turns={getattr(message, 'num_turns', None)} "
            f"error={getattr(message, 'is_error', None)}"
        )
    subtype = getattr(message, "subtype", None)
    if subtype is not None:
        return f"subtype={subtype} data={repr(getattr(message, 'data', None))[:300]}"
    return repr(message)[:200]


def _tool_text(content: Any) -> str:
    """The text of a tool result: a plain string, or the text parts of a list."""
    if isinstance(content, str):
        return content
    return "".join(
        item.get("text", "") for item in content or [] if isinstance(item, dict)
    )


@dataclass(frozen=True)
class Turn:
    text: str
    session_id: str


@tool("get_time", "Return the server's current local time in ISO 8601.", {})
async def get_time(_args: dict[str, Any]) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": datetime.now().isoformat()}]}


TOOLS = create_sdk_mcp_server(name="chat_tools", tools=[get_time])
ALLOWED_TOOLS = ["mcp__chat_tools__get_time"]


async def _deny_unlisted_tools(
    input_data: Any, _tool_use_id: str | None, _context: Any
) -> dict[str, Any]:
    """Refuse any tool call that is not on ALLOWED_TOOLS."""
    if input_data.get("tool_name") in ALLOWED_TOOLS:
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "This tool is not enabled for this agent.",
        }
    }


class ClaudeRunner:
    """Stateless runner (wrt to session)"""

    def __init__(
        self,
        config: ClaudeConfig | None = None,
        session_store: SessionStore | None = None,
    ) -> None:
        self._config = config or ClaudeConfig()
        self._store = session_store

    def _options(self, session_id: str | None) -> ClaudeAgentOptions:
        config = self._config
        return ClaudeAgentOptions(
            cwd=config.project_dir or Path.cwd(),
            system_prompt=config.system_prompt,
            session_store=self._store,
            resume=session_id,
            # Empty list skips CLAUDE.md and settings files
            setting_sources=[],
            # Built-in tools off; only the MCP tools in ALLOWED_TOOLS are usable
            tools=[],
            mcp_servers={"chat_tools": TOOLS},
            allowed_tools=ALLOWED_TOOLS,
            hooks={"PreToolUse": [HookMatcher(hooks=[_deny_unlisted_tools])]},
            # Ask for summarized thinking text; the default returns empty thinking blocks
            thinking={"type": "adaptive", "display": "summarized"},
            # Emit StreamEvent deltas as they arrive; complete blocks still come as AssistantMessage
            include_partial_messages=True,
            # effort="high",  # testing
            max_turns=config.max_turns,
            max_budget_usd=config.max_budget_usd,
            cli_path=config.cli_path,
        )

    async def stream(
        self, prompt: str, session_id: str | None = None
    ) -> AsyncIterator[Event]:
        """One turn as events, in order: thinking, tool calls, text, then Done."""
        async with ClaudeSDKClient(self._options(session_id)) as client:
            await client.query(prompt)
            logger.debug("query sent: %d chars", len(prompt))
            pending_tools: dict[
                str, str
            ] = {}  # tool_use_id -> tool name, to label results
            async for message in client.receive_response():
                log_or_not = {
                    ("SystemMessage", "thinking_tokens"): None,
                    ("StreamEvent"): None,
                    ("RateLimitEvent"): None,  # even when allowed, it will be given
                }
                if not (
                    type(message).__name__ in log_or_not
                    or (
                        hasattr(message, "subtype")
                        and (
                            type(message).__name__,
                            message.subtype,
                        )
                        in log_or_not
                    )
                ):
                    logger.debug(
                        "sdk message: %s %s", type(message).__name__, _summary(message)
                    )

                if isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, ThinkingBlock):
                            # logger.debug(
                            #     "thinking block: %r signature_len=%d",
                            #     block.thinking,
                            #     len(block.signature or ""),
                            # )
                            yield Thinking(block.thinking)
                        elif isinstance(block, ToolUseBlock):
                            pending_tools[block.id] = block.name
                            logger.debug(
                                "tool call: %s id=%s input=%s",
                                block.name,
                                block.id,
                                block.input,
                            )
                            yield ToolCall(block.id, block.name, block.input)
                        elif isinstance(block, TextBlock):
                            logger.debug("text block: %d chars", len(block.text))
                            yield Text(block.text)
                elif isinstance(message, UserMessage) and isinstance(
                    message.content, list
                ):
                    for block in message.content:
                        if isinstance(block, ToolResultBlock):
                            name = pending_tools.pop(block.tool_use_id, "unknown")
                            output = _tool_text(block.content)
                            logger.debug(
                                "tool result: %s id=%s is_error=%s content=%r",
                                name,
                                block.tool_use_id,
                                block.is_error,
                                output,
                            )
                            yield ToolResult(
                                block.tool_use_id, name, output, bool(block.is_error)
                            )
                elif isinstance(message, ResultMessage):
                    if message.is_error:
                        raise RuntimeError(
                            (message.result or message.subtype)
                            or "Claude returned no result."
                        )
                    yield Done(
                        session_id=message.session_id, result=message.result or ""
                    )

    async def run(self, prompt: str, session_id: str | None = None) -> Turn:
        """One turn collected into its final text and session ID."""
        done: Done | None = None
        async for event in self.stream(prompt, session_id):
            if isinstance(event, Done):
                done = event
        if done is None:
            raise RuntimeError("Claude returned no result.")
        return Turn(text=done.result, session_id=done.session_id)
