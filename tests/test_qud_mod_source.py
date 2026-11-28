"""Check the Caves of Qud mod's source wiring.

These source checks cover the parts of the C# mod that the Python runtime
and datagram mirror rely on. The game and Blazon.Qud.csproj compile the mod
against the game assemblies. This suite checks command dispatch, ticker
polling, popup selection, orientation constants and typed list labels
without needing those assemblies.
"""

from __future__ import annotations

import importlib.util
import os
import re
import unittest
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "tools" / "qud" / "mod" / "blazon"

_spec = importlib.util.spec_from_file_location(
    "qud_listen_source", ROOT / "tools" / "qud" / "listen.py"
)
qud_listen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(qud_listen)


def source(name: str) -> str:
    return (MOD / name).read_text(encoding="utf-8")


class CommandContractTests(unittest.TestCase):
    def test_all_seven_commands_are_ui_layer_without_auto(self) -> None:
        # Layer="UI" is enabled by every navigation category; an Auto
        # attribute would enter Qud's automatic command queue and dispatch a
        # second time beside the ticker's poll.
        tree = ElementTree.fromstring(source("Commands.xml"))
        commands = {
            command.get("ID"): command for command in tree.findall("command")
        }
        self.assertEqual(
            sorted(commands),
            ["Blazon_Capture", "Blazon_Hints", "Blazon_Log", "Blazon_Mark",
             "Blazon_Orient", "Blazon_OrientIn", "Blazon_Read", "Blazon_Stop",
             "Blazon_Vitals"],
        )
        expected_keys = {
            "Blazon_Stop": ("F3", None),
            "Blazon_Read": ("F4", None),
            "Blazon_Mark": ("F6", None),
            "Blazon_Orient": ("F7", None),
            # Shift+F7 steps the scan inward. The game binds Shift only
            # on arrows and the numpad (data/Base/Commands.xml).
            "Blazon_OrientIn": ("F7", "shift"),
            "Blazon_Capture": ("F8", None),
            "Blazon_Vitals": ("F10", None),
            "Blazon_Hints": ("F11", None),
            "Blazon_Log": ("F12", None),
        }
        for command_id, command in commands.items():
            self.assertEqual(command.get("Layer"), "UI", command_id)
            self.assertIsNone(command.get("Auto"), command_id)
            binds = command.findall("keyboardBind")
            self.assertEqual(len(binds), 1, command_id)
            key, modifier = expected_keys[command_id]
            self.assertEqual(binds[0].get("Key"), key, command_id)
            self.assertEqual(binds[0].get("Modifier"), modifier, command_id)

    def test_the_retired_player_part_registers_and_forwards_nothing(self) -> None:
        # The part stays serializable for old saves but must not produce a
        # second input per key press beside the ticker poll.
        listener = source("BlazonCommands.cs")
        self.assertIn("class BlazonCommandListener : IPart", listener)
        for forbidden in ("Registrar.Register", "SendInput", "FireEvent",
                          "PlayerMutator", "CallAfterGameLoaded", "RequirePart"):
            self.assertNotIn(forbidden, listener, forbidden)

    def test_the_ticker_polls_each_command_bypassing_tutorial_blocking(self) -> None:
        ticker = source("BlazonTicker.cs")
        for command_id in ("Blazon_Stop", "Blazon_Read", "Blazon_Mark",
                          "Blazon_Capture", "Blazon_Orient", "Blazon_OrientIn",
                          "Blazon_Vitals", "Blazon_Hints", "Blazon_Log"):
            poll = re.search(
                r'isCommandDown\("%s",\s*'
                r"repeat: false, ignoreSkipframes: true, skipTutorialCheck: true\)"
                % command_id,
                ticker,
            )
            self.assertIsNotNone(poll, command_id)
        # The per-frame housekeeping the new surfaces need.
        self.assertIn("BlazonOrientation.CheckMovement(bridge)", ticker)
        self.assertIn("BlazonLists.Sweep(bridge)", ticker)
        self.assertIn("BlazonTerminals.Sweep(bridge, screen)", ticker)
        self.assertIn("BlazonTutorial.BeginFrame()", ticker)
        self.assertLess(
            ticker.index("BlazonOrientation.CheckMovement(bridge)"),
            ticker.index("PollCommands(bridge)"),
        )


class RunnerSourceTests(unittest.TestCase):
    def test_status_and_stop_consume_all_matching_pids(self) -> None:
        runner = (ROOT / "tools" / "qud" / "run.sh").read_text(encoding="utf-8")
        self.assertNotIn("head -1", runner)
        self.assertIn('rt=$(pids_of blazon.runtime "$RUNTIME_SOCK"', runner)
        self.assertIn('sp=$(pids_of blazon.speaker "$SPEAKER_SOCK"', runner)
        self.assertIn("gp=$(game_pids)", runner)
        self.assertIn("duplicate ($joined)", runner)
        self.assertIn("lock_mutation", runner)
        self.assertIn("flock 9", runner)
        self.assertIn("refusing to start a duplicate", runner)
        self.assertIn('stop_procs game "$gp"', runner)
        self.assertIn('stop_procs blazon.runtime "$rt"', runner)
        self.assertIn('stop_procs blazon.speaker "$sp"', runner)
        self.assertNotIn("kill $gp", runner)
        self.assertNotIn("kill $rt", runner)
        self.assertNotIn("kill $sp", runner)


