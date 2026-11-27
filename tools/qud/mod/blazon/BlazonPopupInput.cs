using System;
using System.Collections.Generic;
using Qud.UI;
using XRL.UI;

namespace Blazon
{
    /// <summary>
    /// The submit and cancel controls of a PopupMessage input popup, read
    /// from the popup's own bottom buttons (ShowPopup's buttons argument,
    /// which it stores as controller.bottomContextOptions). AskNumberAsync
    /// and AskStringAsync are the only callers that give ShowPopup an input
    /// default in build 24626113 (Popup.cs:1349, :1396); their buttons come
    /// from PopupMessage.SubmitCancelButton and its Color and Hold siblings,
    /// whose desktop text is "[" + getCommandInputDescription(command) + "]
    /// Submit" (PopupMessage.cs:555-597). The screen's "[Return] Submit" is
    /// therefore the current binding, not a constant.
    ///
    /// The roles follow the game's own handlers, never the English label:
    /// submit is the first button whose hotkey is Submit, Accept or
    /// CmdOptions, the button OnInputSubmit selects when the field submits
    /// (PopupMessage.cs:946-958); cancel is the first button whose command is
    /// Cancel, the one ActivateContextButton turns into Cancel()
    /// (QudBaseMenuController.cs:465). The label is the button's stripped
    /// text, as popup focus speaks it, less the key it was drawn with. The
    /// key is the same ControlManager.getCommandInputDescription call the
    /// button text was built from, for the button's own hotkey command, so a
    /// remapped key is named as remapped. A hotkey that is not one command (a
    /// comma list or a char: key) and a command with nothing bound yield no
    /// key; the bridge then leaves that control out of the spoken controls
    /// rather than guessing Return or Escape.
    /// </summary>
    public sealed class BlazonPopupControls
    {
        /// <summary>getCommandInputDescription's answer off the UI thread
        /// (ControlManager.cs:1375); never a key name.</summary>
        private const string NotOnUiContext = "NEEDUICONTEXT";

        public string SubmitLabel = "";
        public string SubmitKey = "";
        public string CancelLabel = "";
        public string CancelKey = "";

        /// <summary>speakableKey turns a binding description into the words
        /// the maps speak (the ShowPopup postfix passes the coach-mark and
        /// legend normalizer); an empty result is no key.</summary>
        public static BlazonPopupControls Read(List<QudMenuItem> buttons,
            Func<string, string> speakableKey)
        {
            BlazonPopupControls controls = new BlazonPopupControls();
            if (buttons == null)
            {
                return controls;
            }
            bool haveSubmit = false;
            bool haveCancel = false;
            foreach (QudMenuItem button in buttons)
            {
                if (!haveSubmit && IsSubmit(button.hotkey))
                {
                    haveSubmit = true;
                    ReadControl(button, speakableKey,
                        out controls.SubmitLabel, out controls.SubmitKey);
                }
                if (!haveCancel && button.command == "Cancel")
                {
                    haveCancel = true;
                    ReadControl(button, speakableKey,
                        out controls.CancelLabel, out controls.CancelKey);
                }
            }
            return controls;
        }

        private static bool IsSubmit(string hotkey)
        {
            return hotkey == "Submit" || hotkey == "Accept" || hotkey == "CmdOptions";
        }

        private static void ReadControl(QudMenuItem button, Func<string, string> speakableKey,
            out string label, out string key)
        {
            string description = Describe(button.hotkey);
            label = LabelFor(button.text ?? "", description);
            key = "";
            if (description.Length > 0)
            {
                key = ((speakableKey == null ? description : speakableKey(description)) ?? "")
                    .Trim();
            }
        }

        /// <summary>The binding description for one hotkey command, "" when
        /// the hotkey is not a single command or nothing usable is bound.</summary>
        private static string Describe(string hotkey)
        {
            if (string.IsNullOrEmpty(hotkey) || hotkey.IndexOf(',') >= 0
                || hotkey.StartsWith("char:", StringComparison.Ordinal))
            {
                return "";
            }
            string description = ControlManager.getCommandInputDescription(hotkey,
                Options.ModernUI);
            if (string.IsNullOrEmpty(description) || description == NotOnUiContext)
            {
                return "";
            }
            return description;
        }

        /// <summary>
        /// StripLabel removes a bracketed "[Return] " key. The Hold sets
        /// (PopupMessage.cs:599-635), which AskStringAsync uses for the typed
        /// RETIRE confirmations, draw "{{W|Return}} {{y|Submit}}" without
        /// brackets, so their leading key is removed here when it is exactly
        /// the button's own description.
        /// </summary>
        private static string LabelFor(string text, string description)
        {
            string label = BlazonMarkup.StripLabel(text);
            string shown = BlazonMarkup.Strip(description).Trim();
            if (shown.Length > 0
                && !BlazonMarkup.Strip(text).TrimStart().StartsWith("[", StringComparison.Ordinal)
                && label.StartsWith(shown + " ", StringComparison.Ordinal))
            {
                label = label.Substring(shown.Length + 1).TrimStart();
            }
            return label;
        }
    }
}
