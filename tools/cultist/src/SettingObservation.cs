using System;
using System.Reflection;
using SecretHistories.UI;
using TMPro;
using UnityEngine;
using UnityEngine.UI;

namespace Blazon.Cultist
{
    // Reads one real, visible setting control reached from the fresh top uGUI
    // hit. It never enumerates the panel, asks a strategy for configuration,
    // or invokes UpdateValue/a setting mutator.
    public sealed class SettingObservation
    {
        private const int AncestryLimit = 32;
        private static readonly FieldInfo sliderHint = RequiredField(
            typeof(SliderSettingControl), "SliderHint", typeof(TextMeshProUGUI));
        private static readonly FieldInfo sliderControl = RequiredField(
            typeof(SliderSettingControl), "Slider", typeof(Slider));
        private static readonly FieldInfo sliderValue = RequiredField(
            typeof(SliderSettingControl), "SliderValueLabel", typeof(TextMeshProUGUI));
        private static readonly FieldInfo tabText = RequiredField(
            typeof(OptionsPanelTab), "TabText", typeof(TMP_Text));
        private static readonly FieldInfo tabImage = RequiredField(
            typeof(OptionsPanelTab), "TabImage", typeof(Image));

        public sealed class View
        {
            public AbstractSettingControl Control;
            public Component Owner;
            public int InstanceId;
            public string Kind;
            public string SettingId;
            public string Label;
            public string Value;
            public bool Available;
            public bool Selected;
        }

        public string Outcome { get; private set; }

        // Public for the actual-assembly metadata probe. DeclaredOnly prevents
        // a similarly named inherited field from silently changing the source.
        public static FieldInfo RequiredField(Type owner, string name, Type type)
        {
            var field = owner.GetField(name, BindingFlags.Instance | BindingFlags.Public |
                BindingFlags.NonPublic | BindingFlags.DeclaredOnly);
            if (field == null || field.FieldType != type)
                throw new MissingFieldException(owner.FullName, name);
            return field;
        }

        private View Refuse(string reason)
        {
            Outcome = reason;
            return null;
        }

        private static bool Owned(Component component, Component owner)
        {
            if (component == null || owner == null) return false;
            Transform node = component.transform;
            for (int depth = 0; node != null && depth < AncestryLimit; ++depth, node = node.parent)
            {
                var controls = node.GetComponents<AbstractSettingControl>();
                if (controls.Length > 1) return false;
                if (controls.Length == 1 && !ReferenceEquals(controls[0], owner)) return false;
                var tabs = node.GetComponents<OptionsPanelTab>();
                if (tabs.Length > 1) return false;
                if (tabs.Length == 1 && !ReferenceEquals(tabs[0], owner)) return false;
                if (node == owner.transform) return true;
            }
            return false;
        }

        private static bool TryVisibleText(TMP_Text field, Component owner, out string text)
        {
            text = "";
            // All owner, fader and label checks precede the TMP text getter.
            return Owned(field, owner) && field.isActiveAndEnabled && field.alpha > 0f &&
                MenuObservation.Visible(field.transform) && CardText.TryClean(field.text, out text) &&
                !String.IsNullOrEmpty(text);
        }

        private View ObserveSlider(SliderSettingControl control)
        {
            var hint = (TextMeshProUGUI)sliderHint.GetValue(control);
            var slider = (Slider)sliderControl.GetValue(control);
            var value = (TextMeshProUGUI)sliderValue.GetValue(control);
            string label, displayed;
            if (!TryVisibleText(hint, control, out label)) return Refuse("slider_label");
            if (!TryVisibleText(value, control, out displayed)) return Refuse("slider_value");
            if (!Owned(slider, control) || !MenuObservation.Visible(slider.transform))
                return Refuse("slider_binding");
            string id = control.SettingId;
            if (String.IsNullOrEmpty(id) || id.Length > CultistAdapter.TextLimit)
                return Refuse("slider_identity");
            Outcome = "slider " + id;
            return new View {
                Control = control, Owner = control, InstanceId = control.GetInstanceID(), Kind = "slider",
                SettingId = id, Label = label, Value = displayed,
                Available = slider.isActiveAndEnabled && slider.IsInteractable()
            };
        }

