using System;
using System.Collections.Generic;
using System.Globalization;
using System.Reflection;
using SecretHistories.Entities;
using SecretHistories.UI;
using TMPro;
using UnityEngine;
using UnityEngine.UI;

namespace Blazon.Cultist
{
    // One post-ending legacy controller registered by its Start hook. All
    // observations remain under that controller's declared arrays and selected
    // panel; there is no scene scan, object-name inference or input mutation.
    public sealed class LegacyObservation
    {
        public const int ChoiceLimit = 16;
        public const int PreviewLimit = 32;
        private static readonly FieldInfo selected = RequiredControllerField("selectedLegacy", typeof(int));
        private static readonly FieldInfo interactive = RequiredControllerField("canInteract", typeof(bool));
        private static readonly FieldInfo available = RequiredControllerField("AvailableLegaciesForEnding", typeof(List<Legacy>));
        private static readonly FieldInfo fading = MenuObservation.RequiredField(typeof(CanvasGroupFader), "_changeCoroutine", typeof(Coroutine));
        private static readonly FieldInfo previewElement = MenuObservation.RequiredField(typeof(ElementStackSimple), "_element", typeof(Element));
        private static readonly FieldInfo previewQuantity = MenuObservation.RequiredField(typeof(ElementStackSimple), "_quantity", typeof(int));
        private static readonly FieldInfo previewArtwork = MenuObservation.RequiredField(typeof(ElementStackSimple), "artwork", typeof(Image));
        private static readonly FieldInfo previewText = MenuObservation.RequiredField(typeof(ElementStackSimple), "text", typeof(TextMeshProUGUI));
        private static readonly FieldInfo previewBadge = MenuObservation.RequiredField(typeof(ElementStackSimple), "stackBadge", typeof(GameObject));
        private static readonly FieldInfo previewCount = MenuObservation.RequiredField(typeof(ElementStackSimple), "stackCountText", typeof(TextMeshProUGUI));

        public NewGameScreenController Controller { get; private set; }
        public string Outcome { get; private set; }

        public sealed class View
        {
            public object Owner;
            public string Kind;
            public string Label;
            public string Description;
            public string Reason;
            public int Position;
            public int Count;
            public int Quantity;
            public bool Selected;
            public bool Available;
        }

        public static FieldInfo RequiredControllerField(string name, Type type)
        {
            return MenuObservation.RequiredField(typeof(NewGameScreenController), name, type);
        }

        public void Track(NewGameScreenController value)
        {
            if (!ReferenceEquals(Controller, value)) Controller = value;
        }

        public void Forget()
        {
            Controller = null;
        }

        private View Refuse(string reason)
        {
            Outcome = reason;
            return null;
        }

        private static bool TryClean(string source, out string value)
        {
            return CardText.TryClean(source, out value) && !String.IsNullOrEmpty(value);
        }

        private static bool TryVisibleText(TMP_Text label, Transform owner, bool required, out string value)
        {
            value = null;
            if (label == null || !MenuObservation.Within(label.transform, owner)) return false;
            if (!label.isActiveAndEnabled || !MenuObservation.Visible(label.transform) || !(label.alpha > 0f))
                return !required;
            if (!CardText.TryClean(label.text, out value)) return false;
            return !required || !String.IsNullOrEmpty(value);
        }

        private static bool PanelSettled(NewGameScreenController controller)
        {
            var fader = controller.canvasFader;
            return fader != null && fader.isActiveAndEnabled && MenuObservation.Visible(fader.transform) &&
                fader.IsFullyVisible() && !fader.IsAppearing() && fading.GetValue(fader) == null;
        }

        private static bool SameLoadedScene(NewGameScreenController owner, Component value)
        {
            return value != null && value.gameObject.scene.isLoaded &&
                value.gameObject.scene.handle == owner.gameObject.scene.handle;
        }

        private static bool ScreenVisible(NewGameScreenController controller)
        {
            var overlay = controller.fadeOverlay;
            if (!SameLoadedScene(controller, overlay) || !overlay.isActiveAndEnabled ||
                overlay.canvasRenderer == null) return false;
            float alpha = overlay.canvasRenderer.GetAlpha();
            return alpha >= 0f && alpha <= 0.001f;
        }

        // Start enables interaction before the initial black fade finishes.
        // This also guards ordinary buttons, which route before legacy content.
        public bool AllowsHit(GameObject hit)
        {
            var controller = Controller;
            if (controller == null || !controller.isActiveAndEnabled ||
                !controller.gameObject.scene.isLoaded || !MenuObservation.Visible(controller.transform))
            { Forget(); return true; }
            return ScreenVisible(controller) && hit != null &&
                SameLoadedScene(controller, hit.transform) && MenuObservation.Visible(hit.transform);
        }

