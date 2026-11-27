"""Decode Xeen formatting codes in raw draw evidence text.

Raw draw records store the exact strings the engine passed to
``FontSurface::writeString``, with every byte outside printable ASCII
escaped as a literal ``\\xNN`` sequence by the engine-side tap
(``sanitizeRawText``, engines/mm/xeen/blazon.cpp:381-396: backslash
becomes ``\\\\``, bytes 0x20-0x7E pass through, everything else becomes
uppercase ``\\xNN``). Those strings interleave display text with in-band
formatting codes, and any ad-hoc stripper gets the argument lengths
wrong somewhere - the motivating failure turned "Drink" into "D ink"
by eating one character too many after each color code. This module
inverts the tap's escaping and consumes each code's argument with the
same rules as the engine's display loop, so every evidence reader can
share one faithful decoder.

This is evidence-reading tooling for authoring agents and CLI use,
scoped to the Xeen source. It is not part of the runtime speech path,
and its output stays non-semantic: nothing here feeds EvidenceStore or
Voice.

The grammar is derived from ``FontSurface::writeString`` in
engines/mm/xeen/font.cpp (pinned branch blazon-rawdraws-speck-0821,
commit 44e29deb); line numbers below cite that file at that commit.
Two consumption rules govern everything:

- Every byte is masked to 7 bits before interpretation, as the
  English-game ``getNextChar`` does (font.cpp:433). A high byte such as
  0x8D therefore acts as the code 0x0D.
- Numeric arguments follow ``fontAtoi`` (font.cpp:485-500): up to N
  characters, a space counts as the digit zero, and the first non-digit
  stops the argument immediately - that character is consumed and the
  value becomes -1. The early stop is why a color code can sit directly
  against a word: ``\\x0Cd`` consumes only the ``d`` ("use default
  color") and leaves the following word intact.

Code (masked)    Argument         Meaning
0x01             none             reduced font off (font.cpp:224)
0x02             none             reduced font on (font.cpp:227)
0x03             one character    justify: 'r' right, 'c' center,
                                  anything else none (font.cpp:230-238)
0x04             fontAtoi(3)      empty box of given pixel width
                                  (font.cpp:239-247)
0x05             none             ignored by the engine (font.cpp:248)
0x06             none             non-breaking space (font.cpp:250-255)
0x07             fontAtoi(3)      text background color; the engine
                                  falls back to the default outside
                                  0-255 (font.cpp:256-259)
0x08             one character    "character outline": back up over the
                                  previous glyph and redraw the argument
                                  glyph in the background color, erasing
                                  it; a space argument only nudges x
                                  left, an argument of 0x06 erases a
                                  space (font.cpp:260-290)
0x09             fontAtoi(3)      set x within bounds (font.cpp:291-297)
0x0A             none             newline; spaces directly after it are
                                  consumed and never displayed
                                  (font.cpp:298-305, 471-474)
0x0B             fontAtoi(3)      set y within bounds (font.cpp:306-312)
0x0C             fontAtoi(2)      select text color palette entry; the
                                  engine clamps -1 to 0 (font.cpp:313-318)
0x0D             none             clear window to background color and
                                  home the write position (font.cpp:217-223)
0x00, 0x0E-0x1F  none             terminator: display stops and the rest
                                  of the string is never drawn
                                  (font.cpp:324-330)

Not modeled, deliberately: word wrap, vertical overflow, and every
other consequence of font metrics and window bounds. Those depend on
display geometry, not on the string, and the engine's own
width-measuring pass (``getNextCharWidth``) disagrees with the display
loop about argument consumption in corners that never occur in real
data (a 0x0C argument that is neither two digits nor ``d``). The
display loop is the authority for what is drawn, so this decoder
follows it alone.
"""

from __future__ import annotations

from dataclasses import dataclass


__all__ = [
    "FormatCode",
    "Terminator",
    "TextRun",
    "Token",
    "plain_text",
    "tokenize",
    "unescape",
]


@dataclass(frozen=True)
class TextRun:
    """A maximal run of displayed characters, after 7-bit masking."""

    text: str


@dataclass(frozen=True)
class FormatCode:
    """One formatting code with exactly the characters it consumed.

    ``arg`` holds the consumed argument characters after 7-bit masking
    (empty when the code takes none, or when the string ended first).
    For the newline code it holds the spaces the engine consumed
    without displaying. ``value`` is the interpreted argument: the
    fontAtoi result for numeric codes (-1 when a non-digit or the end
    of the string stopped it, exactly as the engine computes it, before
    any engine-side clamping), or 'right'/'center'/'none' for justify.
    """

    code: int
    name: str
    arg: str
    value: int | str | None


@dataclass(frozen=True)
class Terminator:
    """A byte the display loop treats as end-of-string (font.cpp:324-330).

    ``rest`` is the unescaped remainder after the terminating byte; the
    engine never draws it, so ``plain_text`` excludes it, but it is
    preserved here so nothing in the evidence is silently hidden.
    """

    code: int
    rest: str


Token = TextRun | FormatCode | Terminator

_CODE_NAMES = {
    0x01: "reduced_off",
    0x02: "reduced_on",
    0x03: "justify",
    0x04: "box",
    0x05: "ignored",
    0x06: "nbsp",
    0x07: "background",
    0x08: "outline",
    0x09: "set_x",
    0x0A: "newline",
    0x0B: "set_y",
    0x0C: "color",
    0x0D: "clear",
}

