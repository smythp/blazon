using System;
using System.Collections.Generic;
using System.Reflection;
using Assets.Scripts.Application.Spheres;
using SecretHistories;
using SecretHistories.Abstract;
using SecretHistories.Entities;
using SecretHistories.Manifestations;
using SecretHistories.Spheres;
using SecretHistories.UI;
using SecretHistories.UI.Situations;
using TMPro;
using UnityEngine;

namespace Blazon.Cultist
{
    // Reads one already-created SituationWindow. Track is fed by the
    // SituationWindow.PayloadRequestsShow postfix; it never discovers windows or
    // asks a Situation to create/retrieve its notes sphere.
    public sealed class SituationObservation
    {
        public const int AncestorLimit = 32;
        public const int DominionLimit = 16;
        public const int SphereLimit = 64;

        private static readonly FieldInfo WindowFader = RequiredField(
            typeof(SituationWindow), "canvasGroupFader", typeof(CanvasGroupFader));
        private static readonly FieldInfo WindowTitle = RequiredField(
            typeof(SituationWindow), "title", typeof(TextMeshProUGUI));
        private static readonly FieldInfo WindowDominions = RequiredField(
            typeof(SituationWindow), "Dominions", typeof(List<SituationDominion>));
        private static readonly FieldInfo WindowPayload = RequiredField(
            typeof(SituationWindow), "_payload", typeof(ITokenPayload));
        private static readonly FieldInfo DominionFader = RequiredField(
            typeof(AbstractDominion), "canvasGroupFader", typeof(CanvasGroupFader));
        private static readonly FieldInfo ChangeCoroutine = RequiredField(
            typeof(CanvasGroupFader), "_changeCoroutine", typeof(Coroutine));
        private static readonly FieldInfo NoteText = RequiredField(
            typeof(TextManifestation), "textComponent", typeof(TMP_Text));
        private static readonly FieldInfo TokenPayload = RequiredField(
            typeof(Token), "_payload", typeof(ITokenPayload));
        private static readonly FieldInfo CountdownText = RequiredField(
            typeof(SituationCountdownDisplay), "countdownText", typeof(TextMeshProUGUI));

        private SituationWindow openedWindow;
        private readonly Func<string, string> spriteLabel;
        public string Outcome { get; private set; }

        public sealed class View
        {
            public SituationWindow Window { get; internal set; }
            public Situation Situation { get; internal set; }
            public NotesSphere Notes { get; internal set; }
            public Token NoteToken { get; internal set; }
            public TextManifestation NoteManifestation { get; internal set; }
            public TMP_Text TitleComponent { get; internal set; }
            public TMP_Text BodyComponent { get; internal set; }
            public string Title { get; internal set; }
            public string Body { get; internal set; }
            public string Countdown { get; internal set; }

            // Countdown ticks refresh evidence without interrupting narration.
            public string AnnouncementKey
            {
                get { return Title.Length + ":" + Title + "|" + Body.Length + ":" + Body; }
            }
            public string Fingerprint
            {
                get { return AnnouncementKey + "|time:" + Countdown; }
            }
        }

        public SituationObservation(Func<string, string> spriteLabel = null)
        { this.spriteLabel = spriteLabel; }

        private static FieldInfo RequiredField(Type owner, string name, Type type)
        {
            var field = owner.GetField(name, BindingFlags.Instance | BindingFlags.NonPublic);
            if (field == null || field.FieldType != type)
                throw new MissingFieldException(owner.FullName, name);
            return field;
        }

        // Meniscate.CloseAllSituationWindowsExcept enforces one open window.
        // Remember the window shown, not every situation ever created. This
        // remains bounded without excluding later-created verbs or actions.
        public bool Track(SituationWindow window)
        {
            if (window == null) return false;
            openedWindow = window;
            Outcome = "tracked";
            return true;
        }
        public void Clear() { openedWindow = null; }
        public void Forget(SituationWindow window)
        { if (ReferenceEquals(openedWindow, window)) openedWindow = null; }

        private View Refuse(string reason) { Outcome = reason; return null; }

        private static bool Settled(CanvasGroupFader fader)
        {
            return fader != null && fader.isActiveAndEnabled && fader.IsFullyVisible() &&
                !fader.IsAppearing() && ChangeCoroutine.GetValue(fader) == null;
        }

        private bool IsTracked(SituationWindow window)
        { return ReferenceEquals(openedWindow, window); }