class PopupSelectionSourceTests(unittest.TestCase):
    def test_show_popup_reads_the_controller_selection(self) -> None:
        # Opening narration uses controller.selectedOption after Reselect.
        # An input-focused popup has no actionable selection.
        patches = source("BlazonPatches.cs")
        self.assertIn("controller.selectedOption", patches)
        self.assertIn('"input:" + selected', patches)
        bridge = source("BlazonBridge.cs")
        for field in ("selected_index", "selected_position", "selected_label"):
            self.assertIn('"%s"' % field, bridge, field)

    def test_popup_input_uses_the_typed_field_for_open_and_focused_edits(self) -> None:
        patches = source("BlazonPatches.cs")
        ticker = source("BlazonTicker.cs")
        bridge = source("BlazonBridge.cs")

        # ShowPopup has already assigned inputDefault, chosen contentType and
        # reselected the field when this postfix runs. Claim only that exact
        # PopupMessage.inputBox, not another controller input.
        self.assertIn("controller.inputFields[selected] == __instance.inputBox", patches)
        self.assertRegex(
            patches,
            r"bridge\.BeginPopupInput\(number, prompt, __instance\.inputBox\.text, numeric,"
            r"\s*controls\.SubmitLabel, controls\.SubmitKey,"
            r"\s*controls\.CancelLabel, controls\.CancelKey\);",
        )
        self.assertIn("ShowingAskingNumber = askingNumber;", patches)
        self.assertRegex(
            patches,
            r"bool numeric = \(ShowingPopup == __instance && ShowingAskingNumber\)\s*"
            r"\|\|\s*contentType == "
            r"TMPro\.TMP_InputField\.ContentType\.IntegerNumber\s*\|\|\s*"
            r"contentType == TMPro\.TMP_InputField\.ContentType\.DecimalNumber;",
        )
        self.assertIn("ContentType.IntegerNumber", patches)
        self.assertIn("ContentType.DecimalNumber", patches)

        # Poll changes only while the same field retains both controller
        # selection and Unity focus; rendered UITextSkin is never consulted.
        self.assertIn("private static bool ReadInput(PopupMessage popup, out string value)", ticker)
        self.assertIn("input != popup.inputBox || !input.isFocused || !input.selected", ticker)
        self.assertIn("bridge.UpdatePopupInput(TrackedPopupNumber, inputValue);", ticker)
        self.assertNotIn("UITextSkin", ticker)

        for kind in ("qud.popup.input.state", "qud.popup.input.change.state",
                     "qud.popup.input.controls.state"):
            self.assertIn('"%s"' % kind, bridge)
        for field in ("prompt", "value", "numeric", "empty", "controls",
                      "controls_if_empty", "submit_label", "submit_key",
                      "cancel_label", "cancel_key"):
            self.assertIn('"%s"' % field, bridge)
        self.assertIn('string wireValue = value.Length == 0 ? " " : value;', bridge)
        self.assertNotIn('? "empty" : value', bridge)

    def test_trade_style_ask_number_empty_restrict_chars_stays_numeric(self) -> None:
        # Decompile pin: TradeScreen.HandleTradeSome calls AskNumberAsync
        # without RestrictChars; AskNumberAsync passes askingNumber=true, while
        # PopupMessage.ShowPopup leaves inputBox.contentType Standard for the
        # empty restrict mask.
        self.assertEqual(qud_listen.BridgeMirror.popup_input_content_type(""),
                         "Standard")
        mirror = qud_listen.BridgeMirror("qud-mod:test:pid0:randomtrade0000000")
        prompt = "Add how many copper nuggets to trade."
        mirror.begin_popup(prompt, "", [], focus_baseline="input:0")
        mirror.begin_show_popup_input(
            prompt, "2", asking_number=True, restrict_chars="",
        )
        state = mirror.datagrams[1]
        fields = {
            piece["key"]: piece["value"]
            for piece in state["operations"][1]["pieces"]
        }
        self.assertEqual(fields["numeric"]["integer"], 1)

    def test_popup_controls_come_from_the_popup_buttons_and_current_bindings(self) -> None:
        patches = source("BlazonPatches.cs")
        controls = source("BlazonPopupInput.cs")
        # The ShowPopup postfix reads the buttons it was given (the list
        # ShowPopup stores as bottomContextOptions) and names keys with the
        # F11 legend's normalizer; the bridge gets typed strings.
        self.assertIn("BlazonPopupControls.Read(buttons,", patches)
        self.assertIn(
            "key => BlazonTutorial.NameKeyTokens(BlazonTutorial.Normalize(key))",
            patches,
        )
        # The roles are the game's handlers, and the key is the current
        # binding of the button's own hotkey command - never a constant.
        self.assertIn(
            'hotkey == "Submit" || hotkey == "Accept" || hotkey == "CmdOptions"',
            controls,
        )
        self.assertIn('button.command == "Cancel"', controls)
        self.assertIn(
            "ControlManager.getCommandInputDescription(hotkey,\n"
            "                Options.ModernUI)",
            controls,
        )
        self.assertIn('"NEEDUICONTEXT"', controls)
        for guess in ('"Return"', '"Escape"', '"Enter"', '"Esc"'):
            self.assertNotIn(guess, controls)
            self.assertNotIn(guess, source("BlazonBridge.cs"))

    def test_mirror_reads_every_native_input_button_set(self) -> None:
        bindings = qud_listen.DEFAULT_POPUP_BINDINGS
        read = qud_listen.read_popup_controls
        self.assertEqual(
            read(qud_listen.submit_cancel_buttons(bindings), bindings),
            ("Submit", "Return", "Cancel", "Escape"),
        )
        # Color is neither role, whatever its key.
        self.assertEqual(
            read(qud_listen.submit_cancel_color_buttons(bindings), bindings),
            ("Submit", "Return", "Cancel", "Escape"),
        )
        # The Hold sets draw their key without brackets; the label loses it.
        self.assertEqual(
            qud_listen.strip_label(
                qud_listen.submit_cancel_hold_buttons(bindings)[0]["text"]),
            "Return Submit",
        )
        self.assertEqual(
            read(qud_listen.submit_cancel_hold_buttons(bindings), bindings),
            ("Submit", "Return", "Cancel", "Escape"),
        )
        # Without a Submit button OnInputSubmit selects Hold to Accept.
        self.assertEqual(
            read(qud_listen.cancel_hold_buttons(bindings), bindings),
            ("Hold to Accept", "Tab", "Cancel", "Escape"),
        )
        # SingleButton: hotkey "Accept,Cancel", command Accept - no roles.
        self.assertEqual(
            read(qud_listen.single_button(bindings), bindings), ("", "", "", "")
        )
        self.assertEqual(read([], bindings), ("", "", "", ""))
        self.assertEqual(read(None, bindings), ("", "", "", ""))
        # Remapped keys are named as remapped; unbound ones are not guessed.
        remapped = dict(bindings, Submit="Ctrl+Enter", Cancel="Q")
        self.assertEqual(
            read(qud_listen.submit_cancel_buttons(remapped), remapped),
            ("Submit", "Ctrl+Enter", "Cancel", "Q"),
        )
        unbound = dict(bindings, Submit=None, Cancel="NEEDUICONTEXT")
        buttons = qud_listen.submit_cancel_buttons(unbound)
        self.assertEqual(qud_listen.strip_markup(buttons[0]["text"]), "[] Submit")
        self.assertEqual(read(buttons, unbound), ("Submit", "", "Cancel", ""))
        self.assertEqual(qud_listen.popup_controls_mask(*read(buttons, unbound)), 0)
        # A key that is not one command is not described.
        self.assertEqual(
            read([{"text": "{{y|Copy}}", "command": "Cancel", "hotkey": "char:c"}],
                 bindings),
            ("", "", "Copy", ""),
        )

    def test_popup_input_keeps_content_type_numeric_and_text_paths(self) -> None:
        self.assertTrue(qud_listen.BridgeMirror.popup_input_numeric(
            False, "IntegerNumber"))
        self.assertTrue(qud_listen.BridgeMirror.popup_input_numeric(
            False, "DecimalNumber"))
        self.assertFalse(qud_listen.BridgeMirror.popup_input_numeric(
            False, "Standard"))
        self.assertEqual(qud_listen.BridgeMirror.popup_input_content_type(
            "0123456789"), "IntegerNumber")

    def test_the_item_action_menu_is_named_by_its_context_title(self) -> None:
        # Popup.PickOption moves an object's name to the popup's context
        # title whenever it has an icon (Popup.cs:1736-1759), so the item
        # action menu can open with neither a message nor a title. Fall back
        # to the context title so the announcement names the item.
        patches = source("BlazonPatches.cs")
        self.assertIn("string contextTitle", patches)
        self.assertIn("title = contextTitle", patches)

    def test_copied_dynamic_popups_are_observed_after_reselect(self) -> None:
        # Popup.NewPopupMessageAsync renders a copied PopupMessage in the
        # DynamicPopupMessage view. SizeContentToWidth has one game caller,
        # after Reselect and Update, and therefore sees the settled selection
        # even when the copied window misses the ShowPopup postfix.
        patches = source("BlazonPatches.cs")
        self.assertIn(
            "HarmonyPatch(typeof(PopupMessage), "
            "nameof(PopupMessage.SizeContentToWidth))",
            patches,
        )
        self.assertIn("BlazonPatchShowPopup.SettledPopup = __instance;", patches)
        self.assertIn("controller.bottomContextOptions", patches)
        self.assertIn("controller.menuData", patches)
        self.assertIn("__instance.PopupID", patches)

    def test_popup_and_talk_begins_retire_look_and_cursor(self) -> None:
        patches = source("BlazonPatches.cs")
        popup = patches[
            patches.index("public static class BlazonPatchShowPopup"):
            patches.index("public static class BlazonPatchPopupHide")
        ]
        talk_common = patches[
            patches.index("internal static class BlazonTalkPage"):
            patches.index("public static class BlazonPatchRenderClassicConversation")
        ]
        for block in (popup, talk_common):
            self.assertIn("bridge.EndLook();", block)
            self.assertIn("bridge.EndCursor();", block)
        self.assertLess(popup.index("bridge.EndLook();"),
                        popup.index('PopupID.StartsWith("Conversation:")'))
        self.assertNotIn("bridge.CurrentTalk()", popup)
        self.assertLess(talk_common.index("bridge.EndLook();"),
                        talk_common.index("bridge.BeginTalkPage"))
        # BaseLineWithTooltip.compareGo reaches this generic Look method too;
        # keep observing generation and change only the modal begin paths.
        self.assertIn(
            "[HarmonyPatch(typeof(Look), nameof(Look.GenerateTooltipInformation)",
            patches,
        )

    def test_talk_render_paths_each_observe_once_from_their_draw_authority(self) -> None:
        patches = source("BlazonPatches.cs")
        common = patches[
            patches.index("internal static class BlazonTalkPage"):
            patches.index("public static class BlazonPatchRenderClassicConversation")
        ]
        classic = patches[
            patches.index("public static class BlazonPatchRenderClassicConversation"):
            patches.index("public static class BlazonPatchShowConversation")
        ]
        modern = patches[
            patches.index("public static class BlazonPatchShowConversation"):
            patches.index("public static class BlazonPatchConversationEnd")
        ]
        self.assertIn("typeof(IRenderable)", patches)
        self.assertIn(
            "HarmonyPatch(typeof(ConversationUI), "
            "nameof(ConversationUI.RenderClassic))",
            patches,
        )
        for token in (
            "Prefix(string Title, string Intro, List<string> Options)",
            "bridge, Title, Intro, Options, classicRender: false",
        ):
            self.assertIn(token, modern, token)
        self.assertEqual(modern.count("BlazonTalkPage.Observe("), 1)
        self.assertNotIn("ConversationUI.CurrentNode", modern)
        self.assertNotIn("ConversationUI.CurrentChoices", modern)

        for token in (
            "!bridge.Enabled || UIManager.UseNewPopups",
            "ConversationUI.GetTitle()",
            "node.GetDisplayText(true)",
            "choice.GetDisplayText(true)",
            "classicRender: true",
            "BlazonTicker.ConversationPopup = null;",
        ):
            self.assertIn(token, classic, token)
        self.assertEqual(classic.count("BlazonTalkPage.Observe("), 1)
        self.assertLess(classic.index("UIManager.UseNewPopups"),
                        classic.index("BlazonTalkPage.Observe("))

        for token in (
            "BlazonMarkup.Strip(title)",
            "BlazonMarkup.NormalizeTalkBody(intro)",
            "foreach (string option in rawOptions)",
            "BlazonMarkup.StripLabel(option)",
        ):
            self.assertIn(token, common, token)
        self.assertEqual(common.count("bridge.BeginTalkPage("), 1)
        self.assertNotIn("ConversationUI.Prepare", patches)
        self.assertIn("IsDashSeparator", source("BlazonMarkup.cs"))

        ticker = source("BlazonTicker.cs")
        for token in (
            "else if (!UIManager.UseNewPopups)",
            "ReadClassicTalkFocus(out label, out index)",
            '"ConversationUI.SelectedChoice"',
        ):
            self.assertIn(token, ticker, token)

    def test_the_system_menu_uses_its_command_display_text(self) -> None:
        # XRLCore's system PickOption has no title, context title or PopupID.
        # The modern input path supplies CmdSystemMenu first; that typed ID
        # follows the popup to the UI thread and resolves through the command
        # registry loaded from Commands.xml.
        patches = source("BlazonPatches.cs")
        self.assertIn('__0 == "Command:CmdSystemMenu"', patches)
        self.assertIn('PopupID = "CmdSystemMenu";', patches)
        self.assertIn('PopupID == "CmdSystemMenu"', patches)
        self.assertIn("CommandBindingManager.CommandsByID.TryGetValue", patches)
        self.assertIn("title = command.DisplayText;", patches)

    def test_the_resync_restates_every_new_surface_in_mirror_order(self) -> None:
        bridge = source("BlazonBridge.cs")
        order = bridge.split("string[] ReplayOrder = {", 1)[1].split("};", 1)[0]
        appended = re.findall(r'"(\w+Ops)"', order)
        self.assertEqual(
            appended,
            ["lookOps", "popupOps", "popupInputOps", "popupInputChangeOps",
             "popupInputControlsOps", "popupOptionOps", "popupFocusOps",
             "cookingOps", "cookingEventOps", "cookingSelectionOps",
             "cookingFocusOps",
             "messageOps", "talkOps", "talkOptionOps", "talkFocusOps",
             "uiListOps", "uiFocusOps", "uiDetailOps", "questOps",
             "buildSummaryOps",
             "worldGenerationOps",
             "terminalOps", "terminalOptionOps", "terminalFocusOps",
             "terminalFooterOps",
             "tutorialOps", "orientationOps", "hereOps", "cursorOps",
             "bookOps", "vitalsOps", "hintsOps", "conditionOps", "coatingOps",
             "logOps", "tabOps", "sheetPointsOps"],
        )

    def test_the_bridge_names_the_new_collection_kinds_verbatim(self) -> None:
        bridge = source("BlazonBridge.cs")
        for kind in ("qud.ui-list.state", "qud.ui-focus.state",
                     "qud.ui-detail.state", "qud.tutorial.state",
                     "qud.orientation.state", "qud.here.state", "qud.cursor.state",
                     "qud.book.state", "qud.vitals.state", "qud.hints.state",
                     "qud.condition.state", "qud.coating.state",
                     "qud.log.state", "qud.tab.state",
                     "qud.build-summary.state", "qud.world-generation.progress.state",
                     "qud.world-generation.state", "qud.popup.input.state",
                     "qud.popup.input.change.state",
                     "qud.popup.input.controls.state",
                     "qud.terminal.state", "qud.terminal.option.state",
                     "qud.terminal.focus.state", "qud.terminal.footer.state",
                     "qud.quest.state", "qud.skill-points.state",
                     "qud.attribute-points.state"):
            self.assertIn('"%s"' % kind, bridge, kind)

    def test_cybernetics_terminal_is_a_distinct_surface(self) -> None:
        # Qud build 24626113's decompile pins the row model this source must
        # preserve: GetMenuItems yields OptionID -1 first, Show selects row 1,
        # and FrameworkScroller.MakeContextFor gives row 0 the same ordinary
        # navigation/Accept machinery as every option row. Moving 1 -> 0 -> 1
        # must therefore be option 0 -> body -> option 0, never option 0 three
        # times.
        terminal = source("BlazonTerminals.cs")
        ticker = source("BlazonTicker.cs")
        bridge = source("BlazonBridge.cs")
        self.assertIn("screen.GetMenuItems()", terminal)
        self.assertIn("TerminalScreen.RenderedTextForModernUI", bridge)
        self.assertIn("CyberneticsTerminalScreen.FooterText", bridge)
        self.assertIn(
            'CollectionTextField(inst, inst + "/footer/state"', bridge
        )
        self.assertIn("line.OptionID < 0", terminal)
        self.assertIn("selected = row - 1", terminal)
        self.assertNotIn("selected = 0;", terminal)
        self.assertIn("if (selected == -1)", terminal)
        self.assertIn(
            "bridge.UpdateTerminalFocus(currentNumber, body, -1);", terminal
        )
        self.assertRegex(
            terminal,
            r"bridge\.EndLook\(\);\s+bridge\.EndCursor\(\);\s+"
            r"currentNumber = bridge\.BeginTerminal",
        )
        self.assertIn("Observe(BlazonBridge.Instance, screen, true);", terminal)
        self.assertIn("Observe(bridge, screen, false);", terminal)
        self.assertIn(
            "if (acceptContentChange && screen == current)", terminal
        )
        self.assertRegex(
            terminal,
            r"if \(!acceptContentChange\)\s+\{\s+return;\s+\}\s+"
            r"// A terminal is modal\.",
        )
        self.assertIn("BlazonTerminals.Sweep(bridge, screen);", ticker)
        self.assertIn("BlazonPatchCyberneticsTerminalShow", terminal)
        self.assertIn("BlazonPatchCyberneticsTerminalHide", terminal)
        self.assertIn("BeginTerminal", bridge)
        self.assertIn("UpdateTerminalFocus", bridge)

    def test_character_sheet_tabs_use_a_distinct_typed_collection(self) -> None:
        tabs = source("BlazonTabs.cs")
        ticker = source("BlazonTicker.cs")
        bridge = source("BlazonBridge.cs")
        self.assertIn("sheet.Screens", tabs)
        self.assertIn("sheet.CurrentScreen", tabs)
        self.assertIn("GetComponent<IStatusScreen>()", tabs)
        self.assertIn("tab.GetTabString()", tabs)
        self.assertIn("BlazonTabs.Sweep(bridge, screen);", ticker)
        self.assertIn('"qud.tab.state"', bridge)
        self.assertIn('"index", "StatusScreensScreen selected tab position"',
                      bridge)

    def test_the_readouts_come_from_typed_state_not_rendered_text(self) -> None:
        # F10 and F11 compose from the player's stats, the navigation
        # controller's menu options and the ability list - never from the
        # HUD's UITextSkin text.
        status = source("BlazonStatus.cs")
        for token in ("player.hitpoints", 'player.Stat("Level")', "Leveler.GetXPForLevel",
                      "stomach.FoodStatus()", "GetCarriedWeight()",
                      "NavigationController.GetMenuOptions()",
                      "GetAbilityListOrderedByPreference()",
                      # Use the same displayed stats as the status bar.
                      "Stats.GetCombatDV(player)", "Stats.GetCombatMA(player)",
                      'GetStat("MoveSpeed").GetDisplayValue()'):
            self.assertIn(token, status, token)
        self.assertNotIn('player.Stat("DV")', status)
        self.assertNotIn("UITextSkin", status)
        ticker = source("BlazonTicker.cs")
        self.assertIn('"Blazon_Vitals"', ticker)
        self.assertIn('"Blazon_Hints"', ticker)

    def test_punctuation_hotkeys_speak_as_key_names(self) -> None:
        # "Rest until healed" uses the backquote key. Coach marks and
        # keybinding labels speak the name of single punctuation keys.
        tutorial = source("BlazonTutorial.cs")
        self.assertIn('"{{hotkey|"', tutorial)
        self.assertIn("case '`': return \"backquote\";", tutorial)
        self.assertIn("case '.': return \"period\";", tutorial)
        self.assertIn("BlazonTutorial.NameKeyTokens(BlazonTutorial.Normalize(bind", source("BlazonLists.cs"))

    def test_the_book_reader_is_observed_at_its_page_layout(self) -> None:
        # BookScreen.UpdateViewFromData is private and runs on open and on
        # every page turn (the live run proved the postfix fires: qud/book/9
        # applied while a runtime without the map was still up); the page
        # comes from the typed book members, not the rendered page text,
        # and leaving the Book view ends it.
        book = source("BlazonBook.cs")
        self.assertIn('HarmonyPatch(typeof(BookScreen), "UpdateViewFromData")', book)
        self.assertIn("JoinLines(page.Lines)", book)
        self.assertNotIn("page.FullText", book)
        self.assertIn("BookUI.Books.TryGetValue", book)
        self.assertIn("BlazonBook.Sweep(bridge, screen);", source("BlazonTicker.cs"))


