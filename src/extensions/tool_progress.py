from a2a.types.a2a_pb2 import AgentExtension

from .base import DataExtension, JsonObject

MAX_OUTPUT_CHARS = 500


class ToolProgressExtension(DataExtension):
    """Data extension to present tool calls as updates."""

    uri = "urn:ptb-a2a-claude:tool-progress:v1"
    required = False

    def declaration(self) -> AgentExtension:
        return AgentExtension(
            uri=self.uri,
            description="Reports each tool call's start and result as progress updates.",
            required=self.required,
        )

    @staticmethod
    def running(name: str, tool_use_id: str, input: JsonObject) -> JsonObject:
        """The payload when a tool call starts."""
        return {"tool": name, "id": tool_use_id, "status": "running", "input": input}

    @staticmethod
    def done(name: str, tool_use_id: str, output: str, is_error: bool) -> JsonObject:
        """The payload when a tool call finishes."""
        return {
            "tool": name,
            "id": tool_use_id,
            "status": "done",
            "output": ToolProgressExtension._cap(output),
            "is_error": is_error,
        }

    @staticmethod
    def _cap(text: str) -> str:
        if len(text) <= MAX_OUTPUT_CHARS:
            return text
        return (
            text[:MAX_OUTPUT_CHARS] + f"… [{len(text) - MAX_OUTPUT_CHARS} more chars]"
        )
