using System;
using SecretHistories.UI;
using TMPro;
using UnityEngine;

namespace Blazon.Cultist
{
    // One controller is admitted only after its exact displayed fields settle.
    // In the shipped S5GameOver asset the controller and its bound labels are
    // sibling roots, so same-scene bindings replace a false ancestry claim.
    public sealed class EndingObservation
    {
        private GameOverScreenController controller;
        private bool announcementPending;

        public sealed class View
        {
            public GameOverScreenController Controller;
            public string Title, Body;
            public string Fingerprint
            { get { return Title.Length + ":" + Title + "|" + Body.Length + ":" + Body; } }
        }

        public bool Track(GameOverScreenController value)
        {
            if (value == null || ReferenceEquals(controller, value)) return false;
            controller = value;
            announcementPending = true;
            return true;
        }

        public void Clear()
        {
            controller = null;
            announcementPending = false;
        }

        public void CancelAnnouncement() { announcementPending = false; }

        public bool BlocksBackground
        {
            get
            {
                var value = controller;
                return value != null && value.isActiveAndEnabled &&
                    value.gameObject.scene.isLoaded && MenuObservation.Visible(value.transform);
            }
        }

        private static bool SameLoadedScene(GameOverScreenController owner, Component value)
        {
            return value != null && value.gameObject.scene.isLoaded &&
                value.gameObject.scene.handle == owner.gameObject.scene.handle;
        }

        private static bool ReadLabel(GameOverScreenController owner, TMP_Text label, out string text)
        {
            text = null;
            if (!SameLoadedScene(owner, label) || !label.isActiveAndEnabled ||
                !MenuObservation.Visible(label.transform) || !(label.alpha > 0f)) return false;
            return CardText.TryClean(label.text, out text) && !String.IsNullOrEmpty(text);
        }

        public View Observe()
        {
            var value = controller;
            if (!BlocksBackground || value.header == null || value.flavor == null ||
                ReferenceEquals(value.header, value.flavor) || !SameLoadedScene(value, value.blackOverlay) ||
                !value.blackOverlay.isActiveAndEnabled || value.blackOverlay.canvasRenderer == null) return null;
            float overlayAlpha = value.blackOverlay.canvasRenderer.GetAlpha();
            if (!(overlayAlpha >= 0f && overlayAlpha <= 0.001f)) return null;
            string title, body;
            if (!ReadLabel(value, value.header, out title) || !ReadLabel(value, value.flavor, out body)) return null;
            return new View { Controller = value, Title = title, Body = body };
        }

        public bool TakeAnnouncement(out View view)
        {
            view = null;
            if (!announcementPending) return false;
            view = Observe();
            if (view == null) return false;
            // Transport refusal does not turn Update into a retry loop.
            announcementPending = false;
            return true;
        }

        public bool OwnsHit(GameObject hit, View view)
        {
            if (hit == null || view == null || !ReferenceEquals(view.Controller, controller) ||
                !SameLoadedScene(controller, hit.transform) || !MenuObservation.Visible(hit.transform)) return false;
            if (MenuObservation.Within(hit.transform, controller.header.transform) ||
                MenuObservation.Within(hit.transform, controller.flavor.transform)) return true;
            // The shipped title does not receive raycasts. Its Paper sibling
            // does. The two bound labels identify their shared text panel;
            // the router handles buttons within that panel before this path.
            var panel = controller.header.transform.parent;
            return panel != null && ReferenceEquals(panel, controller.flavor.transform.parent) &&
                MenuObservation.Within(hit.transform, panel);
        }
    }
}
