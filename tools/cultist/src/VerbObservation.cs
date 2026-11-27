using System;
using SecretHistories.Entities;
using SecretHistories.Manifestations;
using SecretHistories.UI;

namespace Blazon.Cultist
{
    // The closed action icon's name belongs to its actual Verb. Situation.Label
    // would create a notes sphere and read the latest recipe note instead.
    public static class VerbObservation
    {
        public static string Label(Token token, Situation situation)
        {
            if (token == null || situation == null || !token.isActiveAndEnabled || token.Defunct ||
                !MenuObservation.Visible(token.transform) || situation.Defunct || situation.IsShrouded ||
                !situation.IsValid() || !token.IsValid()) return null;
            var icon = token.GetManifestation() as VerbManifestation;
            if (icon == null || !icon.isActiveAndEnabled || !MenuObservation.Visible(icon.transform) ||
                !MenuObservation.Within(icon.transform, token.transform)) return null;
            var verb = situation.Verb;
            string label;
            return verb != null && CardText.TryClean(verb.Label, out label) && !String.IsNullOrEmpty(label) ? label : null;
        }
    }
}
