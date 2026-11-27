from __future__ import annotations

import unittest

from blazon.xeen_text import (
    FormatCode,
    Terminator,
    TextRun,
    plain_text,
    tokenize,
    unescape,
)


# Short real UI lines from a World of Xeen session, kept because their
# code sequences are the exact shapes authoring agents must read. The
# tavern line's party name is replaced with a game NPC name; everything
# else is verbatim. Larger and story text stays out of the repo.
TAVERN_LINE = (
    "\\x0D\\x03c\\x0B000\\x09000Tavern Options for\\x09039\\x0B027Roland"
    "\\x03l\\x09017\\x0B046\\x0C37D\\x0Cdrink\\x0A\\x09017\\x0C37F\\x0Cdood"
    "\\x0A\\x09017\\x0C37T\\x0Cdip\\x0A\\x09017\\x0C37R\\x0Cdumors"
    "\\x03l\\x09000\\x0B090Gold\\x03r\\x09000800"
    "\\x02\\x03c\\x0B122\\x09021\\x0C37S\\x0Cdign in\\x09060ESC\\x01"
)
LOCATION_LABEL = "\\x02\\x0C08\\x03c\\x09116\\x0B025Slime Temple\\x03l\\x0Cd\\x01"
PLEASE_WAIT = "\\x0Cd\\x03c\\x09000\\x0B002Please Wait..."
OPTIONS_TITLE_PREFIX = "\\x0D\\x01\\x03c\\x0CdMight and Magic Options\\x0AWorld of Xeen"


class UnescapeTests(unittest.TestCase):
    def test_inverts_the_tap_escaping_for_every_byte(self) -> None:
        # Mirror of sanitizeRawText (blazon.cpp:381-396).
        for value in range(256):
            if value == ord("\\"):
                escaped = "\\\\"
            elif 0x20 <= value <= 0x7E:
                escaped = chr(value)
            else:
                escaped = f"\\x{value:02X}"
            self.assertEqual(unescape(escaped), chr(value))

    def test_escaped_backslash_stays_literal_text(self) -> None:
        self.assertEqual(unescape("a\\\\x0Ab"), "a\\x0Ab")
        # The literal backslash is an ordinary displayed character, so
        # the following "x0A" is text, not a newline code.
        self.assertEqual(plain_text("a\\\\x0Ab"), "a\\x0Ab")

    def test_lowercase_hex_is_accepted(self) -> None:
        self.assertEqual(unescape("\\x0a"), "\n")

    def test_malformed_escapes_raise(self) -> None:
        for bad in ("\\", "a\\", "\\x", "\\x0", "\\x0G", "\\xZ1", "\\q"):
            with self.assertRaises(ValueError):
                unescape(bad)

    def test_empty(self) -> None:
        self.assertEqual(unescape(""), "")
        self.assertEqual(tokenize(""), ())
        self.assertEqual(plain_text(""), "")


