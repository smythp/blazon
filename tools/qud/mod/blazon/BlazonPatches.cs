using System;
using System.Collections.Generic;
using ConsoleLib.Console;
using HarmonyLib;
using Qud.UI;
using XRL.UI;
using XRL.World.Conversations;

namespace Blazon
{
    /// <summary>
    /// Harmony prefixes and postfixes observe game state and start the ticker.
    /// During log review and through the frame after it closes, input prefixes
    /// skip PushKey and both PushMouseEvent overloads to keep keys, commands
    /// and mouse events out of the game's input queue. Observation hooks catch
    /// and count bridge errors. Targets, as found in the decompile:
    ///   XRL.Messages.MessageQueue.Add(string Message)          MessageQueue.cs:138 (batched per frame by BlazonMessages)
    ///   Qud.UI.PopupMessage.ShowPopup(...)                     PopupMessage.cs:721
    ///   Qud.UI.PopupMessage.Hide()                             PopupMessage.cs:1083
    ///   ConsoleLib.Console.Keyboard.PushKey / PushMouseEvent   Keyboard.cs:777 (prefixes; the log review swallows keys)
    ///   XRL.UI.Look.GenerateTooltipInformation(GameObject)     Look.cs:256
    ///   XRL.UI.Popup.ShowConversation(IRenderable)             Popup.cs:1571 (modern talk)
    ///   XRL.UI.ConversationUI.RenderClassic()                  ConversationUI.cs:184 (classic talk)
    ///   XRL.UI.ConversationUI.HaveConversation(Conversation,…) ConversationUI.cs:361
    ///   XRL.UI.UITextSkin.SetText(string)                      UITextSkin.cs:158
    ///   GameManager.OnUpdate()                                 GameManager.cs:2891
    /// Further postfixes live beside their surfaces:
    ///   XRL.UI.Framework.FrameworkScroller.Update              BlazonLists.cs
    ///   TutorialManager.Highlight* / EndTutorial               BlazonTutorial.cs
    /// The look postfix also feeds the look cursor (BlazonCursor.cs).
    /// </summary>
    [HarmonyPatch(typeof(XRL.Messages.MessageQueue))]
    [HarmonyPatch(nameof(XRL.Messages.MessageQueue.Add), new Type[] { typeof(string) })]
    public static class BlazonPatchMessageAdd
    {
        public static void Postfix(string Message)
        {
            try
            {
                if (!BlazonBridge.Instance.Enabled || XRL.Messages.MessageQueue.Suppress)
                {
                    return;
                }
                // Message was reassigned by Add to its Markup.Transform result,
                // so this is the stored string with inline &/^ codes; "!clear"
                // is the log-clear sentinel, not a message.
                if (Message == null || Message == "!clear")
                {
                    return;
                }
                string body = BlazonMarkup.Strip(Message);
                if (body.StartsWith("You pass by "))
                {
                    // Physics.cs:2167 logs the objects on the square just
                    // entered; the underfoot surface (qud.here.state)
                    // speaks their names instead, so the sentence would
                    // double up.
                    return;
                }
                // One instance per turn, not per line: the ticker flushes
                // the frame's lines together (BlazonMessages).
                BlazonMessages.Add(body);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("MessageQueue.Add", error);
            }
        }
    }

    /// <summary>
    /// While the log review is active (BlazonLog), no key event reaches the
    /// game thread's queue: the arrows are the log's, and the player must
    /// not move. Keyboard.PushKey(XRLKeyEvent, bool) is the one entry to
    /// KeyQueue (Keyboard.cs:777-792; the KeyCode overload calls it), and
    /// PushMouseEvent carries the command pushes (PushCommand ->
    /// PushMouseEvent, Keyboard.cs:820; GameManager.cs:2608 pushes
    /// CmdSystemMenu that way) and the mouse: both overloads are prefixed,
    /// the four-argument one (:825) being the enqueue that tile clicks,
    /// hover and the control panel call directly. A prefix returning false
    /// skips the original.
    /// </summary>
    [HarmonyPatch(typeof(ConsoleLib.Console.Keyboard))]
    [HarmonyPatch(nameof(ConsoleLib.Console.Keyboard.PushKey),
        new Type[] { typeof(ConsoleLib.Console.Keyboard.XRLKeyEvent), typeof(bool) })]
    public static class BlazonPatchPushKey
    {
        public static bool Prefix()
        {
            return !BlazonLog.Swallowing;
        }
    }

