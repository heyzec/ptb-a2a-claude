"""Definitive source of tool access for Claude runs."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    HookMatcher,
    McpServerConfig,
    PermissionResultAllow,
    SdkMcpTool,
    create_sdk_mcp_server,
)


class BuiltinTool(StrEnum):
    """Claude Code built-in tool names."""

    # QUESTION = "AskUserQuestion"  # off: Telegram bot cannot answer for now
    # Files
    READ = "Read"
    WRITE = "Write"
    EDIT = "Edit"
    # Search
    GLOB = "Glob"
    GREP = "Grep"
    # Shell
    BASH = "Bash"
    # Web
    WEB_FETCH = "WebFetch"
    WEB_SEARCH = "WebSearch"


@dataclass(frozen=True)
class ToolConfig:
    """Configures what tools (e.g. built-ins, MCPs) a run may use."""

    builtins: list[BuiltinTool] = field(default_factory=list)
    mcp_config: Path | None = None
    local_tools: dict[str, list[SdkMcpTool[Any]]] = field(default_factory=dict)


class ToolBuilder:
    """Single source of truth for the tool options."""

    # Note: Each ClaudeRunner creates this class once.

    @classmethod
    def from_config(cls, tool_config: ToolConfig | None = None) -> ToolBuilder:
        tool_config = tool_config or ToolConfig()
        return cls(
            tool_config.builtins, tool_config.mcp_config, tool_config.local_tools
        )

    def __init__(
        self,
        selected_tools: list[BuiltinTool],
        mcp_config: Path | None = None,
        local_tools: dict[str, list[SdkMcpTool[Any]]] | None = None,
    ) -> None:
        # Runtime check enums are valid
        self._selected_tools: list[BuiltinTool] = [
            BuiltinTool(tool) for tool in selected_tools
        ]
        # File should follow the semi-standardised `mcpServers` format
        self._mcp_config: Path | None = mcp_config
        # In-process servers, built once from the caller's groups
        self._in_process: dict[str, McpServerConfig] = {
            **{
                name: create_sdk_mcp_server(name=name, tools=tools)
                for name, tools in (local_tools or {}).items()
            },
        }

    def build_tools(self) -> list[str]:
        """The built-in tools this run may use, by their Claude Code names."""
        return [tool.value for tool in self._selected_tools]

    def build_mcp_servers(self) -> dict[str, McpServerConfig]:
        """All servers for a run: the in-process ones, then those in the config file's "mcpServers" map."""
        # The config file is read per message, so edits apply without a restart
        remote = (
            {}
            if self._mcp_config is None
            else json.loads(self._mcp_config.read_text())["mcpServers"]
        )
        duplicates = self._in_process.keys() & remote.keys()
        if duplicates:
            raise ValueError(f"MCP server names defined twice: {sorted(duplicates)}")
        return {**self._in_process, **remote}

    # ================================================================================
    # See https://code.claude.com/docs/en/agent-sdk/permissions on ordering
    # ================================================================================

    def build_pre_tool_use_hook_guard(self) -> HookMatcher:
        """1. PreToolUse can deny or pass on."""
        prefixes = tuple(f"mcp__{name}__" for name in self.build_mcp_servers())
        builtins = set(self.build_tools())

        async def deny_unlisted_tools(
            input_data: Any,
            _tool_use_id: str | None,
            _context: Any,
        ) -> dict[str, Any]:
            name = input_data.get("tool_name", "")
            if name in builtins or name.startswith(prefixes):
                return {}
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "This tool is not enabled for this agent.",
                }
            }

        return HookMatcher(hooks=[deny_unlisted_tools])

    def build_disallowed_tools(self) -> list[str]:
        """2. If tool is pre-denied, deny."""
        return []

    def build_allowed_tools(self) -> list[str]:
        """3. If tool is pre-allowed, allow."""
        return []

    def build_can_use_tool(
        self,
    ) -> Callable[[str, dict[str, Any], Any], Awaitable[PermissionResultAllow]]:
        """4. Otherwise, this function decides."""

        async def allow_all_tools(
            tool_name: str, tool_input: dict[str, Any], _context: Any
        ) -> PermissionResultAllow:
            return PermissionResultAllow()

        return allow_all_tools