        public View Observe(SituationWindow window)
        {
            if (window == null || !IsTracked(window)) return Refuse("untracked_window");
            if (!window.isActiveAndEnabled || !MenuObservation.Visible(window.transform))
                return Refuse("window_hidden");
            var windowFader = (CanvasGroupFader)WindowFader.GetValue(window);
            if (!Settled(windowFader)) return Refuse("window_unsettled");

            var situation = WindowPayload.GetValue(window) as Situation;
            if (situation == null || situation.Defunct || !situation.IsValid() || !situation.IsOpen)
                return Refuse("payload_closed_or_invalid");

            var titleComponent = (TextMeshProUGUI)WindowTitle.GetValue(window);
            string title;
            if (titleComponent == null || !titleComponent.isActiveAndEnabled || !(titleComponent.alpha > 0f) ||
                !MenuObservation.Within(titleComponent.transform, window.transform) ||
                !MenuObservation.Visible(titleComponent.transform) ||
                !CardText.TryClean(titleComponent.text, out title, spriteLabel) || String.IsNullOrEmpty(title))
                return Refuse("title_unresolved");

            var dominions = (List<SituationDominion>)WindowDominions.GetValue(window);
            if (dominions == null || dominions.Count == 0 || dominions.Count > DominionLimit)
                return Refuse("dominion_count");
            NotesSphere notes = null;
            for (int d = 0; d < dominions.Count; ++d)
            {
                var dominion = dominions[d];
                if (dominion == null || !dominion.isActiveAndEnabled ||
                    !Settled((CanvasGroupFader)DominionFader.GetValue(dominion)) ||
                    !MenuObservation.Visible(dominion.transform)) continue;
                var spheres = dominion.Spheres;
                if (spheres == null || spheres.Count > SphereLimit) return Refuse("sphere_count");
                foreach (var sphere in spheres)
                {
                    var candidate = sphere as NotesSphere;
                    if (candidate == null || candidate.Defunct || !candidate.isActiveAndEnabled ||
                        !MenuObservation.Visible(candidate.transform)) continue;
                    if (notes != null && !ReferenceEquals(notes, candidate)) return Refuse("ambiguous_notes");
                    notes = candidate;
                }
            }
            if (notes == null) return Refuse("missing_notes");
            if (notes.NoteCount <= 0 || notes.CurrentIndex < 0 || notes.CurrentIndex >= notes.NoteCount)
                return Refuse("note_index");
            var token = notes.GetVisibleToken();
            if (token == null || TokenPayload.GetValue(token) == null || !token.IsValid())
                return Refuse("note_token_invalid");
            var manifestation = token.GetManifestation() as TextManifestation;
            if (manifestation == null || !manifestation.isActiveAndEnabled ||
                !MenuObservation.Within(manifestation.transform, notes.transform) ||
                !MenuObservation.Visible(manifestation.transform)) return Refuse("note_not_displayed");
            var bodyComponent = (TMP_Text)NoteText.GetValue(manifestation);
            string body;
            if (bodyComponent == null || !bodyComponent.isActiveAndEnabled || !(bodyComponent.alpha > 0f) ||
                !MenuObservation.Within(bodyComponent.transform, manifestation.transform) ||
                !MenuObservation.Visible(bodyComponent.transform) ||
                !CardText.TryClean(bodyComponent.text, out body, spriteLabel) || String.IsNullOrEmpty(body))
                return Refuse("body_unresolved");

            Outcome = "visible";
            return new View { Window = window, Situation = situation, Notes = notes, NoteToken = token,
                NoteManifestation = manifestation, TitleComponent = titleComponent, BodyComponent = bodyComponent,
                Title = title, Body = body, Countdown = ReadCountdown(window, dominions) };
        }

        private sealed class PendingNode
        {
            public Transform Node;
            public int Depth;
        }
        // SituationDominion.RegisterFor binds its child ISituationSubscribers to
        // this Situation. Read only the declared display's existing TMP field,
        // within the window's own settled dominions; never retrieve game timers.
        private string ReadCountdown(SituationWindow window, List<SituationDominion> dominions)
        {
            string result = "";
            bool found = false;
            int visited = 0;
            foreach (var dominion in dominions)
            {
                if (dominion == null || !dominion.isActiveAndEnabled ||
                    !MenuObservation.Within(dominion.transform, window.transform) ||
                    !MenuObservation.Visible(dominion.transform) ||
                    !Settled((CanvasGroupFader)DominionFader.GetValue(dominion))) continue;
                var pending = new Stack<PendingNode>();
                pending.Push(new PendingNode { Node = dominion.transform });
                while (pending.Count > 0)
                {
                    var item = pending.Pop();
                    var node = item.Node;
                    if (++visited > 256 || item.Depth > 16 || node.childCount > 64) return "";
                    if (!MenuObservation.Visible(node)) continue;
                    if (node != dominion.transform && (node.GetComponents<SituationDominion>().Length > 0 ||
                        node.GetComponents<SituationWindow>().Length > 0 || node.GetComponents<Token>().Length > 0)) continue;
                    var displays = node.GetComponents<SituationCountdownDisplay>();
                    if (displays.Length > 1) return "";
                    if (displays.Length == 1 && displays[0].isActiveAndEnabled)
                    {
                        var text = (TextMeshProUGUI)CountdownText.GetValue(displays[0]);
                        if (text != null && text.isActiveAndEnabled && text.alpha > 0f &&
                            MenuObservation.Within(text.transform, node) && MenuObservation.Visible(text.transform))
                        {
                            string clean;
                            if (found || !CardText.TryClean(text.text, out clean) || String.IsNullOrEmpty(clean)) return "";
                            found = true;
                            result = clean;
                        }
                    }
                    for (int i = node.childCount - 1; i >= 0; --i)
                        pending.Push(new PendingNode { Node = node.GetChild(i), Depth = item.Depth + 1 });
                }
            }
            return result;
        }

