// Scene-specific unavailable host boundary. Production MenuObservation, router,
// adapter, SourceSession and maps are exercised without invoking game actions.
using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;
using TMPro;
using SecretHistories.UI;
using SecretHistories.Infrastructure;

public sealed class MenuHost
{
    public readonly MenuScreenController Controller = new GameObject().Add(new MenuScreenController());
    public readonly GameObject Root = new GameObject { name = "CanvasMenu" };
    public readonly Button[] Buttons = new Button[10];
    public readonly TMP_Text[] Labels = new TMP_Text[10];
    public readonly NotificationWindow Notification = new GameObject { activeInHierarchy = false }.Add(new NotificationWindow());
    public readonly TextMeshProUGUI PurgeTitle, PurgeBody;
    public readonly GameObject PurgeTitleBackground, PurgeBodyBackground;
    public readonly Button Keep, Purge, PurgeClose;
    public MenuHost(bool saved)
    {
        string[] paths = { "MenuHolder/Buttons/Button_BeginGame/Text", "MenuHolder/Buttons/Button_Continue/Text",
            "MenuHolder/Buttons/Button_Credits/Text", "MenuHolder/Buttons/Button_PurgeSave/Text", "MenuHolder/Buttons/Button_Leave/Text",
            "ButtonLayout/ModsBtn/Mods", "ButtonLayout/VersionBtn/Version", "ButtonLayout/SettingsBtn/Options", "ButtonLayout/LanguageBtn/Language", "ButtonLayout/AchievementsBtn/Collection" };
        string[] methods = { "BeginGameWithDefaultLegacy", "ContinueGame", "ShowCredits", "TryPurgeSave", "Exit", "ShowModsPanel", "ShowVersionHints", "ShowSettings", "ShowLanguage", "ShowAchievements" };
        string[] texts = { "BEGIN GAME", "Continue", "WHO IS RESPONSIBLE?", "PURGE SAVE", "LEAVE", "The Sixth History", "News", "Settings", "Language", "Collection" };
        for (int i = 0; i < paths.Length; ++i)
        {
            var node = Root.transform;
            foreach (string segment in paths[i].Split('/'))
            {
                Transform found = node.Children.Find(t => t.gameObject.name == segment);
                if (found == null) { found = new GameObject { name = segment }.transform; found.parent = node; }
                node = found;
            }
            Labels[i] = node.gameObject.Add(new TMP_Text { text = texts[i] });
            Buttons[i] = node.parent.gameObject.Add(new Button());
            Buttons[i].onClick.Bind(Controller, methods[i]);
        }
        // Collection has a second serialized listener to AchievementsPanel.
        Buttons[9].onClick.Bind(new GameObject(), "ResetCategories");
        Controller.newGameButton = Buttons[0]; Controller.continueGameButton = Buttons[1];
        Controller.purgeButton = Buttons[3]; Controller.modsButton = Buttons[5]; Controller.languageButton = Buttons[8];
        Controller.modal = Fader(); Controller.purgeConfirm = Fader(); Controller.credits = Fader();
        Controller.settings = Fader(); Controller.languageMenu = Fader(); Controller.achievementsMenu = Fader();
        Controller.versionNews = Fader(); Controller.modsPanel = Fader(); Controller.startDLCLegacyConfirmPanel = Fader();
        Controller.optionsPanel = new GameObject().Add(new OptionsPanel());
        Controller.BindNotification(Notification);
        var confirm = Controller.purgeConfirm.gameObject;
        confirm.transform.parent = Root.transform;
        PurgeTitle = Child(confirm, "TitleText").Add(new TextMeshProUGUI { text = "Purge Save" });
        var viewport = Child(confirm, "Viewport");
        PurgeBody = Child(viewport, "ContentText").Add(new TextMeshProUGUI {
            text = "This will irrevocably destroy your saved progress. Are you quite sure?" });
        PurgeTitleBackground = Child(confirm, "BG_Title"); PurgeTitleBackground.Add(new Image());
        PurgeBodyBackground = Child(confirm, "BG_Body"); PurgeBodyBackground.Add(new Image());
        var buttons = Child(viewport, "Buttons");
        Keep = ConfirmationButton(buttons, "Button_Leave (1)", "KEEP", "HideCurrentOverlay");
        Purge = ConfirmationButton(buttons, "Button_PurgeSave (1)", "PURGE", "PurgeSave");
        PurgeClose = Child(confirm, "CloseButton").Add(new Button());
        PurgeClose.onClick.Bind(Controller, "HideCurrentOverlay");
        // Shipped hidden footer has retained placeholder text; never gather all
        // text beneath a confirmation just because it shares the owner.
        Child(confirm, "Footer").Add(new TextMeshProUGUI { text = "UNRELATED FOOTER", ThrowOnRead = true });
        SetSave(saved, saved);
    }
    private static GameObject Child(GameObject parent, string name)
    {
        var child = new GameObject { name = name }; child.transform.parent = parent.transform; return child;
    }
    private Button ConfirmationButton(GameObject parent, string name, string text, string action)
    {
        var node = Child(parent, name); var button = node.Add(new Button());
        button.onClick.Bind(Controller, action);
        Child(node, "Text").Add(new TextMeshProUGUI { text = text });
        return button;
    }
    public void ShowPurge(bool show, bool fading = false)
    {
        Controller.SetOverlay(show ? Controller.purgeConfirm : null);
        Controller.purgeConfirm.Alpha = show ? 1 : 0;
        Controller.purgeConfirm.transform.GetComponents<CanvasGroup>()[0].alpha = show ? 1 : 0;
        Controller.purgeConfirm.SetFading(fading);
        Controller.modal.Alpha = show ? 1 : 0;
        PurgeTitle.ThrowOnRead = PurgeBody.ThrowOnRead = !show || fading;
    }
    private CanvasGroupFader Fader() { var obj = new GameObject(); obj.Add(new CanvasGroup { alpha = 0 }); return obj.Add(new CanvasGroupFader()); }
    public void SetSave(bool saved, bool purge)
    {
        Buttons[0].gameObject.activeInHierarchy = !saved;
        Buttons[1].gameObject.activeInHierarchy = saved;
        Buttons[3].gameObject.activeInHierarchy = purge;
        Labels[0].ThrowOnRead = saved; Labels[1].ThrowOnRead = !saved; Labels[3].ThrowOnRead = !purge;
    }
    public void Change(string operation, string value)
    {
        int index;
        if (operation == "saved") SetSave(value == "1", value != "0");
        else if (operation == "active") Controller.gameObject.activeInHierarchy = value == "1";
        else if (operation == "modal") { Controller.modal.Alpha = float.Parse(value, System.Globalization.CultureInfo.InvariantCulture); }
        else if (operation == "appearing") Controller.modal.Appearing = value == "1";
        else if (operation == "overlay") Controller.SetOverlay(value == "1" ? Controller.credits : null);
        else if (operation == "settings") Controller.optionsPanel.Visible = value == "1";
        else if (operation == "notification") Notification.gameObject.activeInHierarchy = value == "1";
        else if (operation == "root_alpha")
        {
            var groups = Root.transform.GetComponents<CanvasGroup>();
            var group = groups.Length == 0 ? Root.Add(new CanvasGroup()) : groups[0];
            group.alpha = float.Parse(value, System.Globalization.CultureInfo.InvariantCulture);
        }
        else if (operation == "fading")
        {
            var faders = Root.transform.GetComponents<CanvasGroupFader>();
            var fader = faders.Length == 0 ? Root.Add(new CanvasGroupFader { Alpha = 1 }) : faders[0];
            fader.SetFading(value == "1");
        }
        else if (operation == "canvas")
        {
            var canvases = Root.transform.GetComponents<Canvas>();
            var canvas = canvases.Length == 0 ? Root.Add(new Canvas()) : canvases[0];
            canvas.enabled = value == "1";
        }
        else if (operation == "disable") { index = int.Parse(value); Buttons[index].Interactable = false; }
        else if (operation == "enable") { index = int.Parse(value); Buttons[index].Interactable = true; }
        else if (operation == "hide") { index = int.Parse(value); Buttons[index].gameObject.activeInHierarchy = false; Labels[index].ThrowOnRead = true; }
        else if (operation == "show") { index = int.Parse(value); Buttons[index].gameObject.activeInHierarchy = true; Labels[index].ThrowOnRead = false; }
        else if (operation == "badlabel") { Labels[int.Parse(value)].text = "<unknown>UNREADABLE</unknown>"; }
        else if (operation == "transparentlabel") Labels[int.Parse(value)].alpha = 0;
        else if (operation == "hiddenlabel") Labels[int.Parse(value)].enabled = false;
        else if (operation == "duplicate_label") Labels[int.Parse(value)].gameObject.Add(new TMP_Text { text = "wrong" });
        else if (operation == "wrongtarget") Buttons[int.Parse(value)].onClick.Targets[0] = new GameObject();
        else if (operation == "wrongrole") Buttons[int.Parse(value)].onClick.Methods[0] = "ContinueGame";
        else if (operation == "listeneroff") Buttons[int.Parse(value)].onClick.State = UnityEngine.Events.UnityEventCallState.Off;
        else if (operation == "duplicate_role") { index = int.Parse(value); Buttons[index].onClick.Bind(Controller, Buttons[index].onClick.Methods[0]); }
        else if (operation == "rename") Buttons[int.Parse(value)].gameObject.name = "unexpected";
        else throw new Exception("unknown menu change " + operation);
    }
}
