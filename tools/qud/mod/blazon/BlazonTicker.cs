using System;
using System.Collections.Generic;
using Qud.UI;
using UnityEngine;

namespace Blazon
{
    /// <summary>
    /// Unity-side runner for the bridge. Created once from the
    /// GameManager.OnUpdate postfix (mods compile inside GameManager's own
    /// Awake routine, so an Awake postfix would never fire). Its Update tick,
    /// a real Unity update and not a Harmony patch, sends the heartbeat,
    /// polls the five Blazon UI-layer commands, watches the player's
    /// position for the orientation reset, sweeps dead semantic lists, and
    /// polls menu focus and the focused popup inputBox: the generic
    /// QudBaseMenuController selectedOption setter is not patched (generic
    /// class patching risk), the live values are read here each frame and
    /// re-emitted on change.
    ///
    /// The commands are polled with ControlManager.isCommandDown(id,
    /// repeat: false, ignoreSkipframes: true, skipTutorialCheck: true):
    /// repeat off so a held key is one press; ignoreSkipframes so
    /// ResetInput's post-menu skip frames cannot eat an explicit
    /// accessibility key; skipTutorialCheck because TutorialManager
    /// deliberately blocks commands during tutorial popups and the reader
    /// keys must keep working there. Rebinding and input-field suppression
    /// stay Qud's own: these are ordinary UI-layer command bindings, and
    /// isCommandDown itself ignores keys typed into an input field. The
    /// retired player-part path (BlazonCommandListener) registers nothing,
    /// so a press dispatches exactly once.
    /// </summary>
    public sealed class BlazonTicker : MonoBehaviour
    {
        private static bool created;

        /// <summary>Tracked non-conversation popup, written on the UI thread.</summary>
        public static PopupMessage TrackedPopup;
        public static long TrackedPopupNumber;

        /// <summary>The popup currently presenting a conversation page.</summary>
        public static PopupMessage ConversationPopup;

        public static void Ensure()
        {
            if (created)
            {
                return;
            }
            created = true;
            if (!BlazonBridge.Instance.Enabled)
            {
                return;
            }
            GameObject holder = new GameObject("BlazonTicker");
            UnityEngine.Object.DontDestroyOnLoad(holder);
            holder.AddComponent<BlazonTicker>();
            UnityEngine.Debug.Log("Blazon: ticker created");
        }

        /// <summary>
        /// Owner cleanup point for the bridge's sender: Unity calls this on
        /// every MonoBehaviour when the application quits, and this object
        /// lives for the whole process (DontDestroyOnLoad). The bridge closes
        /// its transport once; publications after that are dropped.
        /// </summary>
        private void OnApplicationQuit()
        {
            try
            {
                BlazonBridge.Instance.Shutdown();
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("BlazonTicker.OnApplicationQuit", error);
            }
        }