    [HarmonyPatch(typeof(ConsoleLib.Console.Keyboard))]
    [HarmonyPatch(nameof(ConsoleLib.Console.Keyboard.PushMouseEvent),
        new Type[] { typeof(string), typeof(object) })]
    public static class BlazonPatchPushMouseEvent
    {
        public static bool Prefix()
        {
            return !BlazonLog.Swallowing;
        }
    }

    /// <summary>Tile clicks, hover events and the control panel call the
    /// four-argument overload directly (Keyboard.cs:825). Intercept it so
    /// a click cannot move the player during log review.</summary>
    [HarmonyPatch(typeof(ConsoleLib.Console.Keyboard))]
    [HarmonyPatch(nameof(ConsoleLib.Console.Keyboard.PushMouseEvent),
        new Type[] { typeof(string), typeof(int), typeof(int), typeof(object) })]
    public static class BlazonPatchPushMouseEventAt
    {
        /// <param name="__0">The event name. The original parameter is ev.
        /// Bind by position so Harmony can load the patch without a matching
        /// parameter name.</param>
        public static bool Prefix(string __0)
        {
            if (!BlazonLog.Swallowing && __0 == "Command:CmdSystemMenu")
            {
                // GameManager pushes this typed command before XRLCore opens
                // its otherwise anonymous PickOption (GameManager.cs:2608).
                // Use a timestamp because the game can refuse the push when
                // a tutorial popup is open or the queue is full. A latched
                // marker could mislabel a later item action menu "System menu".
                BlazonPatchSystemMenuPopupId.PendingSince = Environment.TickCount;
            }
            return !BlazonLog.Swallowing;
        }
    }

    /// <summary>The system menu is the one titleless PickOption called
    /// after GameManager pushes CmdSystemMenu (XRLCore.cs:983-1022). Carry
    /// that typed command ID as its PopupID before Popup dispatches to the UI
    /// thread; the ShowPopup postfix below then resolves the command's
    /// DisplayText from Commands.xml.</summary>
    [HarmonyPatch(typeof(Popup), nameof(Popup.PickOption))]
    public static class BlazonPatchSystemMenuPopupId
    {
        /// <summary>Environment.TickCount when the command was pushed; 0
        /// when nothing is pending. The system menu's PickOption follows
        /// the push within a frame or two, so a marker older than
        /// MarkerMilliseconds is a push the game refused.</summary>
        public static int PendingSince;
        public const int MarkerMilliseconds = 500;

        public static void Prefix(string Title, ref string PopupID)
        {
            try
            {
                int since = PendingSince;
                if (since == 0)
                {
                    return;
                }
                // Consume the marker at the first PickOption; it belongs to
                // only the next choice popup opened by this command path.
                PendingSince = 0;
                int age = Environment.TickCount - since;
                if (age < 0 || age > MarkerMilliseconds)
                {
                    return;
                }
                if (string.IsNullOrEmpty(PopupID)
                    && BlazonMarkup.Strip(Title).Length == 0)
                {
                    PopupID = "CmdSystemMenu";
                }
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("Popup.PickOption system menu", error);
            }
        }
    }

    [HarmonyPatch(typeof(PopupMessage), nameof(PopupMessage.ShowPopup))]
    public static class BlazonPatchShowPopup
    {
        /// <summary>The SizeContentToWidth postfix already observed this
        /// invocation after Reselect. The ordinary ShowPopup postfix consumes
        /// the marker; DynamicPopupMessage copies were missing that postfix,
        /// so the settled-layout hook is the common observation point.</summary>
        internal static PopupMessage SettledPopup;
        internal static PopupMessage ShowingPopup;
        internal static bool ShowingAskingNumber;

