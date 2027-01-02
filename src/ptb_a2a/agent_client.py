"""A2A client for ptb_a2a: a thin wrapper over the SDK client."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

import httpx
from a2a.client import Client, ClientConfig, create_client
from a2a.helpers.proto_helpers import new_text_message
from a2a.types import (
    Role,
    SendMessageRequest,
)
from google.protobuf.json_format import MessageToDict

from extensions.tool_progress import ToolProgressExtension

from .events import AgentEvent, Answer, ContextAssigned, Line, Started, Step
from .local_a2a_client import LocalA2AClient

if TYPE_CHECKING:
    # Avoid importing a2a_claude at runtime
    from a2a_claude.agent_service import AgentService

logger = logging.getLogger(__name__)


class AgentClient:
    def __init__(self, client: Client | LocalA2AClient) -> None:
        self._client: Client | LocalA2AClient = client

    @classmethod
    async def connect(cls, url: str, streaming: bool = True) -> AgentClient:
        """Fetch the agent card at url and open a client for it."""
        # Claude turns can run for minutes, so the read timeout must outlast them
        http = httpx.AsyncClient(timeout=httpx.Timeout(600.0))
        return cls(
            await create_client(
                url, ClientConfig(streaming=streaming, httpx_client=http)
            )
        )

    @classmethod
    def local(cls, service: AgentService) -> AgentClient:
        """An in-process client for a server exposing its request handler (no socket)."""
        return cls(LocalA2AClient(service.request_handler))

    async def send(self, context_id: str, text: str) -> str:
        """Send one message and return the reply text from the task's artifacts."""
        answer = ""
        async for item in self.progress(context_id, text):
            if isinstance(item, Answer):
                answer = item.text
        return answer

    async def progress(
        self, context_id: str | None, text: str
    ) -> AsyncIterator[AgentEvent]:
        """Yield events from the server, e.g. progress and answers from the server."""
        message = new_text_message(text, context_id=context_id, role=Role.ROLE_USER)
        # TODO(claude): request the tool-progress extension here
        events = self._client.send_message(SendMessageRequest(message=message))
        answer: list[str] = []
        started = False

        async for event in events:
            logger.debug("a2a event: %s", MessageToDict(event))
            if not started:
                started = True
                yield Started()
            kind = event.WhichOneof("payload")
            if context_id is None and kind is not None:
                context_id = getattr(
                    event, kind
                ).context_id  # all payloads have context_id
                yield ContextAssigned(context_id)
            if kind == "status_update":
                message = event.status_update.status.message
                data = ToolProgressExtension.payload_of(message)
                if data is not None:
                    yield Step(data)
                else:
                    line = "".join(part.text for part in message.parts if part.text)
                    if line:
                        yield Line(line)
            elif kind == "artifact_update":
                answer.extend(
                    part.text
                    for part in event.artifact_update.artifact.parts
                    if part.text
                )
            elif kind == "task":
                for artifact in event.task.artifacts:
                    answer.extend(part.text for part in artifact.parts if part.text)
        yield Answer("".join(answer))

    async def close(self) -> None:
        await self._client.close()
