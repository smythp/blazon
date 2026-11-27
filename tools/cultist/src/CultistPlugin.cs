using System;
using System.Threading;
using System.Collections.Generic;
using SecretHistories.UI;
using SecretHistories.Infrastructure;
using SecretHistories.Entities;
using SecretHistories.States;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.Controls;
using UnityEngine.UI;
using BepInEx;
using HarmonyLib;
using TMPro;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace Blazon.Cultist
{
    [BepInPlugin(PluginId, "Blazon Cultist source", "0.14.0")]
    public sealed class CultistPlugin : BaseUnityPlugin
    {
        public const string PluginId = "org.blazon.cultist.silent";
        private static volatile CultistPlugin active;
        private CultistAdapter adapter;
        private Harmony harmony;
        private int ownerThread;
        private bool started, stopped;
        private int lastCommandFrame = -1;
        private Token pointer;
        private SituationWindow hoveredWindow;
        private static readonly System.Reflection.FieldInfo tokenPayload = MenuObservation.RequiredField(
            typeof(Token), "_payload", typeof(SecretHistories.Abstract.ITokenPayload));
        private readonly MenuObservation menu = new MenuObservation();
        private readonly LegacyObservation legacy = new LegacyObservation();
        private readonly SituationObservation situations = new SituationObservation(SpriteLabel);
        private readonly SettingObservation settings = new SettingObservation();
        private readonly TabletopObservation tabletop = new TabletopObservation();
        private readonly EndingObservation ending = new EndingObservation();
        private SlotObservation slots;
        private int observedScene = -1;
        private bool wasFocused;
        private readonly List<RaycastResult> hits = new List<RaycastResult>();
        private readonly List<EventNotice> pendingRecoveries = new List<EventNotice>();
        private void Log(string message)
        {
            try { Logger.LogInfo(message); }
            catch (Exception) { /* A diagnostic sink must never affect the host. */ }
        }
        private void Awake()
        {
            if (started) return;
            started = true;
            ownerThread = Thread.CurrentThread.ManagedThreadId;
            slots = new SlotObservation(situations, SpriteLabel);
            string socket = Environment.GetEnvironmentVariable("BLAZON_SOCKET");
            if (String.IsNullOrEmpty(socket)) return;
            try
            {
                if (active != null) throw new InvalidOperationException("another Cultist source is active");
                string runId = "cultist-mod:" + Guid.NewGuid().ToString("N");
                adapter = new CultistAdapter(socket, runId, Log);
                harmony = new Harmony(PluginId + ":" + runId);
                active = this;
                PatchRegistry.Install(harmony, Log);
                adapter.Connected();
            }
            catch (Exception error) { Fail(error); }
        }
        // Unity's Update is the sole ticker: no timer thread may read Unity state.
        private void Update()
        {
            if (Thread.CurrentThread.ManagedThreadId != ownerThread || stopped || adapter == null) return;
            try
            {
                var scene = SceneManager.GetActiveScene();
                bool focused = Application.isFocused;
                bool sceneChanged = observedScene != -1 && observedScene != scene.handle;
                // Global lifecycle boundaries cancel notices too; ordinary pointer
                // retirement only cancels interaction speech.
                if ((wasFocused && !focused) || sceneChanged) adapter.Stop();
                wasFocused = focused;
                // Retire known invalid targets before heartbeat/command recovery
                // can replay them. This needs no menu or pointer inspection.
                if (observedScene != scene.handle || !focused) adapter.ClearTarget();
                if (sceneChanged) { pendingRecoveries.Clear(); adapter.ClearEventHistory(); ending.Clear(); }
                if (!focused) { pendingRecoveries.Clear(); ending.CancelAnnouncement(); }
                observedScene = scene.handle;
                if (focused) FlushRecoveries();
                adapter.Tick(Time.realtimeSinceStartupAsDouble, Time.frameCount, scene.name);
                var keyboard = Keyboard.current;
                bool stopPressed = keyboard != null && keyboard.f3Key.wasPressedThisFrame;
                bool readPressed = keyboard != null && keyboard.f4Key.wasPressedThisFrame;
                bool markPressed = keyboard != null && keyboard.f6Key.wasPressedThisFrame;
                bool capturePressed = keyboard != null && keyboard.f8Key.wasPressedThisFrame;
                bool historyPressed = keyboard != null && keyboard.f12Key.wasPressedThisFrame;
                bool overviewPressed = keyboard != null && keyboard.f11Key.wasPressedThisFrame;
                bool historyOlder = historyPressed && (keyboard.leftShiftKey.isPressed || keyboard.rightShiftKey.isPressed);
                bool command = stopPressed || readPressed || markPressed || capturePressed || historyPressed || overviewPressed;
                // A repeated Update in the same frame cannot dispatch twice.
                if (command && lastCommandFrame == Time.frameCount) return;
                if (command) lastCommandFrame = Time.frameCount;
                if (command) Log("Cultist command F3=" + stopPressed + " F4=" + readPressed +
                    " F6=" + markPressed + " F8=" + capturePressed + " F12=" + historyPressed +
                    " older=" + historyOlder + " F11=" + overviewPressed + " focused=" + focused);
                if (!focused) { ClearPointer(command); adapter.ClearTarget(); return; }
                // One available command per frame: F3, F8, F6, F12, F11, F4.
                // Return before pointer inspection: diagnostics must survive absent
                // or failing card inspection and must not acquire new card facts.
                // Stop suppresses confirmations which would restart speech.
                if (stopPressed && KeyAvailable(keyboard.f3Key, "F3"))
                { ending.CancelAnnouncement(); adapter.Stop(); return; }
                if (capturePressed && KeyAvailable(keyboard.f8Key, "F8")) { adapter.Capture(); return; }
                if (markPressed && KeyAvailable(keyboard.f6Key, "F6")) { adapter.Mark(); return; }
                if (historyPressed && KeyAvailable(keyboard.f12Key, "F12"))
                { if (historyOlder) adapter.ReplayOlderEvent(); else adapter.ReplayLatestEvent(); return; }
                bool overview = overviewPressed && KeyAvailable(keyboard.f11Key, "F11");
                bool read = !overview && readPressed && KeyAvailable(keyboard.f4Key, "F4");
                // A Unity scene transition invalidates the old raycast tree.
                // Wait for a later frame before acquiring from the new scene.
                if (sceneChanged) { pointer = null; situations.Clear(); return; }
                EndingObservation.View endingView;
                bool endingQueued = ending.TakeAnnouncement(out endingView);
                if (endingQueued) adapter.PublishEvent(EventNotice.Ending(endingView.Title, endingView.Body));
                ObserveTarget(scene.handle, read, overview, endingQueued);
            }
            catch (Exception error) { Fail(error); }
        }
        // Respect effective bindings, including ControlsController's saved and
        // interactive overrides. No action is disabled or input event consumed.
        private bool KeyAvailable(KeyControl key, string command, bool diagnostic = true)
        {
            var players = PlayerInput.all;
            if (players.Count > 16) { if (diagnostic) Log("Cultist " + command + " binding=player_limit"); return false; }
            int count = 0;
            foreach (var player in players)
            {
                if (player == null || player.actions == null) continue;
                foreach (var binding in player.actions.bindings)
                {
                    if (++count > 1024) { if (diagnostic) Log("Cultist " + command + " binding=binding_limit"); return false; }
                    if (!String.IsNullOrEmpty(binding.effectivePath) &&
                        InputControlPath.Matches(binding.effectivePath, key))
                    { if (diagnostic) Log("Cultist " + command + " binding=conflict"); return false; }
                }
            }
            if (diagnostic) Log("Cultist " + command + " binding=available players=" + players.Count + " checked=" + count);
            return true;
        }
        private void ClearPointer(bool diagnostic = false)
        {
            pointer = null;
            adapter.ClearCard(diagnostic);
        }
        private GameObject ResolveTopHit(out string outcome)
        {
            outcome = "no_token";
            var mouse = Mouse.current;
            var events = EventSystem.current;
            if (mouse == null) { outcome = "missing_mouse"; return null; }
            if (events == null || !events.isActiveAndEnabled) { outcome = "missing_or_inactive_event_system"; return null; }
            // StartDrag removes the held card from raycasts. Until release,
            // the top hit may be an unrelated card beneath it. F3 still works.
            if (mouse.leftButton.isPressed || mouse.rightButton.isPressed || mouse.middleButton.isPressed)
            { outcome = "mouse_button_held"; return null; }
            try
            {
                events.RaycastAll(new PointerEventData(events) { position = mouse.position.ReadValue() }, hits);
                if (hits.Count == 0 || hits.Count > 256) { outcome = "hit_count=" + hits.Count; return null; }
                // Never search lower hits through a window/overlay. A card's
                // artwork/text (including slot manifestations) is under Token.
                var top = hits[0];
                if (!(top.module is GraphicRaycaster)) { outcome = "top_not_graphic_raycaster"; return null; }
                if (top.gameObject == null || !top.gameObject.activeInHierarchy) { outcome = "top_missing_or_inactive"; return null; }
                outcome = "graphic_top";
                return top.gameObject;
            }
            finally
            {
                hits.Clear();
                if (hits.Capacity > 256) hits.Capacity = 256;
            }
        }
        private Token ResolveToken(GameObject top, out string outcome)
        {
            outcome = "no_token";
            if (top == null) return null;
            var node = top.transform;
            for (int depth = 0; node != null && depth < 32; ++depth, node = node.parent)
            {
                var tokens = node.GetComponents<Token>();
                if (tokens.Length > 1) { outcome = "ambiguous_token depth=" + depth; return null; }
                if (tokens.Length == 1) { outcome = "token depth=" + depth; return tokens[0]; }
            }
            outcome = node == null ? "top_without_token" : "ancestry_limit";
            return null;
        }
        private static string SpriteLabel(string id)
        {
            // Named inline sprites in Cultist content refer to elements/aspects.
            // Use the game's localized label; never invent speech from an ID.
            var compendium = Watchman.Get<Compendium>();
            if (compendium == null || !compendium.EntityExists<Element>(id)) return null;
            var element = compendium.GetEntityById<Element>(id);
            return element == null || !element.IsValid() ? null : element.Label;
        }
        private void ObserveCard(GameObject top, int scene, bool read)
        {
            string outcome;
            var token = ResolveToken(top, out outcome);
            if (read) Log("Cultist F4 raycast=" + outcome);
            string rejected = null;
            ElementStack stack = null;
            if (token == null) rejected = "no_token";
            else if (!token.isActiveAndEnabled || !token.gameObject.activeInHierarchy) rejected = "token_inactive";
            else if (token.Defunct) rejected = "token_defunct";
            else
            {
                var payload = tokenPayload.GetValue(token);
                stack = payload as ElementStack;
                if (stack == null) rejected = payload == null ? "payload_missing" : "payload_not_element_stack";
                else if (stack.Defunct) rejected = "payload_defunct";
                else if (!stack.IsValid()) rejected = "payload_invalid";
                else if (!token.IsValid()) rejected = "token_invalid";
            }
            if (rejected != null)
            {
                if (read) Log("Cultist F4 rejected=" + rejected);
                ClearPointer(read); adapter.ClearTarget(); return;
            }
            if (read) Log("Cultist F4 payload=valid_element_stack token=valid");
            // Shroud must be tested before every name, description, aspect or identity getter.
            bool shrouded = stack.IsShrouded;
            CardObservation.View cardView = null;
            if (!shrouded)
            {
                string cardOutcome;
                if (!CardObservation.TryCapture(stack, SpriteLabel, out cardView, out cardOutcome))
                { if (read) Log("Cultist F4 rejected=" + cardOutcome); ClearPointer(read); adapter.ClearTarget(); return; }
            }
            if (read) Log("Cultist F4 capture=" + (shrouded ? "shrouded" : "visible_clean"));
            pointer = token;
            adapter.Card(token, stack, scene, shrouded, cardView, read);
        }
        private void ObserveTarget(int scene, bool read, bool overview, bool suppressEndingHover)
        {
            var view = menu.Observe();
            if (overview || (read && menu.Controller != null)) Log("Cultist menu=" + menu.Outcome);
            bool hint = Keyboard.current != null && KeyAvailable(Keyboard.current.f11Key, "F11", false);
            adapter.ValidateMenuAnnouncement(view, hint);
            var mouse = Mouse.current;
            if (mouse != null && (mouse.leftButton.isPressed || mouse.rightButton.isPressed || mouse.middleButton.isPressed))
            { adapter.ClearTarget(); pointer = null; if (read || overview) Log("Cultist target=mouse_button_held"); return; }
            if (view != null && menu.TakeAnnouncement() && !read && !overview) adapter.MenuOpened(view, hint);
            string outcome;
            var top = ResolveTopHit(out outcome);
            FindOwner(top, out hoveredWindow);
            if (read) Log("Cultist F4 raycast=" + outcome);
            int menuIndex = -1;
            bool admitted = false;
            if (view != null) admitted = ResolveMenuTarget(top, outcome, view, out menuIndex);
            object hovered = view != null && admitted && menuIndex >= 0 ? (object)view.Choices[menuIndex].Button :
                view != null && !admitted ? InterfaceOwner(top) : null;
            if (overview)
            {
                pointer = null;
                if (view == null) adapter.ClearTarget();
                else adapter.Menu(view, -1, true, true, hint, hovered);
                return;
            }
            if (view != null && !read && adapter.PreserveMenuOverview(view, hint, hovered)) return;
            if (view != null && !admitted && ObserveInterface(top, read)) { pointer = null; return; }
            if (view != null)
            {
                pointer = null;
                if (admitted && menuIndex >= 0)
                {
                    adapter.Menu(view, menuIndex, false, read, hint);
                    return;
                }
                // Only proven menu background or an empty valid raycast may
                // summarize on explicit F4. Passive blank hover retires a
                // pointer target but leaves the valid opening announcement.
                if (admitted)
                {
                    if (read) adapter.Menu(view, -1, false, true, hint);
                    else if (!adapter.PreserveMenuSummary(view, hint)) adapter.ClearHoverTarget();
                }
                else adapter.ClearTarget();
                return;
            }
            // Recognized foreground controls remain readable while an overlay
            // makes the startup menu itself inadmissible.
            if (menu.Controller != null && menu.Controller.isActiveAndEnabled && !menu.ForegroundHit(top))
            { pointer = null; adapter.ClearTarget(); return; }
            // A known ending screen is itself the obstruction boundary. Its
            // buttons retain generic Button priority; other hits cannot fall
            // through to an old playfield target beneath the additive scene.
            if (ending.BlocksBackground)
            {
                pointer = null;
                if (!ObserveInterface(top, read, suppressEndingHover)) adapter.ClearTarget();
                return;
            }
            if (ObserveInterface(top, read)) return;
            // A tracked active menu with an overlay or uncertain bindings cannot
            // expose underlying cards. Other scenes retain the card top-hit path.
            if (menu.Controller != null && menu.Controller.isActiveAndEnabled)
            { pointer = null; adapter.ClearTarget(); return; }
            string tokenOutcome;
            var token = ResolveToken(top, out tokenOutcome);
            if (token != null && !(tokenPayload.GetValue(token) is Situation)) { ObserveCard(top, scene, read); return; }
            pointer = null;
            var verbSituation = token == null ? null : tokenPayload.GetValue(token) as Situation;
            if (verbSituation != null && !verbSituation.IsOpen)
            {
                string label = VerbObservation.Label(token, verbSituation);
                if (label == null) adapter.ClearTarget();
                else adapter.Content(token, "cultist.verb", label,
                    fields => fields.Text("label", label, "visible VerbManifestation's Situation.Verb.Label"), read);
                return;
            }
            var slot = slots.FromHit(top);
            if (slot != null)
            {
                adapter.Content(slot.Slot, "cultist.situation.empty_slot", slot.Fingerprint, fields => {
                    fields.Text("title", slot.Owner.Title, "SituationWindow displayed title");
                    fields.Text("label", slot.Label, "ThresholdSphere.SlotLabel");
                }, read);
                return;
            }
            if (slots.Outcome != "not_threshold_slot") { adapter.ClearTarget(); return; }
            var situation = situations.FromHit(top);
            if (situation != null)
            {
                hoveredWindow = situation.Window;
                adapter.Content(situation.Window, "cultist.situation.window", situation.Fingerprint, fields => {
                    fields.Text("title", situation.Title, "SituationWindow displayed title");
                    fields.Text("body", situation.Body, "selected NotesSphere TextManifestation");
                    // Text values must be nonempty; the typed presence flag
                    // suppresses this whitespace sentinel in the map.
                    fields.Text("countdown", situation.Countdown.Length > 0 ? situation.Countdown : " ",
                        "displayed SituationCountdownDisplay countdownText");
                    fields.Integer("has_countdown", situation.Countdown.Length > 0 ? 1 : 0,
                        situation.Countdown.Length > 0 ? "1" : "0", "visible owned countdown display");
                }, read, situation.AnnouncementKey);
            }
            else { if (read) Log("Cultist interface=" + situations.Outcome); ObserveCard(top, scene, read); }
        }
        // A recognized but invalid owner is terminal: never fall through to
        // another control or read a window behind a refused button.
        private static bool FindOwner<T>(GameObject top, out T owner) where T : Component
        {
            owner = null;
            var node = top == null ? null : top.transform;
            for (int depth = 0; node != null && depth < 32; ++depth, node = node.parent)
            {
                var owners = node.GetComponents<T>();
                if (owners.Length == 0) continue;
                if (owners.Length == 1) owner = owners[0];
                return true;
            }
            return node != null;
        }
        // Identity-only counterpart for F11: deciding whether the pointer moved
        // must precede publishing generic content. No text or game action reads.
        private static object InterfaceOwner(GameObject top)
        {
            AbstractSettingControl setting;
            if (FindOwner(top, out setting)) return setting;
            OptionsPanelTab tab;
            if (FindOwner(top, out tab)) return tab;
            Button button;
            if (FindOwner(top, out button)) return button;
            SecretHistories.Assets.Scripts.Application.UI.HasHintPanel hint;
            if (FindOwner(top, out hint)) return hint;
            return TextWindowObservation.FromHit(top);
        }
        private bool ObserveInterface(GameObject top, bool read, bool suppressEndingHover = false)
        {
            if (!legacy.AllowsHit(top)) { adapter.ClearTarget(); return true; }
            var tabletopView = tabletop.Observe(top);
            if (tabletopView != null)
            {
                if (tabletopView.Kind == "stack")
                    adapter.Content(tabletopView.Owner, "cultist.tabletop.stack", tabletopView.Available ? "1" : "0", fields =>
                        fields.Integer("available", tabletopView.Available ? 1 : 0,
                            tabletopView.Available ? "1" : "0", "StackButton bound Button.IsInteractable"), read);
                else
                {
                    string mainValue = tabletopView.MainValue.ToString(System.Globalization.CultureInfo.InvariantCulture);
                    string secondaryValue = tabletopView.SecondaryValue.ToString(System.Globalization.CultureInfo.InvariantCulture);
                    string labels = tabletopView.MainLabel.Length + ":" + tabletopView.MainLabel + "|" +
                        tabletopView.SecondaryLabel;
                    adapter.Content(tabletopView.Owner, "cultist.tabletop.counter",
                        labels + "|" + mainValue + "|" + secondaryValue + "|" + tabletopView.HasSecondary, fields => {
                            fields.Text("main_label", tabletopView.MainLabel, "StatusBarElementSpec main Element label");
                            fields.Integer("main_value", tabletopView.MainValue, mainValue,
                                "StatusBarElementCount.SetCount AspectsInContext main value");
                            fields.Text("secondary_label", tabletopView.SecondaryLabel ?? " ",
                                "StatusBarElementSpec secondary Element label or absent sentinel");
                            fields.Integer("secondary_value", tabletopView.SecondaryValue, secondaryValue,
                                "StatusBarElementCount.SetCount AspectsInContext secondary value");
                            fields.Integer("has_secondary", tabletopView.HasSecondary ? 1 : 0,
                                tabletopView.HasSecondary ? "1" : "0", "supported displayed secondary value");
                        }, read, labels);
                }
                return true;
            }
            if (tabletop.Outcome != "not_tabletop") { adapter.ClearTarget(); return true; }
            var setting = settings.FromHit(top);
            if (setting != null)
            {
                string fingerprint = setting.Label.Length + ":" + setting.Label + "|" + setting.Value + "|" + setting.Available + "|" + setting.Selected;
                bool tab = setting.Kind == "tab";
                adapter.Content(setting.Owner, tab ? "cultist.setting.tab" : "cultist.setting", fingerprint, fields => {
                    fields.Text("label", setting.Label, "displayed setting label");
                    if (tab) fields.Integer("selected", setting.Selected ? 1 : 0, setting.Selected ? "1" : "0", "OptionsPanelTab displayed state");
                    else fields.Text("value", setting.Value, "displayed setting value");
                    fields.Integer("available", setting.Available ? 1 : 0, setting.Available ? "1" : "0", "bound Selectable.IsInteractable");
                }, read);
                return true;
            }
            if (settings.Outcome != "not_setting") { adapter.ClearTarget(); return true; }
            Button button;
            if (FindOwner(top, out button))
            {
                // Foreground choices may call the same controller as the menu.
                // Only background menu actions require the stricter menu route.
                if (button != null && menu.Controller != null && !menu.ForegroundHit(top))
                {
                    int count = button.onClick.GetPersistentEventCount();
                    if (count > 16) { adapter.ClearTarget(); return true; }
                    for (int i = 0; i < count; ++i)
                        if (ReferenceEquals(button.onClick.GetPersistentTarget(i), menu.Controller))
                        { adapter.ClearTarget(); return true; }
                }
                var view = menu.IsOverlayClose(button)
                    ? new ButtonObservation.View { Button = button, ClosesWindow = true,
                        Available = button.isActiveAndEnabled && button.IsInteractable() }
                    : button == null ? null : ButtonObservation.Observe(top);
                if (view == null) adapter.ClearTarget();
                else adapter.Content(view.Button, view.ClosesWindow ? "cultist.button.close" : "cultist.button", view.Label + "|" + view.Available, fields => {
                    if (!view.ClosesWindow) fields.Text("label", view.Label, "Button displayed labels or bound hint");
                    fields.Integer("available", view.Available ? 1 : 0, view.Available ? "1" : "0", "Button.IsInteractable");
                }, read);
                return true;
            }
            var hint = HintObservation.Observe(top);
            if (hint != null)
            {
                adapter.Content(hint.Owner, "cultist.hint", hint.Text,
                    fields => fields.Text("text", hint.Text, "HasHintPanel localized bound hint"), read);
                return true;
            }
            var endingView = ending.Observe();
            if (ending.OwnsHit(top, endingView))
            {
                string text = endingView.Title + (".!?".IndexOf(endingView.Title[endingView.Title.Length - 1]) >= 0 ? " " : ". ") + endingView.Body;
                adapter.Content(endingView.Controller, "cultist.text_window", endingView.Fingerprint,
                    fields => fields.Text("text", text, "settled visible GameOverScreenController header and flavor fields"),
                    read, endingView.Fingerprint, !suppressEndingHover);
                return true;
            }
            var window = TextWindowObservation.FromHit(top);
            var windowView = window == null ? menu.ObserveConfirmation(top) : TextWindowObservation.Observe(window);
            if (window != null || windowView != null)
            {
                var view = windowView;
                if (view == null) adapter.ClearTarget();
                else
                {
                    var parts = new List<string>();
                    foreach (var part in new[] { view.Title, view.Body, view.Additional })
                        if (!String.IsNullOrEmpty(part)) parts.Add(part);
                    string text = String.Join(" ", parts.ConvertAll(part => ".!?".IndexOf(part[part.Length - 1]) >= 0 ? part : part + ".").ToArray());
                    adapter.Content(view.Window, "cultist.text_window", text,
                        fields => fields.Text("text", text, "visible bound window title/body TMP fields"), read);
                }
                return true;
            }
            var legacyView = legacy.Observe(top);
            if (legacyView != null)
            {
                if (legacyView.Kind == "choice")
                {
                    int state = legacyView.Selected ? (legacyView.Available ? 1 : 3) : (legacyView.Available ? 0 : 2);
                    string fingerprint = legacyView.Label.Length + ":" + legacyView.Label + "|" + legacyView.Position + "|" +
                        legacyView.Count + "|" + state;
                    adapter.Content(legacyView.Owner, "cultist.legacy.choice", fingerprint, fields => {
                        fields.Text("label", legacyView.Label, "available-list Legacy.Label bound to this Toggle index");
                        fields.Integer("position", legacyView.Position, legacyView.Position.ToString(), "available-list Toggle index");
                        fields.Integer("count", legacyView.Count, legacyView.Count.ToString(), "bounded available legacy list");
                        fields.Integer("selected", legacyView.Selected ? 1 : 0, legacyView.Selected ? "1" : "0", "selectedLegacy index and Toggle.isOn");
                        fields.Integer("available", legacyView.Available ? 1 : 0, legacyView.Available ? "1" : "0", "Toggle.IsInteractable");
                        fields.Integer("state", state, state.ToString(), "derived selected and available state");
                    }, read);
                }
                else if (legacyView.Kind == "description")
                {
                    bool hasReason = !String.IsNullOrEmpty(legacyView.Reason);
                    string fingerprint = legacyView.Label.Length + ":" + legacyView.Label + "|" + legacyView.Description.Length + ":" +
                        legacyView.Description + "|" + (legacyView.Reason ?? "");
                    adapter.Content(legacyView.Owner, "cultist.legacy.description", fingerprint, fields => {
                        fields.Text("label", legacyView.Label, "selected Legacy.Label verified against displayed title");
                        fields.Text("description", legacyView.Description, "selected Legacy.Description verified against displayed description");
                        fields.Text("reason", legacyView.Reason ?? " ", "displayed availableBecause text or absent sentinel");
                        fields.Integer("has_reason", hasReason ? 1 : 0, hasReason ? "1" : "0", "visible nonempty availableBecause binding");
                    }, read);
                }
                else
                {
                    string quantity = legacyView.Quantity.ToString(System.Globalization.CultureInfo.InvariantCulture);
                    adapter.Content(legacyView.Owner, "cultist.legacy.preview", legacyView.Label.Length + ":" + legacyView.Label + "|" + quantity,
                        fields => {
                            fields.Text("label", legacyView.Label, "ElementStackSimple bound localized Element.Label");
                            fields.Integer("count", legacyView.Quantity, quantity, "ElementStackSimple Populate quantity verified against selected Legacy.Effects");
                        }, read);
                }
                return true;
            }
            if (legacy.Outcome != "not_legacy") { adapter.ClearTarget(); return true; }
            return false;
        }
        public static void SituationPostfix(SituationWindow __instance)
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try { current.situations.Track(__instance); }
            catch (Exception error) { current.Fail(error); }
        }
        public static void CounterPostfix(StatusBarElementCount __instance, AspectsInContext aspectsInContext)
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try { current.tabletop.RecordCount(__instance, aspectsInContext); }
            catch (Exception error) { current.Fail(error); }
        }
        public static void SituationRetiredPostfix(SituationWindow __instance)
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                current.situations.Forget(__instance);
                if (ReferenceEquals(current.hoveredWindow, __instance))
                { current.hoveredWindow = null; current.adapter.ClearTarget(); }
            }
            catch (Exception error) { current.Fail(error); }
        }
        private static bool ResolveMenuTarget(GameObject top, string outcome,
            MenuObservation.View view, out int index)
        {
            index = -1;
            bool admitted = top != null && MenuObservation.Visible(top.transform) &&
                MenuObservation.Within(top.transform, view.Root);
            if (admitted)
            {
                var node = top.transform;
                for (int depth = 0; node != null && depth < 32; ++depth, node = node.parent)
                {
                    var buttons = node.GetComponents<Button>();
                    if (buttons.Length > 0)
                    {
                        admitted = false;
                        if (buttons.Length == 1)
                            for (int i = 0; i < view.Choices.Count; ++i)
                                if (view.Choices[i].Button == buttons[0])
                                { index = i; admitted = true; break; }
                        break;
                    }
                    if (node == view.Root) break;
                }
            }
            if (index < 0 && top != null && top.transform != view.Root) admitted = false;
            if (top == null && outcome == "hit_count=0") admitted = true;
            return admitted;
        }
        public static void MenuPostfix(MenuScreenController __instance)
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                if (!ReferenceEquals(current.menu.Controller, __instance)) current.adapter.ClearTarget();
                current.menu.Track(__instance);
            }
            catch (Exception error) { current.Fail(error); }
        }
        public static void MenuDestroyedPostfix(MenuScreenController __instance)
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try { if (ReferenceEquals(current.menu.Controller, __instance)) { current.adapter.ClearTarget(); current.menu.Forget(__instance); } }
            catch (Exception error) { current.Fail(error); }
        }
        public static void LegacyStartedPostfix(NewGameScreenController __instance)
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                if (!ReferenceEquals(current.legacy.Controller, __instance)) current.adapter.ClearTarget();
                current.legacy.Track(__instance);
            }
            catch (Exception error) { current.Fail(error); }
        }
        private static CultistPlugin Current()
        {
            var current = active;
            return ReferenceEquals(current, null) || Thread.CurrentThread.ManagedThreadId != current.ownerThread || current.stopped
                ? null : current;
        }
        // Cultist loads playfields additively; the active master scene need not
        // change. Observe the game's own reset, not just Unity's active scene.
        public static void GameResetPostfix()
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                current.pendingRecoveries.Clear();
                current.ending.Clear();
                current.adapter.ClearEventHistory();
                current.adapter.Stop();
                current.adapter.ClearTarget();
                current.legacy.Forget();
            }
            catch (Exception error) { current.Fail(error); }
        }
        public static void EndingPostfix(GameOverScreenController __instance)
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try { if (current.ending.Track(__instance)) current.adapter.ClearTarget(); }
            catch (Exception error) { current.Fail(error); }
        }
        public static void CompletionPrefix(Situation __instance, SituationState newState,
            out EventObservation.CompletionState __state)
        {
            __state = new EventObservation.CompletionState();
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                if (!Application.isFocused) return;
                EventObservation.BeginCompletion(__instance, newState, SpriteLabel, out __state);
            }
            catch (Exception error) { current.Fail(error); }
        }
        public static void CompletionPostfix(Situation __instance, EventObservation.CompletionState __state)
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                if (!Application.isFocused) return;
                var notice = EventObservation.EndCompletion(__instance, __state);
                if (notice == null) return;
                // A recovery observed earlier in this Unity frame must not be
                // announced after a later completion callback.
                current.FlushRecoveries();
                current.adapter.PublishEvent(notice);
            }
            catch (Exception error) { current.Fail(error); }
        }
        public static void StagePrefix(Situation __instance, Recipe recipe,
            out EventObservation.StageState __state)
        {
            __state = new EventObservation.StageState();
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                if (!Application.isFocused) return;
                EventObservation.BeginStage(__instance, recipe, out __state);
            }
            catch (Exception error) { current.Fail(error); }
        }
        public static void StagePostfix(Situation __instance, Recipe recipe,
            EventObservation.StageState __state)
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                if (!Application.isFocused) return;
                var notice = EventObservation.EndStage(__instance, recipe, __state, SpriteLabel);
                if (notice == null) return;
                current.FlushRecoveries();
                current.adapter.PublishEvent(notice);
            }
            catch (Exception error) { current.Fail(error); }
        }
        public static void ExecutionPrefix(Situation __instance,
            out EventObservation.ExecutionState __state)
        {
            __state = new EventObservation.ExecutionState();
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                if (!Application.isFocused) return;
                EventObservation.BeginExecution(__instance, SpriteLabel, out __state);
            }
            catch (Exception error) { current.Fail(error); }
        }
        public static void ExecutionPostfix(Situation __instance,
            EventObservation.ExecutionState __state)
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                if (!Application.isFocused) return;
                var notice = EventObservation.EndExecution(__instance, __state);
                if (notice == null) return;
                current.FlushRecoveries();
                current.adapter.PublishEvent(notice);
            }
            catch (Exception error) { current.Fail(error); }
        }
        public static void HeartbeatPrefix(ElementStack __instance, float seconds, float metaseconds,
            out EventObservation.HeartbeatState __state)
        {
            __state = new EventObservation.HeartbeatState();
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                if (!Application.isFocused) return;
                EventObservation.BeginHeartbeat(__instance, seconds, SpriteLabel, out __state);
            }
            catch (Exception error) { current.Fail(error); }
        }
        public static void HeartbeatPostfix(ElementStack __instance, float seconds, float metaseconds,
            EventObservation.HeartbeatState __state)
        {
            var current = Current(); if (ReferenceEquals(current, null)) return;
            try
            {
                if (!Application.isFocused) return;
                var notice = EventObservation.EndHeartbeat(__instance, __state, SpriteLabel);
                if (notice == null) return;
                if (notice.Kind == EventNoticeKind.Recovery) current.QueueRecovery(notice);
                else
                {
                    // Recoveries are batched until Update. A later expiry in
                    // the same frame must not overtake those earlier facts.
                    current.FlushRecoveries();
                    current.adapter.PublishEvent(notice);
                }
            }
            catch (Exception error) { current.Fail(error); }
        }
        private void QueueRecovery(EventNotice notice)
        {
            for (int i = 0; i < pendingRecoveries.Count; ++i)
                if (pendingRecoveries[i].ResourceId == notice.ResourceId)
                { pendingRecoveries[i] = pendingRecoveries[i].AddRecovery(notice); return; }
            if (pendingRecoveries.Count < 3) pendingRecoveries.Add(notice);
        }
        private void FlushRecoveries()
        {
            if (pendingRecoveries.Count == 0) return;
            var batch = pendingRecoveries.ToArray();
            pendingRecoveries.Clear();
            foreach (var notice in batch) adapter.PublishEvent(notice);
        }
        public static void EnterPostfix(Token __instance)
        {
            var current = Current();
            if (ReferenceEquals(current, null)) return;
            try
            {
                if (!ReferenceEquals(current.pointer, __instance)) current.ClearPointer();
                current.pointer = __instance;
            }
            catch (Exception error) { current.Fail(error); }
        }
        public static void ExitPostfix(Token __instance)
        {
            var current = Current();
            if (ReferenceEquals(current, null)) return;
            try
            {
                // An old exit can arrive after the new enter.
                if (ReferenceEquals(current.pointer, __instance)) current.ClearPointer();
            }
            catch (Exception error) { current.Fail(error); }
        }
        private void OnApplicationFocus(bool focused)
        {
            if (Thread.CurrentThread.ManagedThreadId != ownerThread || stopped || adapter == null) return;
            try { if (!focused) { adapter.Stop(); wasFocused = false; pendingRecoveries.Clear(); ending.CancelAnnouncement(); ClearPointer(); adapter.ClearTarget(); } }
            catch (Exception error) { Fail(error); }
        }
        public static void RawPostfix(TMP_Text __instance)
        {
            var current = active;
            // Check managed identity before touching even Unity's null operator.
            if (ReferenceEquals(current, null) || Thread.CurrentThread.ManagedThreadId != current.ownerThread || current.stopped) return;
            try
            {
                if (__instance == null) return;
                // Getter after the setter: retained TMP text, including markup.
                // This makes no claim about visibility or rendered glyphs.
                current.adapter.Raw(__instance.GetInstanceID(), __instance.text,
                    SceneManager.GetActiveScene().name, Time.realtimeSinceStartupAsDouble);
            }
            catch (Exception error) { current.Fail(error); }
        }
        private void Fail(Exception error)
        {
            Log("Cultist observation stopped: " + error.GetType().Name + ": " + error.Message);
            Shutdown();
        }
        private void OnApplicationQuit() { Shutdown(); }
        private void OnDestroy() { Shutdown(); }
        private void Shutdown()
        {
            if (stopped || Thread.CurrentThread.ManagedThreadId != ownerThread) return;
            stopped = true;
            if (ReferenceEquals(active, this)) active = null;
            try { if (harmony != null) harmony.UnpatchSelf(); }
            catch (Exception error) { Log("Cultist unpatch failed: " + error.Message); }
            finally { pointer = null; pendingRecoveries.Clear(); ending.Clear(); menu.Forget(menu.Controller); legacy.Forget(); situations.Clear(); hits.Clear(); if (adapter != null) adapter.Close(); }
        }
    }
}
