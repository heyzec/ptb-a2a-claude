from __future__ import annotations

from a2a.helpers.proto_helpers import (
    get_message_text,
    new_task_from_user_message,
    new_text_message,
    new_text_part,
)
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import Role, Task, TaskState
from a2a.utils.errors import UnsupportedOperationError

from extensions.base import JsonObject
from extensions.tool_progress import ToolProgressExtension

from ..claude.claude_runner import SILENCE_MARKER, ClaudeRunner
from ..claude.events import Done, ToolCall, ToolResult
from .context_store import ContextStore


class ClaudeExecutor(AgentExecutor):
    """Our implementation of A2A's AgentExecutor interface.
    Runs one Claude turn per A2A message."""

    # Note: Each AgentService creates this class once.

    def __init__(self, runner: ClaudeRunner, contexts: ContextStore) -> None:
        self._runner = runner
        self._contexts = contexts

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        if context.current_task:
            # client passed a taskId we know about
            task = context.current_task
        else:
            # new task, let's create
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)

        updater = TaskUpdater(event_queue, task.id, task.context_id)
        await updater.start_work()

        try:
            prompt = get_message_text(context.message)
            session_id = await self._contexts.load(task.context_id)
            done: Done | None = None
            async for event in self._runner.stream(prompt, session_id):
                if isinstance(event, ToolCall):
                    payload = ToolProgressExtension.running(
                        event.name, event.id, event.input
                    )
                    await self._send_progress(
                        updater, task, payload, f"Calling {event.name}"
                    )
                elif isinstance(event, ToolResult):
                    payload = ToolProgressExtension.done(
                        event.name, event.id, event.output, event.is_error
                    )
                    await self._send_progress(
                        updater, task, payload, f"{event.name} finished"
                    )
                elif isinstance(event, Done):
                    done = event
            if done is None:
                raise RuntimeError("Claude returned no result.")
        except Exception as exc:
            await updater.failed(message=new_text_message(str(exc)))
            return

        await self._contexts.save(task.context_id, done.session_id)
        # Claude's silence marker goes out as an empty artifact, so the marker never reaches the client
        answer = "" if done.result.strip() == SILENCE_MARKER else done.result
        await updater.add_artifact(
            parts=[new_text_part(answer, media_type="text/plain")], name="result"
        )
        await updater.complete()

    @staticmethod
    async def _send_progress(
        updater: TaskUpdater, task: Task, payload: JsonObject, text: str
    ) -> None:
        """Send one working-status update whose message carries the tool-progress payload."""
        message = new_text_message(
            text, context_id=task.context_id, task_id=task.id, role=Role.ROLE_AGENT
        )
        # TODO: server should check the request's A2A-Extensions header before tagging.
        # The spec says only activated extensions are used; this tags every message regardless.
        ToolProgressExtension.tag(message, payload)
        await updater.update_status(TaskState.TASK_STATE_WORKING, message=message)

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise UnsupportedOperationError(
            message="Cancelling a Claude turn is not supported yet."
        )