        private bool TryController(out NewGameScreenController controller, out List<Legacy> choices, out int selectedIndex)
        {
            controller = Controller;
            choices = null;
            selectedIndex = -1;
            if (controller == null)
            {
                Controller = null;
                Outcome = "not_legacy";
                return false;
            }
            if (!controller.isActiveAndEnabled || !controller.gameObject.scene.isLoaded || !MenuObservation.Visible(controller.transform))
            {
                Controller = null;
                Outcome = "not_legacy";
                return false;
            }
            if (!ScreenVisible(controller)) { Outcome = "legacy_screen_fading"; return false; }
            if (!(bool)interactive.GetValue(controller)) { Outcome = "legacy_not_ready"; return false; }
            choices = (List<Legacy>)available.GetValue(controller);
            var toggles = controller.legacyButtons;
            var artwork = controller.legacyArtwork;
            if (choices == null || choices.Count == 0 || choices.Count > ChoiceLimit || toggles == null || artwork == null ||
                toggles.Length < choices.Count || artwork.Length < choices.Count || toggles.Length > ChoiceLimit || artwork.Length > ChoiceLimit)
            { Outcome = "legacy_choice_bounds"; return false; }
            for (int i = 0; i < choices.Count; ++i)
            {
                if (choices[i] == null || !choices[i].IsValid() || !SameLoadedScene(controller, toggles[i]) ||
                    !SameLoadedScene(controller, artwork[i]) || !MenuObservation.Within(artwork[i].transform, toggles[i].transform))
                { Outcome = "legacy_choice_binding=" + i; return false; }
                for (int j = 0; j < i; ++j)
                    if (ReferenceEquals(toggles[i], toggles[j]) || ReferenceEquals(artwork[i], artwork[j]))
                    { Outcome = "legacy_choice_duplicate=" + i; return false; }
            }
            for (int i = choices.Count; i < toggles.Length; ++i)
                if (toggles[i] != null && toggles[i].isActiveAndEnabled && MenuObservation.Visible(toggles[i].transform))
                { Outcome = "legacy_extra_visible_choice=" + i; return false; }
            selectedIndex = (int)selected.GetValue(controller);
            if (selectedIndex < -1 || selectedIndex >= choices.Count)
            { Outcome = "legacy_selected_index"; return false; }
            Outcome = "legacy_active";
            return true;
        }

        private static bool FindOwner<T>(GameObject hit, out T owner) where T : Component
        {
            owner = null;
            var node = hit == null ? null : hit.transform;
            for (int depth = 0; node != null && depth < 32; ++depth, node = node.parent)
            {
                var matches = node.GetComponents<T>();
                if (matches.Length == 0) continue;
                if (matches.Length == 1) owner = matches[0];
                return true;
            }
            return node != null;
        }

        private View Choice(GameObject hit, NewGameScreenController controller, List<Legacy> choices, int selectedIndex)
        {
            Toggle toggle;
            if (!FindOwner(hit, out toggle)) return null;
            if (toggle == null) return Refuse("legacy_choice_ambiguous");
            int index = Array.IndexOf(controller.legacyButtons, toggle, 0, choices.Count);
            if (index < 0) return Refuse("legacy_foreign_toggle");
            if (!toggle.isActiveAndEnabled || !MenuObservation.Visible(toggle.transform))
                return Refuse("legacy_choice_hidden=" + index);
            string label;
            if (!TryClean(choices[index].Label, out label)) return Refuse("legacy_choice_label=" + index);
            bool isSelected = selectedIndex == index && toggle.isOn;
            Outcome = "legacy_choice=" + index;
            return new View {
                Owner = toggle, Kind = "choice", Label = label, Position = index + 1,
                Count = choices.Count, Selected = isSelected, Available = toggle.IsInteractable()
            };
        }

        private bool TrySelectedPanel(NewGameScreenController controller, List<Legacy> choices, int selectedIndex,
            out Legacy legacy, out string label, out string description, out string reason)
        {
            legacy = null;
            label = description = reason = null;
            if (selectedIndex < 0 || !controller.legacyButtons[selectedIndex].isOn ||
                !SameLoadedScene(controller, controller.canvasFader) || !PanelSettled(controller)) return false;
            var owner = controller.canvasFader.transform;
            if (controller.title == null || controller.description == null || controller.availableBecause == null ||
                controller.elementsHolder == null || !MenuObservation.Within(controller.elementsHolder.transform, owner)) return false;
            string displayedLabel, displayedDescription;
            if (!TryVisibleText(controller.title, owner, true, out displayedLabel) ||
                !TryVisibleText(controller.description, owner, true, out displayedDescription) ||
                !TryVisibleText(controller.availableBecause, owner, false, out reason)) return false;
            legacy = choices[selectedIndex];
            if (!TryClean(legacy.Label, out label) || !TryClean(legacy.Description, out description) ||
                label != displayedLabel || description != displayedDescription) return false;
            return true;
        }

