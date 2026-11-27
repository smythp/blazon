using System;
using System.Collections.Generic;
using Assets.Scripts.Application.Spheres;
using Blazon.Cultist;
using SecretHistories.Entities;
using SecretHistories.Manifestations;
using SecretHistories.UI;
using TMPro;
using UnityEngine;

public static class SituationProbe
{
    private static void Assert(bool value, string reason)
    { if (!value) throw new Exception("situation probe: " + reason); }

    public sealed class Host
    {
        public readonly SituationObservation Situations = new SituationObservation();
        public readonly SlotObservation Slots;
        public readonly Situation Situation = new Situation();
        public readonly SituationWindow Window;
        public readonly CanvasGroupFader WindowFader;
        public readonly SituationDominion Dominion;
        public readonly CanvasGroupFader DominionFader;
        public readonly NotesSphere Notes;
        public readonly Token Note;
        public readonly TextManifestation Manifestation;
        public readonly TextMeshProUGUI Title;
        public readonly TMP_Text Body;
        public readonly GameObject Background;
        public readonly ThresholdSphere Slot;
        public readonly TextMeshProUGUI SlotLabel;
        public readonly SecretHistories.UI.Situations.SituationCountdownDisplay Countdown;
        public readonly TextMeshProUGUI CountdownText;

        public Host()
        {
            Slots = new SlotObservation(Situations);
            var windowObject = new GameObject { name = "SituationWindow" };
            Window = windowObject.Add(new SituationWindow());
            WindowFader = windowObject.Add(new CanvasGroupFader { Alpha = 1f });

            var titleObject = new GameObject { name = "Title" };
            titleObject.transform.parent = windowObject.transform;
            Title = titleObject.Add(new TextMeshProUGUI { text = "<i>Work</i>" });

            var dominionObject = new GameObject { name = "Dominion" };
            dominionObject.transform.parent = windowObject.transform;
            Dominion = dominionObject.Add(new SituationDominion());
            DominionFader = dominionObject.Add(new CanvasGroupFader { Alpha = 1f });
            Dominion.BindFader(DominionFader);

            var countdownObject = new GameObject { name = "Countdown", activeInHierarchy = false };
            countdownObject.transform.parent = dominionObject.transform;
            Countdown = countdownObject.Add(new SecretHistories.UI.Situations.SituationCountdownDisplay());
            var countdownTextObject = new GameObject(); countdownTextObject.transform.parent = countdownObject.transform;
            CountdownText = countdownTextObject.Add(new TextMeshProUGUI { text = "10.0s" });
            Countdown.BindText(CountdownText);

            var notesObject = new GameObject { name = "Notes" };
            notesObject.transform.parent = dominionObject.transform;
            Notes = notesObject.Add(new NotesSphere());
            Dominion.SphereValues.Add(Notes);

            var manifestationObject = new GameObject { name = "SelectedTextManifestation" };
            manifestationObject.transform.parent = notesObject.transform;
            Manifestation = manifestationObject.Add(new TextManifestation());
            var bodyObject = new GameObject { name = "Text" };
            bodyObject.transform.parent = manifestationObject.transform;
            Body = bodyObject.Add(new TMP_Text { text = "Earn a living,<br>or practice the invisible arts. [Choose a card.]" });
            Manifestation.BindText(Body);
            Note = new GameObject { name = "SelectedNoteToken" }.Add(new Token {
                PayloadValue = Situation, ManifestationValue = Manifestation
            });
            Notes.Paged.Add(Note);

            var slotObject = new GameObject { name = "Threshold" };
            slotObject.transform.parent = dominionObject.transform;
            Slot = slotObject.Add(new ThresholdSphere { Empty = true });
            Dominion.SphereValues.Add(Slot);
            var slotLabelObject = new GameObject { name = "SlotLabel" };
            slotLabelObject.transform.parent = slotObject.transform;
            SlotLabel = slotLabelObject.Add(new TextMeshProUGUI { text = "<b>Passion</b>" });
            Slot.SlotLabel = SlotLabel;

            Background = new GameObject { name = "Background" };
            Background.transform.parent = windowObject.transform;
            Window.Bind(WindowFader, Title, new List<SituationDominion> { Dominion }, Situation);
            Assert(Window.InspectPrivate(), "stub bindings");
            Assert(Situations.Track(Window), "window tracked");
        }
    }

