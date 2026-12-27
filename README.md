# ptb-a2a-claude

A library to make it easy to build a Claude-powered Telegram bot.

It contains 2 import packages in one distribution:
- `ptb_a2a`: python-telegram-bot integration for A2A.
- `a2a_claude`: A2A integration for Claude.
Use either package on its own, or both together.

## About A2A

[A2A](https://a2a-protocol.org/) is an open protocol for one AI agent to talk to another.
We use this as the communication protocol between the bot and Claude to reduce coupling.

Some A2A extensions are built in for common functionality that A2A's standard message cannot support.

| Extension | Purpose |
|---|---|
| `urn:ptb-a2a-claude:tool-progress:v1` | Shows tool calls as progress updates to the user |

## Requirements

- Python 3.13+
- A Postgres database (stores transcripts, chat contexts and tasks)
- Claude access

## Usage

1. Apply `sql/schema.sql` to that Postgres database.

2. See [`examples/`](examples/) for how to use it. The agent can be served over HTTP (`socket_server.py` with `socket_bot.py`) or run in-process (`inprocess_bot.py`).