class CodeGrammarTests(unittest.TestCase):
    def test_reduced_font_toggles_take_no_argument(self) -> None:
        self.assertEqual(
            tokenize("\\x02small\\x01big"),
            (
                FormatCode(0x02, "reduced_on", "", None),
                TextRun("small"),
                FormatCode(0x01, "reduced_off", "", None),
                TextRun("big"),
            ),
        )
        self.assertEqual(plain_text("\\x02small\\x01big"), "smallbig")

    def test_justify_consumes_exactly_one_character(self) -> None:
        self.assertEqual(
            tokenize("\\x03cMap"),
            (FormatCode(0x03, "justify", "c", "center"), TextRun("Map")),
        )
        self.assertEqual(
            tokenize("\\x03rMap")[0], FormatCode(0x03, "justify", "r", "right")
        )
        # 'l' is not a recognized mode; the engine falls through to none
        # (font.cpp:237-238) but the character is still consumed.
        self.assertEqual(
            tokenize("\\x03lMap"),
            (FormatCode(0x03, "justify", "l", "none"), TextRun("Map")),
        )
        self.assertEqual(plain_text("\\x03cMap"), "Map")

    def test_justify_at_end_of_string(self) -> None:
        self.assertEqual(
            tokenize("\\x03"), (FormatCode(0x03, "justify", "", "none"),)
        )

    def test_box_takes_three_digits(self) -> None:
        # Real usage: dialogs_input.cpp:85 "\x4%03d".
        self.assertEqual(
            tokenize("\\x04200W"),
            (FormatCode(0x04, "box", "200", 200), TextRun("W")),
        )
        self.assertEqual(plain_text("\\x04200W"), "W")

    def test_ignored_code_five(self) -> None:
        self.assertEqual(
            tokenize("a\\x05b"),
            (
                TextRun("a"),
                FormatCode(0x05, "ignored", "", None),
                TextRun("b"),
            ),
        )
        self.assertEqual(plain_text("a\\x05b"), "ab")

    def test_non_breaking_space_renders_as_space(self) -> None:
        self.assertEqual(
            tokenize("a\\x06b"),
            (TextRun("a"), FormatCode(0x06, "nbsp", "", None), TextRun("b")),
        )
        self.assertEqual(plain_text("a\\x06b"), "a b")

    def test_background_takes_three_digits(self) -> None:
        self.assertEqual(
            tokenize("\\x07123ok"),
            (FormatCode(0x07, "background", "123", 123), TextRun("ok")),
        )
        self.assertEqual(plain_text("\\x07123ok"), "ok")

    def test_outline_consumes_exactly_one_character(self) -> None:
        # Real usage: item.cpp condition markers emit "\b " to nudge x.
        self.assertEqual(
            tokenize("X\\x08 Y"),
            (
                TextRun("X"),
                FormatCode(0x08, "outline", " ", None),
                TextRun("Y"),
            ),
        )
        self.assertEqual(plain_text("X\\x08 Y"), "XY")
        self.assertEqual(
            tokenize("\\x08M")[0], FormatCode(0x08, "outline", "M", None)
        )

    def test_set_x_takes_three_digits_and_renders_as_line_break(self) -> None:
        self.assertEqual(
            tokenize("\\x09017Drink"),
            (FormatCode(0x09, "set_x", "017", 17), TextRun("Drink")),
        )
        self.assertEqual(plain_text("\\x09017Drink"), "\nDrink")

    def test_positioning_digits_do_not_leak_into_text(self) -> None:
        # The gold amount in the tavern line: three argument digits,
        # then the literal text "800".
        self.assertEqual(
            tokenize("\\x09000800"),
            (FormatCode(0x09, "set_x", "000", 0), TextRun("800")),
        )
        self.assertEqual(plain_text("\\x09000800"), "\n800")

    def test_newline_consumes_directly_following_spaces(self) -> None:
        # newLine skips spaces at the wrap point (font.cpp:472-474), so
        # they are consumed but never displayed; the token keeps them.
        self.assertEqual(
            tokenize("a\\x0A  b"),
            (
                TextRun("a"),
                FormatCode(0x0A, "newline", "  ", None),
                TextRun("b"),
            ),
        )
        self.assertEqual(plain_text("a\\x0A  b"), "a\nb")
        self.assertEqual(plain_text("a\\x0A\\x0Ab"), "a\n\nb")

    def test_set_y_takes_three_digits(self) -> None:
        self.assertEqual(
            tokenize("\\x0B055F1 - F6"),
            (FormatCode(0x0B, "set_y", "055", 55), TextRun("F1 - F6")),
        )
        self.assertEqual(plain_text("\\x0B055F1 - F6"), "\nF1 - F6")

    def test_color_takes_two_digits_and_does_not_eat_the_word(self) -> None:
        self.assertEqual(
            tokenize("\\x0C08Might"),
            (FormatCode(0x0C, "color", "08", 8), TextRun("Might")),
        )
        self.assertEqual(plain_text("\\x0C08Might"), "Might")

    def test_color_default_shorthand_stops_at_the_d(self) -> None:
        # fontAtoi stops at the first non-digit, consuming it, so
        # "\x0Cd" is a one-character argument and the word survives.
        # This is the case the ad-hoc stripper got wrong.
        self.assertEqual(
            tokenize("\\x0CdMight and Magic Options"),
            (
                FormatCode(0x0C, "color", "d", -1),
                TextRun("Might and Magic Options"),
            ),
        )
        self.assertEqual(plain_text("\\x0CdDrink"), "Drink")

    def test_color_with_digit_then_nondigit_consumes_both(self) -> None:
        # Engine-faithful: fontAtoi(2) reads '1' then 'M', so the 'M'
        # really is consumed and the engine draws "ight" (font.cpp:485-500).
        self.assertEqual(
            tokenize("\\x0C1Might"),
            (FormatCode(0x0C, "color", "1M", -1), TextRun("ight")),
        )

    def test_color_with_no_digits_consumes_one_character(self) -> None:
        # Also engine-faithful: with no argument at all, the engine
        # itself eats the first letter. Real strings always carry "NN"
        # or "d", so this only fires on malformed evidence.
        self.assertEqual(plain_text("\\x0CMight"), "ight")

    def test_space_counts_as_zero_in_numeric_arguments(self) -> None:
        self.assertEqual(
            tokenize("\\x09 40Rest"),
            (FormatCode(0x09, "set_x", " 40", 40), TextRun("Rest")),
        )
        self.assertEqual(
            tokenize("\\x0C 8ok")[0], FormatCode(0x0C, "color", " 8", 8)
        )

    def test_truncated_numeric_argument_yields_minus_one(self) -> None:
        self.assertEqual(
            tokenize("\\x0912"), (FormatCode(0x09, "set_x", "12", -1),)
        )
        self.assertEqual(
            tokenize("\\x0B04aX"),
            (FormatCode(0x0B, "set_y", "04a", -1), TextRun("X")),
        )

    def test_carriage_return_clears_and_renders_as_line_break(self) -> None:
        self.assertEqual(
            tokenize("\\x0DHello"),
            (FormatCode(0x0D, "clear", "", None), TextRun("Hello")),
        )
        self.assertEqual(plain_text("\\x0DHello"), "\nHello")

    def test_terminator_stops_display_and_keeps_the_rest(self) -> None:
        for code in (0x00, 0x0E, 0x1F):
            escaped = f"AB\\x{code:02X}CD"
            self.assertEqual(
                tokenize(escaped),
                (TextRun("AB"), Terminator(code, "CD")),
            )
            self.assertEqual(plain_text(escaped), "AB")

    def test_high_bytes_are_masked_to_seven_bits(self) -> None:
        # getNextChar masks every byte for the English game
        # (font.cpp:433), so a high byte acts as its low-seven-bit code.
        self.assertEqual(plain_text("\\xC1"), "A")
        self.assertEqual(plain_text("a\\xA0b"), "a b")
        self.assertEqual(
            tokenize("\\x8DHi")[0], FormatCode(0x0D, "clear", "", None)
        )
        self.assertEqual(
            tokenize("\\x8C08Might"),
            (FormatCode(0x0C, "color", "08", 8), TextRun("Might")),
        )