class BuildSummarySourceTests(unittest.TestCase):
    def test_summary_uses_sorted_typed_blocks_and_its_own_lifetime(self) -> None:
        summary = source("BlazonBuildSummary.cs")
        ticker = source("BlazonTicker.cs")
        bridge = source("BlazonBridge.cs")

        self.assertIn("window.GetSelections()", summary)
        self.assertIn("IEnumerable<SummaryBlockData>", summary)
        self.assertIn("block.Title", summary)
        self.assertIn("block.Description", summary)
        self.assertIn("BlazonMarkup.StripLabel", summary)
        self.assertIn("BlazonLists.NormalizeDescription", summary)
        self.assertNotIn("UITextSkin", summary)
        self.assertNotIn("BeginUiList", summary)
        self.assertIn(
            "HarmonyPatch(typeof(QudBuildSummaryModuleWindow),", summary
        )
        self.assertIn("nameof(QudBuildSummaryModuleWindow.BeforeShow)", summary)
        self.assertNotIn("nameof(QudBuildSummaryModuleWindow.AfterShow)", summary)
        self.assertIn("owner != null && owner.Visible", summary)
        self.assertNotIn("owner.isActiveAndEnabled", summary)
        self.assertIn("bridge.EmitBuildSummary(pendingCount, pendingBody)", summary)
        self.assertIn("bridge.EndBuildSummary()", summary)
        self.assertIn('"build_summary_instance"', bridge)
        self.assertIn('"qud.build-summary.state"', bridge)

        # The summary is deferred until after the overlay's active Next
        # context has emitted, so the list interrupt cannot cut it at once.
        self.assertIn("BlazonBuildSummary.Sweep(bridge);", ticker)
        self.assertLess(
            ticker.index("BlazonLists.SweepOverlay(bridge);"),
            ticker.index("BlazonBuildSummary.Sweep(bridge);"),
        )


class WorldGenerationSourceTests(unittest.TestCase):
    def test_progress_uses_typed_static_state_and_a_stable_lifetime(self) -> None:
        progress = source("BlazonWorldGeneration.cs")
        bridge = source("BlazonBridge.cs")
        ticker = source("BlazonTicker.cs")

        for token in (
            "WorldCreationProgress.Page",
            "WorldCreationProgress.Steps",
            "WorldCreationProgress.CurrentStep",
            "WorldCreationProgress.MaxSteps",
            "WorldGenerationScreen.instance",
            "screen.Visible",
            "screen.quoteText.text",
            "screen.attributionText.text",
            "StepEntry entry",
            "entry.Text",
            "entry.StepText",
            "entry.CurrentStep",
            "entry.MaxSteps",
        ):
            self.assertIn(token, progress, token)
        self.assertNotIn("ScreenBuffer", progress)
        self.assertNotIn("UITextSkin", progress)
        for method in ("Begin", "NextStep", "StepProgress"):
            self.assertIn(
                "nameof(WorldCreationProgress.%s)" % method, progress, method
            )
        self.assertIn("BlazonLists.NormalizeDescription", progress)
        self.assertIn(
            "if (string.IsNullOrEmpty(Normalize(stepText)))", progress
        )
        self.assertLess(progress.index("VisibleModernQuote()"),
                        progress.index("NormalizeQuote(WorldCreationProgress.Page)"))
        self.assertIn("bridge.BeginWorldGeneration()", progress)
        self.assertIn("bridge.EndWorldGeneration()", progress)

        update = bridge[
            bridge.index("public void UpdateWorldGeneration"):
            bridge.index("public void EndWorldGeneration")
        ]
        self.assertIn("if (!AllocateNumber(out worldGenerationNumber)) return;", update)
        self.assertNotIn("EndWorldGenerationLocked", update)
        self.assertIn('"world_generation_instance"', update)
        self.assertIn('"qud.world-generation.state"', update)
        self.assertIn('"qud.world-generation.progress.state"', update)
        self.assertIn("ops.Add(readOps[0]);", update)
        self.assertIn('SendTransaction(ops, "worldGenerationOps");', update)
        self.assertIn(
            "BlazonWorldGeneration.Sweep(bridge, screen);", ticker
        )
        self.assertLess(
            ticker.index("BlazonWorldGeneration.Sweep(bridge, screen);"),
            ticker.index("PollCommands(bridge)"),
        )