        public static void Prefix(PopupMessage __instance, bool askingNumber)
        {
            // SizeContentToWidth runs inside ShowPopup, before this patch's
            // postfix. Preserve the caller's intent until that settled-layout
            // hook observes the input field; PopupMessage does not retain the
            // askingNumber argument on the instance.
            ShowingPopup = __instance;
            ShowingAskingNumber = askingNumber;
        }

        public static void Postfix(PopupMessage __instance, string message, string title,
            List<QudMenuItem> buttons, List<QudMenuItem> items, string contextTitle,
            bool askingNumber, string PopupID)
        {
            try
            {
                if (SettledPopup == __instance)
                {
                    SettledPopup = null;
                    return;
                }
                Observe(__instance, message, title, buttons, items, contextTitle, PopupID);
            }
            finally
            {
                if (ShowingPopup == __instance)
                {
                    ShowingPopup = null;
                    ShowingAskingNumber = false;
                }
            }
        }

        public static void Observe(PopupMessage __instance, string message, string title,
            List<QudMenuItem> buttons, List<QudMenuItem> items, string contextTitle,
            string PopupID)
        {
            try
            {
                BlazonBridge bridge = BlazonBridge.Instance;
                if (!bridge.Enabled)
                {
                    return;
                }
                // A popup is modal for the read key. Retire any hover look
                // (and a look-mode cursor if one is still live) before the
                // popup collections begin, so the earlier look map cannot
                // shadow the popup. These calls are idempotent for the
                // conversation popup that follows Prepare.
                bridge.EndLook();
                bridge.EndCursor();
                // A popup opened over an object with an icon carries the
                // object's name as its context title, not its title:
                // Popup.PickOption puts the item's name in the context title
                // when it has a renderable (Popup.cs:1736-1759). An item action
                // menu (EquipmentAPI.TwiddleObject, "InventoryActionMenu:<id>")
                // can then have an empty message and title. Fall back to the
                // context title so "Option 3 of 6: get" identifies the item.
                if (BlazonMarkup.Strip(title).Length == 0
                    && PopupID == "CmdSystemMenu"
                    && CommandBindingManager.CommandsByID != null)
                {
                    GameCommand command;
                    if (CommandBindingManager.CommandsByID.TryGetValue(PopupID, out command)
                        && command != null
                        && BlazonMarkup.Strip(command.DisplayText).Length > 0)
                    {
                        // CmdSystemMenu's DisplayText is game data from
                        // Commands.xml, not English invented by the mod.
                        title = command.DisplayText;
                    }
                }
                if (BlazonMarkup.Strip(title).Length == 0
                    && !string.IsNullOrEmpty(contextTitle))
                {
                    title = contextTitle;
                }
                if (PopupID != null && PopupID.StartsWith("Conversation:"))
                {
                    // Conversation pages present through this same window; the
                    // page's state and options were already emitted from the
                    // Popup.ShowConversation prefix. Remember the window so
                    // the ticker polls its highlight as the talk focus.
                    BlazonTicker.ConversationPopup = __instance;
                    return;
                }
                // A different PopupID is a real modal nested over the talk
                // page (water-ritual pickers, quest notices, trade prompts).
                // Keep the talk lifetime live underneath and emit the nested
                // popup normally; popup precedes talk in resync identity order,
                // so the read key returns here until Hide retires it.
                // The game logged this popup's text just before showing it
                // (Popup.cs:1134-1138 in ShowBlock); the popup speaks it, the
                // log batch must not.
                BlazonMessages.DropPending(BlazonMarkup.Strip(message));
                // Menu items first, then bottom-row buttons: one label per
                // entry, order and count matching the controller's
                // selectedOption index space (after its input fields).
                List<string> labels = new List<string>();
                if (items != null)
                {
                    foreach (QudMenuItem item in items)
                    {
                        labels.Add(BlazonMarkup.StripLabel(item.text));
                    }
                }
                if (buttons != null)
                {
                    foreach (QudMenuItem button in buttons)
                    {
                        labels.Add(BlazonMarkup.StripLabel(button.text));
                    }
                }
                // ShowPopup ends with controller.Reselect(DefaultSelected)
                // and one controller update (PopupMessage.cs:871-872), so the
                // postfix reads the actual actionable selection instead of
                // assuming entry 0 - the live popup 44/45 defect announced
                // "equip (auto)" while Qud's focus was "get". selectedOption
                // walks input fields first; a selection resting on an input
                // field means there is no actionable selection to announce,
                // so no options collection is emitted at all and the focus
                // baseline marks the input, letting the first move to a real
                // entry speak.
                QudTextMenuController controller = __instance.controller;
                int inputs = controller != null && controller.inputFields != null
                    ? controller.inputFields.Count
                    : 0;
                int selected = controller != null ? controller.selectedOption : 0;
                long number;
                bool inputFocused = selected >= 0 && selected < inputs
                    && controller.inputFields[selected] == __instance.inputBox;
                // The campfire's ingredient picker speaks from the game's
                // typed selection (BlazonCooking.cs); its rendered "[X]"
                // rows would read as unchecked here.
                if (!inputFocused && BlazonCooking.Claim(bridge, __instance,
                    BlazonMarkup.Strip(title), items != null ? items.Count : 0, labels,
                    selected - inputs))
                {
                    if (BlazonTicker.TrackedPopup == __instance)
                    {
                        bridge.EndPopup(BlazonTicker.TrackedPopupNumber);
                        BlazonTicker.TrackedPopup = null;
                        BlazonTicker.TrackedPopupNumber = 0;
                    }
                    return;
                }
                string body = BlazonMarkup.Strip(message);
                string popupTitle = BlazonMarkup.Strip(title);
                if (inputFocused)
                {
                    number = bridge.BeginPopup(
                        body,
                        popupTitle,
                        null, 0, "input:" + selected);
                }
                else
                {
                    long selectedIndex = selected < 0 ? 0 : selected - inputs;
                    number = bridge.BeginPopup(
                        body,
                        popupTitle,
                        labels, selectedIndex, null,
                        items == null || items.Count == 0
                            ? BlazonLookAction.Claim(body, popupTitle) : null);
                }
                BlazonTicker.TrackedPopup = __instance;
                BlazonTicker.TrackedPopupNumber = number;
                if (inputFocused)
                {
                    string prompt = body.Length > 0 ? body : popupTitle;
                    TMPro.TMP_InputField.ContentType contentType =
                        __instance.inputBox.contentType;
                    // numeric records that a number was asked for, not that
                    // the field filters to digits. TradeScreen.HandleTradeSome
                    // reaches AskNumberAsync with empty RestrictChars
                    // (TradeScreen.cs:247); AskNumberAsync still passes
                    // askingNumber=true while ShowPopup leaves contentType
                    // Standard, which accepts letters and spaces
                    // (Popup.cs:1349, PopupMessage.cs:785-796, :992-1001).
                    bool numeric = (ShowingPopup == __instance && ShowingAskingNumber)
                        || contentType == TMPro.TMP_InputField.ContentType.IntegerNumber
                        || contentType == TMPro.TMP_InputField.ContentType.DecimalNumber;
                    // The popup's own Submit and Cancel buttons, with the keys
                    // their text was built from (BlazonPopupControls).
                    BlazonPopupControls controls = BlazonPopupControls.Read(buttons,
                        key => BlazonTutorial.NameKeyTokens(BlazonTutorial.Normalize(key)));
                    bridge.BeginPopupInput(number, prompt, __instance.inputBox.text, numeric,
                        controls.SubmitLabel, controls.SubmitKey,
                        controls.CancelLabel, controls.CancelKey);
                }
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("PopupMessage.ShowPopup", error);
            }
        }
    }

