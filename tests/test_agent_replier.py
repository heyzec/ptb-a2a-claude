import asyncio
from typing import final
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from ptb_a2a.agent_replier import AgentReplier
from ptb_a2a.events import Answer, Started, Step

# Patched so "slow" turns take a fraction of a second, not two seconds
TEST_PLACEHOLDER_DELAY = 0.05
SLOW_TURN = 0.2  # longer than TEST_PLACEHOLDER_DELAY
FAST_TURN = 0.0


@final
class FakeClient:
    """Yields the events a server would send for one turn."""

    def __init__(self, answer: str, delay: float, tool: bool) -> None:
        self._answer = answer
        self._delay = delay
        self._tool = tool

    async def progress(self, context_id, text):
        yield Started()
        if self._tool:
            yield Step({"id": "t1", "status": "running", "tool": "get_time"})
        await asyncio.sleep(self._delay)
        yield Answer(self._answer)


def fake_message():
    placeholder = SimpleNamespace(edit_text=AsyncMock(), delete=AsyncMock())
    message = MagicMock()
    message.chat.send_action = AsyncMock()
    message.chat.title = "chat"
    message.reply_text = AsyncMock(return_value=placeholder)
    return message, placeholder


class PlaceholderTest(unittest.IsolatedAsyncioTestCase):
    async def run_turn(
        self, answer: str, delay: float, tool: bool
    ) -> tuple[bool, bool]:
        """Run one turn. Returns (placeholder shown, placeholder deleted)."""
        message, placeholder = fake_message()
        replier = AgentReplier(
            FakeClient(answer, delay, tool)  # pyright: ignore[reportArgumentType] (create interface next time)
        )
        with patch("ptb_a2a.agent_replier.PLACEHOLDER_DELAY", TEST_PLACEHOLDER_DELAY):
            await replier.converse("hi", message, {}, {})
        # reply_text is used for the placeholder and, when there is an answer, for the answer
        replies = message.reply_text.await_count - (1 if answer.strip() else 0)
        return replies > 0, placeholder.delete.await_count > 0

    async def test_fast_silent_no_tools_shows_nothing(self):
        self.assertEqual(await self.run_turn("", FAST_TURN, tool=False), (False, False))

    async def test_fast_answer_no_tools_shows_nothing(self):
        self.assertEqual(
            await self.run_turn("hello", FAST_TURN, tool=False), (False, False)
        )

    async def test_slow_silent_no_tools_shows_then_deletes(self):
        self.assertEqual(await self.run_turn("", SLOW_TURN, tool=False), (True, True))

    async def test_slow_answer_no_tools_shows_and_keeps(self):
        self.assertEqual(
            await self.run_turn("hello", SLOW_TURN, tool=False), (True, False)
        )

    async def test_fast_silent_tool_call_shows_and_keeps(self):
        self.assertEqual(await self.run_turn("", FAST_TURN, tool=True), (True, False))

    async def test_fast_answer_tool_call_shows_and_keeps(self):
        self.assertEqual(
            await self.run_turn("hello", FAST_TURN, tool=True), (True, False)
        )

    async def test_slow_silent_tool_call_shows_and_keeps(self):
        self.assertEqual(await self.run_turn("", SLOW_TURN, tool=True), (True, False))

    async def test_slow_answer_tool_call_shows_and_keeps(self):
        self.assertEqual(
            await self.run_turn("hello", SLOW_TURN, tool=True), (True, False)
        )


if __name__ == "__main__":
    unittest.main()