        private void Update()
        {
            try
            {
                BlazonBridge bridge = BlazonBridge.Instance;
                string screen = null;
                GameManager manager = GameManager.Instance;
                if (manager != null)
                {
                    screen = manager.CurrentGameView;
                }
                bridge.Tick(screen);
                BlazonLog.WatchGame(bridge);
                BlazonMessages.Flush(bridge);
                BlazonCursor.Sweep(bridge, screen);
                BlazonBook.Sweep(bridge, screen);
                BlazonWorldGeneration.Sweep(bridge, screen);
                BlazonTutorial.Flush(bridge);
                BlazonTutorial.BeginFrame();
                BlazonOrientation.CheckMovement(bridge);
                BlazonConditions.Check(bridge, screen);
                PollCommands(bridge);
                BlazonLog.Sweep(bridge, screen);
                BlazonTabs.Sweep(bridge, screen);
                BlazonSheet.Sweep(bridge, screen);
                BlazonTerminals.Sweep(bridge, screen);
                BlazonLists.Sweep(bridge);
                BlazonLists.SweepOverlay(bridge);
                BlazonLists.SweepPaperdoll(bridge);
                // Last among the Embark surfaces: AfterShow activates Next,
                // so the overlay list settles first and cannot interrupt the
                // complete build summary one ticker frame later.
                BlazonBuildSummary.Sweep(bridge);

                PopupMessage popup = TrackedPopup;
                if (popup != null && TrackedPopupNumber != 0)
                {
                    string inputValue;
                    if (ReadInput(popup, out inputValue))
                    {
                        bridge.UpdatePopupInput(TrackedPopupNumber, inputValue);
                    }
                    string label;
                    long index;
                    bool bottomButton;
                    if (ReadFocus(popup, out label, out index, out bottomButton))
                    {
                        // For a plain popup the options collection carries
                        // menu items then bottom buttons in one index space,
                        // so the continuing index is aligned as-is.
                        bridge.UpdatePopupFocus(TrackedPopupNumber, label, index);
                    }
                }

                PopupMessage cooking = BlazonCooking.Window as PopupMessage;
                if (cooking != null)
                {
                    string label;
                    long index;
                    bool bottomButton;
                    if (ReadFocus(cooking, out label, out index, out bottomButton))
                    {
                        // The same index space the picker was claimed with:
                        // Cook, the ingredient rows, then the buttons.
                        BlazonCooking.Poll(bridge, cooking, index);
                    }
                }

                long talk = bridge.CurrentTalk();
                if (talk != 0)
                {
                    PopupMessage conversation = ConversationPopup;
                    if (conversation != null)
                    {
                        string label;
                        long index;
                        bool bottomButton;
                        if (ReadFocus(conversation, out label, out index, out bottomButton))
                        {
                            // The talk options collection holds only the
                            // conversation choices, so a bottom button (Look,
                            // Trade, End) has no option_N to point at: report
                            // its label with index -1, the outside-the-choices
                            // sentinel, instead of an index past the count.
                            bridge.UpdateTalkFocus(talk, label,
                                bottomButton ? -1 : index,
                                "QudBaseMenuController.selectedOption");
                        }
                    }
                    else if (!UIManager.UseNewPopups)
                    {
                        string label;
                        long index;
                        if (ReadClassicTalkFocus(out label, out index))
                        {
                            bridge.UpdateTalkFocus(talk, label, index,
                                "ConversationUI.SelectedChoice");
                        }
                    }
                }
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("BlazonTicker.Update", error);
            }
        }

        /// <summary>
        /// Read only PopupMessage.inputBox while that exact typed field owns
        /// both the controller selection and Unity focus. A field that lost
        /// focus retains its last state for the read key but emits no edits.
        /// </summary>
        private static bool ReadInput(PopupMessage popup, out string value)
        {
            value = null;
            QudTextMenuController controller = popup.controller;
            if (controller == null || popup.inputBox == null
                || controller.inputFields == null)
            {
                return false;
            }
            int selected = controller.selectedOption;
            if (selected < 0 || selected >= controller.inputFields.Count)
            {
                return false;
            }
            ControlledTMPInputField input = controller.inputFields[selected];
            if (input != popup.inputBox || !input.isFocused || !input.selected)
            {
                return false;
            }
            value = input.text ?? "";
            return true;
        }

