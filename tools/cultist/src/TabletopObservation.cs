using System;
using System.Reflection;
using System.Runtime.CompilerServices;
using SecretHistories.Entities;
using SecretHistories.Enums.UI;
using SecretHistories.Infrastructure;
using SecretHistories.UI;
using UnityEngine;
using UnityEngine.Events;
using UnityEngine.UI;

namespace Blazon.Cultist
{
    // The tabletop footer has one icon-only action and populated status counters.
    // Both are admitted through their serialized game components, never names.
    public sealed class TabletopObservation
    {
        private static readonly FieldInfo statusSpec = MenuObservation.RequiredField(
            typeof(StatusBarElementCount), "_spec", typeof(StatusBarElementSpec));

        private sealed class CountEvidence
        {
            public StatusBarElementSpec Spec;
            public TMPro.TextMeshProUGUI Display;
            public string DisplayText;
            public string[] Ids;
            public int[] Values;
        }

        // SetCount is the producer of both the typed values and rendered TMP text.
        // The weak key cannot keep a retired Unity owner alive.
        private readonly ConditionalWeakTable<StatusBarElementCount, CountEvidence> countEvidence =
            new ConditionalWeakTable<StatusBarElementCount, CountEvidence>();

        public sealed class View
        {
            public object Owner;
            public string Kind, MainLabel, SecondaryLabel;
            public int MainValue, SecondaryValue;
            public bool HasSecondary;
            public bool Available;
        }

        public string Outcome { get; private set; }

        private View Refuse(string reason)
        {
            Outcome = reason;
            return null;
        }

        public View Observe(GameObject hit)
        {
            if (hit == null || !MenuObservation.Visible(hit.transform))
                return Refuse("not_tabletop");
            var node = hit.transform;
            for (int depth = 0; node != null && depth < 32; ++depth, node = node.parent)
            {
                var counts = node.GetComponents<StatusBarElementCount>();
                if (counts.Length == 0) continue;
                if (counts.Length != 1) return Refuse("ambiguous_status_owner");
                return Counter(counts[0]);
            }
            if (node != null) return Refuse("ancestry_limit");

            node = hit.transform;
            for (int depth = 0; node != null && depth < 32; ++depth, node = node.parent)
            {
                var stacks = node.GetComponents<StackButton>();
                if (stacks.Length == 0) continue;
                if (stacks.Length != 1) return Refuse("ambiguous_stack_owner");
                return Stack(stacks[0]);
            }
            return Refuse(node == null ? "not_tabletop" : "ancestry_limit");
        }

        private View Stack(StackButton owner)
        {
            if (owner == null || !owner.isActiveAndEnabled || !MenuObservation.Visible(owner.transform))
                return Refuse("stack_hidden");
            var buttons = owner.transform.GetComponents<Button>();
            if (buttons.Length != 1) return Refuse("stack_button_component");
            var button = buttons[0];
            if (button.onClick.GetPersistentEventCount() != 1 ||
                !ReferenceEquals(button.onClick.GetPersistentTarget(0), owner) ||
                button.onClick.GetPersistentMethodName(0) != "StackCards" ||
                button.onClick.GetPersistentListenerState(0) == UnityEventCallState.Off)
                return Refuse("stack_action_binding");
            Outcome = "stack";
            return new View { Owner = button, Kind = "stack",
                Available = button.isActiveAndEnabled && button.IsInteractable() };
        }

