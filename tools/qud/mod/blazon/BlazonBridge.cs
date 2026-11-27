using System;
using Blazon.Source;
using Blazon.Source.Codec;
using FieldEntries = System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string, Blazon.Source.Field>>;
using System.Collections.Generic;
using System.Text;

namespace Blazon
{
    /// <summary>
    /// The Blazon bridge for Caves of Qud: emits blazon.semantic-pieces/draft-1
    /// transactions over a Unix datagram socket, exactly as the OpenEnroth
    /// bridge does (patches/openenroth 0001, 0005, 0006, 0015, 0016 in the
    /// blazon repository). Inert unless the BLAZON_SOCKET environment variable
    /// names a socket path. Never blocks the game: the datagrams go through
    /// the standalone sender (libraries/unix-datagram, shared into the mod as
    /// UnixDatagrams.cs and adapted by BlazonSender), which is non-blocking
    /// and per-datagram addressed, and a failed send simply drops the datagram
    /// (the sequence number is reserved only when a datagram actually leaves,
    /// so a dropped send never opens a permanent gap in the run).
    ///
    /// Collections, subject qud/game unless stated:
    ///   qud.message.state       body                        message_instance
    ///   qud.condition.state     body                        condition_instance
    ///   qud.coating.state       body                        coating_instance
    ///   qud.log.state           position, count, body       log_instance
    ///   qud.popup.state         body, title (when present)  popup_instance
    ///   qud.popup.look.state    name, health, attitude, difficulty, body, summary_mask
    ///                                                       popup_instance
    ///   qud.popup.option.state  count, selected_index, selected_position,
    ///                           selected_label, option_0..N popup_instance
    ///   qud.popup.focus.state   label, index                popup_instance
    ///   qud.popup.input.state   prompt, value, numeric, empty,
    ///                           controls, controls_if_empty,
    ///                           submit_label, submit_key,
    ///                           cancel_label, cancel_key    popup_instance
    ///   qud.popup.input.change.state value, numeric, empty  popup_instance
    ///   qud.popup.input.controls.state controls, submit_label, submit_key,
    ///                           cancel_label, cancel_key    popup_instance
    ///   qud.look.state          name, health, attitude, difficulty, body, summary_mask
    ///                                      (qud/pointer)  look_instance
    ///   qud.talk.state          speaker (when present), body dialogue_instance
    ///   qud.talk.option.state   count, option_0..option_N,
    ///                           first_is_ellipsis, sole_is_ellipsis dialogue_instance
    ///   qud.talk.focus.state    label, index, label_is_ellipsis dialogue_instance
    ///   qud.ui-list.state       role, heading, count, selected_index,
    ///                           selected_position, selected_label,
    ///                           option_0..option_N          ui_list_instance
    ///   qud.ui-focus.state      label, index                ui_list_instance
    ///   qud.tab.state           label, index, count         tab_instance
    ///   qud.terminal.state      body                        terminal_instance
    ///   qud.terminal.footer.state body                      terminal_instance
    ///   qud.terminal.option.state count, selected_index,
    ///                           selected_position, selected_label,
    ///                           option_0..option_N          terminal_instance
    ///   qud.terminal.focus.state label, index               terminal_instance
    ///   qud.tutorial.state      instruction, target_kind,
    ///                           target (when present)       tutorial_instance
    ///   qud.orientation.state   ring, body                  orientation_instance
    ///   qud.cooking.*           the campfire ingredient picker, cooking_instance
    ///                           (BlazonCooking.cs)
    ///
    /// Choices are option_0..option_N field pieces plus a count inside one
    /// options collection per popup or talk page, not one collection per
    /// choice: the runtime's EvidenceStore keeps a single live collection per
    /// kind and would displace per-choice collections one by another. The
    /// popup options and the semantic list carry the authoritative initial
    /// selection (selected_index/position/label read from the live
    /// controller), and that selection is the focus baseline recorded at
    /// emission: focus collections are emitted only when the highlight
    /// changes afterwards, so the initial highlight never speaks twice and an
    /// early move before the first poll is a change and speaks. Talk collections
    /// carry the conversation page shown in the popup window. A separate modal
    /// opened over that page emits its own popup collections while the underlying
    /// conversation stays live.
    /// </summary>
    public sealed partial class BlazonBridge
    {
        private const string Build = "steam-24626113+blazon";
        private const string GameSubjectId = "qud/game";
        private const string PointerSubjectId = "qud/pointer";

        private static BlazonBridge instance;
        private static readonly object instanceGate = new object();

        public static BlazonBridge Instance
        {
            get
            {
                lock (instanceGate)
                {
                    if (instance == null)
                    {
                        instance = new BlazonBridge();
                    }
                    return instance;
                }
            }
        }

        private readonly object gate = new object();
        private readonly string socketPath;
        private readonly string sourceRun;
        private readonly DateTime startedAt;
        private readonly int heartbeatSeconds = 3;

        private readonly SourceSession session;
        private long frame;
        private DateTime lastHeartbeat = DateTime.MinValue;
        private static readonly string[] ReplayOrder = {
            "lookOps",
            "popupOps",
            "popupInputOps",
            "popupInputChangeOps",
            "popupInputControlsOps",
            "popupOptionOps",
            "popupFocusOps",
            "cookingOps",
            "cookingEventOps",
            "cookingSelectionOps",
            "cookingFocusOps",
            "messageOps",
            "talkOps",
            "talkOptionOps",
            "talkFocusOps",
            "uiListOps",
            "uiFocusOps",
            "uiDetailOps",
            "questOps",
            "buildSummaryOps",
            "worldGenerationOps",
            "terminalOps",
            "terminalOptionOps",
            "terminalFocusOps",
            "terminalFooterOps",
            "tutorialOps",
            "orientationOps",
            "hereOps",
            "cursorOps",
            "bookOps",
            "vitalsOps",
            "hintsOps",
            "conditionOps",
            "coatingOps",
            "logOps",
            "tabOps",
            "sheetPointsOps",
        };

        private long popupNumber;
        private long lookNumber;
        private long talkNumber;
        private long uiListNumber;
        private long uiDetailNumber;
        private long buildSummaryNumber;
        private long worldGenerationNumber;
        private long terminalNumber;
        private long tabNumber;
        private long questNumber;
        private long sheetPointsNumber;
        private bool sheetPointsSkills;
        private long tutorialNumber;
        private long orientationNumber;
        private long hereNumber;
        private long cursorNumber;
        private string popupFocusKey;
        private string popupInputKey;
        private string popupInputPrompt;
        private bool popupInputNumeric;
        private string popupInputSubmitLabel;
        private string popupInputSubmitKey;
        private string popupInputCancelLabel;
        private string popupInputCancelKey;
        private long popupInputControls;
        private string talkFocusKey;
        private string uiFocusKey;
        private string uiDetailKey;
        private string questKey;
        private string terminalFocusKey;
        private string tutorialKey;
        private string tutorialInstruction;
        private string tutorialKind;
        private string tutorialTarget;
        private long tutorialPointer;

        // Raw draw refractory: a text re-drawn within this many ticker frames
        // is not resent; the runtime's own refractory filter does the real
        // novelty selection.
        private readonly Dictionary<string, long> rawSeen = new Dictionary<string, long>();
        private const long RawRefractoryFrames = 30;

        private static readonly Dictionary<string, long> errorCounts = new Dictionary<string, long>();

        public bool Enabled { get; }

        private BlazonBridge()
        {
            socketPath = Environment.GetEnvironmentVariable("BLAZON_SOCKET");
            if (string.IsNullOrEmpty(socketPath))
            {
                return;
            }
            string heartbeat = Environment.GetEnvironmentVariable("BLAZON_HEARTBEAT_SECONDS");
            if (!string.IsNullOrEmpty(heartbeat))
            {
                int parsed;
                if (int.TryParse(heartbeat, out parsed))
                {
                    heartbeatSeconds = parsed;
                }
            }
            startedAt = DateTime.UtcNow;
            string token = Guid.NewGuid().ToString("N").Substring(0, 16);
            // Invariant: the run id is wire-visible and the current culture's
            // calendar is not always Gregorian.
            sourceRun = "qud-mod:" + startedAt.ToString("yyyyMMddTHHmmss",
                    System.Globalization.CultureInfo.InvariantCulture) + ":pid"
                + System.Diagnostics.Process.GetCurrentProcess().Id + ":random" + token;
            Enabled = true;
            session = new SourceSession(sourceRun, "CavesOfQud", Build,
                new BlazonSender(socketPath, null), ReplayOrder);
            UnityEngine.Debug.Log("Blazon: bridge enabled, socket " + socketPath
                + ", source run " + sourceRun + ", heartbeat " + heartbeatSeconds + "s");
        }

        /// <summary>
        /// A patch body threw. Count it, log the first occurrence per site,
        /// and carry on: an exception in the bridge must never reach the game.
        /// </summary>
        public static void CountError(string site, Exception error)
        {
            try
            {
                bool first;
                lock (errorCounts)
                {
                    long seen;
                    errorCounts.TryGetValue(site, out seen);
                    errorCounts[site] = seen + 1;
                    first = seen == 0;
                }
                if (first)
                {
                    UnityEngine.Debug.LogWarning("Blazon: error in " + site + ": " + error);
                }
            }
            catch
            {
            }
        }

        // ------------------------------------------------------------------
        // Surfaces
        // ------------------------------------------------------------------