class MarkupDecorationSourceTests(unittest.TestCase):
    def test_cp437_chrome_is_dropped_without_erasing_meaningful_omega_or_phi(self) -> None:
        markup = source("BlazonMarkup.cs")
        self.assertIn("return DropDecorations(SpeakGlyphs(DecodeEntities", markup)
        self.assertIn("c < '\\u00b0' || c > '\\u00df'", markup)
        self.assertIn("return c == '\\u00ea' || c == '\\u00ed';", markup)
        self.assertIn("text[last] == text[first]", markup)
        self.assertEqual(
            qud_listen.drop_decorations("ê Game summary for Yyukat ê"),
            "Game summary for Yyukat",
        )
        self.assertEqual(
            qud_listen.drop_decorations("Diamond quartz in its ê form; Syphon Vim í"),
            "Diamond quartz in its ê form; Syphon Vim í",
        )


class LogReviewSourceTests(unittest.TestCase):
    def test_review_reads_the_games_move_commands_and_swallows_the_queue(self) -> None:
        log = source("BlazonLog.cs")
        patches = source("BlazonPatches.cs")
        messages = source("BlazonMessages.cs")
        ticker = source("BlazonTicker.cs")
        # Every flushed batch is recorded before it is emitted.
        self.assertLess(messages.index("BlazonLog.Record(body);"),
                        messages.index("bridge.EmitMessage(body);"))
        self.assertIn("public const int Capacity = 50;", log)
        # Log review uses the game's movement commands.
        for command, action in (("CmdMoveN", "Step(bridge, 1)"),
                                ("CmdMoveS", "Step(bridge, -1)"),
                                ("CmdMoveW", "Speak(bridge, 1)"),
                                ("CmdMoveE", "Speak(bridge, position)"),
                                ("CmdSystemMenu", "Exit(bridge)")):
            clause = log[log.index('Down("%s")' % command):]
            self.assertIn(action, clause[:120], command)
        # The queue's two feeders are prefixed and skipped while swallowing;
        # leaving swallows one frame more.
        self.assertIn("nameof(ConsoleLib.Console.Keyboard.PushKey)", patches)
        # Both PushMouseEvent overloads: the four-argument one is the enqueue
        # that tile clicks reach directly (Keyboard.cs:825).
        self.assertEqual(patches.count("nameof(ConsoleLib.Console.Keyboard.PushMouseEvent)"), 2)
        self.assertIn("new Type[] { typeof(string), typeof(int), typeof(int), typeof(object) }", patches)
        self.assertEqual(patches.count("return !BlazonLog.Swallowing;"), 3)
        # The grace is a frame stamp, not a countdown the same Update could
        # consume: it holds through the frame after either exit path.
        self.assertIn("return Active || frame <= swallowThroughFrame;", log)
        self.assertIn("swallowThroughFrame = frame + 1;", log)
        self.assertNotIn("swallowFrames", log)
        # The ring and the pending lines belong to one game. A stopped game
        # completes its final action once before the next identity clears it.
        self.assertIn("XRL.XRLGame current = XRL.The.Game;", log)
        self.assertIn("BlazonMessages.Clear();", log)
        self.assertIn("public static void WatchGame(BlazonBridge bridge)", log)
        running = log.index("if (current.Running)")
        rearm = log.index("terminalFlushed = false;", running)
        terminal_guard = log.index("if (terminalFlushed)", rearm)
        terminal = log.index("terminalFlushed = true;", terminal_guard)
        self.assertLess(running, rearm)
        self.assertLess(rearm, terminal_guard)
        complete = log.index("BlazonMessages.CompleteAction();", terminal)
        flush = log.index("BlazonMessages.Flush(bridge);", complete)
        self.assertLess(terminal, complete)
        self.assertLess(complete, flush)
        self.assertIn("BlazonLog.WatchGame(bridge);", ticker)
        self.assertLess(ticker.index("BlazonLog.WatchGame(bridge);"),
                        ticker.index("BlazonMessages.Flush(bridge);"))
        # Off the Stage: the latest once, no mode; a view change ends review.
        self.assertIn("if (screen != BlazonGameThread.StageView)", log)
        self.assertIn("BlazonLog.Sweep(bridge, screen);", ticker)
        self.assertLess(ticker.index("PollCommands(bridge);"),
                        ticker.index("BlazonLog.Sweep(bridge, screen);"))


class ConditionSourceTests(unittest.TestCase):
    def test_effects_follow_the_bars_filter_and_changes_read_on_the_game_thread(self) -> None:
        conditions = source("BlazonConditions.cs")
        ticker = source("BlazonTicker.cs")
        self.assertIn("BlazonConditions.Check(bridge, screen);", ticker)
        # AbilityBar.cs:239-246: the effects the bar shows, by the text it
        # shows - a null or empty GetDescription is the game hiding one.
        self.assertIn("effect.SuppressInStageDisplay() || effect.Duration <= 0", conditions)
        self.assertIn("string description = effect.GetDescription();", conditions)
        self.assertIn("if (string.IsNullOrEmpty(description))", conditions)
        self.assertIn("BlazonMarkup.StripLabel(description)", conditions)
        self.assertNotIn("effect.DisplayName", conditions)
        self.assertIn("stomach.FoodStatus()", conditions)
        self.assertIn("stomach.WaterStatus()", conditions)
        # Read on the game thread, on the Stage only, one queued check at a
        # time through the game's own singleton queue - never a flag that a
        # cleared queue (XRLCore.Reset / NewGame) could strand.
        self.assertIn('BlazonGameThread.RunSingleton("BlazonConditions.Check", "BlazonConditions",',
                      conditions)
        self.assertIn("if (screen != BlazonGameThread.StageView)", conditions)
        self.assertNotIn("private static bool pending", conditions)
        self.assertNotIn("pending = true", conditions)
        thread = source("BlazonGameThread.cs")
        self.assertIn("manager.gameQueue.queueSingletonTask(taskId, delegate { Guarded(site, action); });",
                      thread)
        # The first read seeds silently; a new body seeds again.
        self.assertIn("if (!seeded || player != seededPlayer)", conditions)
        self.assertIn('"no longer " + name', conditions)

    def test_coatings_are_split_off_by_effect_type_and_emitted_separately(self) -> None:
        # The routing itself is executed in tools/qud/test/conditions (the
        # real Check/ReadEffects/Compose* against stub game types); these
        # pin the parts a running test cannot see: that the classification
        # is the effect's type, that the two pools reach two different
        # bridge calls, and that the serious change is emitted first.
        conditions = source("BlazonConditions.cs")
        bridge = source("BlazonBridge.cs")
        self.assertIn("using XRL.World.Effects;", conditions)
        self.assertIn(
            "return effect is LiquidCovered || effect is LiquidStained "
            "|| effect is Wading;",
            conditions,
        )
        self.assertIn(
            "List<string> names = IsCoating(effect) ? coatings : conditions;",
            conditions,
        )
        # Two pools, two collections, and the ordinary condition goes first
        # so a coating arriving behind it never takes its place in the queue.
        self.assertIn("bridge.EmitCondition(body);", conditions)
        self.assertIn("bridge.EmitCoating(coating);", conditions)
        self.assertLess(
            conditions.index("bridge.EmitCondition(body);"),
            conditions.index("bridge.EmitCoating(coating);"),
        )
        # The whole state, not a delta: a replaced coating is not retained,
        # so the survivor has to say everything.
        self.assertIn("public static string ComposeCoating(", conditions)
        self.assertIn(
            "string coating = SameNames(lastCoatings, coatings)", conditions
        )
        self.assertIn(
            'EmitReadout("coating", "qud.coating.state", '
            '"BlazonConditions.ComposeCoating",',
            bridge,
        )
        self.assertIn('ref coatingNumber, "coatingOps", body, endPrevious: false);',
                      bridge)


class SheetCollapsedDetailSourceTests(unittest.TestCase):
    def test_a_collapsed_quest_or_faction_row_reads_no_detail(self) -> None:
        # QuestsLine.cs:154 and FactionsLine.cs:144 hide the details of a
        # collapsed row. The adapters follow line.expanded.
        # A quest row's steps now travel in qud.quest.state, whose composer
        # drops them for a collapsed row (tools/qud/test/sheet runs it).
        lists = source("BlazonLists.cs")
        self.assertIn("line.expanded, steps, bonus);", lists)
        detail = lists[lists.index("private static string DetailFor("):
                       lists.index("private static void ClearDetailCache()")]
        self.assertNotIn("QuestsLineData", detail)
        self.assertIn("if (line == null || string.IsNullOrEmpty(line.id) || !line.expanded)", lists)