        private View Panel(GameObject hit, NewGameScreenController controller, List<Legacy> choices, int selectedIndex)
        {
            if (hit == null) return null;
            // Serialized level7 makes title/description non-raycastable and the
            // controller's Infos/NoteBG the actual hit. The declared fader is
            // therefore the bounded panel owner; preview descendants route first.
            if (controller.canvasFader == null || !MenuObservation.Within(hit.transform, controller.canvasFader.transform))
                return null;
            Legacy legacy;
            string label, description, reason;
            if (!TrySelectedPanel(controller, choices, selectedIndex, out legacy, out label, out description, out reason))
                return Refuse("legacy_panel_unsettled");
            Outcome = "legacy_description=" + selectedIndex;
            return new View { Owner = controller.description, Kind = "description", Label = label,
                Description = description, Reason = reason };
        }

        private View Preview(GameObject hit, NewGameScreenController controller, List<Legacy> choices, int selectedIndex)
        {
            ElementStackSimple stack;
            if (!FindOwner(hit, out stack)) return null;
            if (stack == null) return Refuse("legacy_preview_ambiguous");
            Legacy legacy;
            string ignoredLabel, ignoredDescription, ignoredReason;
            if (!TrySelectedPanel(controller, choices, selectedIndex, out legacy, out ignoredLabel, out ignoredDescription, out ignoredReason))
                return Refuse("legacy_preview_panel_unsettled");
            var holder = controller.elementsHolder.transform;
            if (!MenuObservation.Within(stack.transform, holder) || !stack.isActiveAndEnabled || !MenuObservation.Visible(stack.transform))
                return Refuse("legacy_preview_foreign_or_hidden");
            int nodes = 0, stacks = 0;
            var pending = new Queue<Transform>();
            pending.Enqueue(holder);
            while (pending.Count > 0)
            {
                var node = pending.Dequeue();
                if (++nodes > 256) return Refuse("legacy_preview_node_limit");
                var found = node.GetComponents<ElementStackSimple>();
                if (found.Length > 1) return Refuse("legacy_preview_ambiguous_component");
                stacks += found.Length;
                if (stacks > PreviewLimit || node.childCount > 256) return Refuse("legacy_preview_limit");
                for (int i = 0; i < node.childCount; ++i) pending.Enqueue(node.GetChild(i));
            }
            var element = (Element)previewElement.GetValue(stack);
            int quantity = (int)previewQuantity.GetValue(stack);
            if (element == null || element.IsHidden || !element.IsValid() || quantity <= 0)
                return Refuse("legacy_preview_payload");
            int expected;
            if (legacy.Effects == null || !legacy.Effects.TryGetValue(element.Id, out expected) || expected != quantity)
                return Refuse("legacy_preview_effect");
            var artwork = (Image)previewArtwork.GetValue(stack);
            var text = (TextMeshProUGUI)previewText.GetValue(stack);
            var badge = (GameObject)previewBadge.GetValue(stack);
            var countText = (TextMeshProUGUI)previewCount.GetValue(stack);
            if (artwork == null || text == null || badge == null || countText == null ||
                !MenuObservation.Within(artwork.transform, stack.transform) || !MenuObservation.Within(text.transform, stack.transform) ||
                !MenuObservation.Within(badge.transform, stack.transform) || !MenuObservation.Within(countText.transform, stack.transform))
                return Refuse("legacy_preview_binding");
            string label, displayed;
            if (!TryClean(element.Label, out label) || !TryVisibleText(text, stack.transform, true, out displayed) || label != displayed)
                return Refuse("legacy_preview_label");
            bool multiple = quantity > 1;
            if (badge.activeInHierarchy != multiple) return Refuse("legacy_preview_badge");
            if (multiple)
            {
                string count;
                if (!TryVisibleText(countText, stack.transform, true, out count) ||
                    count != quantity.ToString(CultureInfo.InvariantCulture)) return Refuse("legacy_preview_count");
            }
            Outcome = "legacy_preview=" + selectedIndex;
            return new View { Owner = stack, Kind = "preview", Label = label, Quantity = quantity };
        }

        public View Observe(GameObject hit)
        {
            NewGameScreenController controller;
            List<Legacy> choices;
            int selectedIndex;
            if (!TryController(out controller, out choices, out selectedIndex)) return null;
            if (hit == null || !SameLoadedScene(controller, hit.transform) || !MenuObservation.Visible(hit.transform))
                return Refuse("legacy_foreign_or_hidden_hit");
            var choice = Choice(hit, controller, choices, selectedIndex);
            if (choice != null || Outcome.StartsWith("legacy_choice") || Outcome == "legacy_foreign_toggle") return choice;
            var preview = Preview(hit, controller, choices, selectedIndex);
            if (preview != null || Outcome.StartsWith("legacy_preview")) return preview;
            var panel = Panel(hit, controller, choices, selectedIndex);
            if (panel != null || Outcome == "legacy_panel_unsettled") return panel;
            return Refuse("legacy_unrecognized_hit");
        }
    }
}
