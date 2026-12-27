"""Convert CommonMark Markdown to Telegram MarkdownV2."""

import re
import unittest

from telegram.helpers import escape_markdown

_PATTERN = re.compile(
    r"```(?P<lang>[\w+#.-]*)\n(?P<code>.*?)\n?```"
    r"|(?P<ticks>`+)(?P<inline>[^\n]+?)(?P=ticks)"
    r"|\[(?P<link_text>[^\]\n]+)\]\((?P<link_url>[^\s()]*(?:\([^\s()]*\)[^\s()]*)*)\)"
    r"|\*\*\*(?P<bolditalic>.+?)\*\*\*"
    r"|\*\*(?P<bold>.+?)\*\*"
    r"|(?<!\*)\*(?P<italic_star>[^*\s](?:[^*\n]*?[^*\s])?)\*(?!\*)"
    r"|(?<!\w)_(?P<italic_under>[^_\n]+?)_(?!\w)",
    re.DOTALL,
)


def _escape(text: str) -> str:
    return escape_markdown(text, version=2)


def _escape_code(code: str) -> str:
    # Inside a code block, Telegram only needs backslash and backtick escaped.
    return code.replace("\\", "\\\\").replace("`", "\\`")


def _escape_url(url: str) -> str:
    # Inside a link's (...) part, Telegram only needs ')' and backslash escaped.
    return url.replace("\\", "\\\\").replace(")", "\\)")


def to_markdown_v2(text: str) -> str:
    parts: list[str] = []
    pos = 0
    for match in _PATTERN.finditer(text):
        parts.append(_escape(text[pos : match.start()]))
        if match.group("code") is not None:
            parts.append(
                f"```{match.group('lang')}\n{_escape_code(match.group('code'))}\n```"
            )
        elif match.group("inline") is not None:
            parts.append(f"`{_escape_code(match.group('inline'))}`")
        elif match.group("link_text") is not None:
            parts.append(
                f"[{_escape(match.group('link_text'))}]({_escape_url(match.group('link_url'))})"
            )
        elif match.group("bolditalic") is not None:
            parts.append(f"*_{_escape(match.group('bolditalic'))}_*")
        elif match.group("bold") is not None:
            parts.append(f"*{_escape(match.group('bold'))}*")
        else:
            inner = match.group("italic_star") or match.group("italic_under")
            parts.append(f"_{_escape(inner)}_")
        pos = match.end()
    parts.append(_escape(text[pos:]))
    return "".join(parts)


class ToMarkdownV2Test(unittest.TestCase):
    def test_punctuation_is_escaped(self):
        self.assertEqual(
            to_markdown_v2("Plain (text) with . and !"),
            r"Plain \(text\) with \. and \!",
        )

    # === Emphasis ===

    def test_bold(self):
        # Rest is escaped
        self.assertEqual(
            to_markdown_v2("**One item** (7 crossings)."),
            r"*One item* \(7 crossings\)\.",
        )

    def test_italics(self):
        # Telegram uses only underscore for italics
        self.assertEqual(
            to_markdown_v2("a *soft* and _gentle_ word"), r"a _soft_ and _gentle_ word"
        )

    def test_underscores_inside_words_are_escaped(self):
        self.assertEqual(to_markdown_v2("snake_case"), r"snake\_case")

    def test_star_italic_inside_word_is_converted(self):
        self.assertEqual(to_markdown_v2("2*3*4"), r"2_3_4")

    def test_lone_or_spaced_stars_are_escaped(self):
        self.assertEqual(to_markdown_v2("1*3"), r"1\*3")
        self.assertEqual(to_markdown_v2("1 * 2 * 3"), r"1 \* 2 \* 3")

    def test_underscore_italic_inside_bold(self):
        self.assertEqual(
            to_markdown_v2("**bold _and_ inner** end"), r"*bold \_and\_ inner* end"
        )

    def test_code_block_keeps_code_unescaped(self):
        text = '```python\nprint("Hello, world!")\n```'
        self.assertEqual(to_markdown_v2(text), '```python\nprint("Hello, world!")\n```')

    def test_code_block_escapes_backslash_and_backtick(self):
        text = "```\na\\b `c`\n```"
        self.assertEqual(to_markdown_v2(text), "```\na\\\\b \\`c\\`\n```")

    def test_inline_code_keeps_text_unescaped(self):
        self.assertEqual(to_markdown_v2("use `x.y` here"), "use `x.y` here")

    def test_inline_code_hides_stars_from_italic(self):
        self.assertEqual(to_markdown_v2("`2*3*4`"), "`2*3*4`")

    def test_bold_italic_triple_star_becomes_star_underscore(self):
        self.assertEqual(to_markdown_v2("***x y***"), "*_x y_*")

    def test_bold_italic_does_not_leak_stray_star(self):
        self.assertEqual(
            to_markdown_v2("***bold and italic*** then **bold**"),
            r"*_bold and italic_* then *bold*",
        )

    def test_double_backtick_inline_code_escapes_inner_backtick(self):
        self.assertEqual(to_markdown_v2("``a ` b``"), "`a \\` b`")

    def test_link_is_converted_and_dots_outside_escaped(self):
        self.assertEqual(
            to_markdown_v2("Here's the link: [Telegram](https://telegram.org)"),
            r"Here's the link: [Telegram](https://telegram.org)",
        )

    def test_link_text_is_escaped(self):
        self.assertEqual(
            to_markdown_v2("[a_b*](https://x.y)"), r"[a\_b\*](https://x.y)"
        )

    def test_link_url_escapes_closing_paren(self):
        self.assertEqual(
            to_markdown_v2("[Foo](https://en.wikipedia.org/wiki/Foo_(bar))"),
            r"[Foo](https://en.wikipedia.org/wiki/Foo_(bar\))",
        )


if __name__ == "__main__":
    unittest.main()