class SheetSurfaceSourceTests(unittest.TestCase):
    def test_the_balances_are_read_where_each_tab_draws_them(self) -> None:
        sheet = source("BlazonSheet.cs")
        for target in (
            "typeof(SkillsAndPowersStatusScreen),\n        nameof(SkillsAndPowersStatusScreen.UpdateData))",
            "typeof(SkillsAndPowersStatusScreen),\n        nameof(SkillsAndPowersStatusScreen.ShowScreen))",
            "typeof(CharacterStatusScreen),\n        nameof(CharacterStatusScreen.UpdateViewFromData))",
            "typeof(CharacterStatusScreen),\n        nameof(CharacterStatusScreen.ShowScreen))",
        ):
            self.assertIn("[HarmonyPatch(" + target, sheet, target)
        self.assertIn('screen.GO.GetStat("SP")', sheet)
        self.assertIn('player.Stat("AP")', sheet)
        self.assertIn('player.Stat("MP")', sheet)
        self.assertIn("screen.mutationTermCapital", sheet)
        self.assertIn('"mutationsPanelCanvas"', sheet)
        # Prewarm clears StatusScreensScreen.GO before drawing every tab.
        self.assertIn("screen.GO == null || StatusScreensScreen.GO == null", sheet)
        self.assertIn("XRL.World.GameObject player = StatusScreensScreen.GO;", sheet)
        self.assertIn("if (screen == null || player == null)", sheet)

    def test_the_balance_is_sent_after_its_list_and_before_the_detail(self) -> None:
        lists = source("BlazonLists.cs")
        observe = lists[lists.index("public static void Observe("):]
        begin = observe.index("bridge.BeginUiList(")
        after = observe.index("BlazonSheet.AfterListBegin(")
        detail = observe.index("bridge.UpdateUiDetail(")
        quest = observe.index("bridge.UpdateQuest(")
        self.assertLess(begin, after)
        self.assertLess(after, detail)
        self.assertLess(detail, quest)
        ticker = source("BlazonTicker.cs")
        self.assertLess(ticker.index("BlazonTabs.Sweep(bridge, screen);"),
                        ticker.index("BlazonSheet.Sweep(bridge, screen);"))
        status = source("BlazonStatus.cs")
        vitals = status[status.index("public static void Vitals("):
                        status.index("public static void Hints(")]
        self.assertLess(vitals.index("BlazonGameThread.Run("),
                        vitals.index("BlazonSheet.Restate(bridge);"))

    def test_the_quest_label_no_longer_carries_the_origin(self) -> None:
        lists = source("BlazonLists.cs")
        label = lists[lists.index("private static string QuestLabel("):
                      lists.index("private static string FactionLabel(")]
        self.assertNotIn("QuestGiver", label)
        self.assertIn("quest.QuestGiverName, quest.QuestGiverLocationName", lists)


class SheetMutationDetailSourceTests(unittest.TestCase):
    def test_the_detail_mirrors_the_panels_two_rank_rule(self) -> None:
        # CharacterStatusScreen.cs:270-315: a mutant's levelable mutation
        # below its cap shows the current and next ranks.
        lists = source("BlazonLists.cs")
        for fragment in ("StatusScreen.TreatAsMutant(XRL.The.Player)",
                         "mutation.BaseLevel > 0",
                         "!mutation.CanLevel()",
                         "mutation.BaseLevel >= mutation.GetMaxLevel()",
                         'mutation.GetType().Name == "PsychicGlimmerProxyBaseMutation"',
                         "mutation.GetLevelText(mutation.Level + 1)",
                         'Append("\\nThis rank:\\n")',
                         'Append("\\nNext rank:\\n")'):
            self.assertIn(fragment, lists, fragment)


class SystemMenuMarkerSourceTests(unittest.TestCase):
    def test_the_marker_is_a_timestamp_the_next_popup_consumes_within_half_a_second(self) -> None:
        # The game can refuse the pushed command; a latched marker would then
        # name the next titleless popup "System menu".
        patches = source("BlazonPatches.cs")
        self.assertIn("BlazonPatchSystemMenuPopupId.PendingSince = Environment.TickCount;", patches)
        self.assertIn("public const int MarkerMilliseconds = 500;", patches)
        self.assertIn("PendingSince = 0;", patches)
        self.assertIn("if (age < 0 || age > MarkerMilliseconds)", patches)
        self.assertNotIn("public static bool Pending;", patches)


class ReadoutOriginSourceTests(unittest.TestCase):
    def test_each_readout_names_its_own_composer_as_the_subject_origin(self) -> None:
        bridge = source("BlazonBridge.cs")
        self.assertIn('"BlazonTicker.Update BlazonConditions.Check", "BlazonConditions",', bridge)
        self.assertIn('"BlazonTicker.PollCommands", "BlazonStatus", ref vitalsNumber', bridge)
        self.assertIn('"BlazonTicker.PollCommands", "BlazonStatus", ref hintsNumber', bridge)
        self.assertIn('"Caves of Qud", origin, hook,', bridge)


class MessageBatchSourceTests(unittest.TestCase):
    def test_lines_gather_until_player_input_and_a_popup_drops_its_own_line(self) -> None:
        patches = source("BlazonPatches.cs")
        messages = source("BlazonMessages.cs")
        ticker = source("BlazonTicker.cs")
        # The postfix never emits by itself. Player-turn callbacks cover
        # direct and automatic turns; the Stage's unique IdleWait call covers
        # zero-energy commands returning to input. The ticker only emits
        # batches that one of those boundaries completed.
        self.assertIn("BlazonMessages.Add(body);", patches)
        self.assertNotIn("EmitMessage(body)", patches)
        self.assertIn("BlazonMessages.DropPending(BlazonMarkup.Strip(message));", patches)
        self.assertIn("XRLCore.CallBeginPlayerTurnCallbacks", messages)
        self.assertIn("nameof(ConsoleLib.Console.Keyboard.IdleWait)", messages)
        self.assertIn("manager.CurrentGameView == BlazonGameThread.StageView", messages)
        self.assertIn("BlazonMessages.CompleteAction();", messages)
        self.assertIn("completed.Enqueue(new List<string>(pending));", messages)
        self.assertIn("lines = completed.Dequeue();", messages)
        self.assertIn("BlazonMessages.Flush(bridge);", ticker)
        self.assertIn("string body = JoinBatch(lines);", messages)
        self.assertIn("bridge.EmitMessage(body);", messages)
        self.assertIn('return string.Join(" ", kept.ToArray());', messages)
        self.assertEqual(
            qud_listen.join_message_batch(["The snapjaw bites you!", "", "You bleed."]),
            "The snapjaw bites you! You bleed.",
        )
        # The game thread completes while the Unity thread flushes: every
        # access to pending/completed is under the same gate.
        self.assertEqual(messages.count("lock (gate)"), 5)

    def test_three_ticker_frames_emit_once_at_the_action_boundary(self) -> None:
        mirror = qud_listen.BridgeMirror()
        frames = [
            ["You hit for 2 damage."],
            ["The knollworm takes 1 damage from bleeding."],
            ["The knollworm hits you for 2 damage."],
        ]
        for frame in frames:
            for line in frame:
                mirror.add_message(line)
            self.assertEqual(mirror.flush_messages(), [])

        mirror.complete_message_action()
        datagrams = mirror.flush_messages()
        self.assertEqual(len(datagrams), 1)
        body = "You hit for 2 damage. The knollworm takes 1 damage from bleeding. The knollworm hits you for 2 damage."
        self.assertEqual(
            datagrams[0]["operations"][1]["pieces"][0]["value"]["text"], body
        )
        self.assertEqual(mirror.message_log, (body,))

    def test_two_completed_actions_cross_one_unity_flush_in_order(self) -> None:
        mirror = qud_listen.BridgeMirror()
        mirror.add_message("First action.")
        mirror.complete_message_action()
        mirror.add_message("Second action.")
        mirror.complete_message_action()

        self.assertEqual(mirror.message_log, ())
        datagrams = mirror.flush_messages()
        bodies = [
            datagram["operations"][1]["pieces"][0]["value"]["text"]
            for datagram in datagrams
        ]
        self.assertEqual(bodies, ["First action.", "Second action."])
        self.assertEqual(mirror.message_log, ("First action.", "Second action."))

    def test_terminal_game_boundary_flushes_the_final_action_once(self) -> None:
        mirror = qud_listen.BridgeMirror()
        game = object()

        # XRLCore.NewGame assigns this identity before Embark; it remains
        # stopped until QudGameBootModule.bootGame starts it. The pre-start
        # observation must not consume the later terminal transition.
        self.assertEqual(mirror.watch_message_game(game, running=False), [])
        self.assertEqual(mirror.watch_message_game(game, running=False), [])
        self.assertEqual(mirror.watch_message_game(game, running=True), [])
        mirror.add_message("The chrome pyramid kills you.")
        self.assertEqual(mirror.flush_messages(), [])

        datagrams = mirror.watch_message_game(game, running=False)
        self.assertEqual(len(datagrams), 1)
        self.assertEqual(
            datagrams[0]["operations"][1]["pieces"][0]["value"]["text"],
            "The chrome pyramid kills you.",
        )
        self.assertEqual(mirror.message_log, ("The chrome pyramid kills you.",))
        self.assertEqual(mirror.watch_message_game(game, running=False), [])
        self.assertEqual(mirror.watch_message_game(game, running=False), [])
        self.assertEqual(len(mirror.datagrams), 1)
        self.assertEqual(mirror.message_log, ("The chrome pyramid kills you.",))


