using System;
using System.Collections.Generic;
using System.Threading;
using Blazon.Source;
using Blazon.Source.Codec;

namespace Blazon.Cultist
{
    // All calls belong to the Unity thread captured at construction. No Unity
    // reads occur here: card identities are opaque references; raw instance IDs
    // index a bounded, expiring text cache.
    public sealed class CultistAdapter
    {
        public const int CacheLimit = 512;
        public const int TextLimit = 8192;
        private sealed class Seen
        {
            public string Text, Scene;
            public double Attempt, SeenAt;
        }
        private readonly int ownerThread = Thread.CurrentThread.ManagedThreadId;
        private readonly Dictionary<int, Seen> seen = new Dictionary<int, Seen>();
        private readonly SourceSession session;
        private readonly Action<string> warning;
        private readonly EventHistory eventHistory = new EventHistory(50);
        private double nextHeartbeat;
        private bool closed, announced;
        private Lifetime card, menu, menuAnnouncement, content;
        private object contentOwner;
        private string contentKind, contentFingerprint, contentAnnouncementKey;
        private object menuController, menuTarget, menuOverviewGuard;
        private string menuFingerprint;
        private object announcementController;
        private string announcementFingerprint;
        public bool MenuOverview { get; private set; }
        private object cardToken, cardPayload;
        private string cardName, cardDescription;
        private bool cardAspectsAvailable;
        private CardObservation.Aspect[] cardAspects = new CardObservation.Aspect[0];
        private bool cardShrouded;
        private int cardScene;
        public int CacheCount { get { return seen.Count; } }
        public bool IsOwnerThread { get { return Thread.CurrentThread.ManagedThreadId == ownerThread; } }

        public CultistAdapter(string socket, string runId, Action<string> warning)
        {
            this.warning = warning;
            if (!String.IsNullOrEmpty(socket))
                session = new SourceSession(runId, "CultistSimulator", "menu-1",
                    new BlazonSender(socket, null), new[] { "connected", "card", "menu", "menu_open", "interface", "event" });
        }
        public bool Enabled { get { return session != null && !closed; } }
        // Called only after all hooks register. A one-shot occurrence, never
        // replayed or retried: transport acceptance is not receiver/audio ACK.
        public void Connected()
        {
            if (!IsOwnerThread || !Enabled || announced) return;
            announced = true;
            var allocation = session.BeginLifetime("connection_instance", session.RunId + "/connected");
            if (allocation.Status != AllocationStatus.Allocated) return;
            var lifetime = allocation.Lifetime;
            try
            {
                var provenance = new Provenance("CultistPlugin.Awake/PatchRegistry.Install");
                var subject = new Subject(lifetime.Id + "/source", "game", lifetime,
                    Value.Text("Cultist Simulator"), "source connection", provenance);
                var body = lifetime.Snapshot("connected", "cultist.connected", subject, provenance,
                    fields => fields.Integer("ready", 1, "1", "all registered hooks installed"));
                var published = lifetime.Replace(body, "connected");
                published.Notify(warning);
                Diagnostic("connected publish=" + published.Status + ":" + published.Reason);
            }
            finally
            {
                // Retires accepted replay even if the end is queued. The map
                // retains this occurrence across retirement, as message maps do.
                var ended = lifetime.End();
                ended.Notify(warning);
                Diagnostic("connected end=" + ended.Status + ":" + ended.Reason);
            }
        }
        private void Diagnostic(string message)
        {
            try { if (warning != null) warning("Cultist " + message); }
            catch (Exception) { /* Diagnostics never affect the host. */ }
        }
        public int EventHistoryCount { get { return eventHistory.Count; } }

        public void PublishEvent(EventNotice notice)
        {
            if (!IsOwnerThread || !Enabled || notice == null || notice.Kind == EventNoticeKind.HistoryEmpty) return;
            eventHistory.Add(notice);
            PublishEventOccurrence(notice, "live");
        }

        public void ReplayLatestEvent()
        {
            if (!IsOwnerThread || !Enabled) return;
            PublishEventOccurrence(eventHistory.Latest() ?? EventNotice.HistoryEmpty(), "F12");
        }

