using System;
using SecretHistories.Assets.Scripts.Application.UI;
using SecretHistories.Infrastructure;
using SecretHistories.UI;
using UnityEngine;
namespace Blazon.Cultist
{
    public static class HintObservation
    {
        public sealed class View { public HasHintPanel Owner; public string Text; }
        // Uses the same bound localization lookup as HasHintPanel.ShowHint,
        // without invoking its delayed UI coroutine or changing its Hint field.
        public static string Read(HasHintPanel owner)
        {
            if (owner == null || !owner.isActiveAndEnabled || !MenuObservation.Visible(owner.transform)) return null;
            string raw = owner.Hint;
            if (!String.IsNullOrEmpty(owner.UI_LOC))
            {
                var language = Watchman.Get<LanguageManager>();
                if (language == null) return null;
                raw = language.Get(owner.UI_LOC);
            }
            string text;
            return CardText.TryClean(raw, out text) && !String.IsNullOrEmpty(text) ? text : null;
        }
        public static View Observe(GameObject hit)
        {
            if (hit == null || !MenuObservation.Visible(hit.transform)) return null;
            var node = hit.transform;
            for (int depth = 0; node != null && depth < 32; ++depth, node = node.parent)
            {
                var hints = node.GetComponents<HasHintPanel>();
                if (hints.Length > 1) return null;
                if (hints.Length == 0) continue;
                string text = Read(hints[0]);
                return text == null ? null : new View { Owner = hints[0], Text = text };
            }
            return null;
        }
    }
}
