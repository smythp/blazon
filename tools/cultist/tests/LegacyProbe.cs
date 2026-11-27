using System;
using Blazon.Cultist;
using SecretHistories.Entities;

class LegacyProbe
{
    static void Check(bool value, string why) { if (!value) throw new Exception(why); }
    static void Main()
    {
        var host = new LegacyHost();
        var observer = new LegacyObservation();
        observer.Track(host.Controller);
        host.Overlay.canvasRenderer.Alpha = 1;
        host.Title.ThrowOnRead = host.Description.ThrowOnRead = host.StartLabel.ThrowOnRead = true;
        Check(observer.Observe(host.Icons[0].gameObject) == null && observer.Outcome == "legacy_screen_fading" &&
            !observer.AllowsHit(host.StartLabel.gameObject), "initial black fade blocks choices and generic buttons before text reads");
        host.Overlay.canvasRenderer.Alpha = 0;
        host.Title.ThrowOnRead = host.Description.ThrowOnRead = host.StartLabel.ThrowOnRead = false;
        host.Icons[0].gameObject.SceneHandle = 99;
        Check(observer.Observe(host.Icons[0].gameObject) == null && !observer.AllowsHit(host.Icons[0].gameObject),
            "controller bindings and hits must share its loaded scene");
        host.Icons[0].gameObject.SceneHandle = 0;
        var initial = observer.Observe(host.Icons[0].gameObject);
        Check(initial != null && initial.Kind == "choice" && initial.Label == "Physician" &&
            initial.Position == 1 && initial.Count == 3 && !initial.Selected && initial.Available,
            "initial checked Toggle is not a selected legacy while selectedLegacy is -1");
        Check(observer.Observe(host.PanelBackground.gameObject) == null && observer.Outcome == "legacy_foreign_or_hidden_hit",
            "initial blank hidden panel is not exposed");

        host.Settle(1);
        var choice = observer.Observe(host.Icons[1].gameObject);
        Check(choice.Selected && choice.Label == "Detective" && choice.Position == 2,
            "choice label, position and selected state come from index-bound game state");
        host.Choices[1].Interactable = false;
        Check(!observer.Observe(host.Icons[1].gameObject).Available, "Toggle availability is retained");
        host.Choices[1].Interactable = true;
        var description = observer.Observe(host.PanelBackground.gameObject);
        Check(description.Kind == "description" && description.Label == "Detective" &&
            description.Description.StartsWith("I am an Inspector") && description.Reason == "Available because of your ending.",
            "settled selected description uses verified displayed bindings");
        var preview = observer.Observe(host.Previews[0].gameObject);
        Check(preview.Kind == "preview" && preview.Label == "Reason" && preview.Quantity == 1,
            "starter preview uses ElementStackSimple element and producer quantity");

        host.FadeTo(2);
        host.Title.ThrowOnRead = host.Description.ThrowOnRead = true;
        Check(observer.Observe(host.Previews[0].gameObject) == null && observer.Outcome == "legacy_foreign_or_hidden_hit",
            "changing selection never reads a hidden or fading panel");
        host.Settle(2);
        host.Description.text = "stale description";
        Check(observer.Observe(host.PanelBackground.gameObject) == null && observer.Outcome == "legacy_panel_unsettled",
            "stale selected description refuses");
        host.Settle(2);
        var foreign = host.ForeignPreview();
        Check(observer.Observe(foreign.gameObject) == null && observer.Outcome == "legacy_preview_foreign_or_hidden",
            "foreign ElementStackSimple cannot become a preview");

        var hidden = Watchman.Get<Compendium>().GetEntityById<Element>("passion");
        host.Settle(2);
        hidden.IsHidden = true; hidden.ThrowOnLabelRead = true;
        Check(observer.Observe(host.Previews[0].gameObject) == null && observer.Outcome == "legacy_preview_payload",
            "hidden preview refuses before its label getter");
        hidden.IsHidden = false; hidden.ThrowOnLabelRead = false;

        host.TrapHiddenPanel();
        Check(observer.Observe(host.PanelBackground.gameObject) == null && observer.Outcome == "legacy_foreign_or_hidden_hit",
            "hidden selected panel refuses before retained text getters");
        observer.Forget();
        Check(observer.Observe(host.Icons[0].gameObject) == null && observer.Outcome == "not_legacy",
            "reset drops the retained controller");
        observer.Track(host.Controller);
        host.Controller.gameObject.SceneLoaded = false;
        Check(observer.Observe(host.Icons[0].gameObject) == null && observer.Outcome == "not_legacy" && observer.Controller == null,
            "unloaded controller is retired");
        Console.WriteLine("PASS: bounded legacy choices, initial blank state, settled description/previews, producer counts, fade/stale/foreign/hidden refusal and reset");
    }
}