# Codes whose argument is fontAtoi, mapped to the digit count the
# display loop requests (font.cpp:241, 258, 293, 308, 315).
_NUMERIC_LENGTHS = {0x04: 3, 0x07: 3, 0x09: 3, 0x0B: 3, 0x0C: 2}

_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


def unescape(text: str) -> str:
    """Invert the tap's escaping exactly (blazon.cpp:381-396).

    ``\\\\`` becomes one backslash and ``\\xNN`` becomes the byte NN
    (the tap emits uppercase hex; lowercase is accepted). Any other
    backslash sequence cannot have been produced by the tap, so it
    raises ValueError rather than passing corruption through.
    """
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 < n and text[i + 1] == "\\":
            out.append("\\")
            i += 2
            continue
        if (
            i + 3 < n
            and text[i + 1] == "x"
            and text[i + 2] in _HEX_DIGITS
            and text[i + 3] in _HEX_DIGITS
        ):
            out.append(chr(int(text[i + 2 : i + 4], 16)))
            i += 4
            continue
        raise ValueError(
            f"malformed escape at offset {i}: {text[i : i + 4]!r}"
        )
    return "".join(out)


def _font_atoi(chars: str, i: int, length: int) -> tuple[int, str, int]:
    """Mirror ``FontSurface::fontAtoi`` (font.cpp:485-500).

    Returns (value, consumed characters, next index). A space counts as
    zero; the first non-digit is consumed and makes the value -1. At
    the end of the string the engine would read the NUL terminator,
    which is not a digit, so a truncated argument also yields -1.
    """
    total = 0
    consumed: list[str] = []
    for _ in range(length):
        if i >= len(chars):
            return -1, "".join(consumed), i
        c = chr(ord(chars[i]) & 0x7F)
        i += 1
        consumed.append(c)
        if c == " ":
            c = "0"
        digit = ord(c) - ord("0")
        if digit < 0 or digit > 9:
            return -1, "".join(consumed), i
        total = total * 10 + digit
    return total, "".join(consumed), i


def tokenize(text: str) -> tuple[Token, ...]:
    """Parse escaped raw draw text into tokens, in display-loop order.

    ``text`` is the ``text`` field of a raw_draw record: the tap's
    escaped form. Character and argument consumption follow the display
    loop of ``FontSurface::writeString`` (font.cpp:208-338) exactly, so
    concatenating every TextRun reproduces precisely the characters the
    engine draws, in order. A Terminator, when present, is always the
    final token.
    """
    chars = unescape(text)
    tokens: list[Token] = []
    run: list[str] = []
    i = 0
    n = len(chars)

    def flush() -> None:
        if run:
            tokens.append(TextRun("".join(run)))
            run.clear()

    while i < n:
        c = ord(chars[i]) & 0x7F
        i += 1
        if c >= 0x20:
            run.append(chr(c))
            continue
        flush()
        if c == 0x03:
            arg = ""
            value = "none"
            if i < n:
                arg = chr(ord(chars[i]) & 0x7F)
                i += 1
                if arg == "r":
                    value = "right"
                elif arg == "c":
                    value = "center"
            tokens.append(FormatCode(c, "justify", arg, value))
        elif c == 0x08:
            arg = ""
            if i < n:
                arg = chr(ord(chars[i]) & 0x7F)
                i += 1
            tokens.append(FormatCode(c, "outline", arg, None))
        elif c in _NUMERIC_LENGTHS:
            value, arg, i = _font_atoi(chars, i, _NUMERIC_LENGTHS[c])
            tokens.append(FormatCode(c, _CODE_NAMES[c], arg, value))
        elif c == 0x0A:
            skipped: list[str] = []
            while i < n and (ord(chars[i]) & 0x7F) == 0x20:
                skipped.append(" ")
                i += 1
            tokens.append(FormatCode(c, "newline", "".join(skipped), None))
        elif c in _CODE_NAMES:
            tokens.append(FormatCode(c, _CODE_NAMES[c], "", None))
        else:
            tokens.append(Terminator(c, chars[i:]))
            break
    flush()
    return tuple(tokens)


# The engine's own text-to-speech accumulation is the reference for how
# codes read as plain text: '\r', set_x, newline, and set_y each voice
# a line break (font.cpp:221-223, 295-297, 299-301, 310-312), the
# non-breaking space voices a space (font.cpp:253-255), and every other
# code voices nothing. One deviation: the engine also voices a line
# break at a terminator (font.cpp:327-329); this render omits it
# because the output ends there anyway.
_RENDER_NEWLINE = frozenset({0x09, 0x0A, 0x0B, 0x0D})


def plain_text(text: str) -> str:
    """Render escaped raw draw text as display text, codes removed.

    Words stay intact across adjacent codes ("\\x0CdDrink" renders as
    "Drink"), arguments never leak into the text ("\\x09000800"
    renders as a line break then "800"), and positioning codes become
    line breaks per the engine's own TTS mapping. Text after a
    terminator is never drawn by the engine, so it is excluded here;
    read it from the Terminator token if needed.
    """
    out: list[str] = []
    for token in tokenize(text):
        if isinstance(token, TextRun):
            out.append(token.text)
        elif isinstance(token, Terminator):
            break
        elif token.code in _RENDER_NEWLINE:
            out.append("\n")
        elif token.code == 0x06:
            out.append(" ")
    return "".join(out)