        /// <summary>One player-log message; the next one displaces it (implicit end).</summary>
        public void EmitMessage(string body)
        {
            if (!Enabled || string.IsNullOrEmpty(body))
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    long number;
                    if (!AllocateNumber(out number)) return;
                    string inst = "qud/message/" + number;
                    string coll = inst + "/state";
                    const string hook = "XRL.Messages.MessageQueue.Add(string)";
                    FieldEntries fields = new FieldEntries
                    {
                        TextField(inst, coll, "message_instance", GameSubjectId, "body",
                            "MessageQueue.Messages", hook, body),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, coll, "message_instance",
                        "qud.message.state", GameSubjectId, "game", "Caves of Qud",
                        "XRLCore", hook, fields);
                    SendTransaction(ops, "messageOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>
        /// A modern popup opened: body, optional title, and its choice labels
        /// (menu items first, then bottom-row buttons, one index space, the
        /// same order the controller's selectedOption walks). selectedIndex
        /// is the popup's actual initial selection in that index space - the
        /// ShowPopup postfix reads controller.selectedOption after Reselect
        /// ran, never assuming entry 0 (the live popup 44/45 defect) - and it
        /// becomes the focus baseline here, at emission, so an early
        /// highlight move before the first poll is a change and speaks.
        /// focusBaseline covers the optionless paths: a popup whose initial
        /// focus rests on an input field passes "input:N" so the first move
        /// to an actionable entry emits. Ends any popup still live. Returns
        /// the popup number for focus updates and Hide.
        /// </summary>
        public long BeginPopup(string body, string title, List<string> options,
            long selectedIndex, string focusBaseline, BlazonLookText look = null)
        {
            if (!Enabled)
            {
                return 0;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndPopupLocked();
                long number;
                if (!AllocateNumber(out number)) return 0;
                popupNumber = number;
                string inst = "qud/popup/" + number;
                const string hook = "Qud.UI.PopupMessage.ShowPopup";
                // The body is the one field the Voice renders. PickOption-style
                // popups carry the prompt in the title with no message at all,
                // so an empty stripped body falls back to the stripped title
                // rather than opening silent.
                string bodyText = body ?? "";
                if (bodyText.Length == 0 && !string.IsNullOrEmpty(title))
                {
                    bodyText = title;
                }
                try
                {
                    FieldEntries fields = new FieldEntries
                    {
                        TextField(inst, inst + "/state", "popup_instance", GameSubjectId, "body",
                            "PopupMessage.ShowPopup message", hook, bodyText),
                    };
                    if (!string.IsNullOrEmpty(title))
                    {
                        fields.Add(TextField(inst, inst + "/state", "popup_instance", GameSubjectId,
                            "title", "PopupMessage.ShowPopup title", hook, title));
                    }
                    if (look != null)
                        fields = LookFields(inst, "popup_instance", GameSubjectId, look);
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state", "popup_instance",
                        look == null ? "qud.popup.state" : "qud.popup.look.state",
                        GameSubjectId, "game", "Caves of Qud", "Qud.UI.PopupMessage", hook, fields);
                    SendTransaction(ops, "popupOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                }
                if (options != null && options.Count > 0)
                {
                    if (selectedIndex < 0)
                    {
                        selectedIndex = 0;
                    }
                    if (selectedIndex >= options.Count)
                    {
                        selectedIndex = options.Count - 1;
                    }
                    try
                    {
                        FieldEntries optionFields = OptionFields(inst, inst + "/options/state",
                            "popup_instance",
                            "QudTextMenuController.menuData + bottomContextOptions", hook,
                            options, selectedIndex);
                        List<CollectionSnapshot> optionOps = CollectionOps(inst, inst + "/options/state",
                            "popup_instance", "qud.popup.option.state", GameSubjectId, "game",
                            "Caves of Qud", "Qud.UI.PopupMessage", hook, optionFields);
                        SendTransaction(optionOps, "popupOptionOps");
                    }
                    catch (CodecException error)
                    {
                        BlazonDiagnostics.Add(session.RefuseState(error));
                    }
                    popupFocusKey = selectedIndex + ":" + (options[(int)selectedIndex] ?? "");
                }
                else
                {
                    popupFocusKey = focusBaseline;
                }
                return number;
            }
        }

        /// <summary>The highlighted popup choice changed (polled from the ticker).</summary>
        public void UpdatePopupFocus(long popup, string label, long index)
        {
            if (!Enabled || string.IsNullOrEmpty(label))
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (popup != popupNumber || popupNumber == 0)
                    {
                        return;
                    }
                    string key = index + ":" + label;
                    if (popupFocusKey == null)
                    {
                        // Fallback for a popup that opened with neither options
                        // nor an input baseline: the first poll records the open
                        // state silently. Every ordinary popup already set its
                        // baseline to the authoritative selection in BeginPopup.
                        popupFocusKey = key;
                        return;
                    }
                    if (key == popupFocusKey)
                    {
                        return;
                    }
                    string inst = "qud/popup/" + popupNumber;
                    const string hook = "BlazonTicker.Update selectedOption poll";
                    FieldEntries fields = FocusFields(inst, inst + "/focus/state",
                        "popup_instance", "QudBaseMenuController.selectedOption", hook, label, index);
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/focus/state", "popup_instance",
                        "qud.popup.focus.state", GameSubjectId, "game", "Caves of Qud",
                        "Qud.UI.PopupMessage", hook, fields);
                    if (SendTransaction(ops, "popupFocusOps"))
                    {
                        popupFocusKey = key;
                    }
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>
        /// The popup opened on its own inputBox. The retained state carries the
        /// prompt, current value and the popup's submit and cancel controls for
        /// the read key; the change collection is the automatic, value-only
        /// announcement. The controls collection follows the first delivered
        /// value once, and only when a control has a key to name. All three use
        /// the popup lifetime, so one Hide retires every modal surface. Typed
        /// flags let the maps supply the wording while the bridge emits no
        /// English. Returns only after attempting the opening value, leaving a
        /// failed change send eligible for the ticker to retry.
        /// </summary>
        public void BeginPopupInput(long popup, string prompt, string value, bool numeric,
            string submitLabel, string submitKey, string cancelLabel, string cancelKey)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (popup == 0 || popup != popupNumber || string.IsNullOrEmpty(prompt))
                    {
                        return;
                    }
                    popupInputPrompt = prompt;
                    popupInputNumeric = numeric;
                    popupInputSubmitLabel = ControlText(submitLabel);
                    popupInputSubmitKey = ControlText(submitKey);
                    popupInputCancelLabel = ControlText(cancelLabel);
                    popupInputCancelKey = ControlText(cancelKey);
                    popupInputControls = ControlsMask(popupInputSubmitLabel, popupInputSubmitKey,
                        popupInputCancelLabel, popupInputCancelKey);
                    popupInputKey = null;
                    session.ForgetReplay("popupInputControlsOps");
                    EmitPopupInputLocked(value ?? "", "Qud.UI.PopupMessage.ShowPopup");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>A control's label or key, trimmed; "" when it has none.</summary>
        private static string ControlText(string text)
        {
            return string.IsNullOrWhiteSpace(text) ? "" : text.Trim();
        }

        /// <summary>
        /// 1 when the submit control has both a label and a key, plus 2 when
        /// the cancel control does. A control without a key is not spoken:
        /// naming it would not say how to use it, and it stays reachable by
        /// moving to its button, whose focus speaks its label.
        /// </summary>
        public static long ControlsMask(string submitLabel, string submitKey,
            string cancelLabel, string cancelKey)
        {
            long mask = 0;
            if (!string.IsNullOrWhiteSpace(submitLabel) && !string.IsNullOrWhiteSpace(submitKey))
            {
                mask |= 1;
            }
            if (!string.IsNullOrWhiteSpace(cancelLabel) && !string.IsNullOrWhiteSpace(cancelKey))
            {
                mask |= 2;
            }
            return mask;
        }

        /// <summary>
        /// The live popup input changed while inputBox still owns focus. The
        /// caller polls the typed field rather than rendered UITextSkin text.
        /// </summary>
        public void UpdatePopupInput(long popup, string value)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (popup == 0 || popup != popupNumber || popupInputPrompt == null)
                    {
                        return;
                    }
                    string current = value ?? "";
                    if (current == popupInputKey)
                    {
                        return;
                    }
                    EmitPopupInputLocked(current,
                        "BlazonTicker.Update PopupMessage.inputBox poll");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        private void EmitPopupInputLocked(string value, string hook)
        {
            string inst = "qud/popup/" + popupNumber;
            string wireValue = value.Length == 0 ? " " : value;
            long empty = value.Length == 0 ? 1 : 0;
            // No value has been delivered yet: this emission is the opening
            // one, whether from ShowPopup or the ticker's retry of it.
            bool opening = popupInputKey == null;
            string stateCollection = inst + "/input/state";
            FieldEntries stateFields = new FieldEntries
            {
                CollectionTextField(inst, stateCollection, "popup_instance", GameSubjectId,
                    "prompt", "PopupMessage.ShowPopup message", hook, popupInputPrompt),
                CollectionTextField(inst, stateCollection, "popup_instance", GameSubjectId,
                    "value", "PopupMessage.inputBox.text", hook, wireValue),
                CollectionIntegerField(inst, stateCollection, "popup_instance", GameSubjectId,
                    "numeric", "PopupMessage.ShowPopup askingNumber/inputBox.contentType", hook,
                    popupInputNumeric ? 1 : 0),
                CollectionIntegerField(inst, stateCollection, "popup_instance", GameSubjectId,
                    "empty", "PopupMessage.inputBox.text.Length", hook, empty),
            };
            // The controls bitmask again when the value is empty, -1
            // otherwise: a Voice variant tests one integer, and the read
            // wording depends on both.
            AddPopupControlFields(stateFields, inst, stateCollection, hook,
                value.Length == 0 ? popupInputControls : -1);
            List<CollectionSnapshot> stateOps = CollectionOps(inst, stateCollection,
                "popup_instance", "qud.popup.input.state", GameSubjectId, "game",
                "Caves of Qud", "Qud.UI.PopupMessage", hook, stateFields);
            if (!SendTransaction(stateOps, "popupInputOps"))
            {
                return;
            }

            string changeCollection = inst + "/input/change/state";
            FieldEntries changeFields = new FieldEntries
            {
                CollectionTextField(inst, changeCollection, "popup_instance",
                    GameSubjectId, "value", "PopupMessage.inputBox.text", hook, wireValue),
                CollectionIntegerField(inst, changeCollection, "popup_instance",
                    GameSubjectId, "numeric",
                    "PopupMessage.ShowPopup askingNumber/inputBox.contentType", hook,
                    popupInputNumeric ? 1 : 0),
                CollectionIntegerField(inst, changeCollection, "popup_instance",
                    GameSubjectId, "empty", "PopupMessage.inputBox.text.Length", hook, empty),
            };
            List<CollectionSnapshot> changeOps = CollectionOps(inst, changeCollection,
                "popup_instance", "qud.popup.input.change.state", GameSubjectId, "game",
                "Caves of Qud", "Qud.UI.PopupMessage", hook, changeFields);
            if (!SendTransaction(changeOps, "popupInputChangeOps"))
            {
                return;
            }

            popupInputKey = value;
            if (!opening || popupInputControls == 0)
            {
                return;
            }
            // Queued behind the opening value in the same category, so the
            // first edit supplants both. Sent once: a failed send is not
            // retried after an edit, where it would follow the wrong value.
            string controlsCollection = inst + "/input/controls/state";
            FieldEntries controlsFields = new FieldEntries();
            AddPopupControlFields(controlsFields, inst, controlsCollection, hook, null);
            List<CollectionSnapshot> controlsOps = CollectionOps(inst, controlsCollection,
                "popup_instance", "qud.popup.input.controls.state", GameSubjectId, "game",
                "Caves of Qud", "Qud.UI.PopupMessage", hook, controlsFields);
            SendTransaction(controlsOps, "popupInputControlsOps");
        }

        /// <summary>
        /// The controls bitmask (and, for the retained state, its
        /// empty-value twin), then each control's label and key, retained
        /// from the ShowPopup buttons. A missing label or key travels as
        /// whitespace, since protocol text cannot be empty; the bitmask says
        /// which pairs are real.
        /// </summary>
        private void AddPopupControlFields(FieldEntries fields, string inst,
            string collection, string hook, long? controlsIfEmpty)
        {
            const string labelOrigin = "PopupMessage.ShowPopup buttons QudMenuItem.text";
            const string keyOrigin =
                "ControlManager.getCommandInputDescription(QudMenuItem.hotkey)";
            fields.Add(CollectionIntegerField(inst, collection, "popup_instance", GameSubjectId,
                "controls", "PopupMessage.ShowPopup buttons", hook, popupInputControls));
            if (controlsIfEmpty.HasValue)
            {
                fields.Add(CollectionIntegerField(inst, collection, "popup_instance",
                    GameSubjectId, "controls_if_empty",
                    "PopupMessage.ShowPopup buttons + inputBox.text.Length", hook,
                    controlsIfEmpty.Value));
            }
            fields.Add(CollectionTextField(inst, collection, "popup_instance", GameSubjectId,
                "submit_label", labelOrigin, hook, Carrier(popupInputSubmitLabel)));
            fields.Add(CollectionTextField(inst, collection, "popup_instance", GameSubjectId,
                "submit_key", keyOrigin, hook, Carrier(popupInputSubmitKey)));
            fields.Add(CollectionTextField(inst, collection, "popup_instance", GameSubjectId,
                "cancel_label", labelOrigin, hook, Carrier(popupInputCancelLabel)));
            fields.Add(CollectionTextField(inst, collection, "popup_instance", GameSubjectId,
                "cancel_key", keyOrigin, hook, Carrier(popupInputCancelKey)));
        }

        private static string Carrier(string text)
        {
            return string.IsNullOrEmpty(text) ? " " : text;
        }

        /// <summary>The popup closed; one end_lifetime retires state, options and focus.</summary>
        public void EndPopup(long popup)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (popup == popupNumber)
                {
                    EndPopupLocked();
                }
            }
        }

        private void EndPopupLocked()
        {
            if (popupNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("popup_instance", "qud/popup/" + popupNumber);
            popupNumber = 0;

            popupFocusKey = null;
            popupInputKey = null;
            popupInputPrompt = null;
            popupInputNumeric = false;
            popupInputSubmitLabel = null;
            popupInputSubmitKey = null;
            popupInputCancelLabel = null;
            popupInputCancelKey = null;
            popupInputControls = 0;
        }

        private static FieldEntries LookFields(string inst, string lifetime, string subject,
            BlazonLookText look)
        {
            const string hook = "XRL.UI.Look.GenerateTooltipInformation(GameObject)";
            string coll = inst + "/state";
            // Structure text fields require a nonempty wire value. The mask
            // lets Voice omit absent native fields; a space is never spoken.
            return new FieldEntries
            {
                TextField(inst, coll, lifetime, subject, "name",
                    "Look.TooltipInformation.DisplayName", hook, look.Name.Length == 0 ? " " : look.Name),
                TextField(inst, coll, lifetime, subject, "health",
                    "Look.TooltipInformation.WoundLevel", hook, look.Health.Length == 0 ? " " : look.Health),
                TextField(inst, coll, lifetime, subject, "attitude",
                    "Look.TooltipInformation.FeelingText", hook, look.Attitude.Length == 0 ? " " : look.Attitude),
                TextField(inst, coll, lifetime, subject, "difficulty",
                    "Look.TooltipInformation.DifficultyText", hook, look.Difficulty.Length == 0 ? " " : look.Difficulty),
                TextField(inst, coll, lifetime, subject, "body",
                    "Look.TooltipInformation.LongDescription", hook, look.Body.Length == 0 ? " " : look.Body),
                IntegerField(inst, coll, lifetime, subject, "summary_mask",
                    "nonempty WoundLevel, FeelingText, DifficultyText", hook, look.Mask),
            };
        }

        /// <summary>
        /// A look tooltip was generated for whatever is under the pointer.
        /// Each generation ends the previous look instance and begins a new one.
        /// </summary>
        public void EmitLook(string name, string body, string health = "",
            string attitude = "", string difficulty = "")
        {
            if (!Enabled || (string.IsNullOrEmpty(name) && string.IsNullOrEmpty(body)))
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (lookNumber != 0)
                    {
                        EndLifetimeLocked("look_instance", "qud/look/" + lookNumber);
                        lookNumber = 0;
                    }
                    long number;
                    if (!AllocateNumber(out number)) return;
                    string inst = "qud/look/" + number;
                    string coll = inst + "/state";
                    const string hook = "XRL.UI.Look.GenerateTooltipInformation(GameObject)";
                    FieldEntries fields = LookFields(inst, "look_instance", PointerSubjectId,
                        new BlazonLookText(name, body, health, attitude, difficulty));
                    List<CollectionSnapshot> ops = CollectionOps(inst, coll, "look_instance", "qud.look.state",
                        PointerSubjectId, "pointer", "pointer", "XRL.UI.Look", hook, fields);
                    if (SendTransaction(ops, "lookOps"))
                    {
                        lookNumber = number;
                    }
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>
        /// A conversation page was rendered: who speaks, what they say, and
        /// the visible choices. Modern pages use Popup.ShowConversation's
        /// final arguments; classic pages use the GetDisplayText(true) values
        /// RenderClassic draws. Each page ends the previous page's instance.
        /// Returns the dialogue instance number for focus updates.
        /// </summary>
        public long BeginTalkPage(string speaker, string body, List<string> options,
            bool classicRender)
        {
            if (!Enabled)
            {
                return 0;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndTalkLocked();
                long number;
                if (!AllocateNumber(out number)) return 0;
                talkNumber = number;
                string inst = "qud/talk/" + number;
                string hook = classicRender
                    ? "XRL.UI.ConversationUI.RenderClassic"
                    : "XRL.UI.Popup.ShowConversation(IRenderable)";
                string speakerOrigin = classicRender
                    ? "ConversationUI.GetTitle"
                    : "Popup.ShowConversation Title after RenderNodeEvent";
                string bodyOrigin = classicRender
                    ? "ConversationUI.CurrentNode.GetDisplayText(true)"
                    : "Popup.ShowConversation Intro after DisplayTextEvent";
                string optionsOrigin = classicRender
                    ? "ConversationUI.CurrentChoices Choice.GetDisplayText(true)"
                    : "Popup.ShowConversation Options";
                try
                {
                    FieldEntries fields = new FieldEntries();
                    if (!string.IsNullOrEmpty(speaker))
                    {
                        fields.Add(TextField(inst, inst + "/state", "dialogue_instance",
                            GameSubjectId, "speaker", speakerOrigin, hook, speaker));
                    }
                    fields.Add(TextField(inst, inst + "/state", "dialogue_instance",
                        GameSubjectId, "body", bodyOrigin, hook, body ?? ""));
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state", "dialogue_instance",
                        "qud.talk.state", GameSubjectId, "game", "Caves of Qud",
                        "XRL.UI.ConversationUI", hook, fields);
                    SendTransaction(ops, "talkOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                }
                if (options != null && options.Count > 0)
                {
                    try
                    {
                        FieldEntries optionFields = OptionFields(inst, inst + "/options/state",
                            "dialogue_instance", optionsOrigin, hook, options);
                        bool firstEllipsis = BlazonMarkup.IsEllipsisLabel(options[0]);
                        optionFields.Add(IntegerField(inst, inst + "/options/state",
                            "dialogue_instance", GameSubjectId, "first_is_ellipsis",
                            optionsOrigin, hook, firstEllipsis ? 1 : 0));
                        optionFields.Add(IntegerField(inst, inst + "/options/state",
                            "dialogue_instance", GameSubjectId, "sole_is_ellipsis",
                            optionsOrigin, hook, firstEllipsis && options.Count == 1 ? 1 : 0));
                        List<CollectionSnapshot> optionOps = CollectionOps(inst, inst + "/options/state",
                            "dialogue_instance", "qud.talk.option.state", GameSubjectId, "game",
                            "Caves of Qud", "XRL.UI.ConversationUI", hook, optionFields);
                        SendTransaction(optionOps, "talkOptionOps");
                    }
                    catch (CodecException error)
                    {
                        BlazonDiagnostics.Add(session.RefuseState(error));
                    }
                }
                return number;
            }
        }

        /// <summary>The highlighted conversation choice changed.</summary>
        public void UpdateTalkFocus(long talk, string label, long index, string origin)
        {
            if (!Enabled || string.IsNullOrEmpty(label))
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (talk != talkNumber || talkNumber == 0)
                    {
                        return;
                    }
                    string key = index + ":" + label;
                    if (talkFocusKey == null)
                    {
                        // Same baseline rule as the popup focus: the first poll
                        // after a page opens is the open state and stays silent.
                        talkFocusKey = key;
                        return;
                    }
                    if (key == talkFocusKey)
                    {
                        return;
                    }
                    string inst = "qud/talk/" + talkNumber;
                    const string hook = "BlazonTicker.Update focus poll";
                    FieldEntries fields = FocusFields(inst, inst + "/focus/state",
                        "dialogue_instance", origin, hook, label, index);
                    fields.Add(IntegerField(inst, inst + "/focus/state", "dialogue_instance",
                        GameSubjectId, "label_is_ellipsis", origin, hook,
                        BlazonMarkup.IsEllipsisLabel(label) ? 1 : 0));
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/focus/state",
                        "dialogue_instance", "qud.talk.focus.state", GameSubjectId, "game",
                        "Caves of Qud", "XRL.UI.ConversationUI", hook, fields);
                    if (SendTransaction(ops, "talkFocusOps"))
                    {
                        talkFocusKey = key;
                    }
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>The current dialogue instance number, 0 when no conversation is live.</summary>
        public long CurrentTalk()
        {
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                return talkNumber;
            }
        }

        /// <summary>The conversation ended; retire the last page.</summary>
        public void EndTalk()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndTalkLocked();
            }
        }

        private void EndTalkLocked()
        {
            if (talkNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("dialogue_instance", "qud/talk/" + talkNumber);
            talkNumber = 0;

            talkFocusKey = null;
        }

        // ------------------------------------------------------------------
        // Semantic lists (BlazonLists reconciler output)
        // ------------------------------------------------------------------

        /// <summary>
        /// One admitted FrameworkScroller surface became the live semantic
        /// list. Exactly one list is live at a time (the runtime's store
        /// keeps a single live collection per kind), so beginning a list ends
        /// any previous one: activating the other main-menu scroller, a
        /// PickGameObject rebuild, or an Embark module change is
        /// end-then-begin. The emitted authoritative selection is the focus
        /// baseline. Returns the list number for focus updates and retire.
        /// </summary>
        public long BeginUiList(string role, string heading, List<string> options,
            long selectedIndex)
        {
            if (!Enabled || options == null || options.Count == 0
                || string.IsNullOrEmpty(role) || string.IsNullOrEmpty(heading))
            {
                return 0;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndUiListLocked();
                long number;
                if (!AllocateNumber(out number)) return 0;
                uiListNumber = number;
                string inst = "qud/ui-list/" + number;
                const string hook = "XRL.UI.Framework.FrameworkScroller.Update";
                if (selectedIndex < 0)
                {
                    selectedIndex = 0;
                }
                if (selectedIndex >= options.Count)
                {
                    selectedIndex = options.Count - 1;
                }
                try
                {
                    var lifetime = session.BindLifetime("ui_list_instance", inst);
                    var provenance = new Provenance(hook);
                    var subject = new Subject(GameSubjectId, "game", session.RunLifetime,
                        Value.Text("Caves of Qud"), "XRL.UI.Framework.FrameworkScroller", provenance);
                    var snapshot = lifetime.Snapshot("state", "qud.ui-list.state", subject, provenance, fields =>
                    {
                        fields.Text("role", role, "BlazonLists surface role", inst + "/field/role");
                        fields.Text("heading", heading, "BlazonLists surface heading", inst + "/field/heading");
                        const string origin = "FrameworkScroller.scrollContext.data via typed adapters";
                        fields.Integer("count", options.Count, Invariant(options.Count), origin, inst + "/field/count");
                        fields.Integer("selected_index", selectedIndex, Invariant(selectedIndex), origin, inst + "/field/selected_index");
                        fields.Integer("selected_position", selectedIndex + 1, Invariant(selectedIndex + 1), origin, inst + "/field/selected_position");
                        fields.Text("selected_label", options[(int)selectedIndex] ?? "", origin, inst + "/field/selected_label");
                        for (int i = 0; i < options.Count; i++)
                            fields.Text("option_" + i, options[i] ?? "", origin, inst + "/field/option_" + i);
                    }, id: inst + "/state");
                    BlazonDiagnostics.Add(lifetime.Replace(snapshot, "uiListOps"));
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                }
                uiFocusKey = selectedIndex + ":" + (options[(int)selectedIndex] ?? "");
                return number;
            }
        }

        /// <summary>The admitted list's highlight changed (change-only against
        /// the baseline the list emission recorded).</summary>
        public void UpdateUiFocus(long list, string label, long index)
        {
            if (!Enabled || string.IsNullOrEmpty(label))
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (list != uiListNumber || uiListNumber == 0)
                    {
                        return;
                    }
                    string key = index + ":" + label;
                    if (key == uiFocusKey)
                    {
                        return;
                    }
                    string inst = "qud/ui-list/" + uiListNumber;
                    const string hook = "XRL.UI.Framework.FrameworkScroller.Update";
                    var lifetime = session.BindLifetime("ui_list_instance", inst);
                    var provenance = new Provenance(hook);
                    var subject = new Subject(GameSubjectId, "game", session.RunLifetime,
                        Value.Text("Caves of Qud"), "XRL.UI.Framework.FrameworkScroller", provenance);
                    var snapshot = lifetime.Snapshot("focus", "qud.ui-focus.state", subject, provenance, fields =>
                    {
                        fields.Text("label", label, "FrameworkScroller.selectedPosition", inst + "/field/label");
                        fields.Integer("index", index, Invariant(index), "FrameworkScroller.selectedPosition", inst + "/field/index");
                    }, id: inst + "/focus/state");
                    var result = lifetime.Replace(snapshot, "uiFocusOps");
                    BlazonDiagnostics.Add(result);
                    if (result.Accepted) uiFocusKey = key;
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>The admitted list went away; one end_lifetime retires the
        /// list and its focus together.</summary>
        public void EndUiList(long list)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (list == uiListNumber)
                {
                    EndUiListLocked();
                }
            }
        }

        private void EndUiListLocked()
        {
            if (uiListNumber == 0)
            {
                return;
            }
            EndUiDetailLocked();
            EndQuestLocked();
            EndLifetimeLocked("ui_list_instance", "qud/ui-list/" + uiListNumber);
            uiListNumber = 0;

            uiFocusKey = null;
        }

        // ------------------------------------------------------------------
        // Character-build summary (BlazonBuildSummary)
        // ------------------------------------------------------------------

        /// <summary>The non-navigable build-summary blocks became visible.
        /// Their typed titles and descriptions have already been normalized
        /// and joined in the same SortOrder the window renders.</summary>
        public void EmitBuildSummary(long count, string body)
        {
            if (!Enabled || count < 1 || string.IsNullOrEmpty(body))
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    EndBuildSummaryLocked();
                    long number;
                    if (!AllocateNumber(out number)) return;
                    buildSummaryNumber = number;
                    string inst = "qud/build-summary/" + number;
                    const string hook = "XRL.CharacterBuilds.Qud.UI.QudBuildSummaryModuleWindow.BeforeShow";
                    FieldEntries fields = new FieldEntries
                    {
                        IntegerField(inst, inst + "/state", "build_summary_instance",
                            GameSubjectId, "count",
                            "QudBuildSummaryModuleWindow.GetSelections count", hook, count),
                        TextField(inst, inst + "/state", "build_summary_instance",
                            GameSubjectId, "body",
                            "SummaryBlockData Title and Description in SortOrder", hook, body),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state",
                        "build_summary_instance", "qud.build-summary.state",
                        GameSubjectId, "game", "Caves of Qud",
                        "XRL.CharacterBuilds.Qud.UI.QudBuildSummaryModuleWindow",
                        hook, fields);
                    SendTransaction(ops, "buildSummaryOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>The build-summary module is no longer visible.</summary>
        public void EndBuildSummary()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndBuildSummaryLocked();
            }
        }

        private void EndBuildSummaryLocked()
        {
            if (buildSummaryNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("build_summary_instance",
                "qud/build-summary/" + buildSummaryNumber);
            buildSummaryNumber = 0;
        }

        // ------------------------------------------------------------------
        // World-creation progress (BlazonWorldGeneration)
        // ------------------------------------------------------------------

        /// <summary>A new world build reset the one live progress surface.</summary>
        public void BeginWorldGeneration()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndWorldGenerationLocked();
            }
        }

