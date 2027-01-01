"""Definitive source of tool access for Claude runs."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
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
    SdkPluginConfig,
    create_sdk_mcp_server,
)

logger = logging.getLogger(__name__)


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
    # Skills
    SKILL = "Skill"


def _expand(value: Any) -> Any:
    """Expand $VARS with recursion."""
    if isinstance(value, str):
        return os.path.expandvars(value)
    if isinstance(value, list):
        return [_expand(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item) for key, item in value.items()}
    return value


def _build_skill_bundle(namespace: str, skill_dir: Path) -> Path:
    """Copy one folder's skills into a temporary local plugin named after the namespace."""
    bundle = Path(tempfile.mkdtemp(prefix="ptb-skills-", dir="/tmp"))
    (bundle / ".claude-plugin").mkdir()
    manifest = {"name": namespace, "version": "0.1.0"}
    (bundle / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest))
    for skill in skill_dir.glob("*"):
        if skill.is_dir():
            shutil.copytree(skill, bundle / "skills" / skill.name)
    return bundle


@dataclass(frozen=True)
class ToolConfig:
    """Configures what tools (e.g. built-ins, MCPs) a run may use."""

    builtins: list[BuiltinTool] = field(default_factory=list)
    mcp_servers: dict[str, McpServerConfig] = field(default_factory=dict)
    local_tools: dict[str, list[SdkMcpTool[Any]]] = field(default_factory=dict)
    # Tools beyond the configured servers, by full name or glob, e.g. "mcp__claude_ai_Gmail__*".
    # These come from sources that non-strict MCP config loads, such as claude.ai connectors.
    allowed_extra_tools: list[str] = field(default_factory=list)
    # namespace -> folder: each <name>/SKILL.md in the folder loads as "<namespace>:<name>"
    skill_dirs: dict[str, Path] = field(default_factory=dict)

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
            tool_config.skill_dirs,
        )

    def __init__(
        self,
        selected_tools: list[BuiltinTool],
        mcp_servers: dict[str, McpServerConfig] | None = None,
        local_tools: dict[str, list[SdkMcpTool[Any]]] | None = None,
        allowed_extra_tools: list[str] | None = None,
        skill_dirs: dict[str, Path] | None = None,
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
        # One plugin per namespace, each a temporary copy of its skills; removed in close()
        self._skill_bundles: dict[str, Path] = {
            namespace: _build_skill_bundle(namespace, skill_dir)
            for namespace, skill_dir in (skill_dirs or {}).items()
        }
        # Only these skills are enabled, so the CLI's built-in skills stay hidden
        self._skill_names: list[str] = [
            f"{namespace}:{skill.name}"
            for namespace, bundle in self._skill_bundles.items()
            for skill in sorted((bundle / "skills").glob("*"))
            if skill.is_dir()
        ]

    def build_tools(self) -> list[str]:
        """The built-in tools this run may use, by their Claude Code names."""
        return [tool.value for tool in self._selected_tools]

    def build_plugins(self) -> list[SdkPluginConfig]:
        """One local plugin per skill namespace."""
        return [
            {"type": "local", "path": str(bundle)}
            for bundle in self._skill_bundles.values()
        ]

    def build_skills(self) -> list[str]:
        """The skills to enable, by their namespaced names."""
        return self._skill_names

    def close(self) -> None:
        """Delete the temporary skill plugins."""
        for bundle in self._skill_bundles.values():
            shutil.rmtree(bundle, ignore_errors=True)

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
            logger.debug(
                "pre tool use: %s input=%r", name, input_data.get("tool_input")
            )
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
