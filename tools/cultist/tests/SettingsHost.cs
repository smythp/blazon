// Scene-specific host boundary for the production SettingObservation. These
// controls expose only the serialized references present in the real types.
using TMPro;
using UnityEngine;
using UnityEngine.UI;
using SecretHistories.UI;

public sealed class SliderSettingHost
{
    public readonly GameObject Root = new GameObject { name = "SliderSetting_UIScaling", Id = 101 };
    public readonly SliderSettingControl Control;
    public readonly TextMeshProUGUI Hint;
    public readonly Slider Slider;
    public readonly TextMeshProUGUI Value;
    public readonly Button Minus;

    public SliderSettingHost()
    {
        Control = Root.Add(new SliderSettingControl { Id = 101, SettingName = "UIScaling" });
        Hint = Child<TextMeshProUGUI>("Hint"); Hint.text = "<b>UI Scaling</b>";
        Slider = Child<Slider>("Slider");
        Value = Child<TextMeshProUGUI>("Value"); Value.text = "100%";
        Minus = Child<Button>("Minus");
        Control.Bind(Hint, Slider, Value);
    }

    private T Child<T>(string name) where T : Component, new()
    {
        var obj = new GameObject { name = name };
        obj.transform.parent = Root.transform;
        return obj.Add(new T());
    }
}

public sealed class KeybindSettingHost
{
    public readonly GameObject Root = new GameObject { name = "KeybindSetting_kbpause", Id = 202 };
    public readonly KeybindSettingControl Control;
    public readonly TextMeshProUGUI Label;
    public readonly TMP_InputField Input;
    public readonly TextMeshProUGUI Value;

    public KeybindSettingHost()
    {
        Control = Root.Add(new KeybindSettingControl { Id = 202, SettingName = "kbpause" });
        Label = Child<TextMeshProUGUI>("ActionLabel"); Label.text = "Pause / Unpause";
        Input = Child<TMP_InputField>("Input");
        Value = Child<TextMeshProUGUI>("Text"); Value.text = "<b>Space</b>";
        Input.textComponent = Value;
        Control.ActionLabel = Label;
        Control.keybindingInputField = Input;
    }

    private T Child<T>(string name) where T : Component, new()
    {
        var obj = new GameObject { name = name };
        obj.transform.parent = Root.transform;
        return obj.Add(new T());
    }
}

public sealed class SettingTabHost
{
    public readonly GameObject Root = new GameObject { name = "OptionsTab", Id = 303 };
    public readonly OptionsPanelTab Tab;
    public readonly Button Button;
    public readonly TMP_Text Label;
    public readonly Image Image;

    public SettingTabHost(bool selected)
    {
        Tab = Root.Add(new OptionsPanelTab { Id = 303 });
        Button = Root.Add(new Button());
        var labelObject = new GameObject { name = "TabText" }; labelObject.transform.parent = Root.transform;
        Label = labelObject.Add(new TMP_Text { text = "Sound" });
        var imageObject = new GameObject { name = "TabImage" }; imageObject.transform.parent = Root.transform;
        Image = imageObject.Add(new Image());
        float alpha = selected ? 1f : 0.5f;
        Label.color = new Color { r = 1, g = 1, b = 1, a = alpha };
        Image.color = new Color { r = 1, g = 1, b = 1, a = alpha };
        Tab.Bind("Sound", Image, Label);
    }
}

public sealed class UnsupportedSettingControl : AbstractSettingControl
{
    public override string SettingId { get { return "unsupported"; } }
    public override string TabId { get { return "Sight"; } }
}