        // Root must call this with the fresh first GraphicRaycaster hit only.
        // No lower hit, descendant search, or global window search occurs here.
        public View FromHit(GameObject hit)
        {
            if (hit == null) return Refuse("missing_top_hit");
            Transform node = hit.transform;
            Token token = null;
            SituationWindow window = null;
            TextManifestation text = null;
            for (int depth = 0; node != null && depth < AncestorLimit; ++depth, node = node.parent)
            {
                var tokens = node.GetComponents<Token>();
                var situations = node.GetComponents<SituationWindow>();
                var texts = node.GetComponents<TextManifestation>();
                if (tokens.Length > 1 || situations.Length > 1 || texts.Length > 1)
                    return Refuse("ambiguous_component");
                if (tokens.Length == 1)
                {
                    if (token != null && !ReferenceEquals(token, tokens[0])) return Refuse("ambiguous_token");
                    token = tokens[0];
                }
                if (situations.Length == 1)
                {
                    if (window != null && !ReferenceEquals(window, situations[0])) return Refuse("ambiguous_window");
                    window = situations[0];
                }
                if (texts.Length == 1)
                {
                    if (text != null && !ReferenceEquals(text, texts[0])) return Refuse("ambiguous_text");
                    text = texts[0];
                }
            }
            if (node != null) return Refuse("ancestor_limit");

            if (token != null)
            {
                // Cards and every non-verb token are terminal refusals. Root's
                // card branch may handle them, but Situation must not fall through.
                var payload = TokenPayload.GetValue(token) as ITokenPayload;
                if (payload == null) return Refuse("token_missing_payload");
                if (!token.isActiveAndEnabled || !token.IsValid()) return Refuse("token_invalid");
                var manifestation = token.GetManifestation();
                var verbSituation = payload as Situation;
                if (verbSituation == null || !(manifestation is VerbManifestation))
                    return Refuse(payload is ElementStack ? "card_target" : "other_token");
                var verb = (VerbManifestation)manifestation;
                if (!verb.isActiveAndEnabled || !MenuObservation.Within(verb.transform, token.transform) ||
                    !MenuObservation.Visible(verb.transform)) return Refuse("verb_not_displayed");
                if (openedWindow == null || !ReferenceEquals(WindowPayload.GetValue(openedWindow), verbSituation))
                    return Refuse("verb_without_open_window");
                var match = Observe(openedWindow);
                if (match == null) return Refuse("verb_without_open_window");
                Outcome = "visible_verb";
                return match;
            }

            if (window == null) return Refuse("outside_situation");
            var view = Observe(window);
            if (view == null) return null;
            if (text != null && !ReferenceEquals(text, view.NoteManifestation))
                return Refuse("unselected_note");
            Outcome = text == null ? "visible_window" : "visible_selected_note";
            return view;
        }

        // Used by SlotObservation to prove that a sphere is one of this
        // displayed window's own settled dominions without exposing raw lists.
        internal bool OwnsSphere(View owner, Sphere sphere)
        {
            if (owner == null || sphere == null) return false;
            var dominions = (List<SituationDominion>)WindowDominions.GetValue(owner.Window);
            if (dominions == null || dominions.Count > DominionLimit) return false;
            int matches = 0;
            foreach (var dominion in dominions)
            {
                if (dominion == null || !dominion.isActiveAndEnabled ||
                    !Settled((CanvasGroupFader)DominionFader.GetValue(dominion)) ||
                    !MenuObservation.Visible(dominion.transform)) continue;
                var spheres = dominion.Spheres;
                if (spheres == null || spheres.Count > SphereLimit) return false;
                foreach (var candidate in spheres) if (ReferenceEquals(candidate, sphere)) matches++;
            }
            return matches == 1;
        }
    }
}