        public void ReplayOlderEvent()
        {
            if (!IsOwnerThread || !Enabled) return;
            PublishEventOccurrence(eventHistory.Older() ?? EventNotice.HistoryEmpty(), "Shift+F12");
        }

        public void ClearEventHistory()
        {
            if (!IsOwnerThread) return;
            eventHistory.Clear();
        }

        private void PublishEventOccurrence(EventNotice notice, string cause)
        {
            var allocation = session.BeginLifetime("event_instance", session.RunId + "/event");
            if (allocation.Status != AllocationStatus.Allocated) return;
            var lifetime = allocation.Lifetime;
            try
            {
                string kind, hook;
                if (notice.Kind == EventNoticeKind.Completion)
                { kind = "cultist.situation.completion"; hook = "Situation completion transition or self-removing ExecuteCurrentRecipe prefix/postfix"; }
                else if (notice.Kind == EventNoticeKind.Stage)
                { kind = "cultist.situation.stage"; hook = "Situation.StartRecipe(Recipe) prefix/postfix"; }
                else if (notice.Kind == EventNoticeKind.Recovery)
                { kind = "cultist.resource.recovery"; hook = "ElementStack.ExecuteHeartbeat prefix/postfix"; }
                else if (notice.Kind == EventNoticeKind.Expiry)
                {
                    kind = notice.ResultId == null ? "cultist.card.expired" : "cultist.card.transformed";
                    hook = "ElementStack.ExecuteHeartbeat prefix/postfix";
                }
                else if (notice.Kind == EventNoticeKind.Ending)
                { kind = "cultist.ending"; hook = "GameOverScreenController.InitEnding(Ending) postfix and settled displayed fields"; }
                else
                { kind = "cultist.event.history_empty"; hook = "F12 bounded event history"; }
                var provenance = new Provenance(hook);
                var subject = new Subject(lifetime.Id + "/game", "game", lifetime,
                    Value.Text("Cultist Simulator"), "source event", provenance);
                var body = lifetime.Snapshot("event", kind, subject, provenance, fields =>
                {
                    if (notice.Kind == EventNoticeKind.Completion)
                    {
                        fields.Text("action_label", notice.ActionLabel, "localized Situation.Verb.Label");
                        fields.Text("result_label", notice.ResultLabel ?? " ", "localized final Recipe.Label or absent sentinel");
                        fields.Integer("has_result_label", notice.ResultLabel == null ? 0 : 1,
                            notice.ResultLabel == null ? "0" : "1", "safe materially distinct final recipe label");
                        fields.Integer("result_ready", 1, "1", "guarded committed completion or self-removing execution");
                    }
                    else if (notice.Kind == EventNoticeKind.Stage)
                        fields.Text("stage_label", notice.StageLabel, "localized committed timed Recipe.StartLabel or Label");
                    else if (notice.Kind == EventNoticeKind.Recovery)
                    {
                        fields.Enum("cause", "timer_decay", "timer_decay", "positive ElementStack heartbeat identity transition");
                        fields.Enum("resource_id", notice.ResourceId, notice.ResourceId, "usable Element stable ID");
                        fields.Text("resource_label", notice.ResourceLabel, "localized usable Element.Label");
                        fields.Enum("from_id", notice.FromId, notice.FromId, "exhausted Element stable ID or bounded multiple marker");
                        fields.Integer("count", notice.Count, notice.Count.ToString(System.Globalization.CultureInfo.InvariantCulture),
                            "unchanged stack quantity summed within one Update batch");
                    }
                    else if (notice.Kind == EventNoticeKind.Expiry)
                    {
                        fields.Enum("cause", "timer_decay", "timer_decay", "positive ElementStack heartbeat crossed its exact Timeshadow boundary");
                        fields.Enum("previous_id", notice.PreviousId, notice.PreviousId, "pre-heartbeat Element stable ID");
                        fields.Text("previous_label", notice.PreviousLabel, "localized pre-heartbeat visible Element.Label");
                        if (notice.ResultId != null)
                        {
                            fields.Enum("result_id", notice.ResultId, notice.ResultId, "committed DecayTo Element stable ID");
                            fields.Text("result_label", notice.ResultLabel, "localized visible resulting Element.Label");
                        }
                        fields.Integer("count", notice.Count, notice.Count.ToString(System.Globalization.CultureInfo.InvariantCulture),
                            "unchanged stack quantity captured before the timer transition");
                    }
                    else if (notice.Kind == EventNoticeKind.Ending)
                    {
                        fields.Text("title", notice.Title, "cleaned visible GameOverScreenController.header text");
                        fields.Text("body", notice.Body, "cleaned visible GameOverScreenController.flavor text");
                    }
                    else fields.Integer("empty", 1, "1", "bounded event history has no notices");
                });
                var published = lifetime.Replace(body, "event");
                published.Notify(warning);
                Diagnostic("event " + cause + " publish=" + published.Status + ":" + published.Reason);
            }
            catch (CodecException error) { session.RefuseState(error).Notify(warning); }
            finally
            {
                var ended = lifetime.End();
                ended.Notify(warning);
            }
        }
        public void Tick(double seconds, long frame, string scene)
        {
            if (!IsOwnerThread || !Enabled || !ValidTime(seconds)) return;
            Prune(seconds);
            if (seconds < nextHeartbeat) return;
            nextHeartbeat = seconds + 3;
            var result = session.Heartbeat((long)seconds, frame, scene);
            result.Drain.Notify(warning);
            result.Heartbeat.Notify(warning);
        }
        public void Raw(int componentId, string text, string scene, double seconds)
        {
            if (!IsOwnerThread || !Enabled || !ValidTime(seconds) ||
                String.IsNullOrEmpty(text) || text.Length > TextLimit) return;
            Seen entry;
            if (seen.TryGetValue(componentId, out entry))
            {
                entry.SeenAt = seconds;
                if ((entry.Text == text && entry.Scene == scene) || seconds - entry.Attempt < 0.1) return;
            }
            else
            {
                Prune(seconds);
                if (seen.Count >= CacheLimit)
                {
                    int oldest = 0; double time = Double.MaxValue;
                    foreach (var item in seen)
                        if (item.Value.SeenAt < time) { oldest = item.Key; time = item.Value.SeenAt; }
                    seen.Remove(oldest);
                }
                entry = new Seen(); seen.Add(componentId, entry);
            }
            // Limit attempts too, including refused sends. No queued text or
            // retry policy: the next observed change may publish again.
            entry.Attempt = entry.SeenAt = seconds;
            var result = session.RawDraw(text, scene);
            if (result.Accepted) { entry.Text = text; entry.Scene = scene; }
            result.Notify(warning);
        }
        // Captured on the owner thread by the plugin. Identity is never sent.
        // A new semantic target publishes and reads once. Stable observation is
        // silent; F4 sends one repeat read. Content changes on the same physical
        // target refresh retained evidence without speaking.
        public void Card(object token, object payload, int scene, bool shrouded,
            CardObservation.View view, bool read)
        {
            if (!IsOwnerThread || !Enabled) return;
            if (token == null || payload == null) { ClearCard(read); if (read) Diagnostic("F4 rejected=missing_identity"); return; }
            string name = view == null ? null : view.Name;
            string description = view == null ? null : view.Description;
            CardObservation.Aspect[] aspects = view == null ? new CardObservation.Aspect[0] : view.Aspects;
            if (shrouded) { name = null; description = null; aspects = new CardObservation.Aspect[0]; }
            else if (view == null || aspects == null || aspects.Length > CardObservation.AspectLimit)
            { ClearCard(read); if (read) Diagnostic("F4 rejected=invalid_card_view"); return; }
            else if (String.IsNullOrEmpty(name) && String.IsNullOrEmpty(description)) { ClearCard(read); if (read) Diagnostic("F4 rejected=empty_text"); return; }
            bool aspectsAvailable = !shrouded && view != null && view.AspectsAvailable;
            bool physicalChange = !ReferenceEquals(token, cardToken) ||
                !ReferenceEquals(payload, cardPayload) || scene != cardScene;
            bool contentChange = shrouded != cardShrouded || name != cardName ||
                description != cardDescription || aspectsAvailable != cardAspectsAvailable || !SameAspects(aspects, cardAspects);
            if (physicalChange || contentChange)
            {
                RetireTarget();
                cardToken = token; cardPayload = payload; cardScene = scene;
                cardShrouded = shrouded; cardName = name; cardDescription = description;
                cardAspects = aspects; cardAspectsAvailable = aspectsAvailable;
                if (!PublishCard(read)) return;
                // A content-only refresh under a stationary pointer is silent.
                // F4 on that frame is still an explicit repeat of current facts.
                if (physicalChange || read) ReadTarget(read ? "F4" : "hover");
                return;
            }
            if (read)
            {
                if (card == null && !PublishCard(true)) return;
                ReadTarget("F4");
            }
        }
        private bool PublishCard(bool diagnostic)
        {
            if (card == null)
            {
                var allocation = session.BeginLifetime("hover_instance", session.RunId + "/card");
                if (allocation.Status != AllocationStatus.Allocated)
                { if (diagnostic) Diagnostic("F4 allocation=" + allocation.Status + ":" + allocation.Reason); return false; }
                card = allocation.Lifetime;
            }
            bool shrouded = cardShrouded;
            string name = cardName, description = cardDescription;
            CardObservation.Aspect[] aspects = cardAspects;
            string kind = shrouded ? "cultist.card.face_down" :
                String.IsNullOrEmpty(name) ? "cultist.card.description" :
                String.IsNullOrEmpty(description) ? "cultist.card.name" : "cultist.card";
            try
            {
                var provenance = new Provenance("hover-or-F4/RaycastAll/ElementStack");
                var subject = new Subject(card.Id + "/pointer", "pointer", card,
                    Value.Text("pointer"), "current pointer target", provenance);
                var body = card.Snapshot("card", kind, subject, provenance, fields =>
                {
                    fields.Integer("shrouded", shrouded ? 1 : 0, shrouded ? "1" : "0", "ElementStack.IsShrouded");
                    if (!shrouded)
                    {
                        if (!String.IsNullOrEmpty(name)) fields.Text("name", name, "ElementStack.MetafictionalLabel (CardManifestation.UpdateVisuals)");
                        if (!String.IsNullOrEmpty(description)) fields.Text("description", description, "ElementStack.Description (TokenDetailsWindow.SetElementCard/ShowMetafictionalText)");
                        int aspectCount = cardAspectsAvailable ? aspects.Length : -1;
                        fields.Integer("aspect_count", aspectCount, aspectCount.ToString(),
                            "visible aspect count; -1 when optional aspect evidence is unavailable");
                        for (int i = 0; i < CardObservation.AspectLimit; ++i)
                        {
                            bool present = i < aspects.Length;
                            fields.Text("aspect_" + i + "_label", present ? aspects[i].Label : " ",
                                "localized visible Element label or absent slot");
                            fields.Integer("aspect_" + i + "_level", present ? aspects[i].Level : 0,
                                present ? aspects[i].Level.ToString() : "0",
                                "ElementStack aspect level per card or absent slot");
                        }
                    }
                });
                var published = card.Replace(body, "card");
                published.Notify(warning);
                if (diagnostic) Diagnostic("F4 publish=" + published.Status + ":" + published.Reason);
                if (!published.Accepted) { EndCard(); return false; }
                return true;
            }
            catch (CodecException error)
            {
                session.RefuseState(error).Notify(warning);
                if (diagnostic) Diagnostic("F4 rejected=codec");
                EndCard();
                return false;
            }
        }
        public void ClearCard(bool diagnostic = false)
        {
            if (!IsOwnerThread || !Enabled) return;
            bool existed = card != null || cardToken != null || cardPayload != null;
            if (existed) StopPlayback();
            EndCard();
            cardToken = cardPayload = null; cardName = cardDescription = null;
            cardAspects = new CardObservation.Aspect[0];
            if (!existed && diagnostic) Diagnostic("card end=no_lifetime");
        }
        private void EndCard()
        {
            if (card == null) return;
            var ended = card.End();
            // A queued end has already retired accepted replay locally.
            card = null;
            ended.Notify(warning);
        }
        private void EndMenu()
        {
            if (menu == null) return;
            var ended = menu.End(); menu = null; ended.Notify(warning);
        }
        private void EndMenuAnnouncement()
        {
            if (menuAnnouncement == null) return;
            var ended = menuAnnouncement.End(); menuAnnouncement = null; ended.Notify(warning);
        }
        private bool HasTarget
        {
            get { return card != null || cardToken != null || menu != null || menuController != null || menuAnnouncement != null || contentOwner != null || content != null; }
        }
        private void StopPlayback()
        {
            // Retiring a pointer target must leave queued event notices intact.
            var stopped = session.SendInput("stop", "cultist.interaction");
            stopped.Recovery.Notify(warning); stopped.Input.Notify(warning);
        }
        private void RetireTarget()
        {
            if (HasTarget) StopPlayback();
            EndCard(); EndMenu(); EndMenuAnnouncement(); EndContent();
            contentOwner = null; contentKind = contentFingerprint = contentAnnouncementKey = null;
            cardToken = cardPayload = null; cardName = cardDescription = null;
            cardAspects = new CardObservation.Aspect[0];
            menuController = menuTarget = menuOverviewGuard = null; menuFingerprint = null;
            announcementController = null; announcementFingerprint = null;
            MenuOverview = false;
        }
        public void ClearMenu()
        {
            if (!IsOwnerThread || !Enabled) return;
            if (menu != null || menuController != null) StopPlayback();
            EndMenu();
            menuController = menuTarget = menuOverviewGuard = null; menuFingerprint = null;
            MenuOverview = false;
        }
        public void ClearMenuAnnouncement()
        {
            if (!IsOwnerThread || !Enabled) return;
            if (menuAnnouncement != null) StopPlayback();
            EndMenuAnnouncement();
            announcementController = null; announcementFingerprint = null;
        }
        public void ClearTarget()
        {
            if (!IsOwnerThread || !Enabled) return;
            RetireTarget();
        }
        public void ClearHoverTarget()
        {
            if (!IsOwnerThread || !Enabled) return;
            bool existed = card != null || cardToken != null || menu != null || menuController != null || contentOwner != null;
            if (existed) StopPlayback();
            EndCard(); EndMenu(); EndContent();
            contentOwner = null; contentKind = contentFingerprint = contentAnnouncementKey = null;
            cardToken = cardPayload = null; cardName = cardDescription = null;
            cardAspects = new CardObservation.Aspect[0];
            menuController = menuTarget = menuOverviewGuard = null; menuFingerprint = null;
            MenuOverview = false;
        }
        // UI families use the same one-target lifecycle as cards and menus.
        // The caller supplies typed observed fields; English remains in maps.
        // An optional announcement key excludes continuously changing values
        // such as countdowns. Those replace retained evidence in the same
        // lifetime without stopping speech; F4 reads the latest accepted value.
        public void Content(object owner, string kind, string fingerprint, Action<Fields> fields, bool read,
            string announcementKey = null, bool speakOnChange = true)
        {
            if (!IsOwnerThread || !Enabled) return;
            if (owner == null) { ClearTarget(); return; }
            announcementKey = announcementKey ?? fingerprint;
            bool moved = !ReferenceEquals(contentOwner, owner) || contentKind != kind;
            bool announce = moved || contentAnnouncementKey != announcementKey;
            bool changed = moved || contentFingerprint != fingerprint;
            if (!changed && content != null) { if (read) ReadTarget("F4"); return; }
            if (!changed && !read) return; // A refused publication is not retried by polling.
            if (announce) RetireTarget();
            contentOwner = owner; contentKind = kind; contentFingerprint = fingerprint;
            contentAnnouncementKey = announcementKey;
            if (content == null)
            {
                // A failed publication must not be retried on each timer tick.
                if (!announce && !read) return;
                var allocation = session.BeginLifetime("interface_instance", session.RunId + "/interface");
                if (allocation.Status != AllocationStatus.Allocated) return;
                content = allocation.Lifetime;
            }
            try
            {
                var provenance = new Provenance("hover-or-F4/first-uGUI-hit/owned-visible-fields");
                var subject = new Subject(content.Id + "/pointer", "pointer", content,
                    Value.Text("pointer"), "current pointer target", provenance);
                var published = content.Replace(content.Snapshot("content", kind, subject, provenance, fields), "interface");
                published.Notify(warning);
                if (!published.Accepted) { StopPlayback(); EndContent(); return; }
                if ((announce && speakOnChange) || read) ReadTarget(read ? "F4" : "hover");
            }
            catch (CodecException error) { session.RefuseState(error).Notify(warning); StopPlayback(); EndContent(); }
        }
        private void EndContent()
        {
            if (content == null) return;
            var ended = content.End(); content = null; ended.Notify(warning);
        }
        private static bool SameAspects(CardObservation.Aspect[] left, CardObservation.Aspect[] right)
        {
            if (ReferenceEquals(left, right)) return true;
            if (left == null || right == null || left.Length != right.Length) return false;
            for (int i = 0; i < left.Length; ++i)
                if (left[i].Label != right[i].Label || left[i].Level != right[i].Level) return false;
            return true;
        }
        private static string MenuContents(MenuObservation.View view, bool hint)
        {
            string result = hint.ToString();
            foreach (var choice in view.Choices) result += "|" + choice.Label.Length + ":" + choice.Label + ":" + choice.Available;
            return result;
        }
        public void ValidateMenuAnnouncement(MenuObservation.View view, bool hint)
        {
            if (!IsOwnerThread || !Enabled || menuAnnouncement == null) return;
            if (view == null || !ReferenceEquals(announcementController, view.Controller) ||
                announcementFingerprint != MenuContents(view, hint)) ClearMenuAnnouncement();
        }
        public bool PreserveMenuOverview(MenuObservation.View view, bool hint, object hoveredTarget)
        {
            if (!IsOwnerThread || !Enabled || !MenuOverview || view == null) return false;
            string fingerprint = "list:" + MenuContents(view, hint);
            if (!ReferenceEquals(menuController, view.Controller) || menuFingerprint != fingerprint)
            { ClearMenu(); return false; }
            return hoveredTarget == null || ReferenceEquals(hoveredTarget, menuOverviewGuard);
        }
        public bool PreserveMenuSummary(MenuObservation.View view, bool hint)
        {
            return IsOwnerThread && Enabled && !MenuOverview && menu != null && menuTarget == null &&
                view != null && ReferenceEquals(menuController, view.Controller) &&
                menuFingerprint == "target:" + MenuContents(view, hint);
        }
        public void Menu(MenuObservation.View view, int index, bool overview, bool read, bool hint,
            object hoveredTarget = null)
        {
            if (!IsOwnerThread || !Enabled) return;
            if (view == null) { ClearTarget(); return; }
            object target = index >= 0 ? (object)view.Choices[index].Button : null;
            string fingerprint = (overview ? "list" : "target") + ":" + MenuContents(view, hint);
            bool physicalChange = !ReferenceEquals(menuController, view.Controller) ||
                !ReferenceEquals(menuTarget, target) || MenuOverview != overview;
            bool contentChange = menuFingerprint != fingerprint;
            if (!physicalChange && !contentChange)
            {
                if (!read || menu != null)
                {
                    if (read) ReadTarget(overview ? "F11" : "F4");
                    return;
                }
                // A prior input refusal ended publication locally. Explicit
                // F4/F11 may recover and republish; passive hover never retries.
            }
            RetireTarget();
            menuController = view.Controller; menuTarget = target;
            menuOverviewGuard = overview ? hoveredTarget : null;
            menuFingerprint = fingerprint; MenuOverview = overview;
            var allocation = session.BeginLifetime("menu_instance", session.RunId + "/menu");
            if (allocation.Status != AllocationStatus.Allocated) return;
            menu = allocation.Lifetime;
            string kind = overview ? "cultist.menu.list" : index < 0 ? "cultist.menu.summary" : "cultist.menu.target";
            try
            {
                var published = menu.Replace(MenuBody(menu, view, index, kind, hint), "menu");
                published.Notify(warning); if (read) Diagnostic("menu publish=" + published.Status + ":" + published.Reason);
                if (!published.Accepted) { EndMenu(); return; }
                if (physicalChange || read) ReadTarget(overview ? "F11" : read ? "F4" : "hover");
            }
            catch (CodecException error) { session.RefuseState(error).Notify(warning); EndMenu(); }
        }
        public void MenuOpened(MenuObservation.View view, bool hint)
        {
            if (!IsOwnerThread || !Enabled) return;
            RetireTarget();
            var allocation = session.BeginLifetime("menu_open_instance", session.RunId + "/menu_open");
            if (allocation.Status != AllocationStatus.Allocated) return;
            menuAnnouncement = allocation.Lifetime;
            announcementController = view.Controller;
            announcementFingerprint = MenuContents(view, hint);
            try
            {
                var result = menuAnnouncement.Replace(MenuBody(menuAnnouncement, view, -1, "cultist.menu.open", hint), "menu_open");
                result.Notify(warning);
                if (!result.Accepted) EndMenuAnnouncement();
                else ReadTarget("menu opening");
            }
            catch (CodecException error) { session.RefuseState(error).Notify(warning); EndMenuAnnouncement(); }
        }
        private void ReadTarget(string cause)
        {
            var sent = session.SendInput("read_collection", "cultist.interaction");
            sent.Recovery.Notify(warning); sent.Input.Notify(warning);
            if (cause == "F4") Diagnostic("F4 recovery=" + sent.Recovery.Status + ":" + sent.Recovery.Reason +
                " input=" + sent.Input.Status + ":" + sent.Input.Reason);
            else if (cause == "F11") Diagnostic("menu recovery=" + sent.Recovery.Status + " input=" + sent.Input.Status);
            if (!sent.Input.Accepted)
            {
                EndCard(); EndMenu(); EndContent(); EndMenuAnnouncement();
            }
        }
        private static CollectionSnapshot MenuBody(Lifetime lifetime, MenuObservation.View view, int index, string kind, bool hint)
        {
            var provenance = new Provenance("MenuScreenController/visible Button.onClick/known TMP label");
            var subject = new Subject(lifetime.Id + "/menu", "game", lifetime,
                Value.Text("menu"), "observed menu controller", provenance);
            return lifetime.Snapshot("menu", kind, subject, provenance, fields =>
            {
                fields.Integer("count", view.Choices.Count, view.Choices.Count.ToString(), "visible bound buttons");
                fields.Integer("hint", hint ? 1 : 0, hint ? "1" : "0", "effective F11 binding availability");
                if (index >= 0)
                {
                    var choice = view.Choices[index];
                    fields.Text("label", choice.Label, "displayed localized TMP button label");
                    fields.Integer("position", index + 1, (index + 1).ToString(), "primary then utility order");
                    fields.Integer("available", choice.Available ? 1 : 0, choice.Available ? "1" : "0", "Button.IsInteractable");
                }
                else
                {
                    for (int i = 0; i < 10; ++i)
                    {
                        // Fixed bounded schema; count variants never speak the padding.
                        fields.Text("option_" + i, i < view.Choices.Count ? view.Choices[i].Label : " ", "displayed localized TMP button label or absent slot");
                        fields.Integer("available_" + i, i < view.Choices.Count && view.Choices[i].Available ? 1 : 0,
                            i < view.Choices.Count && view.Choices[i].Available ? "1" : "0", "Button.IsInteractable");
                    }
                }
            });
        }
        public void Stop() { SendCommand("stop", "F3"); }
        public void Mark() { SendCommand("mark", "F6"); }
        public void Capture() { SendCommand("capture", "F8"); }
        private void SendCommand(string action, string key)
        {
            if (!IsOwnerThread || !Enabled) return;
            // No screen number: Unity scene names remain in heartbeat/raw evidence.
            // Capture retains existing Reader evidence; it does not read game data.
            var input = session.SendInput(action);
            input.Recovery.Notify(warning); input.Input.Notify(warning);
            Diagnostic(key + " recovery=" + input.Recovery.Status + ":" + input.Recovery.Reason +
                " input=" + input.Input.Status + ":" + input.Input.Reason);
        }
        private static bool ValidTime(double value)
        { return !Double.IsNaN(value) && !Double.IsInfinity(value) && value >= 0 && value < long.MaxValue; }
        private void Prune(double seconds)
        {
            var expired = new List<int>();
            foreach (var item in seen)
                if (seconds - item.Value.SeenAt >= 60) expired.Add(item.Key);
            foreach (int id in expired) seen.Remove(id);
        }
        public void Close()
        {
            if (!IsOwnerThread || closed) return;
            Stop();
            ClearTarget();
            eventHistory.Clear();
            closed = true; seen.Clear();
            if (session != null) session.Close().Sender.Notify(warning);
        }
    }
}
