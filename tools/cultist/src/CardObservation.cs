using System;
using System.Collections.Generic;
using System.Linq;
using SecretHistories.Core;
using SecretHistories.Entities;
using SecretHistories.UI;

namespace Blazon.Cultist
{
    // Mirrors TokenDetailsWindow's player-visible aspect list without retaining
    // game identities. The caller must check IsShrouded before entering here.
    public static class CardObservation
    {
        public const int AspectLimit = 16;
        private const int AspectScanLimit = 64;

        public sealed class Aspect
        {
            public string Label { get; private set; }
            public int Level { get; private set; }
            internal string SortGroup { get; private set; }
            internal string SortOrder { get; private set; }

            internal Aspect(string label, int level, string sortGroup, string sortOrder)
            {
                Label = label;
                Level = level;
                SortGroup = sortGroup;
                SortOrder = sortOrder;
            }
        }

        public sealed class View
        {
            public string Name { get; private set; }
            public string Description { get; private set; }
            public Aspect[] Aspects { get; private set; }
            public bool AspectsAvailable { get; private set; }

            internal View(string name, string description, Aspect[] aspects, bool aspectsAvailable = true)
            {
                Name = name;
                Description = description;
                Aspects = aspects;
                AspectsAvailable = aspectsAvailable;
            }
        }

        public static bool TryCapture(ElementStack stack, Func<string, string> spriteLabel,
            out View view, out string outcome)
        {
            view = null;
            outcome = "text_cleanup";
            string name, description;
            if (!CardText.TryClean(stack.MetafictionalLabel, out name, spriteLabel) ||
                !CardText.TryClean(stack.Description, out description, spriteLabel))
                return false;

            // Optional aspect evidence must never silence otherwise readable text.
            view = new View(name, description, new Aspect[0], false);

            // TokenDetailsWindow uses GetAspects(false), then displays per-card
            // levels by dividing the stack-total aspects by Quantity. Copy first:
            // DivideByQuantity must not mutate ElementStack's operable dictionary.
            int quantity = stack.Quantity;
            if (quantity <= 0) { outcome = "quantity_invalid"; return true; }
            var aspects = new AspectsDictionary(stack.GetAspects(false));
            if (aspects.Count > AspectScanLimit) { outcome = "aspects_scan_limit"; return true; }
            aspects.DivideByQuantity(quantity);

            var compendium = Watchman.Get<Compendium>();
            if (compendium == null) { outcome = "compendium_missing"; return true; }
            var visible = new List<Aspect>();
            foreach (var entry in aspects)
            {
                var element = compendium.GetEntityById<Element>(entry.Key);
                // This is the same visibility test as AspectsDisplay. Hidden
                // elements are rejected before their localized label is read.
                if (element == null || !element.IsValid() || element.IsHidden) continue;
                string label;
                if (!CardText.TryClean(element.Label, out label, spriteLabel) ||
                    String.IsNullOrEmpty(label))
                { outcome = "aspect_label_cleanup"; return true; }
                visible.Add(new Aspect(label, entry.Value,
                    element.GetSortGroup(), element.GetSortOrder()));
                if (visible.Count > AspectLimit) { outcome = "visible_aspects_limit"; return true; }
            }

            // LINQ ordering is stable, matching AspectsDisplay for equal keys.
            var ordered = visible.OrderBy(item => item.SortGroup)
                .ThenBy(item => item.SortOrder)
                .ThenByDescending(item => item.Level)
                .ToArray();
            view = new View(name, description, ordered);
            outcome = "visible_clean";
            return true;
        }
    }
}