    public static void Run()
    {
        var host = new Host();
        var view = host.Situations.FromHit(host.Background);
        Assert(view != null, host.Situations.Outcome);
        Assert(view.Title == "Work", "displayed title cleaned");
        Assert(view.Body == "Earn a living, or practice the invisible arts. [Choose a card.]", "selected displayed body cleaned");
        Assert(ReferenceEquals(view.Situation, host.Situation) && ReferenceEquals(view.NoteToken, host.Note) &&
            ReferenceEquals(view.NoteManifestation, host.Manifestation), "observed identities retained");
        Assert(view.AnnouncementKey == "4:Work|63:Earn a living, or practice the invisible arts. [Choose a card.]", "stable narrative key");
        Assert(view.Countdown == "", "hidden countdown omitted");
        var narrative = view.AnnouncementKey;
        host.Countdown.gameObject.activeInHierarchy = true;
        view = host.Situations.FromHit(host.Background);
        Assert(view.Countdown == "10.0s" && view.AnnouncementKey == narrative, "displayed countdown with stable narration");
        var beforeTick = view.Fingerprint;
        host.CountdownText.text = "9.9s";
        view = host.Situations.FromHit(host.Background);
        Assert(view.Countdown == "9.9s" && view.Fingerprint != beforeTick && view.AnnouncementKey == narrative, "countdown updates evidence only");
        host.CountdownText.ThrowOnRead = true;
        host.Countdown.gameObject.activeInHierarchy = false;
        Assert(host.Situations.FromHit(host.Background).Countdown == "", "hidden countdown getter untouched");
        host.Countdown.gameObject.activeInHierarchy = true;
        host.DominionFader.SetFading(true);
        Assert(host.Situations.FromHit(host.Background) == null, "unsettled dominion getter untouched");
        host.DominionFader.SetFading(false);
        host.CountdownText.ThrowOnRead = false;
        var originalParent = host.CountdownText.transform.parent;
        host.CountdownText.transform.parent = new GameObject().transform;
        Assert(host.Situations.FromHit(host.Background).Countdown == "", "foreign text binding refused");
        host.CountdownText.transform.parent = originalParent;
        host.CountdownText.text = "<unknown>10s</unknown>";
        Assert(host.Situations.FromHit(host.Background).Countdown == "", "unsafe countdown markup omitted");
        host.CountdownText.text = "10.0s";
        host.Countdown.gameObject.Add(new SecretHistories.UI.Situations.SituationCountdownDisplay());
        Assert(host.Situations.FromHit(host.Background).Countdown == "", "ambiguous countdown refused");
        host.Countdown.gameObject.activeInHierarchy = false;

        Assert(host.Situations.FromHit(host.Body.gameObject) != null &&
            host.Situations.Outcome == "visible_selected_note", "selected manifestation admitted");
        var oldObject = new GameObject { name = "OldTextManifestation" };
        oldObject.transform.parent = host.Notes.transform;
        var old = oldObject.Add(new TextManifestation());
        Assert(host.Situations.FromHit(old.gameObject) == null && host.Situations.Outcome == "unselected_note",
            "unselected note cannot masquerade as body");

        var cardObject = new GameObject { name = "Card" };
        cardObject.transform.parent = host.Window.transform;
        cardObject.Add(new Token { PayloadValue = new ElementStack(), ManifestationValue = host.Manifestation });
        Assert(host.Situations.FromHit(cardObject) == null && host.Situations.Outcome == "card_target",
            "card is terminal and cannot fall through to window");

        var verbObject = new GameObject { name = "Verb" };
        var verbManifestation = verbObject.Add(new VerbManifestation());
        verbObject.Add(new Token { PayloadValue = host.Situation, ManifestationValue = verbManifestation });
        Assert(host.Situations.FromHit(verbObject) != null && host.Situations.Outcome == "visible_verb",
            "grounded verb payload resolves its open tracked window");
        verbObject.transform.GetComponents<Token>()[0].PayloadValue = new Situation { IsOpen = false };
        Assert(host.Situations.FromHit(verbObject) == null && host.Situations.Outcome == "verb_without_open_window",
            "different or closed verb cannot fall through");

        var slot = host.Slots.FromHit(host.SlotLabel.gameObject);
        Assert(slot != null && slot.Label == "Passion" && ReferenceEquals(slot.Owner.Window, host.Window),
            "empty slot label and owner");
        Assert(slot.Fingerprint.EndsWith("|slot:7:Passion"), "slot fingerprint");
        host.Slot.Empty = false;
        Assert(host.Slots.FromHit(host.SlotLabel.gameObject) == null && host.Slots.Outcome == "occupied_slot",
            "occupied slot is terminal");
        host.Slot.Empty = true;
        host.Slot.Hidden = true;
        Assert(host.Slots.FromHit(host.SlotLabel.gameObject) == null && host.Slots.Outcome == "slot_hidden",
            "hidden slot retired");
        host.Slot.Hidden = false;
        host.SlotLabel.text = "@heart|not displayed evidence@";
        Assert(host.Slots.FromHit(host.SlotLabel.gameObject) == null && host.Slots.Outcome == "slot_label_unresolved",
            "unsafe label refused whole");
        host.SlotLabel.text = "Passion";

        var foreignObject = new GameObject { name = "ForeignThreshold" };
        foreignObject.transform.parent = host.Window.transform;
        var foreign = foreignObject.Add(new ThresholdSphere());
        var foreignLabelObject = new GameObject(); foreignLabelObject.transform.parent = foreignObject.transform;
        foreign.SlotLabel = foreignLabelObject.Add(new TextMeshProUGUI { text = "Forge" });
        Assert(host.Slots.FromHit(foreignLabelObject) == null && host.Slots.Outcome == "unowned_slot",
            "unregistered sphere cannot claim window ownership");

        host.WindowFader.Alpha = 0f;
        Assert(host.Situations.FromHit(host.Background) == null, "hidden window retired");
        host.WindowFader.Alpha = 1f;
        host.WindowFader.SetFading(true);
        Assert(host.Situations.FromHit(host.Background) == null && host.Situations.Outcome == "window_hidden",
            "transitioning window retired");
        host.WindowFader.SetFading(false);
        host.Situation.IsOpen = false;
        Assert(host.Situations.FromHit(host.Background) == null && host.Situations.Outcome == "payload_closed_or_invalid",
            "closed payload retired before fade");
        host.Situation.IsOpen = true;
        host.Notes.CurrentIndex = 1;
        Assert(host.Situations.FromHit(host.Background) == null && host.Situations.Outcome == "note_index",
            "invalid selected note refused before GetVisibleToken");
        host.Notes.CurrentIndex = 0;

        var deep = host.Background.transform;
        for (int i = 0; i < SituationObservation.AncestorLimit + 1; ++i)
        {
            var child = new GameObject(); child.transform.parent = deep; deep = child.transform;
        }
        Assert(host.Situations.FromHit(deep.gameObject) == null && host.Situations.Outcome == "ancestor_limit",
            "top-hit ancestry is bounded with no lower fallback");

        for (int i = 0; i < 12; ++i)
        {
            var later = new Host();
            Assert(host.Situations.Track(later.Window), "later shown window " + i);
            Assert(host.Situations.FromHit(later.Body.gameObject) != null, "later window remains readable " + i);
            Assert(host.Situations.FromHit(host.Background) == null, "previous window no longer current");
            host.Situations.Forget(host.Window);
            Assert(host.Situations.FromHit(later.Body.gameObject) != null, "unrelated retirement preserves shown window");
        }

        Console.WriteLine("PASS: production Situation/empty-slot observers; selected displayed TMP, ownership, visibility, identity, bounded fresh-hit refusal; stubbed host boundary only");
    }
}
