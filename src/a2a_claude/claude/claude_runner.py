"""ClaudeRunner: runs Claude turns, either streamed as events or collected into one Turn."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SessionStore,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from ..config import ClaudeConfig
from .events import Done, Event, Text, Thinking, ToolCall, ToolResult
from .tools import ToolBuilder, ToolConfig

logger = logging.getLogger(__name__)

# Claude's answer meaning "send nothing". The executor turns it into an empty artifact.
SILENCE_MARKER = "<silent/>"
SILENCE_INSTRUCTION = f"""When you have nothing to say, for example because the user asked you not to \
reply, answer with exactly {SILENCE_MARKER} and nothing else."""


def _system_prompt(base: str | None) -> str:
    """Configured system prompt from both user and this library."""
    return "\n\n".join(part for part in (base, SILENCE_INSTRUCTION) if part)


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


class ClaudeRunner:
    """Runs turns. Keeps one connected client per conversation, so MCP servers stay up between turns."""

    # Note: Each AgentService creates this class once.

    def __init__(
        self,
        config: ClaudeConfig | None = None,
        session_store: SessionStore | None = None,
        tool_config: ToolConfig | None = None,
    ) -> None:
        self._config = config or ClaudeConfig()
        self._store = session_store
        self._tool_builder = ToolBuilder.from_config(tool_config)
        # session_id -> connected client for that Claude session
        self._clients: dict[str, ClaudeSDKClient] = {}

    def _options(self, session_id: str | None) -> ClaudeAgentOptions:
        config = self._config
        return ClaudeAgentOptions(
            # ========================================
            # Basics
            # ========================================
            cli_path=config.cli_path,
            cwd=config.project_dir or Path.cwd(),
            system_prompt=_system_prompt(config.system_prompt),
            # Empty list skips CLAUDE.md and settings files
            setting_sources=[],
            # effort="high",  # testing
            max_turns=config.max_turns,
            max_budget_usd=config.max_budget_usd,
            session_store=self._store,
            resume=session_id,
            # Ask for summarized thinking text; the default returns empty thinking blocks
            thinking={"type": "adaptive", "display": "summarized"},
            # Emit StreamEvent deltas as they arrive; complete blocks still come as AssistantMessage
            include_partial_messages=True,
            # ========================================
            # Tool exposure
            # ========================================
            # Built-in tools selected for this run; none by default
            tools=self._tool_builder.build_tools(),
            mcp_servers=self._tool_builder.build_mcp_servers(),
            # Only the servers above unless extra tools are allowed
            strict_mcp_config=self._tool_builder.build_strict_mcp_config(),
            # We use plugins to load skills
            plugins=self._tool_builder.build_plugins(),
            # Enable only the skills we bundled (this also allows the Skill tool)
            skills=self._tool_builder.build_skills(),
            # ========================================
            # Tool approvals
            # ========================================
            hooks={"PreToolUse": [self._tool_builder.build_pre_tool_use_hook_guard()]},
            disallowed_tools=self._tool_builder.build_disallowed_tools(),
            allowed_tools=self._tool_builder.build_allowed_tools(),
            can_use_tool=self._tool_builder.build_can_use_tool(),
            # ========================================
            # Extras
            # ========================================
        )

    async def _client_for(self, session_id: str | None) -> ClaudeSDKClient:
        """The cached client for session_id, or a new one that resumes it."""
        client = self._clients.get(session_id) if session_id else None
        if client is None:
            client = ClaudeSDKClient(self._options(session_id))
            await client.connect()
        return client

    async def close(self) -> None:
        """Disconnect every cached client."""
        for client in self._clients.values():
            await client.disconnect()
        self._clients.clear()
        self._tool_builder.close()

    async def stream(
        self, prompt: str, session_id: str | None = None
    ) -> AsyncIterator[Event]:
        """One turn as events, in order: thinking, tool calls, text, then Done."""
        client = await self._client_for(session_id)
        done: Done | None = None
        try:
            async for event in self._turn_events(client, prompt):
                if isinstance(event, Done):
                    done = event
                yield event
        except BaseException:
            # The client may be broken or mid-turn, so drop it; the next turn reconnects.
            await client.disconnect()
            raise
        if done is None:
            await client.disconnect()
        else:
            self._clients[done.session_id] = client

    async def _turn_events(
        self, client: ClaudeSDKClient, prompt: str
    ) -> AsyncIterator[Event]:
        """Send one prompt and yield multiple events from the turn."""
        await client.query(prompt)
        logger.debug("query sent: %d chars", len(prompt))
        pending_tools: dict[str, str] = {}  # tool_use_id -> tool name, to label results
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
            elif isinstance(message, UserMessage) and isinstance(message.content, list):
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
                yield Done(session_id=message.session_id, result=message.result or "")

    async def run(self, prompt: str, session_id: str | None = None) -> Turn:
        """One turn collected into its final text and session ID."""
        done: Done | None = None
        async for event in self.stream(prompt, session_id):
            if isinstance(event, Done):
                done = event
        if done is None:
            raise RuntimeError("Claude returned no result.")
        return Turn(text=done.result, session_id=done.session_id)
