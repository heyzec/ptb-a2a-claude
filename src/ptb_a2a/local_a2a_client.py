from collections.abc import AsyncIterator
from typing import Any

from a2a.server.context import ServerCallContext
from a2a.server.request_handlers import RequestHandler
from a2a.types import SendMessageRequest, StreamResponse
from a2a.utils.proto_utils import to_stream_response


class LocalA2AClient:
    """Stands in for the A2A SDK client for in-process transport."""

    def __init__(self, request_handler: RequestHandler) -> None:
        self._handler = request_handler

    async def send_message(
        self, request: SendMessageRequest, *, context: Any = None
    ) -> AsyncIterator[StreamResponse]:
        async for event in self._handler.on_message_send_stream(
            request, ServerCallContext()
        ):
            yield to_stream_response(event)

    async def close(self) -> None:
        pass
