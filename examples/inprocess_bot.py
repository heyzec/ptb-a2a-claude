"""Telegram bot with the agent in the same process. No server is needed."""

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from lib.logging_setup import setup_logging
from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from psycopg_pool import AsyncConnectionPool
from telegram.ext import Application, CommandHandler, MessageHandler, filters

from a2a_claude import AgentService, BuiltinTool, ClaudeConfig, ToolConfig, tool
from ptb_a2a import AgentClient, AgentReplier, reset_conversation, switch_conversation

SYSTEM_PROMPT = "You are a concise assistant."


@tool("get_time", "Return the server's current local time in ISO 8601.", {})
async def get_time(_args: dict[str, Any]) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": datetime.now().isoformat()}]}


pool = AsyncConnectionPool[AsyncConnection[TupleRow]](
    os.environ["DATABASE_URL"], kwargs={"connect_timeout": 10}, open=False
)
service = AgentService(
    ClaudeConfig(
        system_prompt=SYSTEM_PROMPT,
        project_dir=Path.cwd(),
    ),
    pool,
    tool_config=ToolConfig(
        builtins=list(BuiltinTool),
        mcp_servers=ToolConfig.mcps_from(Path(__file__).with_name("mcp.json")),
        local_tools={"chat_tools": [get_time]},
        skill_dirs={"ptb-skills": Path(__file__).parent / "skills"},
    ),
)


async def post_init(app: Application) -> None:
    await service.open()
    client = AgentClient.local(service)
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, AgentReplier(client).callback)
    )
    app.add_handler(CommandHandler("reset", reset_conversation))
    app.add_handler(CommandHandler("switch", switch_conversation))


async def post_shutdown(app: Application) -> None:
    await service.close()


def main() -> None:
    # INFO for everything; DEBUG for our packages; httpx quiet
    setup_logging("a2a_claude", {"ptb_a2a": logging.DEBUG, "httpx": logging.WARNING})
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