        /// <summary>
        /// The five Blazon commands, polled once per frame. isCommandDown
        /// answers true exactly on the frame the press was dequeued
        /// (FrameDownCommand), so each press dispatches once; the poll never
        /// consumes the command, and no game command shares these IDs.
        /// </summary>
        private static void PollCommands(BlazonBridge bridge)
        {
            if (ControlManager.isCommandDown("Blazon_Stop",
                repeat: false, ignoreSkipframes: true, skipTutorialCheck: true))
            {
                bridge.SendInput("stop");
            }
            if (ControlManager.isCommandDown("Blazon_Read",
                repeat: false, ignoreSkipframes: true, skipTutorialCheck: true))
            {
                bridge.SendInput("read_collection");
            }
            if (ControlManager.isCommandDown("Blazon_Mark",
                repeat: false, ignoreSkipframes: true, skipTutorialCheck: true))
            {
                bridge.SendInput("mark");
            }
            if (ControlManager.isCommandDown("Blazon_Capture",
                repeat: false, ignoreSkipframes: true, skipTutorialCheck: true))
            {
                bridge.SendInput("capture");
            }
            if (ControlManager.isCommandDown("Blazon_Orient",
                repeat: false, ignoreSkipframes: true, skipTutorialCheck: true))
            {
                BlazonOrientation.Scan(bridge);
            }
            if (ControlManager.isCommandDown("Blazon_OrientIn",
                repeat: false, ignoreSkipframes: true, skipTutorialCheck: true))
            {
                BlazonOrientation.ScanInward(bridge);
            }
            if (ControlManager.isCommandDown("Blazon_Vitals",
                repeat: false, ignoreSkipframes: true, skipTutorialCheck: true))
            {
                BlazonStatus.Vitals(bridge);
            }
            if (ControlManager.isCommandDown("Blazon_Hints",
                repeat: false, ignoreSkipframes: true, skipTutorialCheck: true))
            {
                GameManager manager = GameManager.Instance;
                BlazonStatus.Hints(bridge, manager == null ? null : manager.CurrentGameView);
            }
            if (ControlManager.isCommandDown("Blazon_Log",
                repeat: false, ignoreSkipframes: true, skipTutorialCheck: true))
            {
                GameManager manager = GameManager.Instance;
                BlazonLog.Toggle(bridge, manager == null ? null : manager.CurrentGameView);
            }
        }

        /// <summary>
        /// The highlighted entry of a modern popup menu. selectedOption walks
        /// input fields, then menu items, then bottom-row buttons
        /// (QudBaseMenuController.cs:81-129); the reported index is relative
        /// to the menu items, buttons continuing after them, matching the
        /// order the options collection was emitted in.
        /// </summary>
        private static bool ReadFocus(PopupMessage popup, out string label, out long index,
            out bool bottomButton)
        {
            label = null;
            index = -1;
            bottomButton = false;
            QudTextMenuController controller = popup.controller;
            if (controller == null)
            {
                return false;
            }
            int selected = controller.selectedOption;
            if (selected < 0)
            {
                return false;
            }
            int inputs = controller.inputFields != null ? controller.inputFields.Count : 0;
            if (selected < inputs)
            {
                return false;
            }
            int menuIndex = selected - inputs;
            List<QudMenuItem> menu = controller.menuData;
            int menuCount = menu != null ? menu.Count : 0;
            if (menuIndex < menuCount)
            {
                label = BlazonMarkup.StripLabel(menu[menuIndex].text);
                index = menuIndex;
                return label.Length > 0;
            }
            List<QudMenuItem> buttons = controller.bottomContextOptions;
            int buttonIndex = menuIndex - menuCount;
            if (buttons != null && buttonIndex < buttons.Count)
            {
                label = BlazonMarkup.StripLabel(buttons[buttonIndex].text);
                index = menuIndex;
                bottomButton = true;
                return label.Length > 0;
            }
            return false;
        }

        private static bool ReadClassicTalkFocus(out string label, out long index)
        {
            label = null;
            index = -1;
            List<XRL.World.Conversations.Choice> choices = XRL.UI.ConversationUI.CurrentChoices;
            int selected = XRL.UI.ConversationUI.SelectedChoice;
            if (choices == null || selected < 0 || selected >= choices.Count)
            {
                return false;
            }
            XRL.World.Conversations.Choice choice = choices[selected];
            if (choice == null)
            {
                return false;
            }
            label = BlazonMarkup.StripLabel(choice.GetDisplayText(false));
            index = selected;
            return label.Length > 0;
        }
    }
}