    /// <summary>
    /// Popup.NewPopupMessageAsync renders a copied PopupMessage in the
    /// DynamicPopupMessage view (Popup.cs:751-798). Its call reaches
    /// PopupMessage.SizeContentToWidth only after controller.Reselect and
    /// controller.Update (PopupMessage.cs:871-873), so this declared,
    /// single-caller method is an authoritative fallback for copied windows.
    /// It also observes ordinary windows; the ShowPopup postfix above uses
    /// SettledPopup to avoid emitting the same opening twice.
    /// </summary>
    [HarmonyPatch(typeof(PopupMessage), nameof(PopupMessage.SizeContentToWidth))]
    public static class BlazonPatchDynamicPopup
    {
        public static void Postfix(PopupMessage __instance)
        {
            try
            {
                QudTextMenuController controller = __instance.controller;
                string title = __instance.TitleContainer != null
                    && __instance.TitleContainer.activeSelf
                    && __instance.Title != null
                    ? __instance.Title.text
                    : "";
                string contextTitle = __instance.contextContainer != null
                    && __instance.contextContainer.activeSelf
                    && __instance.contextText != null
                    && __instance.contextText.gameObject.activeSelf
                    ? __instance.contextText.text
                    : "";
                BlazonPatchShowPopup.SettledPopup = __instance;
                BlazonPatchShowPopup.Observe(
                    __instance,
                    __instance.Message == null ? "" : __instance.Message.text,
                    title,
                    controller == null ? null : controller.bottomContextOptions,
                    controller == null ? null : controller.menuData,
                    contextTitle,
                    __instance.PopupID);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("PopupMessage.SizeContentToWidth", error);
            }
        }
    }