        private View Counter(StatusBarElementCount owner)
        {
            if (owner == null || !owner.isActiveAndEnabled || !MenuObservation.Visible(owner.transform))
                return Refuse("counter_hidden");
            var spec = (StatusBarElementSpec)statusSpec.GetValue(owner);
            string[] ids;
            if (!TrySupportedSpec(spec, out ids)) return Refuse("counter_spec");
            CountEvidence evidence;
            if (!countEvidence.TryGetValue(owner, out evidence)) return Refuse("counter_evidence_missing");
            if (!ReferenceEquals(spec, evidence.Spec) || evidence.Ids.Length != ids.Length)
                return Refuse("counter_evidence_binding");
            for (int i = 0; i < ids.Length; ++i)
                if (!String.Equals(ids[i], evidence.Ids[i], StringComparison.Ordinal))
                    return Refuse("counter_evidence_binding");
            if (owner.ElementCount == null || !MenuObservation.Within(owner.ElementCount.transform, owner.transform) ||
                !owner.ElementCount.isActiveAndEnabled || !(owner.ElementCount.alpha > 0f) ||
                !MenuObservation.Visible(owner.ElementCount.transform)) return Refuse("counter_value_binding");
            if (!ReferenceEquals(owner.ElementCount, evidence.Display) ||
                !String.Equals(owner.ElementCount.text, evidence.DisplayText, StringComparison.Ordinal))
                return Refuse("counter_evidence_stale");
            string displayed;
            if (!CardText.TryClean(evidence.DisplayText, out displayed) || String.IsNullOrEmpty(displayed))
                return Refuse("counter_value");
            // SpecialCases can override Format independently of Styles. Validate
            // the supported display from the producer's typed values; do not
            // infer values by parsing formatted text or speak a hidden value.
            string expected = evidence.Values[0].ToString();
            if (ids.Length == 2 && evidence.Values[1] != 0)
                expected += " (" + evidence.Values[1].ToString() + ")";
            if (!String.Equals(displayed, expected, StringComparison.Ordinal))
                return Refuse("counter_value_mismatch");
            var compendium = Watchman.Get<Compendium>();
            string[] labels = new string[ids.Length];
            if (compendium == null) return Refuse("counter_element");
            for (int i = 0; i < ids.Length; ++i)
            {
                if (!compendium.EntityExists<Element>(ids[i])) return Refuse("counter_element");
                var element = compendium.GetEntityById<Element>(ids[i]);
                if (element == null || !element.IsValid() ||
                    !CardText.TryClean(element.Label, out labels[i]) || String.IsNullOrEmpty(labels[i]))
                    return Refuse("counter_label");
            }
            Outcome = "counter";
            return new View {
                Owner = owner, Kind = "counter", MainLabel = labels[0], MainValue = evidence.Values[0],
                SecondaryLabel = ids.Length == 2 ? labels[1] : null,
                SecondaryValue = ids.Length == 2 ? evidence.Values[1] : 0,
                HasSecondary = ids.Length == 2 && evidence.Values[1] != 0
            };
        }

        // Called only by the exact SetCount postfix on Unity's owner thread.
        public void RecordCount(StatusBarElementCount owner, AspectsInContext aspectsInContext)
        {
            if (ReferenceEquals(owner, null)) return;
            countEvidence.Remove(owner);
            var spec = (StatusBarElementSpec)statusSpec.GetValue(owner);
            string[] ids;
            if (!TrySupportedSpec(spec, out ids) || aspectsInContext == null ||
                aspectsInContext.AspectsExtant == null || owner.ElementCount == null) return;
            var values = new int[ids.Length];
            for (int i = 0; i < ids.Length; ++i)
                values[i] = aspectsInContext.AspectsExtant.AspectValue(ids[i]);
            countEvidence.Add(owner, new CountEvidence {
                Spec = spec, Display = owner.ElementCount, DisplayText = owner.ElementCount.text,
                Ids = ids, Values = values
            });
        }

        private static bool TrySupportedSpec(StatusBarElementSpec spec, out string[] ids)
        {
            ids = null;
            if (spec == null || spec.Ids == null || spec.Format == null || spec.Styles == null ||
                (spec.Ids.Count != 1 && spec.Ids.Count != 2) || spec.Format.Count != spec.Ids.Count ||
                spec.Styles.Count != spec.Ids.Count) return false;
            for (int i = 0; i < spec.Ids.Count; ++i)
                if (String.IsNullOrEmpty(spec.Ids[i])) return false;
            if (!String.Equals(spec.Format[0], "{value}", StringComparison.OrdinalIgnoreCase) ||
                !String.Equals(spec.Styles[0], "colour_red_0", StringComparison.Ordinal)) return false;
            if (spec.Ids.Count == 2 &&
                (!String.Equals(spec.Format[1], " ({value})", StringComparison.OrdinalIgnoreCase) ||
                 !String.Equals(spec.Styles[1], "hide_0", StringComparison.Ordinal))) return false;
            ids = new string[spec.Ids.Count];
            spec.Ids.CopyTo(ids);
            return true;
        }
    }
}