class OrientationSourceTests(unittest.TestCase):
    def test_the_bound_and_vocabulary_match_the_mirror(self) -> None:
        orientation = source("BlazonOrientation.cs")
        bound = re.search(r"public const int MaxRing = (\d+);", orientation)
        self.assertIsNotNone(bound)
        self.assertEqual(int(bound.group(1)), qud_listen.MAX_RING)
        self.assertIn(
            '"Scan bound at ring " + MaxRing + "."', orientation
        )
        for word in ('"zone edge"', '"not visible"', '"blocked by "',
                     '"blocked"', '"clear"', '"Ring "', '"; "'):
            self.assertIn(word, orientation, word)
        # The four perimeter walks in the mirrored order: top edge eastward,
        # right edge southward, bottom edge westward, left edge northward.
        self.assertIn("for (int dx = -ring; dx <= ring; dx++)", orientation)
        self.assertIn("for (int dy = -ring + 1; dy <= ring; dy++)", orientation)
        self.assertIn("for (int dx = ring - 1; dx >= -ring; dx--)", orientation)
        self.assertIn("for (int dy = ring - 1; dy >= -ring + 1; dy--)", orientation)
        # Movement resets silently through the bridge, never by emitting.
        self.assertIn("bridge.ResetOrientation()", orientation)
        self.assertIn("positionPlayer", orientation)
        self.assertIn("player != positionPlayer", orientation)
        self.assertRegex(
            orientation,
            r"(?s)if \(cell == null \|\| zone == null\).*?lastRing = 0;.*?"
            r"bridge\.ResetOrientation\(\);",
        )

    def test_the_body_joiner_and_the_inward_scan_are_present(self) -> None:
        orientation = source("BlazonOrientation.cs")
        # The joining rules mirrored by listen.join_ring_body: clears
        # skipped, runs collapsed with "from ... to", "all <desc>" for a
        # uniform ring, the loop's wrap-around merged.
        self.assertIn("public static string JoinRingBody(int ring, List<string> labels, "
                      "List<string> descriptions,\n            List<bool> collapsible)", orientation)
        for fragment in ('": all "', '" from "', '" to "',
                         'runDescriptions[0] == runDescriptions[tail]',
                         '&& runCollapsible[last] && collapsible[i])',
                         '&& runCollapsible[0] && runCollapsible[tail])',
                         'if (description == "clear" && runCollapsible[r])',
                         'if (runs.Count == 1 && runCollapsible[0])',
                         # DescribeCell decides: a creature in the way and an
                         # object never run; walls, edges, darkness, clear do.
                         'out bool collapsible)',
                         'collapsible = !creature;',
                         'creature = true;',
                         'collapsible = false;\n                    return name;'):
            self.assertIn(fragment, orientation, fragment)
        self.assertNotIn("Collapsible(", orientation)
        # Shift+F7: one ring inward, never below ring 1, and the bound
        # message only on the outward press.
        self.assertIn('BlazonGameThread.Run("BlazonOrientation.ScanInward"', orientation)
        self.assertIn("ScanNow(bridge, -1)", orientation)
        self.assertIn("ScanNow(bridge, 1)", orientation)
        self.assertIn("if (step > 0 && lastRing >= MaxRing)", orientation)
        self.assertIn("int ring = Math.Max(1, lastRing + step);", orientation)
        # Both presses decline in look mode, where the looker's thread owns
        # the pooled name builder.
        self.assertEqual(
            orientation.count("manager.CurrentGameView == BlazonCursor.LookerView"), 2
        )

    def test_direction_vocabulary_matches_the_mirror(self) -> None:
        orientation = source("BlazonOrientation.cs")
        for fragment in ('dy < 0 ? "north" : "south"',
                         'dx > 0 ? "east" : "west"'):
            self.assertIn(fragment, orientation)