    [HarmonyPatch(typeof(PopupMessage), nameof(PopupMessage.Hide))]
    public static class BlazonPatchPopupHide
    {
        public static void Postfix(PopupMessage __instance)
        {
            try
            {
                BlazonBridge bridge = BlazonBridge.Instance;
                if (!bridge.Enabled)
                {
                    return;
                }
                BlazonCooking.Hidden(__instance);
                if (BlazonTicker.ConversationPopup == __instance)
                {
                    // A page transition or the conversation's end; the talk
                    // lifetime is owned by the HaveConversation postfix.
                    BlazonTicker.ConversationPopup = null;
                }
                if (BlazonTicker.TrackedPopup == __instance)
                {
                    long number = BlazonTicker.TrackedPopupNumber;
                    BlazonTicker.TrackedPopup = null;
                    BlazonTicker.TrackedPopupNumber = 0;
                    bridge.EndPopup(number);
                }
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("PopupMessage.Hide", error);
            }
        }
    }

    [HarmonyPatch(typeof(Look), nameof(Look.GenerateTooltipInformation),
        new Type[] { typeof(XRL.World.GameObject) })]
    public static class BlazonPatchLook
    {
        public static void Postfix(XRL.World.GameObject go, Look.TooltipInformation __result)
        {
            try
            {
                if (!BlazonBridge.Instance.Enabled)
                {
                    return;
                }
                string name = BlazonMarkup.Strip(__result.DisplayName).Trim();
                BlazonBridge.Instance.EmitLook(
                    __result.DisplayName, __result.LongDescription, __result.WoundLevel,
                    __result.FeelingText, __result.DifficultyText);
                BlazonLookAction.Capture(go, __result);
                BlazonCursor.Observe(BlazonBridge.Instance, go, name);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("Look.GenerateTooltipInformation", error);
            }
        }
    }

    /// <summary>Common normalization and lifetime begin for the two mutually
    /// exclusive conversation render paths. The callers own the authority of
    /// their raw values; this helper ensures both paths retire pointer evidence
    /// and normalize the talk body and labels identically before beginning
    /// exactly one page.</summary>
    internal static class BlazonTalkPage
    {
        public static void Observe(BlazonBridge bridge, string title, string intro,
            List<string> rawOptions, bool classicRender)
        {
            bridge.EndLook();
            bridge.EndCursor();
            string speaker = BlazonMarkup.Strip(title).Trim();
            string body = BlazonMarkup.NormalizeTalkBody(intro);
            List<string> options = new List<string>();
            if (rawOptions != null)
            {
                foreach (string option in rawOptions)
                {
                    options.Add(BlazonMarkup.StripLabel(option));
                }
            }
            bridge.BeginTalkPage(speaker, body, options, classicRender);
        }
    }

