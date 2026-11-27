using TMPro;
using UnityEngine;
using UnityEngine.UI;
using SecretHistories.UI;

public sealed class EndingHost
{
    public readonly GameOverScreenController Controller;
    public readonly TextMeshProUGUI Title, Body, ButtonLabel;
    public readonly Image Overlay, Paper;
    public readonly Button Button;

    public EndingHost(string title, string body)
    {
        var controller = SceneObject();
        Controller = controller.Add(new GameOverScreenController());
        var panel = SceneObject();
        Title = Label(panel, title);
        Body = Label(panel, body);
        var paper = SceneObject(); paper.transform.parent = panel.transform;
        Paper = paper.Add(new Image());
        Overlay = SceneObject().Add(new Image());
        Overlay.canvasRenderer.Alpha = 1f;
        Controller.header = Title;
        Controller.flavor = Body;
        Controller.blackOverlay = Overlay;

        var button = SceneObject();
        button.transform.parent = panel.transform;
        Button = button.Add(new Button());
        ButtonLabel = Label(button, "Main menu");
    }

    private static GameObject SceneObject()
    { return new GameObject { SceneHandle = 6 }; }

    private static TextMeshProUGUI Label(GameObject parent, string text)
    {
        var value = new GameObject { SceneHandle = parent.SceneHandle };
        value.transform.parent = parent.transform;
        return value.Add(new TextMeshProUGUI { text = text });
    }
}
