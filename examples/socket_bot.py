"""Telegram bot that talks to the agent over HTTP. Start socket_server.py first."""

import os

from telegram.ext import Application, MessageHandler, filters

from ptb_a2a import AgentClient, AgentReplier


async def post_init(app: Application) -> None:
    client = await AgentClient.connect(
        f"http://{os.environ['A2A_HOST']}:{os.environ['A2A_PORT']}"
    )
    # register handler only after connecting to A2A
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, AgentReplier(client).callback)
    )


def main() -> None:
    app = (
        Application.builder()
        .token(os.environ["TELE_API_TOKEN"])
        .post_init(post_init)
        .build()
    )
    app.run_polling()


if __name__ == "__main__":
    main()