        /// <summary>Replace the current typed progress state under one stable
        /// lifetime. Repeated substeps update the numeric fields for F4, while
        /// the automatic map keys only on step/detail and therefore does not
        /// repeat a loop's identical label.</summary>
        public void UpdateWorldGeneration(string step, string detail,
            long hasDetail, long stepPosition, long stepCount, long progress,
            long progressTotal, string quote, string hook)
        {
            if (!Enabled || string.IsNullOrEmpty(step)
                || string.IsNullOrEmpty(detail) || string.IsNullOrEmpty(quote)
                || (hasDetail != 0 && hasDetail != 1) || stepPosition < 1
                || stepCount < 1 || progress < 0 || progressTotal < 1)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (worldGenerationNumber == 0)
                    {
                        if (!AllocateNumber(out worldGenerationNumber)) return;
                    }
                    string inst = "qud/world-generation/" + worldGenerationNumber;
                    string progressCollection = inst + "/progress/state";
                    FieldEntries progressFields = new FieldEntries
                    {
                        TextField(inst, progressCollection, "world_generation_instance",
                            GameSubjectId, "announcement_step",
                            "WorldCreationProgress StepEntry.Text", hook, step),
                        TextField(inst, progressCollection, "world_generation_instance",
                            GameSubjectId, "announcement_detail",
                            "WorldCreationProgress StepEntry.StepText, or Text", hook,
                            detail),
                        IntegerField(inst, progressCollection,
                            "world_generation_instance", GameSubjectId,
                            "announcement_has_detail",
                            "whether StepEntry.StepText is meaningful", hook, hasDetail),
                    };
                    FieldEntries readFields = new FieldEntries
                    {
                        TextField(inst, inst + "/state", "world_generation_instance",
                            GameSubjectId, "step", "WorldCreationProgress StepEntry.Text",
                            hook, step),
                        TextField(inst, inst + "/state", "world_generation_instance",
                            GameSubjectId, "detail",
                            "WorldCreationProgress StepEntry.StepText, or Text", hook,
                            detail),
                        IntegerField(inst, inst + "/state", "world_generation_instance",
                            GameSubjectId, "has_detail",
                            "whether StepEntry.StepText is meaningful", hook, hasDetail),
                        IntegerField(inst, inst + "/state", "world_generation_instance",
                            GameSubjectId, "step_position",
                            "WorldCreationProgress.CurrentStep + 1", hook, stepPosition),
                        IntegerField(inst, inst + "/state", "world_generation_instance",
                            GameSubjectId, "step_count",
                            "WorldCreationProgress.MaxSteps", hook, stepCount),
                        IntegerField(inst, inst + "/state", "world_generation_instance",
                            GameSubjectId, "progress",
                            "WorldCreationProgress StepEntry.CurrentStep", hook, progress),
                        IntegerField(inst, inst + "/state", "world_generation_instance",
                            GameSubjectId, "progress_total",
                            "WorldCreationProgress StepEntry.MaxSteps", hook,
                            progressTotal),
                        TextField(inst, inst + "/state", "world_generation_instance",
                            GameSubjectId, "quote",
                            "visible WorldGenerationScreen quote and attribution, or WorldCreationProgress.Page.Lines", hook,
                            quote),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, progressCollection,
                        "world_generation_instance",
                        "qud.world-generation.progress.state", GameSubjectId, "game",
                        "Caves of Qud", "XRL.UI.WorldCreationProgress", hook,
                        progressFields);
                    List<CollectionSnapshot> readOps = CollectionOps(inst, inst + "/state",
                        "world_generation_instance", "qud.world-generation.state",
                        GameSubjectId, "game", "Caves of Qud",
                        "XRL.UI.WorldCreationProgress", hook, readFields);
                    ops.Add(readOps[0]);
                    SendTransaction(ops, "worldGenerationOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>The WorldCreationProgress view is no longer current.</summary>
        public void EndWorldGeneration()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndWorldGenerationLocked();
            }
        }

