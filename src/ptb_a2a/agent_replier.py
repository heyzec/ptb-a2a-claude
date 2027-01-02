import asyncio
import logging
import time
from collections.abc import MutableMapping
from contextlib import suppress
from datetime import timedelta
from typing import Any

from telegram import Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest, RetryAfter, TelegramError
from telegram.ext import CallbackContext

from .agent_client import AgentClient
from .events import Answer, ContextAssigned, Started, Step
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
# seconds after the server accepts a message before the progress message appears
PLACEHOLDER_DELAY = 5.0  # Telegram's typing hint lasts 5s
# True: answer as new message; False: replace progress
ANSWER_AS_NEW_MESSAGE = True


# marks in front of a tool's progress line
RUNNING_MARK = "⏳"
DONE_MARK = "✅"
ERROR_MARK = "❌"


class ProgressMessage:
    """Placeholder message as user feedback, showing a turn's progress."""

    def __init__(self, message: Message) -> None:
        self._reply_to: Message = message  # the user's message this replies to
        self._message: Message | None = None  # the progress message, once sent
        self._timer: asyncio.Task[None] | None = None
        self._tool_called: bool = False
        self._entries: dict[
            str, str
        ] = {}  # one line per tool call, or per plain progress line
        self._text: str = PROGRESS_HEADER  # what the message should show
        self._last_text: str = PROGRESS_HEADER  # what it shows now
        self._last_edit: float = 0.0

        self._sending: bool = False  # True while its reply_text is in flight

    @property
    def message(self) -> Message | None:
        return self._message

    async def _show_after_delay(self) -> None:
        await asyncio.sleep(PLACEHOLDER_DELAY)
        await self._show("timer")

    def _cancel_timer(self) -> None:
        if self._timer is None:
            return
        # detect potential race: cancelling aborts a send in flight
        if self._sending:
            logger.warning("placeholder race: timer cancelled during its send")
        self._timer.cancel()

    def arm(self) -> None:
        """Start the timer that shows the message after PLACEHOLDER_DELAY."""
        self._timer = asyncio.create_task(self._show_after_delay())

    async def add_step(self, step_id: str, line: str) -> None:
        """A tool call: show the message at once, without waiting for the delay."""
        self._entries[step_id] = line
        self._tool_called = True
        self._cancel_timer()
        await self._record()

    async def add_line(self, line: str) -> None:
        """A plain progress line from the server."""
        self._entries[f"line-{len(self._entries)}"] = line
        await self._record()

    async def _record(self) -> None:
        """Rebuild the text from the entries, send the message if a tool ran, then edit it if it changed."""
        self._text = PROGRESS_HEADER + "\n" + "\n".join(self._entries.values())
        if self._tool_called:
            await self._show("step")
        if (
            self._message is not None
            and self._text != self._last_text
            and time.monotonic() - self._last_edit >= EDIT_GAP
            and await self._edit(self._text)
        ):
            self._last_text, self._last_edit = self._text, time.monotonic()

    async def _show(self, source: str) -> None:
        """Send the progress message once. `source` names the caller for the race warning."""
        if self._message is not None:
            return
        # detect potential race: a second send started while the first is in flight
        if self._sending:
            logger.warning("placeholder race: %s sent during an in-flight send", source)
        self._sending = True
        try:
            self._message = await self._reply_to.reply_text(self._text)
            # The sent message already shows this text, so the next edit must not repeat it
            self._last_text, self._last_edit = self._text, time.monotonic()
        finally:
            self._sending = False

    async def _edit(self, text: str) -> bool:
        """Edit the progress message. On a rate limit, wait as Telegram asks and return False."""
        if self._message is None:
            return False
        try:
            await self._message.edit_text(text)
            return True
        except RetryAfter as exc:
            retry_after = exc.retry_after
            seconds = (
                retry_after.total_seconds()
                if isinstance(retry_after, timedelta)
                else retry_after
            )
            await asyncio.sleep(seconds)
            return False
        except TelegramError as exc:
            logger.info("could not edit progress message: %s", exc)
            return False

    async def close(self) -> None:
        """The turn is over: stop the timer, then flush the final state."""
        self._cancel_timer()
        if self._timer is not None:
            with suppress(asyncio.CancelledError):
                await self._timer
        # The throttle can skip the last update, so flush the final state before the answer.
        if self._message is not None and self._text != self._last_text:
            await self._edit(self._text)

    async def discard_if_silent(self) -> None:
        """Silent answer: delete the message, unless tools ran so the user can see them."""
        if self._message is None or self._tool_called:
            return
        try:
            await self._message.delete()
        except TelegramError as exc:
            logger.info("could not delete progress message: %s", exc)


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
        progress = ProgressMessage(message)
        answer = ""
        context_id = chat_data.get(CONTEXT_KEY)  # None: new conversation
        async for item in self._client.progress(context_id, text):
            if isinstance(item, Started):
                progress.arm()
                continue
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
                payload = item.payload
                if payload["status"] == "running":
                    line = f"{RUNNING_MARK} {payload['tool']}"
                else:
                    mark = ERROR_MARK if payload.get("is_error") else DONE_MARK
                    line = f"{mark} {payload['tool']}"
                await progress.add_step(payload["id"], line)
            else:
                await progress.add_line(item.text[:160])
        await progress.close()

        # An empty answer means the agent chose not to reply: remove the progress message and send nothing.
        if not answer.strip():
            await progress.discard_if_silent()
            return

        # Where the answer goes: a new message, or a replacement of the progress message.
        sent = progress.message
        send = (
            message.reply_text
            if ANSWER_AS_NEW_MESSAGE or sent is None
            else sent.edit_text
        )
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
