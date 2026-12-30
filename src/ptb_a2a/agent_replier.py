import asyncio
import logging
import time
from collections.abc import MutableMapping
from typing import Any

from telegram import Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest, RetryAfter
from telegram.ext import CallbackContext

from .agent_client import AgentClient
from .events import Answer, ContextAssigned, Step
from .markdown import to_markdown_v2

logger = logging.getLogger(__name__)

# Mapping type of the bot's chat_data and bot_data
Store = MutableMapping[str, Any]

# chat_data key holding the server's contextId for this chat
CONTEXT_KEY = "a2a_context_id"
# bot_data key mapping every contextId (all chats) to name of the chat that started it
CONTEXTS_KEY = "a2a_contexts"
# seconds between progress edits (Telegram has rate limit)
EDIT_GAP = 0.5
# first line of the progress message
PROGRESS_HEADER = "Working..."
# True: answer as new message; False: replace progress
ANSWER_AS_NEW_MESSAGE = True


def _step_line(step: Step) -> str:
    payload = step.payload
    if payload["status"] == "running":
        return f"⏳ {payload['tool']}"
    mark = "❌" if payload.get("is_error") else "✅"
    return f"{mark} {payload['tool']}"


async def _edit(message, text: str) -> bool:
    """Edit the progress message. On a rate limit, wait as Telegram asks and return False."""
    try:
        await message.edit_text(text)
        return True
    except RetryAfter as exc:
        await asyncio.sleep(exc.retry_after)
        return False


class AgentReplier[CD: Store, BD: Store]:
    """Talks to an A2A agent for a Telegram chat, with live progress."""

    def __init__(self, client: AgentClient) -> None:
        self._client: AgentClient = client

    async def callback(
        self, update: Update, context: CallbackContext[Any, Any, CD, BD]
    ) -> None:
        """Handler callback compatible with python-telegram-bot."""
        message = update.message
        if message is None or message.text is None or context.chat_data is None:
            logger.warning(
                "Skipping update %s: no text message or chat data", update.update_id
            )
            return
        await self.converse(message.text, message, context.chat_data, context.bot_data)

    async def converse(
        self,
        text: str,
        message: Message,
        chat_data: CD,
        bot_data: BD,
    ) -> None:
        """Send text to the agent and reply to message with live progress and the answer."""
        await message.chat.send_action(ChatAction.TYPING)
        placeholder = await message.reply_text(PROGRESS_HEADER)

        # One entry per tool call, keyed by its ID, so a done step replaces its running line.
        # Plain progress lines get their own keys. Dicts keep insertion order.
        entries: dict[str, str] = {}
        answer = ""
        progress_text = last_text = PROGRESS_HEADER
        last_edit = 0.0
        context_id = chat_data.get(CONTEXT_KEY)  # None: new conversation
        async for item in self._client.progress(context_id, text):
            if isinstance(item, ContextAssigned):
                chat_data[CONTEXT_KEY] = item.context_id
                chat = message.chat
                bot_data.setdefault(CONTEXTS_KEY, {})[item.context_id] = (
                    chat.title
                    or chat.full_name  # group title, or the user's name in a DM
                )
                continue
            if isinstance(item, Answer):
                answer = item.text
                continue
            if isinstance(item, Step):
                entries[item.payload["id"]] = _step_line(item)
            else:
                entries[f"line-{len(entries)}"] = item.text[:160]
            progress_text = PROGRESS_HEADER + "\n" + "\n".join(entries.values())
            if (
                progress_text != last_text
                and time.monotonic() - last_edit >= EDIT_GAP
                and await _edit(placeholder, progress_text)
            ):
                last_text, last_edit = progress_text, time.monotonic()

        # The throttle can skip the last update, so flush the final state before the answer.
        if progress_text != last_text:
            await _edit(placeholder, progress_text)

        # Where the answer goes: a new message, or a replacement of the progress message.
        send = message.reply_text if ANSWER_AS_NEW_MESSAGE else placeholder.edit_text
        try:
            await send(to_markdown_v2(answer), parse_mode=ParseMode.MARKDOWN_V2)
        except BadRequest as exc:
            print(f"BadRequest sending Markdown, falling back to plain text: {exc}")
            # Telegram rejects some Markdown (e.g. an unmatched underscore); send plain text instead
            await send(answer)


async def reset_conversation[CD: Store](
    update: Update, context: CallbackContext[Any, Any, CD, Any]
) -> None:
    """Forget this chat's context; next message starts a new conversation."""
    context.chat_data.pop(CONTEXT_KEY, None)
    await update.message.reply_text("Started a new conversation.")


async def switch_conversation[CD: Store, BD: Store](
    update: Update, context: CallbackContext[Any, Any, CD, BD]
) -> None:
    """Lists every chat's conversations or > moves this chat to number n."""
    contexts: dict[str, str] = context.bot_data.get(CONTEXTS_KEY, {})
    ids = list(contexts)
    current = context.chat_data.get(CONTEXT_KEY)
    if not context.args:
        lines = [
            f"{n}. {contexts[c]} · {c[:8]}{' ◀' if c == current else ''}"
            for n, c in enumerate(ids, 1)
        ]
        await update.message.reply_text("\n".join(lines) or "No conversations yet.")
        return
    try:
        context.chat_data[CONTEXT_KEY] = ids[int(context.args[0]) - 1]
    except (ValueError, IndexError):
        await update.message.reply_text("No such conversation.")
        return
    await update.message.reply_text(f"Switched to {context.args[0]}.")
