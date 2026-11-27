using UnityEngine;
using UnityEngine.UI;
using TMPro;
using SecretHistories.UI;
using SecretHistories.Entities;
using SecretHistories.Enums.UI;

public sealed class InterfaceHost
{
    public readonly SituationProbe.Host Work = new SituationProbe.Host();
    public readonly SliderSettingHost Setting = new SliderSettingHost();
    public readonly KeybindSettingHost Keybinding = new KeybindSettingHost();
    public readonly SettingTabHost Tab = new SettingTabHost(true);
    public readonly NotificationWindow Dialog;
    public readonly TextMeshProUGUI Title, Body, Extra, ButtonLabel;
    public readonly Button Button, Close;
    public readonly Button FooterButton, StackControl;
    public readonly TextMeshProUGUI FooterLabel, CounterValue;
    public readonly StatusBarElementCount Counter;
    public readonly Token Verb;
    public readonly SecretHistories.Entities.Situation ClosedSituation;
    public InterfaceHost()
    {
        var root = new GameObject(); Dialog = root.Add(new NotificationWindow());
        Title = Label(root, "Tutorial"); Body = Label(root, "Choose a card."); Extra = Label(root, "Drag it to Work.");
        Dialog.BindLabels(Title, Body, Extra);
        var button = new GameObject(); button.transform.parent = Work.Window.transform;
        Button = button.Add(new Button { Interactable = false });
        ButtonLabel = Label(button, "Start [S]");
        var footer = new GameObject(); FooterButton = footer.Add(new Button());
        FooterLabel = Label(footer, "Unpause\n<size=20px><alpha=#99><smallcaps>[Space]</smallcaps>");
        var stackControl = new GameObject(); var stackOwner = stackControl.Add(new StackButton());
        StackControl = stackControl.Add(new Button()); StackControl.onClick.Bind(stackOwner, "StackCards");
        var counter = new GameObject(); Counter = counter.Add(new StatusBarElementCount());
        CounterValue = Label(counter, "0"); var counterSpec = new StatusBarElementSpec();
        counterSpec.Ids.Add("health"); counterSpec.Ids.Add("fatigue");
        counterSpec.Format.Add("{value}"); counterSpec.Format.Add(" ({value})");
        counterSpec.Styles.Add("colour_red_0"); counterSpec.Styles.Add("hide_0");
        Counter.Bind(counterSpec, CounterValue);
        SetCounter(0, 0);
        var close = new GameObject(); close.transform.parent = Work.Window.transform;
        Close = close.Add(new Button()); Close.onClick.Bind(Work.Window, "CloseButtonClicked");
        var icon = new GameObject();
        ClosedSituation = new SecretHistories.Entities.Situation { IsOpen = false };
        Verb = icon.Add(new Token { PayloadValue = ClosedSituation,
            ManifestationValue = icon.Add(new SecretHistories.Manifestations.VerbManifestation()) });
    }
    public void SetCounter(int health, int fatigue)
    {
        var aspects = new SecretHistories.Core.AspectsDictionary { { "health", health }, { "fatigue", fatigue } };
        var context = new AspectsInContext(aspects);
        Counter.SetCount(context);
        Blazon.Cultist.CultistPlugin.CounterPostfix(Counter, context);
    }
    public void RebindCounterToFunds()
    {
        var spec = new StatusBarElementSpec();
        spec.Ids.Add("funds"); spec.Format.Add("{value}"); spec.Styles.Add("colour_red_0");
        Counter.Bind(spec, CounterValue);
        var context = new AspectsInContext(new SecretHistories.Core.AspectsDictionary { { "funds", 0 } });
        Counter.SetCount(context);
        Blazon.Cultist.CultistPlugin.CounterPostfix(Counter, context);
    }
    private static TextMeshProUGUI Label(GameObject parent, string text)
    {
        var obj = new GameObject(); obj.transform.parent = parent.transform;
        return obj.Add(new TextMeshProUGUI { text = text });
    }
}
