using System;
using SecretHistories.UI;
using UnityEngine;

namespace Blazon.Cultist
{
    // Empty input-slot labels only. SlotDetailsWindow is a separate panel and
    // is deliberately not inferred from ThresholdSphere or SphereSpec data.
    public sealed class SlotObservation
    {
        private readonly SituationObservation situations;
        private readonly Func<string, string> spriteLabel;
        public string Outcome { get; private set; }

        public sealed class View
        {
            public SituationObservation.View Owner { get; internal set; }
            public ThresholdSphere Slot { get; internal set; }
            public TMPro.TMP_Text LabelComponent { get; internal set; }
            public string Label { get; internal set; }
            public string Fingerprint
            { get { return Owner.AnnouncementKey + "|slot:" + Label.Length + ":" + Label; } }
        }

        public SlotObservation(SituationObservation situations, Func<string, string> spriteLabel = null)
        {
            if (situations == null) throw new ArgumentNullException("situations");
            this.situations = situations;
            this.spriteLabel = spriteLabel;
        }

        private View Refuse(string reason) { Outcome = reason; return null; }

        // Root must call with the fresh first GraphicRaycaster hit only, after
        // its card classification. A malformed/occupied slot is terminal.
        public View FromHit(GameObject hit)
        {
            if (hit == null) return Refuse("missing_top_hit");
            Transform node = hit.transform;
            ThresholdSphere slot = null;
            SituationWindow window = null;
            for (int depth = 0; node != null && depth < SituationObservation.AncestorLimit; ++depth, node = node.parent)
            {
                var slots = node.GetComponents<ThresholdSphere>();
                var windows = node.GetComponents<SituationWindow>();
                if (slots.Length > 1 || windows.Length > 1) return Refuse("ambiguous_component");
                if (slots.Length == 1)
                {
                    if (slot != null && !ReferenceEquals(slot, slots[0])) return Refuse("ambiguous_slot");
                    slot = slots[0];
                }
                if (windows.Length == 1)
                {
                    if (window != null && !ReferenceEquals(window, windows[0])) return Refuse("ambiguous_window");
                    window = windows[0];
                }
            }
            if (node != null) return Refuse("ancestor_limit");
            if (slot == null) return Refuse("not_threshold_slot");
            if (window == null) return Refuse("slot_without_window");
            var owner = situations.Observe(window);
            if (owner == null) return Refuse("owner_" + situations.Outcome);
            if (!situations.OwnsSphere(owner, slot)) return Refuse("unowned_slot");
            if (slot.Defunct || !slot.isActiveAndEnabled || slot.ContentsHidden ||
                !MenuObservation.Visible(slot.transform)) return Refuse("slot_hidden");
            if (!slot.IsEmpty()) return Refuse("occupied_slot");
            var labelComponent = slot.SlotLabel;
            string label;
            if (labelComponent == null || !labelComponent.isActiveAndEnabled || !(labelComponent.alpha > 0f) ||
                !MenuObservation.Within(labelComponent.transform, slot.transform) ||
                !MenuObservation.Visible(labelComponent.transform) ||
                !CardText.TryClean(labelComponent.text, out label, spriteLabel) || String.IsNullOrEmpty(label))
                return Refuse("slot_label_unresolved");
            Outcome = "visible_empty_slot";
            return new View { Owner = owner, Slot = slot, LabelComponent = labelComponent, Label = label };
        }
    }
}
