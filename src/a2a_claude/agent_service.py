from contextlib import asynccontextmanager

import uvicorn
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from psycopg_pool import AsyncConnectionPool
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware

from .agent.claude_executor import ClaudeExecutor
from .agent.context_store import ContextStore
from .agent.db_task_store import DbTaskStore
from .claude.claude_runner import ClaudeRunner
from .claude.db_session_store import DbSessionStore
from .claude.tools import ToolConfig
from .config import ClaudeConfig


# TODO: Make library user be able to configure these
def build_card(url: str) -> AgentCard:
    skill = AgentSkill(
        id="chat",
        name="Chat",
        description="Chat with Claude.",
        tags=["chat"],
        input_modes=["text/plain"],
        output_modes=["text/plain"],
    )
    return AgentCard(
        name="Claude",
        description="A Claude assistant.",
        version="0.1.0",
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        capabilities=AgentCapabilities(streaming=True),
        supported_interfaces=[
            AgentInterface(
                protocol_binding="JSONRPC", url=url or "local://claude", protocol_version="1.0"
            )
        ],
        skills=[skill],
    )


class AgentService:
    """Serve an AI agent (currently Claude) as an A2A agent, over HTTP or in-process."""

    def __init__(
        self,
        config: ClaudeConfig,
        pool: AsyncConnectionPool,
        url: str = "",
        tool_config: ToolConfig | None = None,
    ) -> None:
        self._pool: AsyncConnectionPool = pool
        self._runner: ClaudeRunner = ClaudeRunner(config, DbSessionStore(pool), tool_config)
        self.card: AgentCard = build_card(url)
        self._request_handler: DefaultRequestHandler = DefaultRequestHandler(
            agent_executor=ClaudeExecutor(self._runner, ContextStore(pool)),
            task_store=DbTaskStore(pool),
            agent_card=self.card,
        )

    @property
    def request_handler(self) -> DefaultRequestHandler:
        return self._request_handler

    async def open(self) -> None:
        await self._pool.open()

    async def close(self) -> None:
        await self._runner.close()
        await self._pool.close()

    def run(self, host: str = "127.0.0.1", port: int = 9999) -> None:
        """Serve over HTTP until stopped. Blocks."""
        uvicorn.run(self.app(), host=host, port=port)

    def app(self) -> Starlette:
        """The HTTP app for the socket setup."""
        routes = [
            *create_agent_card_routes(self.card),
            *create_jsonrpc_routes(self._request_handler, "/"),
        ]

        @asynccontextmanager
        async def lifespan(app: Starlette):
            # The pool opens inside the server's event loop and closes when the server stops
            await self.open()
            yield
            await self.close()

        middleware = [
            Middleware(
                CORSMiddleware,
                allow_origins=["*"],
                allow_methods=["*"],
                allow_headers=["*"],
            )
        ]
        return Starlette(routes=routes, lifespan=lifespan, middleware=middleware)