        private void EndWorldGenerationLocked()
        {
            if (worldGenerationNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("world_generation_instance",
                "qud/world-generation/" + worldGenerationNumber);
            worldGenerationNumber = 0;
        }

        // ------------------------------------------------------------------
        // Character-sheet tab (BlazonTabs reconciler output)
        // ------------------------------------------------------------------

        /// <summary>The character sheet opened on a tab or changed tabs.
        /// The tab is its own collection so it can coexist with the one live
        /// semantic list owned by the active tab. index is 1-based because
        /// the template language cannot add one for the spoken position.</summary>
        public long EmitTab(string label, long index, long count)
        {
            if (!Enabled || string.IsNullOrEmpty(label) || count < 1
                || index < 1 || index > count)
            {
                return 0;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    EndTabLocked();
                    long number;
                    if (!AllocateNumber(out number)) return 0;
                    tabNumber = number;
                    string inst = "qud/tab/" + number;
                    const string hook = "BlazonTicker.Update BlazonTabs.Sweep";
                    FieldEntries fields = new FieldEntries
                    {
                        TextField(inst, inst + "/state", "tab_instance", GameSubjectId,
                            "label", "IStatusScreen.GetTabString", hook, label),
                        IntegerField(inst, inst + "/state", "tab_instance", GameSubjectId,
                            "index", "StatusScreensScreen selected tab position", hook, index),
                        IntegerField(inst, inst + "/state", "tab_instance", GameSubjectId,
                            "count", "StatusScreensScreen non-null tab count", hook, count),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state", "tab_instance",
                        "qud.tab.state", GameSubjectId, "game", "Caves of Qud",
                        "Qud.UI.StatusScreensScreen", hook, fields);
                    SendTransaction(ops, "tabOps");
                    return number;
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return tabNumber;
                }
            }
        }

