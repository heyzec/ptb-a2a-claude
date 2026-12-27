"""Telegram bot with the agent in the same process. No server is needed."""

import os
from pathlib import Path

from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from psycopg_pool import AsyncConnectionPool
from telegram.ext import Application

from a2a_claude import AgentService, ClaudeConfig
from ptb_a2a import A2AHandler, AgentClient

SYSTEM_PROMPT = "You are a concise assistant."

pool = AsyncConnectionPool[AsyncConnection[TupleRow]](
    os.environ["DATABASE_URL"], kwargs={"connect_timeout": 10}, open=False
)
service = AgentService(
    ClaudeConfig(system_prompt=SYSTEM_PROMPT, project_dir=Path.cwd()),
    pool,
)


async def post_init(app: Application) -> None:
    await service.open()
    client = AgentClient.local(service)
    app.add_handler(A2AHandler(client))


async def post_shutdown(app: Application) -> None:
    await service.close()


def main() -> None:
    app = (
        Application.builder()
        .token(os.environ["TELE_API_TOKEN"])
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.run_polling()


if __name__ == "__main__":
    main()
