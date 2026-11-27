using System;
using System.Reflection;
using SecretHistories.UI;
using TMPro;
using UnityEngine;

namespace Blazon.Cultist
{
    // Actual displayed notification or details windows. This covers tutorial,
    // card/aspect/slot explanations without treating raw TMP as a visible UI.
    // Tracking/opening policy belongs to the plugin router.
    public static class TextWindowObservation
    {
        private static readonly FieldInfo title = MenuObservation.RequiredField(typeof(NotificationWindow), "_titleTxt", typeof(TextMeshProUGUI));
        private static readonly FieldInfo body = MenuObservation.RequiredField(typeof(NotificationWindow), "_descriptionTxt", typeof(TextMeshProUGUI));
        private static readonly FieldInfo additional = MenuObservation.RequiredField(typeof(NotificationWindow), "_additionalText", typeof(TextMeshProUGUI));
        private static readonly FieldInfo detailsTitle = MenuObservation.RequiredField(typeof(AbstractDetailsWindow), "title", typeof(TextMeshProUGUI));
        private static readonly FieldInfo detailsBody = MenuObservation.RequiredField(typeof(AbstractDetailsWindow), "description", typeof(TextMeshProUGUI));
        private static readonly FieldInfo busy = MenuObservation.RequiredField(typeof(NavigationAnimation), "isBusy", typeof(bool));
        public sealed class View
        {
            public Behaviour Window;
            public string Title, Body, Additional;
        }
        public static Behaviour FromHit(GameObject hit)
        {
            var node = hit == null ? null : hit.transform;
            for (int depth = 0; node != null && depth < 32; ++depth, node = node.parent)
            {
                var windows = node.GetComponents<NotificationWindow>();
                var details = node.GetComponents<AbstractDetailsWindow>();
                if (windows.Length + details.Length > 1) return null;
                if (windows.Length == 1) return windows[0];
                if (details.Length == 1) return details[0];
            }
            return null;
        }
        private static bool ReadLabel(Behaviour window, FieldInfo field, out string text)
        {
            text = null;
            var label = (TMP_Text)field.GetValue(window);
            if (label == null) return false;
            if (!MenuObservation.Within(label.transform, window.transform)) return false;
            // Never read retained text from a hidden/disabled label.
            if (!label.isActiveAndEnabled || !MenuObservation.Visible(label.transform) || !(label.alpha > 0f)) return true;
            return CardText.TryClean(label.text, out text);
        }
        public static View Observe(Behaviour window)
        {
            if (!(window is NotificationWindow) && !(window is AbstractDetailsWindow)) return null;
            if (window == null || !window.isActiveAndEnabled || !MenuObservation.Visible(window.transform) || (bool)busy.GetValue(window)) return null;
            string heading, description, extra = null;
            bool notification = window is NotificationWindow;
            if (!ReadLabel(window, notification ? title : detailsTitle, out heading) ||
                !ReadLabel(window, notification ? body : detailsBody, out description) ||
                (notification && !ReadLabel(window, additional, out extra))) return null;
            if (String.IsNullOrEmpty(heading) && String.IsNullOrEmpty(description) && String.IsNullOrEmpty(extra)) return null;
            return new View { Window = window, Title = heading, Body = description, Additional = extra };
        }
    }
}