class RealLineTests(unittest.TestCase):
    def test_tavern_options_line(self) -> None:
        self.assertEqual(
            plain_text(TAVERN_LINE),
            "\n\n\nTavern Options for\n\nRoland\n\nDrink\n\nFood\n\nTip"
            "\n\nRumors\n\nGold\n800\n\nSign in\nESC",
        )

    def test_tavern_line_token_structure_survives(self) -> None:
        tokens = tokenize(TAVERN_LINE)
        colors = [t for t in tokens if isinstance(t, FormatCode) and t.name == "color"]
        self.assertEqual(
            [t.arg for t in colors],
            ["37", "d", "37", "d", "37", "d", "37", "d", "37", "d"],
        )
        justify = [t.value for t in tokens if isinstance(t, FormatCode) and t.name == "justify"]
        self.assertEqual(justify, ["center", "none", "none", "right", "center"])
        # The highlighted first letters split their words into separate
        # runs; concatenation restores exactly what the engine draws.
        drawn = "".join(t.text for t in tokens if isinstance(t, TextRun))
        self.assertIn("DrinkFoodTipRumors", drawn.replace(" ", ""))

    def test_location_label(self) -> None:
        self.assertEqual(plain_text(LOCATION_LABEL), "\n\nSlime Temple")

    def test_please_wait(self) -> None:
        self.assertEqual(plain_text(PLEASE_WAIT), "\n\nPlease Wait...")

    def test_options_title(self) -> None:
        self.assertEqual(
            plain_text(OPTIONS_TITLE_PREFIX),
            "\nMight and Magic Options\nWorld of Xeen",
        )


if __name__ == "__main__":
    unittest.main()
