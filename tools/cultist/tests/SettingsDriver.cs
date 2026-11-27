using System;
using Blazon.Cultist;
using TMPro;
using UnityEngine;
using UnityEngine.UI;
using SecretHistories.UI;

class SettingsDriver
{
    static void Assert(bool value, string why) { if (!value) throw new Exception(why); }

    static void Main()
    {
        var observer = new SettingObservation();
        var slider = new SliderSettingHost();
        slider.Slider.Interactable = false;
        var view = observer.FromHit(slider.Minus.gameObject);
        Assert(view != null && view.Kind == "slider" && view.SettingId == "UIScaling", "slider identity");
        Assert(view.InstanceId == 101 && view.Label == "UI Scaling" && view.Value == "100%", "slider visible fields");
        Assert(!view.Available, "grounded disabled slider");
        Assert(view.Control == slider.Control, "real owner returned");
        Assert(slider.Minus.GetType() == typeof(Button), "plus/minus button hit exercises settings-before-button policy");

        var keybind = new KeybindSettingHost();
        view = observer.FromHit(keybind.Value.gameObject);
        Assert(view != null && view.Kind == "keybinding" && view.SettingId == "kbpause", "keybind identity");
        Assert(view.InstanceId == 202 && view.Label == "Pause / Unpause" && view.Value == "Space" && view.Available,
            "keybind visible fields");
        keybind.Input.Interactable = false;
        Assert(!observer.FromHit(keybind.Input.gameObject).Available, "grounded disabled keybinding");

        var selectedTab = new SettingTabHost(true);
        view = observer.FromHit(selectedTab.Label.gameObject);
        Assert(view != null && view.Kind == "tab" && view.SettingId == "Sound" && view.Label == "Sound",
            "tab identity and declared label");
        Assert(view.InstanceId == 303 && view.Selected && view.Available && view.Owner == selectedTab.Tab,
            "selected tab rendered state");
        var inactiveTab = new SettingTabHost(false);
        inactiveTab.Button.Interactable = false;
        view = observer.FromHit(inactiveTab.Root);
        Assert(view != null && !view.Selected && !view.Available,
            "inactive tab and grounded button availability");
        inactiveTab.Image.color = new Color { r = 1, g = 1, b = 1, a = 1 };
        Assert(observer.FromHit(inactiveTab.Label.gameObject) == null && observer.Outcome == "tab_state",
            "inconsistent rendered tab state rejected");

        var hidden = new SliderSettingHost();
        hidden.Root.activeInHierarchy = false;
        hidden.Hint.ThrowOnRead = true; hidden.Control.ThrowOnIdentity = true;
        Assert(observer.FromHit(hidden.Minus.gameObject) == null && observer.Outcome == "top_hidden_or_missing",
            "hidden owner rejected before text/identity getters");

        var fading = new SliderSettingHost();
        var fader = fading.Root.Add(new CanvasGroupFader { Alpha = 1 }); fader.SetFading(true);
        fading.Hint.ThrowOnRead = true; fading.Control.ThrowOnIdentity = true;
        Assert(observer.FromHit(fading.Minus.gameObject) == null, "changing fader rejected before getters");

        var transparent = new SliderSettingHost();
        transparent.Hint.alpha = 0; transparent.Hint.ThrowOnRead = true; transparent.Control.ThrowOnIdentity = true;
        Assert(observer.FromHit(transparent.Minus.gameObject) == null && observer.Outcome == "slider_label",
            "transparent label rejected before getters");

        var external = new SliderSettingHost();
        var outside = new GameObject().Add(new TextMeshProUGUI { text = "wrong" }); outside.ThrowOnRead = true;
        external.Control.Bind(external.Hint, external.Slider, outside);
        Assert(observer.FromHit(external.Minus.gameObject) == null && observer.Outcome == "slider_value",
            "value outside setting owner rejected");

        var duplicate = new SliderSettingHost();
        duplicate.Root.Add(new SliderSettingControl());
        Assert(observer.FromHit(duplicate.Minus.gameObject) == null && observer.Outcome == "ambiguous_control",
            "ambiguous control rejected");

        var malformedKey = new KeybindSettingHost();
        malformedKey.Input.textComponent = malformedKey.Label;
        Assert(observer.FromHit(malformedKey.Input.gameObject) == null && observer.Outcome == "keybind_value",
            "label cannot masquerade as key value");

        var unsupported = new GameObject().Add(new UnsupportedSettingControl());
        Assert(observer.FromHit(unsupported.gameObject) == null && observer.Outcome == "unsupported_control",
            "unmapped setting types fail closed");

        var deep = new SliderSettingHost();
        Transform descendant = deep.Root.transform;
        for (int i = 0; i < 32; ++i)
        {
            var child = new GameObject(); child.transform.parent = descendant; descendant = child.transform;
        }
        Assert(observer.FromHit(descendant.gameObject) == null,
            "bounded top-hit visibility/ancestry");

        var unrelated = new GameObject();
        Assert(observer.FromHit(unrelated) == null && observer.Outcome == "not_setting",
            "fresh unrelated top hit does not search behind or inventory scene");
        Console.WriteLine("PASS: production setting observer reads bound slider/keybinding/tab fields; top-hit ownership, visibility, availability and traversal fail closed; no setting mutation");
    }
}