    [HarmonyPatch(typeof(ConversationUI), nameof(ConversationUI.RenderClassic))]
    public static class BlazonPatchRenderClassicConversation
    {
        public static void Prefix()
        {
            try
            {
                BlazonBridge bridge = BlazonBridge.Instance;
                if (!bridge.Enabled || UIManager.UseNewPopups)
                {
                    return;
                }
                Node node = ConversationUI.CurrentNode;
                List<Choice> choices = ConversationUI.CurrentChoices;
                if (node == null || choices == null)
                {
                    return;
                }
                // RenderableLines and RenderableSelection construct their
                // drawn lines from these same GetDisplayText(true) values.
                // This path is guarded out of modern mode, whose final
                // RenderNodeEvent/DisplayTextEvent values remain owned by the
                // Popup.ShowConversation prefix below.
                List<string> options = new List<string>(choices.Count);
                foreach (Choice choice in choices)
                {
                    options.Add(choice == null ? "" : choice.GetDisplayText(true));
                }
                BlazonTicker.ConversationPopup = null;
                BlazonTalkPage.Observe(
                    bridge,
                    ConversationUI.GetTitle(),
                    node.GetDisplayText(true),
                    options,
                    classicRender: true);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("ConversationUI.RenderClassic", error);
            }
        }
    }

    [HarmonyPatch(typeof(Popup), nameof(Popup.ShowConversation),
        new Type[]
        {
            typeof(string), typeof(IRenderable), typeof(string), typeof(List<string>),
            typeof(bool), typeof(bool), typeof(bool),
        })]
    public static class BlazonPatchShowConversation
    {
        public static void Prefix(string Title, string Intro, List<string> Options)
        {
            try
            {
                BlazonBridge bridge = BlazonBridge.Instance;
                if (!bridge.Enabled)
                {
                    return;
                }
                // ConversationUI.Render calls this overload only after it has
                // converted choices with GetDisplayText(true), sent
                // RenderNodeEvent (which may rewrite Title), and rendered the
                // node with GetDisplayText(true). These arguments remain the
                // modern path's final authority, unlike the earlier Prepare
                // snapshot.
                BlazonTalkPage.Observe(
                    bridge, Title, Intro, Options, classicRender: false);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("Popup.ShowConversation", error);
            }
        }
    }

    [HarmonyPatch(typeof(ConversationUI), nameof(ConversationUI.HaveConversation),
        new Type[]
        {
            typeof(Conversation), typeof(XRL.World.GameObject), typeof(XRL.World.GameObject),
            typeof(XRL.World.GameObject), typeof(XRL.World.GameObject),
            typeof(bool), typeof(bool), typeof(bool),
        })]
    public static class BlazonPatchConversationEnd
    {
        public static void Postfix()
        {
            try
            {
                if (!BlazonBridge.Instance.Enabled)
                {
                    return;
                }
                // HaveConversation blocks for the whole conversation and has
                // already Reset() the statics in its finally; only the
                // lifetime end is left to announce.
                BlazonTicker.ConversationPopup = null;
                BlazonBridge.Instance.EndTalk();
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("ConversationUI.HaveConversation", error);
            }
        }
    }

    [HarmonyPatch(typeof(UITextSkin), nameof(UITextSkin.SetText), new Type[] { typeof(string) })]
    public static class BlazonPatchTextSkin
    {
        public static void Postfix(string text, bool __result)
        {
            try
            {
                // SetText returns false when the text is unchanged; only real
                // changes are raw evidence.
                if (!__result || !BlazonBridge.Instance.Enabled)
                {
                    return;
                }
                string plain = BlazonMarkup.Strip(text).Trim();
                if (plain.Length == 0)
                {
                    return;
                }
                string screen = null;
                GameManager manager = GameManager.Instance;
                if (manager != null)
                {
                    screen = manager.CurrentGameView;
                }
                BlazonBridge.Instance.RawDraw(plain, screen);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("UITextSkin.SetText", error);
            }
        }
    }

    [HarmonyPatch(typeof(GameManager), "OnUpdate")]
    public static class BlazonPatchTickerBootstrap
    {
        public static void Postfix()
        {
            try
            {
                BlazonTicker.Ensure();
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("GameManager.OnUpdate", error);
            }
        }
    }
}
