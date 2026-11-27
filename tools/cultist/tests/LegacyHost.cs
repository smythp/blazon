using System.Collections.Generic;
using SecretHistories.Entities;
using SecretHistories.UI;
using TMPro;
using UnityEngine;
using UnityEngine.UI;

public sealed class LegacyHost
{
    public readonly NewGameScreenController Controller;
    public readonly Toggle[] Choices = new Toggle[3];
    public readonly Image[] Icons = new Image[3];
    public readonly TextMeshProUGUI Title, Description, Reason;
    public readonly Image PanelBackground;
    public readonly Image Overlay;
    public readonly CanvasGroupFader Fader;
    public readonly CanvasGroup FaderGroup;
    public readonly RectTransform Holder;
    public readonly List<Legacy> Legacies = new List<Legacy>();
    public readonly Button StartButton;
    public readonly TextMeshProUGUI StartLabel;
    public readonly List<ElementStackSimple> Previews = new List<ElementStackSimple>();

    public LegacyHost()
    {
        Controller = new GameObject().Add(new NewGameScreenController());
        // The shipped controller and CanvasMenu are sibling scene roots.
        var root = new GameObject();
        var overlay = new GameObject(); overlay.transform.parent = root.transform;
        Overlay = overlay.Add(new Image()); Overlay.canvasRenderer.Alpha = 0;
        Controller.fadeOverlay = Overlay;
        AddElement("inspectorsposition", "Inspector's Position");
        Legacies.Add(Legacy("Physician", "I tend to the maladies of the flesh.", "health", 1));
        Legacies.Add(Legacy("Detective", "I am an Inspector in the capital's police, charged with the investigation of the most vile and wretched things that one human does to another.", "reason", 1, "inspectorsposition", 1));
        Legacies.Add(Legacy("Dancer", "I move beneath the gaze of the Hours.", "passion", 2));
        for (int i = 0; i < Choices.Length; ++i)
        {
            var choice = new GameObject(); choice.transform.parent = root.transform;
            Choices[i] = choice.Add(new Toggle { isOn = i == 0 });
            var icon = new GameObject(); icon.transform.parent = choice.transform;
            Icons[i] = icon.Add(new Image());
        }
        var panel = new GameObject(); panel.transform.parent = root.transform;
        Fader = panel.Add(new CanvasGroupFader { Alpha = 0 });
        FaderGroup = panel.Add(new CanvasGroup { alpha = 0 });
        var background = new GameObject(); background.transform.parent = panel.transform;
        PanelBackground = background.Add(new Image());
        Title = Label(panel, ""); Description = Label(panel, ""); Reason = Label(panel, "");
        var holder = new GameObject(); holder.transform.parent = panel.transform;
        Holder = holder.Add(new RectTransform());
        var start = new GameObject(); start.transform.parent = root.transform;
        StartButton = start.Add(new Button { Interactable = false });
        StartLabel = Label(start, "Start New Game");
        Controller.legacyButtons = Choices;
        Controller.legacyArtwork = Icons;
        Controller.canvasFader = Fader;
        Controller.title = Title;
        Controller.description = Description;
        Controller.availableBecause = Reason;
        Controller.elementsHolder = Holder;
        Controller.startGameButton = StartButton;
        Controller.Bind(Legacies, -1, true);
    }

    private static void AddElement(string id, string label)
    {
        Watchman.Get<Compendium>().Add(new Element { Id = id, Label = label });
    }

    private static Legacy Legacy(string label, string description, params object[] effects)
    {
        var legacy = new Legacy { Label = label, Description = description };
        for (int i = 0; i < effects.Length; i += 2)
            legacy.Effects.Add((string)effects[i], (int)effects[i + 1]);
        return legacy;
    }

    private static TextMeshProUGUI Label(GameObject parent, string text)
    {
        var child = new GameObject(); child.transform.parent = parent.transform;
        return child.Add(new TextMeshProUGUI { text = text });
    }

    private void ClearPreviews()
    {
        foreach (var preview in Previews)
        {
            preview.gameObject.activeInHierarchy = false;
            preview.transform.parent = null;
        }
        Previews.Clear();
    }

    private void Populate(int index)
    {
        ClearPreviews();
        foreach (var effect in Legacies[index].Effects)
        {
            var element = Watchman.Get<Compendium>().GetEntityById<Element>(effect.Key);
            var root = new GameObject(); root.transform.parent = Holder.transform;
            var stack = root.Add(new ElementStackSimple());
            var artObject = new GameObject(); artObject.transform.parent = root.transform;
            var image = artObject.Add(new Image());
            var text = Label(root, element.Label);
            var badge = new GameObject(); badge.transform.parent = root.transform;
            badge.activeInHierarchy = effect.Value > 1;
            var count = Label(badge, effect.Value.ToString());
            stack.Bind(image, text, badge, count, element, effect.Value);
            Previews.Add(stack);
        }
    }

    public void Settle(int index)
    {
        for (int i = 0; i < Choices.Length; ++i) Choices[i].isOn = i == index;
        Controller.Bind(Legacies, index, true);
        Title.ThrowOnRead = Description.ThrowOnRead = Reason.ThrowOnRead = false;
        Title.text = Legacies[index].Label;
        Description.text = Legacies[index].Description;
        Reason.text = index == 1 ? "Available because of your ending." : "";
        Populate(index);
        Fader.SetFading(false); Fader.Appearing = false; Fader.Alpha = 1; FaderGroup.alpha = 1;
        StartButton.Interactable = true;
    }

    public void FadeTo(int index)
    {
        for (int i = 0; i < Choices.Length; ++i) Choices[i].isOn = i == index;
        Controller.Bind(Legacies, index, true);
        Title.text = Legacies[index].Label;
        Description.text = Legacies[index].Description;
        Populate(index);
        Fader.Alpha = 0; FaderGroup.alpha = 0; Fader.SetFading(true);
    }

    public void TrapHiddenPanel()
    {
        Fader.Alpha = 0; FaderGroup.alpha = 0; Fader.SetFading(true);
        Title.ThrowOnRead = Description.ThrowOnRead = Reason.ThrowOnRead = true;
        foreach (var preview in Previews)
        {
            foreach (var component in preview.gameObject.Components)
            {
                var text = component as TMP_Text;
                if (text != null) text.ThrowOnRead = true;
            }
        }
    }

    public ElementStackSimple ForeignPreview()
    {
        var element = Watchman.Get<Compendium>().GetEntityById<Element>("reason");
        var root = new GameObject(); root.transform.parent = Controller.transform;
        var stack = root.Add(new ElementStackSimple());
        var art = new GameObject(); art.transform.parent = root.transform;
        var text = Label(root, element.Label);
        var badge = new GameObject(); badge.transform.parent = root.transform; badge.activeInHierarchy = false;
        var count = Label(badge, "1");
        stack.Bind(art.Add(new Image()), text, badge, count, element, 1);
        return stack;
    }
}
