using System;
using Blazon.Cultist;
using UnityEngine;
using UnityEngine.UI;
using TMPro;
using SecretHistories.UI;
using SecretHistories.Assets.Scripts.Application.UI;
using SecretHistories.Entities;
using SecretHistories.Enums.UI;
class InterfaceProbe
{
    static void Check(bool value, string why) { if (!value) throw new Exception(why); }
    static TextMeshProUGUI Label(GameObject parent, string text)
    {
        var child = new GameObject(); child.transform.parent = parent.transform;
        return child.Add(new TextMeshProUGUI { text = text });
    }
    static StatusBarElementSpec CounterSpec(string first, string second = null)
    {
        var spec = new StatusBarElementSpec();
        spec.Ids.Add(first); spec.Format.Add("{value}"); spec.Styles.Add("colour_red_0");
        if (second != null)
        {
            spec.Ids.Add(second); spec.Format.Add(" ({value})"); spec.Styles.Add("hide_0");
        }
        return spec;
    }
    static AspectsInContext Counts(string first, int firstValue, string second = null, int secondValue = 0)
    {
        var aspects = new SecretHistories.Core.AspectsDictionary { { first, firstValue } };
        if (second != null) aspects.Add(second, secondValue);
        return new AspectsInContext(aspects);
    }
    static void Main()
    {
        // The shipped ending controller and labels are sibling scene roots,
        // not descendants. Exact field bindings plus the loaded scene provide
        // ownership; the black overlay alpha provides fade readiness.
        var endingRoot = new GameObject(); var endingController = endingRoot.Add(new GameOverScreenController());
        var endingPanel = new GameObject();
        var endingTitle = Label(endingPanel, "NO MORE");
        var endingBody = Label(endingPanel, "Despair devours thought.");
        var endingPaper = new GameObject(); endingPaper.transform.parent = endingPanel.transform;
        endingPaper.Add(new Image());
        var endingOverlay = new GameObject().Add(new Image());
        endingController.header = endingTitle; endingController.flavor = endingBody;
        endingController.blackOverlay = endingOverlay;
        var endings = new EndingObservation(); endings.Track(endingController);
        endingOverlay.canvasRenderer.Alpha = 1f; endingTitle.ThrowOnRead = endingBody.ThrowOnRead = true;
        Check(endings.Observe() == null, "ending fade refuses before reading retained labels");
        endingTitle.ThrowOnRead = endingBody.ThrowOnRead = false; endingOverlay.canvasRenderer.Alpha = 0f;
        var endingView = endings.Observe();
        Check(endingView != null && endingView.Title == "NO MORE" && endingView.Body == "Despair devours thought.",
            "settled sibling-root ending fields are cleaned and admitted");
        endingOverlay.canvasRenderer.Alpha = Single.NaN;
        Check(endings.Observe() == null, "nonfinite overlay alpha is never treated as settled");
        endingOverlay.canvasRenderer.Alpha = 0f;
        Check(endings.OwnsHit(endingBody.gameObject, endingView) && endings.OwnsHit(endingPaper, endingView) &&
            !endings.OwnsHit(endingOverlay.gameObject, endingView) && !endings.OwnsHit(new GameObject(), endingView),
            "bound labels and their shared paper panel own hits; unrelated overlays do not");
        EndingObservation.View announced;
        Check(endings.TakeAnnouncement(out announced) && announced.Title == "NO MORE" &&
            !endings.TakeAnnouncement(out announced), "one announcement per tracked controller");
        endingTitle.gameObject.activeInHierarchy = false; endingTitle.ThrowOnRead = true;
        Check(endings.Observe() == null, "hidden ending title never reads stale text");
        endingTitle.gameObject.activeInHierarchy = true; endingTitle.ThrowOnRead = false;
        endingBody.gameObject.SceneHandle = 2; endingBody.ThrowOnRead = true;
        Check(endings.Observe() == null, "foreign-scene ending label is rejected before text access");
        endingBody.ThrowOnRead = false; endingBody.gameObject.SceneHandle = 0;
        endings.Clear();
        Check(!endings.BlocksBackground && endings.Observe() == null, "ending reset removes obstruction and pending state");

        var panel = new GameObject(); var window = panel.Add(new NotificationWindow());
        var heading = Label(panel, "Where were we?"); var body = Label(panel, "<i>We have loaded the game.</i>"); var extra = Label(panel, "");
        window.BindLabels(heading, body, extra);
        var visible = TextWindowObservation.Observe(window);
        Check(visible.Title == "Where were we?" && visible.Body == "We have loaded the game.", "observed cleaned displayed notification");
        Check(TextWindowObservation.FromHit(body.gameObject) == window, "child hit belongs to notification");
        panel.activeInHierarchy = false; heading.ThrowOnRead = body.ThrowOnRead = true;
        Check(TextWindowObservation.Observe(window) == null, "hidden notification never reads retained labels");
        panel.activeInHierarchy = true; window.SetBusy(true);
        Check(TextWindowObservation.Observe(window) == null, "animating notification never reads text");
        window.SetBusy(false); heading.ThrowOnRead = body.ThrowOnRead = false;
        extra.gameObject.activeInHierarchy = false; extra.ThrowOnRead = true;
        Check(TextWindowObservation.Observe(window).Additional == null, "hidden additional text omitted without getter");
        body.text = "<unknown>bad</unknown>";
        Check(TextWindowObservation.Observe(window) == null, "unknown markup refuses notification");
        body.text = "We have loaded the game.";
        heading.transform.parent = new GameObject().transform;
        Check(TextWindowObservation.Observe(window) == null, "foreign label binding refuses notification");
        var detailsRoot = new GameObject(); var details = detailsRoot.Add(new SlotDetailsWindow());
        var slotHeading = Label(detailsRoot, "Slot: Work"); var slotBody = Label(detailsRoot, "Something I can do.");
        details.BindLabels(slotHeading, slotBody);
        Check(TextWindowObservation.FromHit(slotBody.gameObject) == details && TextWindowObservation.Observe(details).Body == "Something I can do.", "selected details window shares the actual base fields");
        details.SetBusy(true); slotBody.ThrowOnRead = true;
        Check(TextWindowObservation.Observe(details) == null, "details transition never reads old text");
        var control = new GameObject(); var button = control.Add(new Button()); var label = Label(control, "<b>Start</b>");
        Check(ButtonObservation.Observe(label.gameObject).Label == "Start", "button owns cleaned descendant label");
        button.Interactable = false;
        Check(!ButtonObservation.Observe(label.gameObject).Available, "disabled visible control is unavailable");
        var nested = new GameObject(); nested.transform.parent = control.transform; nested.Add(new Selectable());
        var secret = Label(nested, "not button text"); secret.ThrowOnRead = true;
        Check(ButtonObservation.Observe(control).Label == "Start", "nested input control text excluded");
        label.gameObject.activeInHierarchy = false; label.ThrowOnRead = true;
        Check(ButtonObservation.Observe(control) == null, "hidden-only labels cannot name button");
        var hint = control.Add(new HasHintPanel { UI_LOC = "START", Hint = "stale language" });
        LanguageManager.Labels["START"] = "Start working";
        Check(ButtonObservation.Observe(control).Label == "Start working", "icon uses actual bound localized hint");
        Check(HintObservation.Observe(control).Text == "Start working", "standalone tooltip owner is readable");
        hint.enabled = false;
        Check(ButtonObservation.Observe(control) == null, "disabled hint does not name button");
        control.Add(new CanvasGroup { alpha = 0 });
        Check(ButtonObservation.Observe(control) == null, "transparent ancestor refuses button");
        var footer = new GameObject(); footer.Add(new Button());
        var pauseLabel = Label(footer, "Unpause\n<size=20px><alpha=#99><smallcaps>[Space]</smallcaps>");
        Check(ButtonObservation.Observe(pauseLabel.gameObject).Label == "Unpause [Space]",
            "tabletop localized alpha markup is accepted by canonical button observation");
        var stackObject = new GameObject(); var stack = stackObject.Add(new StackButton());
        var stackButton = stackObject.Add(new Button()); stackButton.onClick.Bind(stack, "StackCards");
        var tabletop = new TabletopObservation(); var stackView = tabletop.Observe(stackObject);
        Check(stackView != null && stackView.Kind == "stack" && stackView.Owner == stackButton && stackView.Available,
            "icon-only stack action requires exact serialized action ownership");
        stackButton.onClick.Methods[0] = "NotStackCards";
        Check(tabletop.Observe(stackObject) == null && tabletop.Outcome == "stack_action_binding",
            "unproven icon action is terminal");
        var counterObject = new GameObject(); var counter = counterObject.Add(new StatusBarElementCount());
        var countLabel = Label(counterObject, "unproduced");
        var spec = CounterSpec("health", "fatigue"); counter.Bind(spec, countLabel);
        Check(tabletop.Observe(countLabel.gameObject) == null && tabletop.Outcome == "counter_evidence_missing",
            "status counter refuses when the native producer has not run since hooks installed");
        var zero = Counts("health", 0, "fatigue", 0); counter.SetCount(zero); tabletop.RecordCount(counter, zero);
        var counterView = tabletop.Observe(countLabel.gameObject);
        Check(counterView != null && counterView.Kind == "counter" && counterView.Owner == counter &&
            counterView.MainLabel == "Health" && counterView.MainValue == 0 && !counterView.HasSecondary,
            "shipped Health/Fatigue counter speaks main zero and suppresses hidden secondary zero");
        var tired = Counts("health", 1, "fatigue", 2); counter.SetCount(tired); tabletop.RecordCount(counter, tired);
        counterView = tabletop.Observe(countLabel.gameObject);
        Check(counterView.MainLabel == "Health" && counterView.MainValue == 1 && counterView.HasSecondary &&
            counterView.SecondaryLabel == "Fatigue" && counterView.SecondaryValue == 2,
            "displayed paired value retains its own localized Element label and typed count");
        countLabel.text = "stale";
        Check(tabletop.Observe(countLabel.gameObject) == null && tabletop.Outcome == "counter_evidence_stale",
            "display changed after producer evidence refuses rather than publishing stale typed values");
        countLabel.text = "9 (2)"; tabletop.RecordCount(counter, tired);
        Check(tabletop.Observe(countLabel.gameObject) == null && tabletop.Outcome == "counter_value_mismatch",
            "producer evidence whose displayed value contradicts its typed value refuses");
        countLabel.text = "1"; tabletop.RecordCount(counter, tired);
        Check(tabletop.Observe(countLabel.gameObject) == null && tabletop.Outcome == "counter_value_mismatch",
            "a nonzero secondary hidden by a special case is not falsely voiced");
        foreach (var shipped in new[] {
            new[] { "passion", "exhausted.passion", "Passion", "Exhausted Passion" },
            new[] { "reason", "concentration", "Reason", "Concentration" }
        })
        {
            var pairObject = new GameObject(); var pair = pairObject.Add(new StatusBarElementCount());
            var pairLabel = Label(pairObject, ""); var pairSpec = CounterSpec(shipped[0], shipped[1]); pair.Bind(pairSpec, pairLabel);
            var values = Counts(shipped[0], 0, shipped[1], 1); pair.SetCount(values); tabletop.RecordCount(pair, values);
            var pairView = tabletop.Observe(pairLabel.gameObject);
            Check(pairView != null && pairView.MainLabel == shipped[2] && pairView.SecondaryLabel == shipped[3] &&
                pairView.MainValue == 0 && pairView.SecondaryValue == 1 && pairView.HasSecondary,
                "real shipped paired legacy spec is observed with distinct labels");
        }
        var fundsObject = new GameObject(); var funds = fundsObject.Add(new StatusBarElementCount());
        var fundsLabel = Label(fundsObject, ""); var fundsSpec = CounterSpec("funds"); funds.Bind(fundsSpec, fundsLabel);
        var noFunds = Counts("funds", 0); funds.SetCount(noFunds); tabletop.RecordCount(funds, noFunds);
        var fundsView = tabletop.Observe(fundsLabel.gameObject);
        Check(fundsView != null && fundsView.MainLabel == "Funds" && fundsView.MainValue == 0 && !fundsView.HasSecondary,
            "real shipped single Funds spec speaks zero without a secondary");
        var unsupportedObject = new GameObject(); var unsupported = unsupportedObject.Add(new StatusBarElementCount());
        var unsupportedLabel = Label(unsupportedObject, "0"); var unsupportedSpec = CounterSpec("health", "fatigue");
        unsupportedSpec.Format[1] = " / {value}"; unsupported.Bind(unsupportedSpec, unsupportedLabel);
        var unsupportedValues = Counts("health", 0, "fatigue", 0); unsupported.SetCount(unsupportedValues);
        tabletop.RecordCount(unsupported, unsupportedValues);
        Check(tabletop.Observe(unsupportedLabel.gameObject) == null && tabletop.Outcome == "counter_spec",
            "unshipped composite format remains explicitly unsupported");
        counterObject.activeInHierarchy = false; countLabel.ThrowOnRead = true;
        Check(tabletop.Observe(countLabel.gameObject) == null, "hidden status counter never reads value");
        Console.WriteLine("PASS: production ending/notification/button/tabletop observation, fade readiness, scene ownership, alpha markup, exact stack action, shipped single/pair counters, producer evidence, visible text ownership, animation, hidden getter traps, nested controls, unavailable state and localized icon hint");
    }
}