class ListReconcilerSourceTests(unittest.TestCase):
    def test_the_innermost_active_scroller_is_the_live_list(self) -> None:
        # IsActive walks parents, so a dropdown and the enclosing Options list
        # can both be active. Give the dropdown precedence so the live list
        # cannot alternate every frame.
        lists = source("BlazonLists.cs")
        self.assertIn("if (NestedScrollerIsActive(context))", lists)
        self.assertLess(lists.index("!context.IsActive()"),
                        lists.index("if (NestedScrollerIsActive(context))"))
        self.assertIn("if (node is ScrollContext<FrameworkDataElement, NavigationContext>)", lists)
        self.assertIn("node = node.parentContext;", lists)

    def test_labels_come_from_typed_adapters_never_the_element_id(self) -> None:
        lists = source("BlazonLists.cs")
        for typed in ("MainMenuOptionData", "ChoiceWithColorIcon",
                      "StartingLocationData", "PrefixMenuOption",
                      "PickGameObjectLineData"):
            self.assertIn(typed, lists, typed)
        self.assertNotIn("element.Id", lists)
        self.assertNotIn(".Id)", lists)

    def test_the_equipment_tab_is_admitted_by_reference(self) -> None:
        # The character sheet's equipment tab: inventory and equipment-list
        # scrollers by reference, the paperdoll (not a FrameworkScroller)
        # swept from the ticker, labels from the typed line data.
        lists = source("BlazonLists.cs")
        self.assertIn("scroller == screen.inventoryController", lists)
        self.assertIn("scroller == screen.equipmentListController", lists)
        self.assertIn("screen.equipmentPaperdollController", lists)
        self.assertIn("element as InventoryLineData", lists)
        self.assertIn("element as EquipmentLineData", lists)
        self.assertIn("part.GetCardinalDescription()", lists)
        self.assertIn("BlazonLists.SweepPaperdoll(bridge);", source("BlazonTicker.cs"))

    def test_other_character_sheet_lists_use_typed_rows_and_owner_references(self) -> None:
        lists = source("BlazonLists.cs")
        owners = {
            "CharacterStatusScreen": (
                "primaryAttributesController", "secondaryAttributesController",
                "resistanceAttributesController", "mutationsController",
                "effectsController",
            ),
            "SkillsAndPowersStatusScreen": ("controller",),
            "TinkeringStatusScreen": ("controller",),
            "QuestsStatusScreen": ("controller",),
            "FactionsStatusScreen": ("controller",),
            "JournalStatusScreen": ("controller",),
            "MessageLogStatusScreen": ("controller",),
        }
        for owner, fields in owners.items():
            self.assertIn("GetComponentInParent<%s>()" % owner, lists, owner)
            for field in fields:
                self.assertIn("screen.%s" % field, lists,
                              "%s.%s" % (owner, field))
        for row in (
            "CharacterAttributeLineData", "CharacterMutationLineData",
            "CharacterEffectLineData", "SkillsAndPowersLineData",
            "TinkeringLineData", "QuestsLineData", "FactionsLineData",
            "JournalLineData", "MessageLogLineData",
        ):
            self.assertIn("element as %s" % row, lists, row)
        for role in (
            "attributes-primary", "attributes-secondary",
            "attributes-resistances", "mutations", "effects", "skills",
            "tinkering", "quests", "reputation", "journal", "message-log",
        ):
            self.assertIn('"%s"' % role, lists, role)
        self.assertIn("BitType.BitOrder", lists)
        self.assertIn("BitType.BitMap", lists)
        self.assertNotIn("StripLabel(line.costString", lists)
        self.assertIn('line.categoryName == "~<none>"', lists)
        self.assertIn("line.categoryName == JournalStatusScreen.NO_ENTRIES_TEXT", lists)
        self.assertIn("&& line.go == null", lists)
        self.assertIn("if (!line.entry.Expand)", lists)
        self.assertIn("Your {{W|Compute Power (CP)}} scales the bonuses", lists)
        self.assertGreaterEqual(lists.count("ClearDetailCache();"), 2)

    def test_the_ability_manager_is_a_typed_list_by_owning_reference(self) -> None:
        lists = source("BlazonLists.cs")
        for token in (
            "GetComponentInParent<AbilityManagerScreen>()",
            "scroller != abilityManager.leftSideScroller",
            'AbilitiesRole = "abilities"',
            "element as AbilityManagerLineData",
            "line.ability.Description",
            "ability.DisplayName",
            "ability.ToggleState",
            "ability.CooldownRounds",
            "ability.DisabledMessage",
            "ability.IsRealityDistortionBased",
            "!line.realityIsWeak",
        ):
            self.assertIn(token, lists, token)
        self.assertNotIn("abilityManager.hotkeyBar", lists)

    def test_journal_heading_uses_the_filter_bars_enabled_category(self) -> None:
        lists = source("BlazonLists.cs")
        heading = lists[
            lists.index("private static string JournalHeading"):
            lists.index("private const string EmbarkMutationsRole")
        ]
        self.assertIn("screen.categoryBar.enabledCategories[0]", heading)
        self.assertIn("JournalScreen.GetTabDisplayName(categoryName)", heading)
        self.assertLess(
            heading.index("screen.categoryBar.enabledCategories[0]"),
            heading.index("screen.currentInfo.Name"),
        )

    def test_options_and_control_mapping_are_admitted_by_reference(self) -> None:
        # Options: rows and categories by reference, values from the typed
        # row subclasses. Control Mapping: keybind rows with their bindings
        # (glyphs spoken as words) and categories.
        lists = source("BlazonLists.cs")
        self.assertIn("scroller == options.optionsScroller", lists)
        self.assertIn("scroller == options.categoryScroller", lists)
        self.assertIn("scroller == keybinds.keybindsScroller", lists)
        self.assertIn("scroller == keybinds.categoryScroller", lists)
        for row in ("OptionsCategoryRow", "OptionsCheckboxRow", "OptionsComboBoxRow",
                    "OptionsSliderRow", "OptionsUnknownTypeRow"):
            self.assertIn("row as %s" % row, lists)
        self.assertIn("element as KeybindDataRow", lists)
        self.assertIn("BlazonTutorial.Normalize(bind", lists)

    def test_save_and_option_value_lists_are_admitted_by_reference(self) -> None:
        lists = source("BlazonLists.cs")
        self.assertIn("scroller == saves.savesScroller", lists)
        self.assertIn("element as SaveInfoData", lists)
        for field in ("SaveGame.Name", "SaveGame.Description",
                      "SaveGame.Info", "SaveGame.SaveTime"):
            self.assertIn(field, lists, field)
        self.assertIn("scroller == combo.optionsScroller", lists)
        self.assertIn("combo.data.Title", lists)
        self.assertIn('OptionValuesRole = "option-values"', lists)
        self.assertIn('SavesRole = "saves"', lists)

    def test_pick_list_heading_is_the_show_screen_argument(self) -> None:
        lists = source("BlazonLists.cs")
        self.assertIn('HarmonyPatch(typeof(PickGameObjectScreen), "showScreen")', lists)
        self.assertIn("ObservePickHeading(__instance, Title)", lists)
        self.assertIn('? pickHeading\n                        : "Item list";', lists)
        self.assertNotIn("pick.titleText.text", lists)

    def test_the_pick_hotkey_bar_is_a_typed_list_by_owning_reference(self) -> None:
        # Down past the pick list's last row and Up past its first land on
        # the screen's hotkey bar (PickGameObjectScreen.SetupContext wraps its
        # vertical navigator; the item list does not wrap). The item scroller
        # keeps its pick-item role.
        lists = source("BlazonLists.cs")
        self.assertIn("scroller == pick.hotkeyBar", lists)
        self.assertIn("scroller != pick.itemScrollerController", lists)
        self.assertIn('role = "pick-item";', lists)
        self.assertIn('PickActionsRole = "pick-actions"', lists)
        start = lists.index("private static bool AdmitPickActions")
        admit = lists[start:lists.index("\n        }\n", start)]
        # The bar speaks only once it holds the screen's own current entries,
        # and only the entries its navigation can reach.
        self.assertIn("pick.yieldMenuOptions()", admit)
        self.assertIn("ReferenceEquals(data[position], entry)", admit)
        self.assertIn("settling = true;", admit)
        self.assertIn("entryContext.disabled", admit)
        self.assertIn("LabelFor(data[index])", admit)
        self.assertIn('heading = "Actions";', admit)
        # A settling bar is neither announced nor retired.
        self.assertIn("if (scroller == current && !settling)", lists)
        self.assertEqual(
            qud_listen.pick_action_labels(
                [("Close Menu, Escape", False), ("navigate", True),
                 ("take all, Tab", False)], 2),
            (["Close Menu, Escape", "take all, Tab"], 1),
        )
        self.assertIsNone(
            qud_listen.pick_action_labels([("Close Menu", False), ("navigate", True)], 1)
        )

    def test_the_trade_screen_is_admitted_by_reference(self) -> None:
        # Trade: the trader's goods (index 0) and yours (index 1), labels
        # from TradeLineData with the price TradeUI computes.
        lists = source("BlazonLists.cs")
        self.assertIn("scroller.GetComponentInParent<TradeScreen>()", lists)
        self.assertIn("scroller == sides[0]", lists)
        self.assertIn("scroller == sides[1]", lists)
        self.assertIn("element as TradeLineData", lists)
        self.assertIn("XRL.UI.TradeUI.GetValue(line.go, line.traderInventory)", lists)

    def test_game_state_reads_from_the_ticker_run_on_the_game_thread(self) -> None:
        # AnnounceHere can encounter InvalidOperationException if both threads
        # access DescriptionBuilder's pooled dictionary. Queue ticker reads
        # of cells, names and stats on the Stage, where the game thread drains
        # its queue while waiting for input.
        helper = source("BlazonGameThread.cs")
        self.assertIn("manager.gameQueue.queueTask", helper)
        self.assertIn("Thread.CurrentThread == manager.gameQueue.threadContext", helper)
        orientation = source("BlazonOrientation.cs")
        self.assertIn('BlazonGameThread.Run("BlazonOrientation.AnnounceHere"', orientation)
        self.assertIn('BlazonGameThread.Run("BlazonOrientation.Scan"', orientation)
        self.assertIn("manager.CurrentGameView != StageView", helper)
        status = source("BlazonStatus.cs")
        self.assertIn('BlazonGameThread.Run("BlazonStatus.Vitals"', status)
        self.assertIn('BlazonGameThread.Run("BlazonStatus.Hints"', status)
        # The cursor never queues: the looker drains the queue only when
        # its object changes (Look.cs:648-663) and the picker never; a
        # looker cell with an object waits for the tooltip's name instead.
        cursor = source("BlazonCursor.cs")
        self.assertNotIn("BlazonGameThread", cursor)
        self.assertIn("Describe(bridge, x, y, screen == TargetView)", cursor)
        # The tooltip postfix names cells that Looker will tooltip, or gives
        # "clear" on an unremarkable first pick. It drops results for cells the
        # cursor has left by checking Looker's own buffer. The ticker names
        # the remaining cells, so neither thread builds a name the other owns.
        self.assertIn("LookerWillTooltip(cell)", cursor)
        self.assertIn("item.HasPart<XRL.World.Parts.Description>()", cursor)
        # Match the tooltip loop's visibility test (Look.cs:475).
        self.assertIn("&& item.IsVisible()", cursor)
        self.assertNotIn("CanInteractInCellWithSolid", cursor)
        self.assertIn("RemarkableAndVisible", cursor)
        self.assertIn('name = "clear";', cursor)
        self.assertNotIn("NameFrames", cursor)
        self.assertIn("buffer.focusPosition.x != cell.X", cursor)

    def test_the_readouts_use_rounds_and_visible_windows_only(self) -> None:
        status = source("BlazonStatus.cs")
        self.assertIn("entry.CooldownRounds", status)
        self.assertNotIn("entry.Cooldown;", status)
        for window in ("mainMenu", "saves", "sheet", "options", "keybinds", "book", "pick", "trade"):
            self.assertIn("%s != null && %s.Visible" % (window, window), status, window)
        self.assertNotIn("line.categoryAmount", source("BlazonLists.cs"))
        # A disabled legend widget can still represent an active binding.
        # Ability numbers follow the hotbar's page. The ring scan declines
        # while the look cursor owns the readout.
        self.assertNotIn("option.disabled", status)
        self.assertIn('AccessTools.Field(typeof(AbilityBar), "offset")', status)
        self.assertIn("index - offset + 1", status)
        # Snapshot the page on the UI thread before queuing the read. Only ten
        # slots have keys.
        self.assertLess(status.index("ReadAbilityPage(out offset, out perPage);"),
                        status.index('BlazonGameThread.Run("BlazonStatus.Hints"'))
        self.assertIn("ComposeAbilities(The.Player, offset, perPage)", status)
        self.assertIn("index - offset < 10", status)
        self.assertIn("manager.CurrentGameView == BlazonCursor.LookerView", source("BlazonOrientation.cs"))

    def test_the_look_cursor_waits_out_the_buffers_entry_value(self) -> None:
        # ShowLooker copies the previous focus position before its loop sets
        # the real cursor. Wait EntryFrames ticks before trusting that copied
        # value. A tooltip
        # refines the cursor's name only for an object the ring scan would
        # name (the looker tooltips a brick walkway too).
        cursor = source("BlazonCursor.cs")
        self.assertIn("EntryFrames", cursor)
        self.assertIn("++entryFrames < EntryFrames", cursor)
        self.assertIn("!BlazonOrientation.Remarkable(go)", cursor)

    def test_category_scroller_trees_are_flattened_from_typed_rows(self) -> None:
        lists = source("BlazonLists.cs")
        for token in (
            "AdmitCategoryTree(CategoryMenusScroller tree",
            "tree == mutations.prefabComponent",
            "tree == cybernetics.prefabComponent",
            'EmbarkMutationsRole = "embark-mutations"',
            'EmbarkCyberneticsRole = "embark-cybernetics"',
            "tree.scrollContext.data[categoryIndex] as CategoryMenuData",
            "category.menuOptions.Count",
            "CategoryChild(tree, activeCategory)",
            "child.FrameworkControl as CategoryMenuController",
            "option.LongDescription",
            "BlazonMarkup.StripLabel(option.Prefix",
            "int.TryParse(pointText, out points)",
            "window.module.IsSelected(",
        ):
            self.assertIn(token, lists, token)
        # Child FrameworkScrollers also update; only their owning root tree
        # emits, or the two representations would displace one another.
        self.assertIn("categoryTree == null || categoryTree != parentTree", lists)

    def test_attribute_scroller_uses_value_cost_points_and_description(self) -> None:
        lists = source("BlazonLists.cs")
        for token in (
            'EmbarkAttributesRole = "embark-attributes"',
            "scroller == attributes.prefabComponent",
            "element as AttributeDataElement",
            "attribute.Value",
            "attribute.APToRaise",
            "attributes.apRemaining",
            "NormalizeDescription(attribute.Description)",
        ):
            self.assertIn(token, lists, token)

    def test_main_menu_scrollers_are_matched_by_reference(self) -> None:
        # The hotkey bar shares the screen; only the two option scrollers
        # are lists, each its own logical list.
        lists = source("BlazonLists.cs")
        self.assertIn("menu.leftScroller", lists)
        self.assertIn("menu.rightScroller", lists)
        self.assertIn("pick.itemScrollerController", lists)

    def test_rebuilds_are_seen_and_embark_is_an_explicit_allowlist(self) -> None:
        lists = source("BlazonLists.cs")
        self.assertIn(
            "HarmonyPatch(typeof(FrameworkScroller), nameof(FrameworkScroller.Update))",
            lists,
        )
        self.assertNotIn("nameof(FrameworkScroller.UpdateSelection)", lists)
        for window in (
            "QudChartypeModuleWindow",
            "QudGenotypeModuleWindow",
            "QudSubtypeModuleWindow",
            "QudGamemodeModuleWindow",
            "QudChooseStartingLocationModuleWindow",
            "QudPregenModuleWindow",
            "QudBuildLibraryModuleWindow",
            "QudAttributesModuleWindow",
            "QudCustomizeCharacterModuleWindow",
        ):
            self.assertIn(window, lists)
        self.assertIn("QudSubtypeModuleCategoryWindow", lists)
        self.assertNotIn("element.Description", lists)

    def test_true_kin_castes_admit_only_the_selected_native_child(self) -> None:
        lists = source("BlazonLists.cs")
        resolver = source("BlazonCasteLists.cs")

        # Category subtype windows are handled before the base subtype case;
        # the ordinary mutant calling list remains the exact flat owner.
        self.assertLess(
            lists.index("QudSubtypeModuleCategoryWindow casteWindow"),
            lists.index("QudSubtypeModuleWindow subtype"),
        )
        self.assertIn("return scroller == subtype.prefabComponent;", lists)
        self.assertIn("BlazonCasteLists.TryResolve(casteWindow, scroller", lists)
        self.assertIn('heading += ", " + arcology;', lists)

        # Observation uses only an already-instantiated selected clone.  The
        # selected root row, its proxy, the child instance and all typed rows
        # must agree by reference before the existing list path sees it.
        for token in (
            "root.selectionClones[categoryIndex]",
            "selectedClone.FrameworkControl as CategoryIconScroller",
            "ReferenceEquals(candidate, child)",
            "ReferenceEquals(rootRow.proxyTo, child.scrollContext)",
            "ReferenceEquals(child.scrollContext.data[index]",
            "selectedCategory.Choices[index]",
            "child.scrollContext.selectedPosition",
        ):
            self.assertIn(token, resolver, token)
        self.assertNotIn(".GetPrefabForIndex(", resolver)