        private View ObserveKeybind(KeybindSettingControl control)
        {
            var labelField = control.ActionLabel;
            var input = control.keybindingInputField;
            string label, displayed;
            if (!TryVisibleText(labelField, control, out label)) return Refuse("keybind_label");
            if (!Owned(input, control) || !input.isActiveAndEnabled ||
                !MenuObservation.Visible(input.transform)) return Refuse("keybind_input");
            // TMP_InputField declares the rendered text component. Reading this
            // field captures the visible binding, not ControlsController state.
            var valueField = input.textComponent;
            if (ReferenceEquals(valueField, labelField) ||
                !TryVisibleText(valueField, control, out displayed)) return Refuse("keybind_value");
            string id = control.SettingId;
            if (String.IsNullOrEmpty(id) || id.Length > CultistAdapter.TextLimit)
                return Refuse("keybind_identity");
            Outcome = "keybinding " + id;
            return new View {
                Control = control, Owner = control, InstanceId = control.GetInstanceID(), Kind = "keybinding",
                SettingId = id, Label = label, Value = displayed,
                Available = input.IsInteractable()
            };
        }

        private View ObserveTab(OptionsPanelTab tab)
        {
            var labelField = (TMP_Text)tabText.GetValue(tab);
            var image = (Image)tabImage.GetValue(tab);
            string label;
            if (!TryVisibleText(labelField, tab, out label) || !(labelField.color.a > 0f))
                return Refuse("tab_label");
            if (!Owned(image, tab) || !image.isActiveAndEnabled || !(image.color.a > 0f) ||
                !MenuObservation.Visible(image.transform)) return Refuse("tab_image");
            var buttons = tab.transform.GetComponents<Button>();
            if (buttons.Length != 1 || !Owned(buttons[0], tab) || !MenuObservation.Visible(buttons[0].transform))
                return Refuse("tab_button");
            float textAlpha = labelField.color.a, imageAlpha = image.color.a;
            bool selected = textAlpha >= 0.99f && imageAlpha >= 0.99f;
            bool inactive = textAlpha < 0.99f && imageAlpha < 0.99f &&
                Math.Abs(textAlpha - imageAlpha) < 0.01f;
            if (!selected && !inactive) return Refuse("tab_state");
            string id = tab.TabId;
            if (String.IsNullOrEmpty(id) || id.Length > CultistAdapter.TextLimit)
                return Refuse("tab_identity");
            Outcome = "tab " + id;
            return new View {
                Owner = tab, InstanceId = tab.GetInstanceID(), Kind = "tab", SettingId = id,
                Label = label, Value = "", Selected = selected,
                Available = buttons[0].isActiveAndEnabled && buttons[0].IsInteractable()
            };
        }

        public View FromHit(GameObject top)
        {
            if (top == null || !top.activeInHierarchy || !MenuObservation.Visible(top.transform))
                return Refuse("top_hidden_or_missing");
            AbstractSettingControl owner = null;
            Transform node = top.transform;
            int depth = 0;
            for (; node != null && depth < AncestryLimit; ++depth, node = node.parent)
            {
                var controls = node.GetComponents<AbstractSettingControl>();
                var tabs = node.GetComponents<OptionsPanelTab>();
                if (controls.Length > 1) return Refuse("ambiguous_control");
                if (tabs.Length > 1 || (controls.Length == 1 && tabs.Length == 1))
                    return Refuse("ambiguous_control");
                if (controls.Length == 1) { owner = controls[0]; break; }
                if (tabs.Length == 1)
                {
                    var tab = tabs[0];
                    if (!tab.isActiveAndEnabled || !MenuObservation.Visible(tab.transform))
                        return Refuse("control_hidden");
                    return ObserveTab(tab);
                }
            }
            if (owner == null)
                return Refuse(node == null ? "not_setting" : "ancestry_limit");
            if (!owner.isActiveAndEnabled || !MenuObservation.Visible(owner.transform))
                return Refuse("control_hidden");
            if (owner.GetType() == typeof(SliderSettingControl))
                return ObserveSlider((SliderSettingControl)owner);
            if (owner.GetType() == typeof(KeybindSettingControl))
                return ObserveKeybind((KeybindSettingControl)owner);
            return Refuse("unsupported_control");
        }
    }
}
