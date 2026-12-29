"""Definitive source of tool access for Claude runs."""

from __future__ import annotations

import json
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from fnmatch import fnmatchcase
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


def _expand(value: Any) -> Any:
    """Expand $VARS with recursion."""
    if isinstance(value, str):
        return os.path.expandvars(value)
    if isinstance(value, list):
        return [_expand(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item) for key, item in value.items()}
    return value


@dataclass(frozen=True)
class ToolConfig:
    """Configures what tools (e.g. built-ins, MCPs) a run may use."""

    builtins: list[BuiltinTool] = field(default_factory=list)
    mcp_servers: dict[str, McpServerConfig] = field(default_factory=dict)
    local_tools: dict[str, list[SdkMcpTool[Any]]] = field(default_factory=dict)
    # Tools beyond the configured servers, by full name or glob, e.g. "mcp__claude_ai_Gmail__*".
    # These come from sources that non-strict MCP config loads, such as claude.ai connectors.
    allowed_extra_tools: list[str] = field(default_factory=list)

    @staticmethod
    def mcps_from(path: Path | str) -> dict[str, McpServerConfig]:
        """Read the `mcpServers` map from a JSON file, expanding $VARS in its values.
        File should follow the semi-standardised `mcpServers` format."""
        return _expand(json.loads(Path(path).read_text())["mcpServers"])


class ToolBuilder:
    """Single source of truth for the tool options."""

    # Note: Each ClaudeRunner creates this class once.

    @classmethod
    def from_config(cls, tool_config: ToolConfig | None = None) -> ToolBuilder:
        tool_config = tool_config or ToolConfig()
        return cls(
            tool_config.builtins,
            tool_config.mcp_servers,
            tool_config.local_tools,
            tool_config.allowed_extra_tools,
        )

    def __init__(
        self,
        selected_tools: list[BuiltinTool],
        mcp_servers: dict[str, McpServerConfig] | None = None,
        local_tools: dict[str, list[SdkMcpTool[Any]]] | None = None,
        allowed_extra_tools: list[str] | None = None,
    ) -> None:
        # Runtime check enums are valid
        self._selected_tools: list[BuiltinTool] = [
            BuiltinTool(tool) for tool in selected_tools
        ]
        # Extra tools allowed, on top of the built-ins and configured servers
        self._allowed_extra_tools: list[str] = list(allowed_extra_tools or [])
        # External servers, as given by the caller
        self._mcp_servers: dict[str, McpServerConfig] = dict(mcp_servers or {})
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

    def build_strict_mcp_config(self) -> bool:
        # Strict unless extra tools are allowed.
        return not self._allowed_extra_tools

    def build_mcp_servers(self) -> dict[str, McpServerConfig]:
        """All servers for a run: the in-process ones, then the inline ones."""
        duplicates = self._in_process.keys() & self._mcp_servers.keys()
        if duplicates:
            raise ValueError(f"MCP server names defined twice: {sorted(duplicates)}")
        return {**self._in_process, **self._mcp_servers}

    # ================================================================================
    # See https://code.claude.com/docs/en/agent-sdk/permissions on ordering
    # ================================================================================

    def build_pre_tool_use_hook_guard(self) -> HookMatcher:
        """1. PreToolUse can deny or pass on."""
        prefixes = tuple(f"mcp__{name}__" for name in self.build_mcp_servers())
        builtins = set(self.build_tools())
        allowed_extra_tools = self._allowed_extra_tools

        async def deny_unlisted_tools(
            input_data: Any,
            _tool_use_id: str | None,
            _context: Any,
        ) -> dict[str, Any]:
            name = input_data.get("tool_name", "")
            if name in builtins or name.startswith(prefixes):
                return {}
            if any(fnmatchcase(name, pattern) for pattern in allowed_extra_tools):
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