        public void EndTab(long tab)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (tab == tabNumber)
                {
                    EndTabLocked();
                }
            }
        }

        private void EndTabLocked()
        {
            if (tabNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("tab_instance", "qud/tab/" + tabNumber);
            tabNumber = 0;
        }

        /// <summary>
        /// The description of the admitted list's highlighted entry - what
        /// the game's own description panel shows for it. One instance per
        /// highlighted entry that has one (change-only against the list
        /// number, index and text); an entry without a description ends the
        /// live instance so nothing stale answers the read key. Its own
        /// lifetime, ended with the list.
        /// </summary>
        public void UpdateUiDetail(long list, long index, string body)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (list != uiListNumber || uiListNumber == 0)
                    {
                        return;
                    }
                    if (string.IsNullOrEmpty(body))
                    {
                        EndUiDetailLocked();
                        return;
                    }
                    string key = list + ":" + index + ":" + body;
                    if (key == uiDetailKey)
                    {
                        return;
                    }
                    EndUiDetailLocked();
                    long number;
                    if (!AllocateNumber(out number)) return;
                    uiDetailNumber = number;
                    string inst = "qud/ui-detail/" + number;
                    const string hook = "XRL.UI.Framework.FrameworkScroller.Update";
                    FieldEntries fields = new FieldEntries
                    {
                        TextField(inst, inst + "/state", "ui_detail_instance", GameSubjectId,
                            "body", "FrameworkDataElement.Description via typed adapters",
                            hook, body),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state", "ui_detail_instance",
                        "qud.ui-detail.state", GameSubjectId, "game", "Caves of Qud",
                        "XRL.UI.Framework.FrameworkScroller", hook, fields);
                    if (SendTransaction(ops, "uiDetailOps"))
                    {
                        uiDetailKey = key;
                    }
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        private void EndUiDetailLocked()
        {
            if (uiDetailNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("ui_detail_instance", "qud/ui-detail/" + uiDetailNumber);
            uiDetailNumber = 0;

            uiDetailKey = null;
        }

        /// <summary>
        /// The highlighted quest row of the Quests tab, in place of a
        /// description: its origin (giver and the place it was given) and
        /// its objectives grouped by status, as typed fields. One instance
        /// per highlighted quest and content; a row that is not a quest ends
        /// the live one, and the list's end ends it too.
        /// </summary>
        public void UpdateQuest(long list, long index, QuestSummary quest)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (list != uiListNumber || uiListNumber == 0)
                    {
                        return;
                    }
                    if (quest == null)
                    {
                        EndQuestLocked();
                        return;
                    }
                    string key = list + ":" + index + ":" + quest.Key;
                    if (key == questKey)
                    {
                        return;
                    }
                    EndQuestLocked();
                    long number;
                    if (!AllocateNumber(out number)) return;
                    questNumber = number;
                    string inst = "qud/quest/" + number;
                    string coll = inst + "/state";
                    const string hook = "XRL.UI.Framework.FrameworkScroller.Update";
                    const string lifetime = "quest_instance";
                    FieldEntries fields = new FieldEntries
                    {
                        TextField(inst, coll, lifetime, GameSubjectId, "title",
                            "Quest.DisplayName", hook, quest.Title),
                        TextField(inst, coll, lifetime, GameSubjectId, "giver",
                            "Quest.QuestGiverName as QuestsLine renders it", hook, quest.Giver),
                        IntegerField(inst, coll, lifetime, GameSubjectId, "giver_known",
                            "Quest.QuestGiverName is set", hook, quest.GiverKnown ? 1 : 0),
                        TextField(inst, coll, lifetime, GameSubjectId, "location",
                            "Quest.QuestGiverLocationName as QuestsLine renders it", hook,
                            quest.Location),
                        IntegerField(inst, coll, lifetime, GameSubjectId, "location_known",
                            "Quest.QuestGiverLocationName is set", hook,
                            quest.LocationKnown ? 1 : 0),
                        IntegerField(inst, coll, lifetime, GameSubjectId, "expanded",
                            "QuestsLineData.expanded", hook, quest.Expanded ? 1 : 0),
                        IntegerField(inst, coll, lifetime, GameSubjectId, "form",
                            "BlazonQuestText.Compose group shape", hook, quest.Form),
                        TextField(inst, coll, lifetime, GameSubjectId, "objectives",
                            "open QuestStep names and text", hook, quest.Objectives),
                        IntegerField(inst, coll, lifetime, GameSubjectId, "objective_count",
                            "open QuestStep count", hook, quest.ObjectiveCount),
                        TextField(inst, coll, lifetime, GameSubjectId, "completed",
                            "finished QuestStep names and text", hook, quest.Completed),
                        IntegerField(inst, coll, lifetime, GameSubjectId, "completed_count",
                            "finished QuestStep count", hook, quest.CompletedCount),
                        TextField(inst, coll, lifetime, GameSubjectId, "failed",
                            "failed QuestStep names and text", hook, quest.Failed),
                        IntegerField(inst, coll, lifetime, GameSubjectId, "failed_count",
                            "failed QuestStep count", hook, quest.FailedCount),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, coll, lifetime,
                        "qud.quest.state", GameSubjectId, "game", "Caves of Qud",
                        "Qud.UI.QuestsStatusScreen", hook, fields);
                    if (SendTransaction(ops, "questOps"))
                    {
                        questKey = key;
                    }
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        private void EndQuestLocked()
        {
            if (questNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("quest_instance", "qud/quest/" + questNumber);
            questNumber = 0;

            questKey = null;
        }

        // ------------------------------------------------------------------
        // Character-sheet point balance (BlazonSheetPoints)
        // ------------------------------------------------------------------

        /// <summary>
        /// The shown tab's point balance: skill points on Skills, attribute
        /// and mutation points on Attributes and Powers. restart begins a
        /// new lifetime (a new presentation of the tab, or F10 asking again);
        /// otherwise the live instance is replaced with the changed values.
        /// </summary>
        public void EmitSheetPoints(SheetPoints points, bool restart)
        {
            if (!Enabled || points == null)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (restart || sheetPointsNumber == 0 || sheetPointsSkills != points.Skills)
                    {
                        EndSheetPointsLocked();
                        if (!AllocateNumber(out sheetPointsNumber)) return;
                        sheetPointsSkills = points.Skills;
                    }
                    string inst = "qud/sheet-points/" + sheetPointsNumber;
                    string coll = inst + "/state";
                    const string lifetime = "sheet_points_instance";
                    FieldEntries fields;
                    List<CollectionSnapshot> ops;
                    if (points.Skills)
                    {
                        const string hook = "Qud.UI.SkillsAndPowersStatusScreen.UpdateData";
                        fields = new FieldEntries
                        {
                            IntegerField(inst, coll, lifetime, GameSubjectId, "skill_points",
                                "GameObject.GetStat(\"SP\").Value", hook, points.SkillPoints),
                        };
                        ops = CollectionOps(inst, coll, lifetime, "qud.skill-points.state",
                            GameSubjectId, "game", "Caves of Qud",
                            "Qud.UI.SkillsAndPowersStatusScreen", hook, fields);
                    }
                    else
                    {
                        const string hook = "Qud.UI.CharacterStatusScreen.UpdateViewFromData";
                        fields = new FieldEntries
                        {
                            IntegerField(inst, coll, lifetime, GameSubjectId, "attribute_points",
                                "GameObject.Stat(\"AP\")", hook, points.AttributePoints),
                            IntegerField(inst, coll, lifetime, GameSubjectId, "mutation_points",
                                "GameObject.Stat(\"MP\")", hook, points.MutationPoints),
                            TextField(inst, coll, lifetime, GameSubjectId, "mutation_term",
                                "CharacterStatusScreen.mutationTermCapital", hook,
                                string.IsNullOrEmpty(points.MutationTerm) ? " " : points.MutationTerm),
                            IntegerField(inst, coll, lifetime, GameSubjectId,
                                "mutation_points_shown",
                                "CharacterStatusScreen.mutationsPanelCanvas.enabled", hook,
                                points.MutationPointsShown ? 1 : 0),
                        };
                        ops = CollectionOps(inst, coll, lifetime, "qud.attribute-points.state",
                            GameSubjectId, "game", "Caves of Qud",
                            "Qud.UI.CharacterStatusScreen", hook, fields);
                    }
                    SendTransaction(ops, "sheetPointsOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        public void EndSheetPoints()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndSheetPointsLocked();
            }
        }

        private void EndSheetPointsLocked()
        {
            if (sheetPointsNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("sheet_points_instance", "qud/sheet-points/" + sheetPointsNumber);
            sheetPointsNumber = 0;
        }

        // ------------------------------------------------------------------
        // Cybernetics and generic terminal screen (BlazonTerminals)
        // ------------------------------------------------------------------

        /// <summary>
        /// CyberneticsTerminalScreen presented a terminal page. The visual
        /// scroller's row 0 is the rendered terminal text; actionable options
        /// begin at row 1, so selectedIndex is the option index after that
        /// translation. A screen transition or content mutation is a new
        /// lifetime; focus movement within the same content emits only focus.
        /// </summary>
        public long BeginTerminal(string body, string footer, List<string> options,
            long selectedIndex)
        {
            if (!Enabled || string.IsNullOrEmpty(body))
            {
                return 0;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndTerminalLocked();
                long number;
                if (!AllocateNumber(out number)) return 0;
                terminalNumber = number;
                string inst = "qud/terminal/" + number;
                const string hook = "Qud.UI.CyberneticsTerminalScreen.Show";
                try
                {
                    FieldEntries fields = new FieldEntries
                    {
                        TextField(inst, inst + "/state", "terminal_instance",
                            GameSubjectId, "body",
                            "TerminalScreen.RenderedTextForModernUI", hook, body),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state",
                        "terminal_instance", "qud.terminal.state", GameSubjectId,
                        "game", "Caves of Qud", "Qud.UI.CyberneticsTerminalScreen",
                        hook, fields);
                    SendTransaction(ops, "terminalOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                }
                if (options != null && options.Count > 0)
                {
                    if (selectedIndex < 0)
                    {
                        selectedIndex = 0;
                    }
                    if (selectedIndex >= options.Count)
                    {
                        selectedIndex = options.Count - 1;
                    }
                    try
                    {
                        FieldEntries optionFields = OptionFields(inst,
                            inst + "/options/state", "terminal_instance",
                            "CyberneticsTerminalScreen.GetMenuItems options", hook,
                            options, selectedIndex);
                        List<CollectionSnapshot> optionOps = CollectionOps(inst,
                            inst + "/options/state", "terminal_instance",
                            "qud.terminal.option.state", GameSubjectId, "game",
                            "Caves of Qud", "Qud.UI.CyberneticsTerminalScreen",
                            hook, optionFields);
                        SendTransaction(optionOps, "terminalOptionOps");
                    }
                    catch (CodecException error)
                    {
                        BlazonDiagnostics.Add(session.RefuseState(error));
                    }
                    terminalFocusKey = selectedIndex + ":"
                        + (options[(int)selectedIndex] ?? "");
                }
                else
                {
                    terminalFocusKey = null;
                }
                if (!string.IsNullOrEmpty(footer))
                {
                    try
                    {
                        FieldEntries footerFields = new FieldEntries
                        {
                            CollectionTextField(inst, inst + "/footer/state",
                                "terminal_instance", GameSubjectId, "body",
                                "CyberneticsTerminalScreen.FooterText", hook, footer),
                        };
                        List<CollectionSnapshot> footerOps = CollectionOps(inst,
                            inst + "/footer/state", "terminal_instance",
                            "qud.terminal.footer.state", GameSubjectId, "game",
                            "Caves of Qud", "Qud.UI.CyberneticsTerminalScreen",
                            hook, footerFields);
                        SendTransaction(footerOps, "terminalFooterOps");
                    }
                    catch (CodecException error)
                    {
                        BlazonDiagnostics.Add(session.RefuseState(error));
                    }
                }
                return number;
            }
        }

        /// <summary>The terminal highlight moved to another row. Index -1 is
        /// the rendered terminal body; nonnegative indices are actionable
        /// options.</summary>
        public void UpdateTerminalFocus(long terminal, string label, long index)
        {
            if (!Enabled || string.IsNullOrEmpty(label))
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (terminal != terminalNumber || terminalNumber == 0)
                    {
                        return;
                    }
                    string key = index + ":" + label;
                    if (terminalFocusKey == null)
                    {
                        terminalFocusKey = key;
                        return;
                    }
                    if (key == terminalFocusKey)
                    {
                        return;
                    }
                    string inst = "qud/terminal/" + terminalNumber;
                    const string hook = "BlazonTicker.Update terminal selection poll";
                    FieldEntries fields = FocusFields(inst, inst + "/focus/state",
                        "terminal_instance",
                        "CyberneticsTerminalScreen.displayScroller.selectedPosition",
                        hook, label, index);
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/focus/state",
                        "terminal_instance", "qud.terminal.focus.state",
                        GameSubjectId, "game", "Caves of Qud",
                        "Qud.UI.CyberneticsTerminalScreen", hook, fields);
                    if (SendTransaction(ops, "terminalFocusOps"))
                    {
                        terminalFocusKey = key;
                    }
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        public void EndTerminal(long terminal)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (terminal == terminalNumber)
                {
                    EndTerminalLocked();
                }
            }
        }

        private void EndTerminalLocked()
        {
            if (terminalNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("terminal_instance", "qud/terminal/" + terminalNumber);
            terminalNumber = 0;

            terminalFocusKey = null;
        }

        // ------------------------------------------------------------------
        // Tutorial coach marks (BlazonTutorial patches)
        // ------------------------------------------------------------------

        /// <summary>
        /// One coach-mark instruction, already hotkey-resolved and stripped.
        /// The tutorial repaints its highlight every frame, so an unchanged
        /// instruction plus target identity is the same instance and emits
        /// nothing; a changed one retires the old instance and begins a new
        /// one.
        /// </summary>
        /// <summary>Returns true when the instruction is live on the wire
        /// afterwards (already live, or sent now); false when the send
        /// failed, so the caller may retry.</summary>
        public bool EmitTutorial(string instruction, string targetKind, string target,
            long pointer)
        {
            if (!Enabled || string.IsNullOrEmpty(instruction)
                || string.IsNullOrEmpty(targetKind))
            {
                return true;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                string key = instruction + "|" + targetKind + "|" + (target ?? "")
                    + "|" + pointer;
                if (key == tutorialKey)
                {
                    return true;
                }
                EndTutorialLocked();
                return EmitTutorialLocked(instruction, targetKind, target, pointer, key);
            }
        }

        /// <summary>
        /// Speak the live coach mark again as a new instance: the tutorial
        /// just refused a popup command while pointing at the one it wants.
        /// </summary>
        public void ReassertTutorial()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (tutorialNumber == 0 || tutorialInstruction == null)
                {
                    return;
                }
                string instruction = tutorialInstruction;
                string kind = tutorialKind;
                string target = tutorialTarget;
                long pointer = tutorialPointer;
                string key = tutorialKey;
                EndTutorialLocked();
                EmitTutorialLocked(instruction, kind, target, pointer, key);
            }
        }

        private bool EmitTutorialLocked(string instruction, string targetKind,
            string target, long pointer, string key)
        {
            try
            {
                long number;
                if (!AllocateNumber(out number)) return false;
                tutorialNumber = number;
                string inst = "qud/tutorial/" + number;
                const string hook = "XRL.UI.TutorialManager highlight postfixes";
                FieldEntries fields = new FieldEntries
                {
                    TextField(inst, inst + "/state", "tutorial_instance", GameSubjectId,
                        "instruction", "TutorialManager highlight text via hotkeyReplace",
                        hook, instruction),
                    TextField(inst, inst + "/state", "tutorial_instance", GameSubjectId,
                        "target_kind", "BlazonTutorial target kind", hook, targetKind),
                    IntegerField(inst, inst + "/state", "tutorial_instance", GameSubjectId,
                        "pointer", "BlazonTutorial: a highlight with no message on a popup item",
                        hook, pointer),
                };
                if (!string.IsNullOrEmpty(target))
                {
                    fields.Add(TextField(inst, inst + "/state", "tutorial_instance",
                        GameSubjectId, "target", "BlazonTutorial target identity",
                        hook, target));
                }
                List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state", "tutorial_instance",
                    "qud.tutorial.state", GameSubjectId, "game", "Caves of Qud",
                    "TutorialManager", hook, fields);
                if (!SendTransaction(ops, "tutorialOps"))
                {
                    tutorialNumber = 0;
                    return false;
                }

                tutorialKey = key;
                tutorialInstruction = instruction;
                tutorialKind = targetKind;
                tutorialTarget = target;
                tutorialPointer = pointer;
                return true;
            }
            catch (CodecException error)
            {
                BlazonDiagnostics.Add(session.RefuseState(error));
                tutorialNumber = 0;
                return false;
            }
        }

        /// <summary>The highlight cleared or the tutorial ended.</summary>
        public void EndTutorial()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndTutorialLocked();
            }
        }

        private void EndTutorialLocked()
        {
            if (tutorialNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("tutorial_instance", "qud/tutorial/" + tutorialNumber);
            tutorialNumber = 0;

            tutorialKey = null;
            tutorialInstruction = null;
            tutorialKind = null;
            tutorialTarget = null;
            tutorialPointer = 0;
        }

        // ------------------------------------------------------------------
        // Orientation scans (BlazonOrientation)
        // ------------------------------------------------------------------

        /// <summary>
        /// One explicit F7 ring scan with its precomposed body. Each press is
        /// a new instance and ends the previous one, so every press speaks.
        /// </summary>
        public void EmitOrientation(long ring, string body)
        {
            if (!Enabled || ring < 1 || string.IsNullOrEmpty(body))
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    EndOrientationLocked();
                    long number;
                    if (!AllocateNumber(out number)) return;
                    orientationNumber = number;
                    string inst = "qud/orient/" + number;
                    const string hook = "BlazonTicker.Update Blazon_Orient poll";
                    FieldEntries fields = new FieldEntries
                    {
                        IntegerField(inst, inst + "/state", "orientation_instance",
                            GameSubjectId, "ring", "BlazonOrientation ring", hook, ring),
                        TextField(inst, inst + "/state", "orientation_instance",
                            GameSubjectId, "body", "BlazonOrientation composed scan",
                            hook, body),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state",
                        "orientation_instance", "qud.orientation.state", GameSubjectId,
                        "game", "Caves of Qud", "BlazonOrientation", hook, fields);
                    SendTransaction(ops, "orientationOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>
        /// Successful movement: retire the live scan silently. Nothing new is
        /// emitted and nothing speaks - the next F7 starts again at ring 1.
        /// </summary>
        public void ResetOrientation()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndOrientationLocked();
            }
        }

        private void EndOrientationLocked()
        {
            if (orientationNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("orientation_instance", "qud/orient/" + orientationNumber);
            orientationNumber = 0;
        }

        // ------------------------------------------------------------------
        // Underfoot (BlazonOrientation.AnnounceHere)
        // ------------------------------------------------------------------

        /// <summary>
        /// A successful step onto a square with something notable on it:
        /// the names, as the game's own pass-by rule would list them (the
        /// relayed "You pass by a chest." is dropped in favour of this). One
        /// instance per step; a step onto an empty square ends the live one
        /// so nothing stale answers the read key or the resync.
        /// </summary>
        public void EmitHere(string body, long count)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    EndHereLocked();
                    if (string.IsNullOrEmpty(body) || count < 1)
                    {
                        return;
                    }
                    long number;
                    if (!AllocateNumber(out number)) return;
                    hereNumber = number;
                    string inst = "qud/here/" + number;
                    const string hook = "BlazonTicker.Update movement watch";
                    FieldEntries fields = new FieldEntries
                    {
                        IntegerField(inst, inst + "/state", "here_instance", GameSubjectId,
                            "count", "BlazonOrientation notable objects on the player's cell",
                            hook, count),
                        TextField(inst, inst + "/state", "here_instance", GameSubjectId,
                            "body", "BlazonOrientation composed names", hook, body),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state", "here_instance",
                        "qud.here.state", GameSubjectId, "game", "Caves of Qud",
                        "BlazonOrientation", hook, fields);
                    SendTransaction(ops, "hereOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>The player is gone or is a different body: nothing is
        /// underfoot any more.</summary>
        public void EndHere()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndHereLocked();
            }
        }

        private void EndHereLocked()
        {
            if (hereNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("here_instance", "qud/here/" + hereNumber);
            hereNumber = 0;
        }

        // ------------------------------------------------------------------
        // On-demand readouts (BlazonStatus)
        // ------------------------------------------------------------------

        private long vitalsNumber;
        private long hintsNumber;
        private long conditionNumber;
        private long coatingNumber;
        private long logNumber;

        /// <summary>F10: the top bar's vitals as one composed body. Each
        /// press is a new instance replacing the last.</summary>
        public void EmitVitals(string body)
        {
            EmitReadout("vitals", "qud.vitals.state", "BlazonStatus.ComposeVitals",
                "BlazonTicker.PollCommands", "BlazonStatus", ref vitalsNumber, "vitalsOps", body);
        }

        /// <summary>F11: the screen's hint legend, or the ability hotbar on
        /// the map, as one composed body.</summary>
        public void EmitHints(string body)
        {
            EmitReadout("hints", "qud.hints.state", "BlazonStatus.ComposeLegend",
                "BlazonTicker.PollCommands", "BlazonStatus", ref hintsNumber, "hintsOps", body);
        }

        /// <summary>A change in the player's conditions (BlazonConditions):
        /// one instance per change, replacing the last.</summary>
        public void EmitCondition(string body)
        {
            // The next change displaces this one. Leaving the lifetime open
            // lets a change queued behind an explicit read reach its trigger.
            EmitReadout("condition", "qud.condition.state", "BlazonConditions.ComposeChanges",
                "BlazonTicker.Update BlazonConditions.Check", "BlazonConditions",
                ref conditionNumber, "conditionOps", body, endPrevious: false);
        }

        /// <summary>The player's liquid coatings, entire (BlazonConditions):
        /// one instance per change, replacing the last. Its own collection,
        /// so a coating and an ordinary condition changing in the same poll
        /// are two live surfaces and neither displaces the other; its map
        /// supplants its own category, so the newest coating cuts the
        /// pending and the speaking one and nothing else.</summary>
        public void EmitCoating(string body)
        {
            // No explicit end, as with a condition: the next coating
            // displaces this one, and the displaced occurrence is not
            // retained - the body always states the whole coating state, so
            // the survivor says everything the dropped one would have.
            EmitReadout("coating", "qud.coating.state", "BlazonConditions.ComposeCoating",
                "BlazonTicker.Update BlazonConditions.Check", "BlazonConditions",
                ref coatingNumber, "coatingOps", body, endPrevious: false);
        }

        /// <summary>The log review (BlazonLog) landed on a batch: its
        /// position (1 = latest), the ring's count, and the batch. One
        /// instance per landing, replacing the last; leaving review ends
        /// it.</summary>
        public void EmitLog(long position, long count, string body)
        {
            if (!Enabled || string.IsNullOrEmpty(body) || position < 1 || count < 0)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    EndLogLocked();
                    long number;
                    if (!AllocateNumber(out number)) return;
                    logNumber = number;
                    string inst = "qud/log/" + number;
                    const string hook = "BlazonTicker.Update BlazonLog.Sweep";
                    FieldEntries fields = new FieldEntries
                    {
                        IntegerField(inst, inst + "/state", "log_instance", GameSubjectId,
                            "position", "BlazonLog position, 1 = latest", hook, position),
                        IntegerField(inst, inst + "/state", "log_instance", GameSubjectId,
                            "count", "BlazonLog ring count", hook, count),
                        TextField(inst, inst + "/state", "log_instance", GameSubjectId,
                            "body", "BlazonLog recorded batch", hook, body),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state", "log_instance",
                        "qud.log.state", GameSubjectId, "game", "Caves of Qud", "BlazonLog",
                        hook, fields);
                    SendTransaction(ops, "logOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        public void EndLog()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndLogLocked();
            }
        }

        private void EndLogLocked()
        {
            if (logNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("log_instance", "qud/log/" + logNumber);
            logNumber = 0;
        }

        /// <param name="origin">The class that composed the subject piece.
        /// For a condition, the origin is BlazonConditions.</param>
        private void EmitReadout(string name, string kind, string basis, string hook,
            string origin, ref long number, string replay, string body,
            bool endPrevious = true)
        {
            if (!Enabled || string.IsNullOrEmpty(body))
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    string lifetimeKind = name + "_instance";
                    if (number != 0 && endPrevious)
                    {
                        EndLifetimeLocked(lifetimeKind, "qud/" + name + "/" + number);
                        number = 0;
                    }
                    long next;
                    if (!AllocateNumber(out next)) return;
                    number = next;
                    string inst = "qud/" + name + "/" + next;
                    FieldEntries fields = new FieldEntries
                    {
                        TextField(inst, inst + "/state", lifetimeKind, GameSubjectId,
                            "body", basis, hook, body),
                    };
                    List<CollectionSnapshot> sent = CollectionOps(inst, inst + "/state", lifetimeKind,
                        kind, GameSubjectId, "game", "Caves of Qud", origin, hook,
                        fields);
                    SendTransaction(sent, replay);
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        // ------------------------------------------------------------------
        // Book pages (BlazonBook)
        // ------------------------------------------------------------------

        private long bookNumber;

        /// <summary>The book reader laid out a page: title, 1-based page,
        /// page count, and the page's text. One instance per page shown;
        /// the next page or the view's end retires it.</summary>
        public void EmitBook(string title, long page, long pages, string body)
        {
            if (!Enabled || string.IsNullOrEmpty(title) || string.IsNullOrEmpty(body)
                || page < 1 || pages < 1)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    EndBookLocked();
                    long number;
                    if (!AllocateNumber(out number)) return;
                    bookNumber = number;
                    string inst = "qud/book/" + number;
                    const string hook = "Qud.UI.BookScreen.UpdateViewFromData";
                    FieldEntries fields = new FieldEntries
                    {
                        TextField(inst, inst + "/state", "book_instance", GameSubjectId,
                            "title", "MarkovBook.Title / BookInfo.Title", hook, title),
                        IntegerField(inst, inst + "/state", "book_instance", GameSubjectId,
                            "page", "BookScreen.CurrentPage + 1", hook, page),
                        IntegerField(inst, inst + "/state", "book_instance", GameSubjectId,
                            "pages", "Pages.Count", hook, pages),
                        TextField(inst, inst + "/state", "book_instance", GameSubjectId,
                            "body", "BookPage.Lines, markup stripped", hook, body),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state", "book_instance",
                        "qud.book.state", GameSubjectId, "game", "Caves of Qud",
                        "Qud.UI.BookScreen", hook, fields);
                    SendTransaction(ops, "bookOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>The Book view closed.</summary>
        public void EndBook()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndBookLocked();
            }
        }

        private void EndBookLocked()
        {
            if (bookNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("book_instance", "qud/book/" + bookNumber);
            bookNumber = 0;
        }

        // ------------------------------------------------------------------
        // Look cursor (BlazonCursor)
        // ------------------------------------------------------------------

        /// <summary>The look cursor landed on a cell: what is there and its
        /// bearing from the player. One instance per cell.</summary>
        public void EmitCursor(string name, string bearing)
        {
            if (!Enabled || string.IsNullOrEmpty(name) || string.IsNullOrEmpty(bearing))
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    EndCursorLocked();
                    long number;
                    if (!AllocateNumber(out number)) return;
                    cursorNumber = number;
                    string inst = "qud/cursor/" + number;
                    const string hook = "XRL.UI.Look.GenerateTooltipInformation(GameObject) in the Looker view";
                    FieldEntries fields = new FieldEntries
                    {
                        TextField(inst, inst + "/state", "cursor_instance", PointerSubjectId,
                            "name", "Look.TooltipInformation.DisplayName, or clear", hook, name),
                        TextField(inst, inst + "/state", "cursor_instance", PointerSubjectId,
                            "bearing", "BlazonOrientation.ComposeBearing from the player's cell",
                            hook, bearing),
                    };
                    List<CollectionSnapshot> ops = CollectionOps(inst, inst + "/state", "cursor_instance",
                        "qud.cursor.state", PointerSubjectId, "pointer", "pointer",
                        "XRL.UI.Look", hook, fields);
                    SendTransaction(ops, "cursorOps");
                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return;
                }
            }
        }

        /// <summary>Look mode closed or a modal surface began.</summary>
        public void EndCursor()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndCursorLocked();
            }
        }

        private void EndCursorLocked()
        {
            if (cursorNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("cursor_instance", "qud/cursor/" + cursorNumber);
            cursorNumber = 0;
        }

        /// <summary>The look the cursor was reading is over (look mode closed
        /// or a modal surface began): end the live look instance so it cannot
        /// shadow the read key.</summary>
        public void EndLook()
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (lookNumber != 0)
                {
                    EndLifetimeLocked("look_instance", "qud/look/" + lookNumber);
                    lookNumber = 0;
                }
            }
        }

        // ------------------------------------------------------------------
        // Heartbeat, input, raw evidence
        // ------------------------------------------------------------------

        /// <summary>
        /// Called once per frame by the ticker MonoBehaviour, never from a
        /// Harmony patch. Advances the frame counter and sends the heartbeat
        /// when due, with the current game view name as the screen.
        /// </summary>
        public void Tick(string screen)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                frame++;
                DateTime now = DateTime.UtcNow;
                if (heartbeatSeconds <= 0 || (now - lastHeartbeat).TotalSeconds < heartbeatSeconds)
                {
                    return;
                }
                lastHeartbeat = now;
                var result = session.Heartbeat((long)(now - startedAt).TotalSeconds, frame, screen);
                BlazonDiagnostics.Add(result.Drain);
                BlazonDiagnostics.Add(result.Heartbeat);
            }
        }

        /// <summary>
        /// Explicit Blazon command from a key press: "stop", "read_collection",
        /// "mark" or "capture". A resync transaction restating the live
        /// instances precedes the input datagram, as the protocol requires.
        /// The input carries no screen field: the runtime requires an integer
        /// there and Qud screens are names; the heartbeat carries the name.
        /// </summary>
        public void SendInput(string action)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                var result = session.SendInput(action);
                BlazonDiagnostics.Add(result.Recovery);
                BlazonDiagnostics.Add(result.Input);
            }
        }

        /// <summary>
        /// A modern UI text skin changed its text: raw evidence for offline
        /// map authoring, never semantic authority (patch 0003 pattern).
        /// </summary>
        public void RawDraw(string text, string screen)
        {
            if (!Enabled || string.IsNullOrEmpty(text))
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                long seenFrame;
                if (rawSeen.TryGetValue(text, out seenFrame) && frame - seenFrame < RawRefractoryFrames)
                {
                    rawSeen[text] = frame;
                    return;
                }
                if (rawSeen.Count > 4096)
                {
                    rawSeen.Clear();
                }
                rawSeen[text] = frame;
                BlazonDiagnostics.Add(session.RawDraw(text, screen));
            }
        }

        // ------------------------------------------------------------------
        // Envelope
        // ------------------------------------------------------------------

        private static KeyValuePair<string, Field> TextField(
            string instance, string collection, string lifetimeKind, string subjectId,
            string key, string origin, string hook, string text)
        {
            return new KeyValuePair<string, Field>(key,
                new Field(instance + "/field/" + key, origin, Value.Text(text), new Provenance(hook)));
        }

        private static KeyValuePair<string, Field> IntegerField(
            string instance, string collection, string lifetimeKind, string subjectId,
            string key, string origin, string hook, long value)
        {
            return new KeyValuePair<string, Field>(key, new Field(instance + "/field/" + key,
                origin, Value.Integer(value, value.ToString(System.Globalization.CultureInfo.InvariantCulture)), new Provenance(hook)));
        }

        private static KeyValuePair<string, Field> CollectionTextField(
            string instance, string collection, string lifetimeKind, string subjectId,
            string key, string origin, string hook, string text)
        { return TextField(collection, collection, lifetimeKind, subjectId, key, origin, hook, text); }

        private static KeyValuePair<string, Field> CollectionIntegerField(
            string instance, string collection, string lifetimeKind, string subjectId,
            string key, string origin, string hook, long value)
        { return IntegerField(collection, collection, lifetimeKind, subjectId, key, origin, hook, value); }

        /// <summary>
        /// count first: the closed view's always-present anchor - the map
        /// language renders through a fixed dependency manifest, so a
        /// template can rely only on fields every instance carries. When the
        /// surface has an authoritative initial selection (popups and
        /// semantic lists; talk pages do not claim one), the selection triple
        /// follows the count so the opening announcement can name the actual
        /// selection instead of option_0. Then option_0..option_N.
        /// </summary>
        private static FieldEntries OptionFields(
            string instance, string collection, string lifetimeKind,
            string origin, string hook, List<string> options, long selectedIndex = -1)
        {
            FieldEntries fields = new FieldEntries(options.Count + 4);
            fields.Add(IntegerField(instance, collection, lifetimeKind, GameSubjectId,
                "count", origin, hook, options.Count));
            if (selectedIndex >= 0)
            {
                fields.Add(IntegerField(instance, collection, lifetimeKind, GameSubjectId,
                    "selected_index", origin, hook, selectedIndex));
                fields.Add(IntegerField(instance, collection, lifetimeKind, GameSubjectId,
                    "selected_position", origin, hook, selectedIndex + 1));
                fields.Add(TextField(instance, collection, lifetimeKind, GameSubjectId,
                    "selected_label", origin, hook, options[(int)selectedIndex] ?? ""));
            }
            for (int i = 0; i < options.Count; i++)
            {
                fields.Add(TextField(instance, collection, lifetimeKind, GameSubjectId,
                    "option_" + i, origin, hook, options[i] ?? ""));
            }
            return fields;
        }

        private static FieldEntries FocusFields(
            string instance, string collection, string lifetimeKind,
            string origin, string hook, string label, long index)
        {
            return new FieldEntries
            {
                TextField(instance, collection, lifetimeKind, GameSubjectId, "label",
                    origin, hook, label),
                IntegerField(instance, collection, lifetimeKind, GameSubjectId, "index",
                    origin, hook, index),
            };
        }

        /// <summary>
        /// One complete collection as [upsert subject, replace collection],
        /// the shape every state transaction shares (mirrors the OpenEnroth
        /// bridge's makeCollection).
        /// </summary>
        private List<CollectionSnapshot> CollectionOps(
            string instance, string collectionId, string lifetimeKind, string collectionKind,
            string subjectId, string subjectKind, string subjectName, string subjectOrigin,
            string hook, List<KeyValuePair<string, Field>> fields)
        {
            var lifetime = session.BindLifetime(lifetimeKind, instance);
            var subject = new Subject(subjectId, subjectKind, session.RunLifetime,
                Value.Text(subjectName), subjectOrigin, new Provenance(hook));
            var entries = new Fields();
            foreach (var field in fields) entries.Add(field.Key, field.Value);
            return new List<CollectionSnapshot> {
                new CollectionSnapshot(collectionId, collectionKind, lifetime, subject, new Provenance(hook), entries)
            };
        }

        private bool SendTransaction(List<CollectionSnapshot> snapshots, string replay)
        {
            var result = snapshots[0].Lifetime.Replace(snapshots.ToArray(), replay);
            BlazonDiagnostics.Add(result);
            return result.Accepted;
        }

        private void EndLifetimeLocked(string kind, string id)
        { BlazonDiagnostics.Add(session.End(kind, id)); }

        private static string Invariant(long value)
        { return value.ToString(System.Globalization.CultureInfo.InvariantCulture); }

        private bool AllocateNumber(out long number)
        {
            var result = session.AllocateNumber();
            number = result.Number;
            return result.Status == AllocationStatus.Allocated;
        }

        public void Shutdown()
        {
            if (!Enabled) return;
            using (BlazonDiagnostics.Scope())
            lock (gate) { if (!session.Closed) BlazonDiagnostics.Add(session.Close().Sender); }
        }
    }
}
