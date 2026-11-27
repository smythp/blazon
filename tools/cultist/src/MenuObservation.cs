using System;
using System.Collections.Generic;
using System.Reflection;
using SecretHistories.Infrastructure;
using SecretHistories.UI;
using UnityEngine;
using UnityEngine.UI;
using UnityEngine.Events;
using TMPro;

namespace Blazon.Cultist
{
    // A single known controller, observed only on the Unity owner thread.
    // No scene-name authority, global text search, selection or game mutation.
    public sealed class MenuObservation
    {
        internal static readonly string[] Actions = { "BeginGameWithDefaultLegacy", "ContinueGame",
            "ShowCredits", "TryPurgeSave", "Exit", "ShowModsPanel", "ShowVersionHints",
            "ShowSettings", "ShowLanguage", "ShowAchievements" };
        // Serialized level4: primary column then utility column. Each exact
        // path is paired with its actual persistent listener, not a name guess.
        private static readonly string[] Paths = { "MenuHolder/Buttons/Button_BeginGame", "MenuHolder/Buttons/Button_Continue",
            "MenuHolder/Buttons/Button_Credits", "MenuHolder/Buttons/Button_PurgeSave", "MenuHolder/Buttons/Button_Leave",
            "ButtonLayout/ModsBtn", "ButtonLayout/VersionBtn", "ButtonLayout/SettingsBtn", "ButtonLayout/LanguageBtn", "ButtonLayout/AchievementsBtn" };
        private static readonly string[] LabelChildren = { "Text", "Text", "Text", "Text", "Text", "Mods", "Version", "Options", "Language", "Collection" };
        private static readonly FieldInfo input = PrivateField("canTakeInput", typeof(bool));
        private static readonly FieldInfo overlay = PrivateField("currentOverlay", typeof(CanvasGroupFader));
        private static readonly FieldInfo optionsWindow = RequiredField(typeof(OptionsPanel), "OverlayWindow", typeof(GameObject));
        private static readonly FieldInfo fading = RequiredField(typeof(CanvasGroupFader), "_changeCoroutine", typeof(Coroutine));
        private static readonly FieldInfo notifier = PrivateField("menuNotifier", typeof(NotificationWindow));
        public MenuScreenController Controller { get; private set; }
        private bool announced;
        public string Outcome { get; private set; }
        public sealed class Choice
        {
            public Button Button;
            public string Label;
            public bool Available;
        }
        public sealed class View
        {
            public MenuScreenController Controller;
            public Transform Root;
            public readonly List<Choice> Choices = new List<Choice>();
        }
        public static FieldInfo PrivateField(string name, Type type)
        {
            return RequiredField(typeof(MenuScreenController), name, type);
        }
        public static FieldInfo RequiredField(Type owner, string name, Type type)
        {
            var field = owner.GetField(name, BindingFlags.Instance | BindingFlags.NonPublic);
            if (field == null || field.FieldType != type) throw new MissingFieldException(owner.FullName, name);
            return field;
        }
        public void Track(MenuScreenController value)
        {
            if (!ReferenceEquals(Controller, value)) { Controller = value; announced = false; }
        }
        public void Forget(MenuScreenController value)
        { if (ReferenceEquals(Controller, value)) { Controller = null; announced = false; } }
        public bool TakeAnnouncement() { if (announced) return false; announced = true; return true; }
        private View Refuse(string reason) { Outcome = reason; return null; }
        // Every ancestor must be settled and opaque. ignoreParentGroups affects
        // interaction, not our conservative visibility proof. Disabled Buttons
        // remain visible choices; their availability comes from IsInteractable.
        public static bool Visible(Transform node)
        {
            int depth = 0;
            for (; node != null && depth < 32; ++depth, node = node.parent)
            {
                if (!node.gameObject.activeInHierarchy) return false;
                var canvases = node.GetComponents<Canvas>();
                if (canvases.Length > 1) return false;
                foreach (var canvas in canvases) if (!canvas.isActiveAndEnabled) return false;
                var groups = node.GetComponents<CanvasGroup>();
                if (groups.Length > 8) return false;
                foreach (var group in groups)
                    if (!(group.alpha >= 1f)) return false;
                var faders = node.GetComponents<CanvasGroupFader>();
                if (faders.Length > 1) return false;
                foreach (var fader in faders)
                    if (!fader.IsFullyVisible() || fading.GetValue(fader) != null) return false;
            }
            return node == null;
        }
        public static bool Within(Transform node, Transform root)
        {
            for (int i = 0; node != null && i < 32; ++i, node = node.parent)
                if (node == root) return true;
            return false;
        }
        private static bool OverlayHidden(CanvasGroupFader value)
        {
            if (value == null) return false;
            if (!value.gameObject.activeInHierarchy) return true;
            return value.transform.GetComponents<CanvasGroup>().Length == 1 && value.IsInvisible() &&
                !value.IsAppearing() && fading.GetValue(value) == null;
        }
        private static Transform KnownPath(Transform root, string path)
        {
            foreach (string part in path.Split('/'))
            {
                if (root.childCount > 256) return null;
                Transform found = null;
                for (int i = 0; i < root.childCount; ++i)
                {
                    var child = root.GetChild(i);
                    if (child.gameObject.name != part) continue;
                    if (found != null) return null;
                    found = child;
                }
                if (found == null) return null;
                root = found;
            }
            return root;
        }
        // When the menu itself is blocked, only a hit inside an actual owned
        // foreground window may use generic interface routing. This also keeps
        // background promotional buttons quiet during overlay transitions.
        public bool ForegroundHit(GameObject hit)
        {
            var c = Controller;
            if (hit == null || c == null) return false;
            foreach (var fader in new[] { (CanvasGroupFader)overlay.GetValue(c), c.modal, c.purgeConfirm,
                c.credits, c.settings, c.languageMenu, c.achievementsMenu, c.versionNews,
                c.modsPanel, c.startDLCLegacyConfirmPanel })
                if (fader != null && Within(hit.transform, fader.transform)) return true;
            var options = c.optionsPanel == null ? null : (GameObject)optionsWindow.GetValue(c.optionsPanel);
            if (options != null && Within(hit.transform, options.transform)) return true;
            var notification = (NotificationWindow)notifier.GetValue(c);
            return notification != null && Within(hit.transform, notification.transform);
        }
        private CanvasGroupFader ActiveOverlay()
        {
            var c = Controller;
            if (c == null || !c.isActiveAndEnabled || !c.gameObject.scene.isLoaded ||
                !Visible(c.transform) || !(bool)input.GetValue(c)) return null;
            var owner = (CanvasGroupFader)overlay.GetValue(c);
            if (owner == null || !owner.isActiveAndEnabled || !owner.gameObject.scene.isLoaded ||
                owner.gameObject.scene.handle != c.gameObject.scene.handle || !Visible(owner.transform)) return null;
            return owner;
        }
        // This confirmation is a plain CanvasGroupFader, not a NotificationWindow.
        // Shipped level4 binds purgeConfirm to TitleText and Viewport/ContentText;
        // BG_Title/BG_Body receive mouse hits because the labels do not.
        public TextWindowObservation.View ObserveConfirmation(GameObject hit)
        {
            var owner = ActiveOverlay();
            if (owner == null || !ReferenceEquals(owner, Controller.purgeConfirm) || hit == null ||
                !Within(hit.transform, owner.transform) || !Visible(hit.transform)) return null;
            string heading, description;
            if (!ReadOverlayLabel(owner.transform, "TitleText", out heading) ||
                !ReadOverlayLabel(owner.transform, "Viewport/ContentText", out description)) return null;
            return new TextWindowObservation.View { Window = owner, Title = heading, Body = description };
        }
        private static bool ReadOverlayLabel(Transform owner, string path, out string text)
        {
            text = null;
            var node = KnownPath(owner, path);
            if (node == null || !Visible(node)) return false;
            var labels = node.GetComponents<TextMeshProUGUI>();
            return labels.Length == 1 && labels[0].isActiveAndEnabled && labels[0].alpha > 0f &&
                CardText.TryClean(labels[0].text, out text) && !String.IsNullOrEmpty(text);
        }
        public bool IsOverlayClose(Button button)
        {
            var owner = ActiveOverlay();
            if (owner == null || button == null || !Visible(button.transform) ||
                !ReferenceEquals(KnownPath(owner.transform, "CloseButton"), button.transform)) return false;
            // Exact bound overlay, exact close control, exact persistent action.
            // Keep is separately labelled even though it has this same callback.
            return button.onClick.GetPersistentEventCount() == 1 &&
                button.onClick.GetPersistentListenerState(0) != UnityEventCallState.Off &&
                ReferenceEquals(button.onClick.GetPersistentTarget(0), Controller) &&
                button.onClick.GetPersistentMethodName(0) == "HideCurrentOverlay";
        }
        public View Observe()
        {
            var c = Controller;
            if (c == null) { Controller = null; return Refuse("no_controller"); }
            if (!c.isActiveAndEnabled || !Visible(c.transform)) { announced = false; return Refuse("controller_hidden"); }
            if (!(bool)input.GetValue(c)) return Refuse("controller_not_ready");
            if (overlay.GetValue(c) != null || !OverlayHidden(c.modal) || !OverlayHidden(c.purgeConfirm) ||
                !OverlayHidden(c.credits) || !OverlayHidden(c.settings) || !OverlayHidden(c.languageMenu) ||
                !OverlayHidden(c.achievementsMenu) || !OverlayHidden(c.versionNews) || !OverlayHidden(c.modsPanel) ||
                !OverlayHidden(c.startDLCLegacyConfirmPanel) || c.optionsPanel == null || optionsWindow.GetValue(c.optionsPanel) == null || c.optionsPanel.IsVisible())
                return Refuse("overlay_or_missing_visibility_binding");
            var notification = (NotificationWindow)notifier.GetValue(c);
            if (notification == null || notification.gameObject.activeInHierarchy) return Refuse("notification_or_missing_binding");
            if (c.newGameButton == null || c.continueGameButton == null || c.purgeButton == null ||
                c.modsButton == null || c.languageButton == null) return Refuse("missing_button_binding");
            // Common ancestry of the controller's own primary/utility Buttons.
            var root = c.newGameButton.transform;
            int depth = 0;
            while (root != null && depth++ < 32 && !Within(c.modsButton.transform, root)) root = root.parent;
            if (root == null || depth > 32 || !Within(c.continueGameButton.transform, root) ||
                !Within(c.purgeButton.transform, root) || !Within(c.languageButton.transform, root))
                return Refuse("button_ancestry");
            var view = new View { Controller = c, Root = root };
            bool begin = c.newGameButton.gameObject.activeInHierarchy;
            bool resume = c.continueGameButton.gameObject.activeInHierarchy;
            if (begin == resume) return Refuse("initial_action_visibility");
            for (int role = 0; role < Actions.Length; ++role)
            {
                var node = KnownPath(root, Paths[role]);
                if (node == null) return Refuse("button_path=" + role);
                var buttons = node.GetComponents<Button>();
                if (buttons.Length != 1) return Refuse("button_component=" + role);
                var button = buttons[0];
                if ((role == 0 && button != c.newGameButton) || (role == 1 && button != c.continueGameButton) ||
                    (role == 3 && button != c.purgeButton) || (role == 5 && button != c.modsButton) ||
                    (role == 8 && button != c.languageButton)) return Refuse("controller_button=" + role);
                int n = button.onClick.GetPersistentEventCount(), matches = 0;
                if (n > 16) return Refuse("listener_limit");
                for (int i = 0; i < n; ++i)
                {
                    if (button.onClick.GetPersistentTarget(i) != c) continue;
                    int candidate = Array.IndexOf(Actions, button.onClick.GetPersistentMethodName(i));
                    if (candidate < 0) continue;
                    if (candidate != role || button.onClick.GetPersistentListenerState(i) == UnityEventCallState.Off)
                        return Refuse("action_binding=" + role);
                    matches++;
                }
                if (matches != 1) return Refuse("action_count=" + role);
                if (!Visible(node)) continue;
                var labelNode = KnownPath(node, LabelChildren[role]);
                if (labelNode == null || !Visible(labelNode)) return Refuse("label_path=" + role);
                var labels = labelNode.GetComponents<TMP_Text>();
                string label;
                if (labels.Length != 1 || !labels[0].isActiveAndEnabled || !(labels[0].alpha > 0f) ||
                    !CardText.TryClean(labels[0].text, out label) || String.IsNullOrEmpty(label))
                    return Refuse("label_unresolved=" + role);
                view.Choices.Add(new Choice { Button = button, Label = label,
                    Available = button.isActiveAndEnabled && button.IsInteractable() });
            }
            if (view.Choices.Count == 0 || view.Choices[0].Button != (begin ? c.newGameButton : c.continueGameButton))
                return Refuse("initial_action_hidden");
            Outcome = "visible choices=" + view.Choices.Count;
            return view;
        }
    }
}
