using System;
using System.Collections.Generic;
using SecretHistories.Assets.Scripts.Application.UI;
using SecretHistories.Infrastructure;
using SecretHistories.UI;
using TMPro;
using UnityEngine;
using UnityEngine.UI;

namespace Blazon.Cultist
{
    // A label belongs to the nearest actual Button under the top UI hit.
    // Icon-only controls may use the game's own bound/localized hover hint.
    public static class ButtonObservation
    {
        public sealed class View
        {
            public Button Button;
            public string Label;
            public bool Available, ClosesWindow;
        }
        private sealed class Pending
        {
            public Transform Node;
            public int Depth;
        }
        public static View Observe(GameObject hit)
        {
            if (hit == null || !MenuObservation.Visible(hit.transform)) return null;
            var node = hit.transform;
            Button button = null;
            for (int depth = 0; node != null && depth < 32; ++depth, node = node.parent)
            {
                var buttons = node.GetComponents<Button>();
                if (buttons.Length > 1) return null;
                if (buttons.Length == 1) { button = buttons[0]; break; }
            }
            if (button == null || !MenuObservation.Visible(button.transform)) return null;
            var labels = new List<string>();
            var pending = new Stack<Pending>();
            pending.Push(new Pending { Node = button.transform, Depth = 0 });
            int visited = 0;
            while (pending.Count > 0)
            {
                var item = pending.Pop();
                if (++visited > 128 || item.Depth > 16 || item.Node.childCount > 64) return null;
                if (!MenuObservation.Visible(item.Node)) continue;
                // A nested control owns its own text; do not annex its label.
                if (item.Node != button.transform && item.Node.GetComponents<Selectable>().Length > 0) continue;
                foreach (var label in item.Node.GetComponents<TMP_Text>())
                {
                    if (!label.isActiveAndEnabled || !(label.alpha > 0f)) continue;
                    string text;
                    if (!CardText.TryClean(label.text, out text)) return null;
                    if (!String.IsNullOrEmpty(text)) labels.Add(text);
                    if (labels.Count > 8) return null;
                }
                for (int i = item.Node.childCount - 1; i >= 0; --i)
                    pending.Push(new Pending { Node = item.Node.GetChild(i), Depth = item.Depth + 1 });
            }
            string name = String.Join(". ", labels.ToArray());
            if (String.IsNullOrEmpty(name))
            {
                var hints = button.transform.GetComponents<HasHintPanel>();
                if (hints.Length == 1 && hints[0].isActiveAndEnabled) name = HintObservation.Read(hints[0]);
                if (String.IsNullOrEmpty(name))
                {
                    // Exact serialized game action, never an object-name guess.
                    if (button.onClick.GetPersistentEventCount() != 1 ||
                        button.onClick.GetPersistentListenerState(0) == UnityEngine.Events.UnityEventCallState.Off ||
                        button.onClick.GetPersistentMethodName(0) != "CloseButtonClicked") return null;
                    var window = button.onClick.GetPersistentTarget(0) as SituationWindow;
                    if (window == null || !MenuObservation.Within(button.transform, window.transform) ||
                        !MenuObservation.Visible(window.transform)) return null;
                    return new View { Button = button, ClosesWindow = true,
                        Available = button.isActiveAndEnabled && button.IsInteractable() };
                }
            }
            return new View { Button = button, Label = name, Available = button.isActiveAndEnabled && button.IsInteractable() };
        }
    }
}
