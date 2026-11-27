from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCUMMVM = ROOT / "repos" / "scummvm"


class XeenPatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not SCUMMVM.exists():
            raise unittest.SkipTest("pinned ScummVM worktree is not present")

    def test_character_collection_is_emitted_before_renderer_flattening(self) -> None:
        source = (
            SCUMMVM / "engines/mm/xeen/dialogs/dialogs_char_info.cpp"
        ).read_text(encoding="utf-8")
        hook = source.index("_vm->_blazon->emitCharacterInfo(")
        flatten = source.index("loadCharacterDetails(*c)", hook)
        write = source.index("w.writeString(", flatten)
        self.assertLess(hook, flatten)
        self.assertLess(flatten, write)

    def test_extractor_uses_twenty_semantic_keys_and_not_flattened_text(self) -> None:
        source = (SCUMMVM / "engines/mm/xeen/blazon.cpp").read_text(
            encoding="utf-8"
        )
        keys = {
            "might",
            "intellect",
            "personality",
            "endurance",
            "speed",
            "accuracy",
            "luck",
            "age",
            "level",
            "armor_class",
            "hit_points",
            "spell_points",
            "resistances",
            "skills",
            "awards",
            "experience",
            "party_gold",
            "party_gems",
            "party_food",
            "condition",
        }
        declaration = source[source.index("kFieldKeys[20]") : source.index("};", source.index("kFieldKeys[20]"))]
        self.assertEqual({key for key in keys if f'"{key}"' in declaration}, keys)
        self.assertNotIn("loadCharacterDetails(", source)
        self.assertNotIn("writeString", source)
        self.assertIn("character.getStat(MIGHT)", source)
        self.assertIn("character._currentHp", source)
        self.assertIn("party._gold", source)

    def test_ctrl_read_and_stop_override_global_bindings_as_game_actions(self) -> None:
        events = (SCUMMVM / "engines/mm/xeen/events.cpp").read_text(encoding="utf-8")
        bridge = (SCUMMVM / "engines/mm/xeen/blazon.cpp").read_text(
            encoding="utf-8"
        )
        metaengine = (SCUMMVM / "engines/mm/metaengine.cpp").read_text(
            encoding="utf-8"
        )
        self.assertIn("EVENT_CUSTOM_ENGINE_ACTION_START", events)
        self.assertIn("_blazon->handleAction(event.customType)", events)
        self.assertIn('addDefaultInputMapping("C+r")', metaengine)
        self.assertIn("kBlazonReadCollection", metaengine)
        self.assertIn('addDefaultInputMapping("C+v")', metaengine)
        self.assertIn("kBlazonStop", metaengine)
        self.assertIn('sendInput("read_collection")', bridge)
        self.assertIn('sendInput("stop")', bridge)
        self.assertIn('input["source_run"] = new Common::JSONValue(_sourceRun)', bridge)

    def test_read_hotkey_lands_from_every_screen(self) -> None:
        """An ask must never be swallowed in-engine by screen scoping."""
        bridge = (SCUMMVM / "engines/mm/xeen/blazon.cpp").read_text(
            encoding="utf-8"
        )
        header = (SCUMMVM / "engines/mm/xeen/blazon.h").read_text(
            encoding="utf-8"
        )
        dialog = (
            SCUMMVM / "engines/mm/xeen/dialogs/dialogs_char_info.cpp"
        ).read_text(encoding="utf-8")
        self.assertNotIn("_characterInfoActive", bridge)
        self.assertNotIn("_characterInfoActive", header)
        self.assertNotIn("setCharacterInfoActive", dialog)
        read = bridge.index("action == kBlazonReadCollection")
        stop = bridge.index("action == kBlazonStop", read)
        self.assertIn('sendInput("read_collection")', bridge[read:stop])

    def test_raw_draw_tap_covers_the_font_chokepoint(self) -> None:
        font = (SCUMMVM / "engines/mm/xeen/font.cpp").read_text(
            encoding="utf-8"
        )
        bridge = (SCUMMVM / "engines/mm/xeen/blazon.cpp").read_text(
            encoding="utf-8"
        )
        entry = font.index("const char *FontSurface::writeString(")
        tap = font.index("emitRawDraw(this, s, bounds)", entry)
        parse_loop = font.index("for (;;) {", entry)
        self.assertLess(tap, parse_loop)

        emit = bridge.index("void BlazonXeenBridge::emitRawDraw(")
        block = bridge[emit:bridge.index("bool BlazonXeenBridge::sendRawDatagram(")]
        self.assertIn("sanitizeRawText", block)
        self.assertIn("_lastRawDraw[slot] == sanitized", block)
        self.assertIn('"raw_draw"', block)

        scan = bridge.index("int BlazonXeenBridge::windowIndex(")
        scan_block = bridge[scan:bridge.index("void BlazonXeenBridge::emitRawDraw(")]
        self.assertIn(
            "windows.size()",
            scan_block,
            "the window scan must be bounded by the container's real size, "
            "not a hardcoded capacity",
        )

    def test_source_run_identity_is_not_only_process_relative_time(self) -> None:
        bridge = (SCUMMVM / "engines/mm/xeen/blazon.cpp").read_text(
            encoding="utf-8"
        )
        start = bridge.index("TimeDate now")
        source_run = bridge[start : bridge.index("#else", start)]
        self.assertIn("getTimeAndDate", source_run)
        self.assertIn("getpid()", source_run)
        self.assertIn("getMillis(true)", source_run)

    def test_phase_one_bridge_refuses_non_english_games(self) -> None:
        bridge = (SCUMMVM / "engines/mm/xeen/blazon.cpp").read_text(
            encoding="utf-8"
        )
        guard = bridge.index("_vm->getLanguage() != Common::EN_ANY")
        enable = bridge.index("_enabled = true", guard)
        self.assertLess(guard, enable)
        self.assertIn("available only for English games", bridge[guard:enable])

    def test_location_currency_follows_the_displayed_screen(self) -> None:
        """A location claims currency only while it is the drawn screen.

        Ending before doOptions is what keeps a location from speaking over
        a nested dialog that draws its own screen (a tavern narrating the
        party roster after Sign In).

        This reads statement order, so it catches the bracket being moved,
        removed, or re-opened, but it cannot see control flow: a blazonEnd
        made conditional would still read as present. Behavioral coverage
        of the emitted transactions belongs in the runtime tests.
        """
        locations = (SCUMMVM / "engines/mm/xeen/locations.cpp").read_text(
            encoding="utf-8"
        )
        show = locations.index("int BaseLocation::show()")
        show_block = locations[show : locations.index(
            "void BaseLocation::drawBackground()", show
        )]

        def anchor(needle: str, start: int = 0) -> int:
            position = show_block.find(needle, start)
            self.assertNotEqual(
                position, -1, f"BaseLocation::show no longer contains {needle!r}"
            )
            return position

        entry_emit = anchor("blazonEmitMenu(*charP)")
        idle = anchor("wait();", entry_emit)
        suspend = anchor("blazonEnd()", entry_emit)
        options = anchor("doOptions(charP)", entry_emit)
        early_exit = anchor("blazonEnd()", suspend + 1)
        redraw_emit = anchor("blazonEmitMenu(*charP)", early_exit)
        loop_end = anchor("blazonEnd()", redraw_emit)

        # The location stays current while it idles: wait() blocks until a
        # button is pressed, and the ask key is a custom engine action that
        # never sets one, so the idle is where nearly every ask lands.
        # Dropping currency above wait() would silence the screen entirely.
        self.assertLess(entry_emit, idle)
        self.assertLess(idle, suspend)
        # Currency is dropped before control leaves for option handling, and
        # stays dropped: re-emitting in between would hand a live collection
        # to whatever the option handler draws.
        self.assertLess(suspend, options)
        self.assertNotIn(
            "blazonEmit",
            show_block[suspend:options],
            "nothing may re-open the location between the suspend and doOptions",
        )
        # Both exits end the lifetime, and returning to the loop re-emits.
        self.assertLess(options, early_exit)
        self.assertLess(early_exit, redraw_emit)
        self.assertLess(redraw_emit, loop_end)
        # The redraw emit follows the game's own redraw of the location text.
        self.assertLess(anchor("createLocationText(*charP)"), redraw_emit)

    def test_tavern_emits_typed_state_not_flattened_frame_text(self) -> None:
        bridge = (SCUMMVM / "engines/mm/xeen/blazon.cpp").read_text(
            encoding="utf-8"
        )
        locations = (SCUMMVM / "engines/mm/xeen/locations.cpp").read_text(
            encoding="utf-8"
        )
        emit = bridge.index("void BlazonXeenBridge::emitLocationState(")
        block = bridge[emit : bridge.index("void BlazonXeenBridge::endLocation(")]
        self.assertIn('"xeen.location.%s.state"', block)
        self.assertIn('"body_kind"', block)
        self.assertIn('"body"', block)
        self.assertIn('"gold"', block)
        self.assertIn("party._gold", block)
        # The body comes from resource strings, never the assembled frame
        self.assertIn("stripMessageText(Res.GOOD_STUFF)", locations)
        self.assertIn("stripMenuText(Res.FOOD_AND_DRINK)", locations)
        self.assertNotIn("stripMessageText(ttsMessage)", locations)
        header = (SCUMMVM / "engines/mm/xeen/locations.h").read_text(
            encoding="utf-8"
        )
        self.assertIn('return "tavern"', header)

    def test_code_stripper_consumes_arguments_like_font_atoi(self) -> None:
        """A short color argument must never eat the following letter."""
        bridge = (SCUMMVM / "engines/mm/xeen/blazon.cpp").read_text(
            encoding="utf-8"
        )
        strip = bridge.index("static Common::String stripXeenCodes(")
        block = bridge[strip : bridge.index("static Common::String joinRuns(")]
        self.assertIn("break;", block)
        self.assertIn("argument != ' '", block)
        self.assertIn("case 12:", block)

    def test_phase_one_bridge_and_bindings_require_english_world_of_xeen(self) -> None:
        bridge = (SCUMMVM / "engines/mm/xeen/blazon.cpp").read_text(
            encoding="utf-8"
        )
        metaengine = (SCUMMVM / "engines/mm/metaengine.cpp").read_text(
            encoding="utf-8"
        )

        game_guard = bridge.index("_vm->getGameID() != GType_WorldOfXeen")
        enable = bridge.index("_enabled = true", game_guard)
        self.assertLess(game_guard, enable)
        self.assertIn("if (isBlazonGame(target)", metaengine)
        helper = metaengine[metaengine.index("bool MMMetaEngine::isBlazonGame") :]
        self.assertIn('getGameId(target) == "worldofxeen"', helper)
        self.assertIn("Common::parseLanguage", helper)
        self.assertIn("Common::EN_ANY", helper)

    def test_maze_zero_sentinel_never_reaches_map_load_or_a_savegame(self) -> None:
        """Tavern sign-in parks the party in maze 0; that sentinel must be
        restored before any map load and must never be written to or trusted
        from a savegame (the maze0000.evt crash)."""
        locations = (SCUMMVM / "engines/mm/xeen/locations.cpp").read_text(
            encoding="utf-8"
        )
        dialog = locations.index("PartyDialog::show(g_vm);")
        restore = locations.index("party._mazeId = partyId;", dialog)
        load = locations.index("map.load(party._mazeId);", dialog)
        self.assertLess(restore, load)

        saves = (SCUMMVM / "engines/mm/xeen/saves.cpp").read_text(encoding="utf-8")
        load_party = saves.index("loadParty();")
        rescue = saves.index("party._mazeId = party._priorMazeId;", load_party)
        map_load = saves.index("map.load(party._mazeId);", load_party)
        self.assertLess(rescue, map_load)

        xeen = (SCUMMVM / "engines/mm/xeen/xeen.cpp").read_text(encoding="utf-8")
        can_save = xeen.index("bool XeenEngine::canSaveGameStateCurrently")
        self.assertIn("_party->_mazeId != 0", xeen[can_save : xeen.index("}", can_save)])


if __name__ == "__main__":
    unittest.main()
