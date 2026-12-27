"""Claude agent as an A2A server over HTTP. socket_bot.py connects to it."""

import os
from pathlib import Path

from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from psycopg_pool import AsyncConnectionPool

from a2a_claude import AgentService, ClaudeConfig

SYSTEM_PROMPT = "You are a concise assistant."
HOST = os.environ["A2A_HOST"]
PORT = int(os.environ["A2A_PORT"])

pool = AsyncConnectionPool[AsyncConnection[TupleRow]](
    os.environ["DATABASE_URL"], kwargs={"connect_timeout": 10}, open=False
)
service = AgentService(
    ClaudeConfig(system_prompt=SYSTEM_PROMPT, project_dir=Path.cwd()),
    pool,
    f"http://{HOST}:{PORT}",
)

if __name__ == "__main__":
    service.run(HOST, PORT)