class TutorialSourceTests(unittest.TestCase):
    def test_all_semantic_highlight_methods_are_patched(self) -> None:
        tutorial = source("BlazonTutorial.cs")
        for method in ("HighlightObject", "HighlightCell", "HighlightByCID",
                       "Highlight", "EndTutorial", "AllowSelectedPopupCommand",
                       "AllowOnSelected"):
            patched = re.search(
                r"HarmonyPatch\(typeof\(TutorialManager\), "
                r'nameof\(TutorialManager\.%s\)\)' % method,
                tutorial,
            )
            self.assertIsNotNone(patched, method)

    def test_binding_glyphs_speak_as_words_in_coach_marks(self) -> None:
        # ControlManager.ConvertModifierGlyphs writes private-use glyphs for
        # Ctrl, Alt, Shift and the mouse buttons into hotkey text; dropped,
        # they left "Press L or the snapjaw" and "Press +Space". Each has a
        # word; other pictures are still dropped.
        tutorial = source("BlazonTutorial.cs")
        self.assertIn("GlyphWord(", tutorial)
        for glyph, word in (
            ("e816", "Ctrl"),
            ("e818", "Alt"),
            ("e802", "Shift"),
            ("e809", "left-click"),
            ("e814", "right-click"),
        ):
            self.assertIn("case '\\u%s': return \"%s\";" % (glyph, word), tutorial)

    def test_armor_stat_glyphs_speak_as_words(self) -> None:
        # Armor.cs:512/523 and Shield.cs:116-119 prefix the armor value with
        # CP437 4 (a diamond) and the dodge value with CP437 9 (a tab).
        markup = source("BlazonMarkup.cs")
        self.assertIn("case '\\u0004': return \"armor \";", markup)
        self.assertIn("case '\\t': return \"dodge \";", markup)

    def test_bracketed_shader_preserves_the_hotkey_delimiter(self) -> None:
        # PopupMessage.AcceptCancelTradeButton is the complete '{{[' sibling
        # set in the decompile: Trade, Accept, and Cancel all split the
        # opening bracket into the [W action and the closing one into text.
        markup = source("BlazonMarkup.cs")
        self.assertIn("text[pos + 2] == '['", markup)
        self.assertIn("plain.Append('[');", markup)
        stripper = (ROOT / "tools" / "qud" / "test" / "StripperTest.cs").read_text(
            encoding="utf-8"
        )
        for label in ("Trade", "Accept", "Cancel"):
            self.assertIn('{{[W|', stripper)
            self.assertIn(label, stripper)

    def test_frame_sentinels_are_stripped_from_instructions(self) -> None:
        tutorial = source("BlazonTutorial.cs")
        for sentinel in ("<noframe>", "<no message>", "<nohighlight>"):
            self.assertIn(sentinel, tutorial, sentinel)

    def test_postfix_resolves_hotkeys_explicitly(self) -> None:
        tutorial = source("BlazonTutorial.cs")
        self.assertIn("manager.hotkeyReplace(text)", tutorial)


class SenderAdoptionTests(unittest.TestCase):
    """The standalone Unix datagram sender replaced the bridge's socket helper.

    The mod includes the sender library as source. The bridge keeps its commit
    points and session. The sender owns the transport and warn-once latch,
    and the ticker calls owner cleanup in OnApplicationQuit.
    """

    LIBRARY = ROOT / "libraries" / "unix-datagram" / "Contract.cs"
    CODEC = ROOT / "libraries" / "codec"
    BRIDGE_PROJECTS = ["CampfireTest.csproj", "CodecAdapterTest.csproj",
                       "CookingTest.csproj", "DialogueTest.csproj",
                       "LookTest.csproj", "PopupInputTest.csproj", "SheetTest.csproj"]

    def test_shared_source_is_a_relative_symlink_to_the_library(self) -> None:
        # The game compiles every *.cs under the mod directory, so the one
        # library copy is linked in rather than duplicated; relative, because
        # the installed mod directory is itself a symlink into a checkout.
        link = MOD / "UnixDatagrams.cs"
        self.assertTrue(link.is_symlink())
        self.assertFalse(os.path.isabs(os.readlink(link)))
        self.assertEqual(link.resolve(), self.LIBRARY.resolve())
        self.assertEqual(link.read_bytes(), self.LIBRARY.read_bytes())

    def test_codec_sources_are_flat_relative_symlinks_to_the_manifest(self) -> None:
        entries = [line for line in (self.CODEC / "sources.txt").read_text(
            encoding="ascii").splitlines() if line]
        self.assertEqual(5, len(entries))
        for entry in entries:
            canonical = self.CODEC / entry
            link = MOD / canonical.name
            self.assertTrue(link.is_symlink(), canonical.name)
            self.assertFalse(os.path.isabs(os.readlink(link)), canonical.name)
            self.assertEqual(link.resolve(), canonical.resolve(), canonical.name)
            self.assertEqual(link.read_bytes(), canonical.read_bytes(), canonical.name)

    def test_session_sources_have_one_canonical_owner(self) -> None:
        shared = ROOT / "libraries/source"
        for entry in (shared / "sources.txt").read_text().splitlines():
            link = MOD / entry
            self.assertTrue(link.is_symlink(), entry)
            self.assertFalse(os.path.isabs(os.readlink(link)), entry)
            self.assertEqual(link.resolve(), (shared / entry).resolve(), entry)
        self.assertIn('Include="../Authoring.cs;', (shared / "tests/Source.Tests.Net8.csproj").read_text())
        self.assertNotIn("class SourceSession", (shared / "tests/RecordingSourceHost.cs").read_text())

    def test_compile_check_and_bridge_harnesses_build_the_shared_arrangement(self) -> None:
        compile_check = (ROOT / "tools" / "qud" / "Blazon.Qud.csproj").read_text(encoding="utf-8")
        self.assertIn('<Compile Include="mod/blazon/*.cs" />', compile_check)
        projects = sorted((ROOT / "tools" / "qud" / "test").glob("*/*.csproj"))
        with_bridge = [p for p in projects if "BlazonBridge.cs" in p.read_text(encoding="utf-8")]
        self.assertEqual(sorted(p.name for p in with_bridge), self.BRIDGE_PROJECTS)
        for project in with_bridge:
            text = project.read_text(encoding="utf-8")
            self.assertIn('<Compile Include="../../mod/blazon/BlazonSender.cs" />', text, project.name)
            self.assertIn('<Compile Include="../../mod/blazon/BlazonJsonCodec.cs" />', text, project.name)
            self.assertIn('<Compile Include="../../mod/blazon/UnixDatagrams.cs" />', text, project.name)
            for source_name in ("Authoring.cs", "Lifetime.cs", "SourceSession.cs", "BlazonDiagnostics.cs",
                                "CodecException.cs", "EncodedJson.cs", "JsonCodec.cs",
                                "JsonMember.cs", "JsonValue.cs"):
                self.assertIn('<Compile Include="../../mod/blazon/%s" />' % source_name,
                              text, project.name)

    def test_bridge_owns_no_socket_and_keeps_its_commit_points(self) -> None:
        bridge = source("BlazonBridge.cs")
        for retired in ("new Socket(", ".SendTo(", "UnixDatagramEndPoint", "System.Net.Sockets"):
            self.assertNotIn(retired, bridge)
        self.assertNotIn("BlazonJson.Serialize", bridge)
        self.assertNotIn("PublishEnvelope(", bridge)
        for moved in ("transactionSequence", "inputSequence", "rawSequence", "instanceSequence", "pendingEnds"):
            self.assertNotIn(moved, bridge)
        session = (ROOT / "libraries/source/SourceSession.cs").read_text()
        self.assertIn("sender.PublishStructured(bytes)", session)
        for counter in ("transactionSequence", "inputSequence", "rawSequence"):
            self.assertIn("if (result.Accepted) " + counter + "++;", session)
        self.assertIn("snapshots[0].Lifetime.Replace(snapshots.ToArray(), replay)", bridge)

    def test_only_an_accepted_send_clears_the_warning_latch(self) -> None:
        sender = source("BlazonSender.cs")
        self.assertEqual(sender.count("warned = false;"), 1)
        self.assertRegex(sender, r"if \(result\.Status == SendStatus\.Accepted\)\s*\{\s*committed\+\+;\s*warned = false;\s*return true;")
        declaration = sender.split("public sealed class BlazonSender", 1)[1].split("{", 1)[0]
        self.assertNotIn("IDisposable", declaration)
        self.assertIn("UnixDatagramTransport.Open", sender)

    def test_owner_cleanup_point_is_application_quit(self) -> None:
        ticker = source("BlazonTicker.cs")
        bridge = source("BlazonBridge.cs")
        self.assertRegex(ticker, r"private void OnApplicationQuit\(\)\s*\{\s*try\s*\{\s*BlazonBridge\.Instance\.Shutdown\(\);")
        self.assertRegex(bridge, r"public void Shutdown\(\)[\s\S]*?lock \(gate\)[\s\S]*?session\.Close\(\)\.Sender")

    def test_configured_socket_paths_are_inside_the_sender_domain(self) -> None:
        # Absolute, Unicode scalar, strict UTF-8, at most 106 bytes. The
        # desktop's own launch configuration is inventoried separately.
        launcher = (ROOT / "tools" / "qud" / "run.sh").read_text(encoding="utf-8")
        readme = (ROOT / "tools" / "qud" / "README.md").read_text(encoding="utf-8")
        qud_md = (ROOT / "QUD.md").read_text(encoding="utf-8")
        paths = set(re.findall(r"RUNTIME_SOCK=(\S+)", launcher))
        paths |= set(re.findall(r"BLAZON_SOCKET=(/\S+\.sock)", readme + qud_md))
        self.assertEqual(paths, {"/tmp/blazon/qud.sock"})
        for path in paths:
            encoded = path.encode("utf-8")
            self.assertTrue(path.startswith("/"))
            self.assertNotIn(b"\0", encoded)
            self.assertLessEqual(len(encoded), 106)


if __name__ == "__main__":
    unittest.main()
