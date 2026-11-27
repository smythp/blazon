using System;
using System.Collections.Generic;
using XRL;
using XRL.World;
using XRL.World.Effects;
using XRL.World.Parts;

namespace Blazon
{
    /// <summary>
    /// The player's conditions, announced as they change: the effects the
    /// ability bar lists, by the text it shows (AbilityBar.cs:239-246: not
    /// SuppressInStageDisplay, Duration above zero, a non-empty
    /// GetDescription) and the stomach's hunger and thirst words
    /// (Stomach.FoodStatus / WaterStatus, the same words F10 reads). Polled
    /// from the ticker every PollFrames frames on the Stage, read and
    /// compared on the game thread (BlazonGameThread.RunSingleton). Each
    /// change gets its own instance, such as "Wet" or "no longer Bleeding,
    /// Hungry". The map queues changes in a separate category so that the
    /// next turn's log and step announcements cannot cut them off. The first
    /// read of a player or a new body seeds the baseline silently.
    ///
    /// Two pools, read in one pass and emitted as two collections. The
    /// liquid coatings (IsCoating: LiquidCovered, LiquidStained, Wading) are
    /// one environmental state that can change several times a second along
    /// a shoreline. Grouping changes such as "slimy" and "no longer slimy"
    /// in qud.coating.state lets the newest state replace both queued and
    /// speaking announcements. Other effects such as bleeding, fear,
    /// metabolism, hunger and thirst stay in
    /// qud.condition.state, queued and retained, and a poll that changes both
    /// emits both.
    /// </summary>
    public static class BlazonConditions
    {
        public const int PollFrames = 10;

        private static int frame;
        private static bool seeded;
        private static GameObject seededPlayer;
        private static List<string> lastEffects = new List<string>();
        private static List<string> lastCoatings = new List<string>();
        private static string lastFood = "";
        private static string lastWater = "";

        /// <summary>Once per ticker frame (Unity thread).</summary>
        public static void Check(BlazonBridge bridge, string screen)
        {
            if (!bridge.Enabled)
            {
                return;
            }
            frame++;
            if (frame % PollFrames != 0)
            {
                return;
            }
            if (screen != BlazonGameThread.StageView)
            {
                // Conditions change only while the game thread runs turns,
                // and it runs them on the Stage; elsewhere it is blocked in
                // a screen and there is nothing to compare.
                return;
            }
            // The singleton queue holds one check and drops it on load or new
            // game. A separate pending flag would stay set after the queue was
            // cleared and prevent future checks.
            BlazonGameThread.RunSingleton("BlazonConditions.Check", "BlazonConditions",
                delegate { CheckNow(bridge); });
        }

        private static void CheckNow(BlazonBridge bridge)
        {
            GameObject player = The.Player;
            if (player == null)
            {
                seeded = false;
                seededPlayer = null;
                return;
            }
            List<string> effects = new List<string>();
            List<string> coatings = new List<string>();
            ReadEffects(player, effects, coatings);
            string food;
            string water;
            ReadStomach(player, out food, out water);
            if (!seeded || player != seededPlayer)
            {
                lastEffects = effects;
                lastCoatings = coatings;
                lastFood = food;
                lastWater = water;
                seeded = true;
                seededPlayer = player;
                return;
            }
            string body = ComposeChanges(lastEffects, effects, lastFood, food, lastWater, water);
            // The coating body is the whole state, so it is only worth
            // sending when the set of coatings itself changed; the same
            // coatings in any order are the same state and would be a
            // repeat.
            string coating = SameNames(lastCoatings, coatings)
                ? ""
                : ComposeCoating(lastCoatings, coatings);
            lastEffects = effects;
            lastCoatings = coatings;
            lastFood = food;
            lastWater = water;
            if (body.Length > 0)
            {
                // The serious change leads: it is queued and retained, and a
                // coating arriving behind it never cuts it.
                bridge.EmitCondition(body);
            }
            if (coating.Length > 0)
            {
                bridge.EmitCoating(coating);
            }
        }

        /// <summary>The effects the ability bar would show, by the text
        /// it shows (AbilityBar.cs:239-246). The effect must have
        /// SuppressInStageDisplay unset, Duration above zero and a nonempty
        /// GetDescription. Hidden effects such as unseen RealityStabilized and
        /// the player's Burning and Frozen return null and stay silent. Effects
        /// keep list order, with duplicates removed and liquid coatings separated
        /// from ordinary conditions (IsCoating).</summary>
        public static void ReadEffects(GameObject player, List<string> conditions,
            List<string> coatings)
        {
            if (player.Effects == null)
            {
                return;
            }
            // GameObject.Effects is an XRL.Collections.Rack, enumerated
            // like the ability bar does (AbilityBar.cs:239).
            foreach (Effect effect in player.Effects)
            {
                if (effect == null || effect.SuppressInStageDisplay() || effect.Duration <= 0)
                {
                    continue;
                }
                string description = effect.GetDescription();
                if (string.IsNullOrEmpty(description))
                {
                    continue;
                }
                string name = BlazonMarkup.StripLabel(description);
                if (name.Length == 0)
                {
                    continue;
                }
                List<string> names = IsCoating(effect) ? coatings : conditions;
                if (!names.Contains(name))
                {
                    names.Add(name);
                }
            }
        }

        /// <summary>The environmental liquid pool, by the effect's own type
        /// and never by its English text: what the player is covered in
        /// (LiquidCovered), stained by (LiquidStained), and standing in
        /// (Wading). A covering is named for its liquid mixture
        /// (LiquidVolume.SmearedName: "slimy wet", "bloody slimy wet",
        /// "salty slimy"), so its text changes as the mixture does and no
        /// word list could recognize it. Wading belongs in this pool because
        /// the same shoreline steps apply and remove the covering within
        /// fractions of a second, and wading calls for no player action.</summary>
        public static bool IsCoating(Effect effect)
        {
            return effect is LiquidCovered || effect is LiquidStained || effect is Wading;
        }

        private static void ReadStomach(GameObject player, out string food, out string water)
        {
            food = "";
            water = "";
            Stomach stomach = player.GetPart<Stomach>();
            if (stomach == null)
            {
                return;
            }
            food = BlazonMarkup.StripLabel(stomach.FoodStatus() ?? "");
            water = BlazonMarkup.StripLabel(stomach.WaterStatus() ?? "");
        }

        /// <summary>The same names, in any order: the names in one list are
        /// already unique, so an equal count and containment is set
        /// equality.</summary>
        public static bool SameNames(List<string> before, List<string> after)
        {
            if (before.Count != after.Count)
            {
                return false;
            }
            foreach (string name in after)
            {
                if (!before.Contains(name))
                {
                    return false;
                }
            }
            return true;
        }

        /// <summary>What changed in the ordinary conditions, in one body
        /// (mirrored as compose_condition_changes): effects gained by name,
        /// effects lost as "no longer &lt;name&gt;", then a changed hunger
        /// word, then a changed thirst word, comma-separated; empty when
        /// nothing changed.</summary>
        public static string ComposeChanges(List<string> before, List<string> after,
            string foodBefore, string foodAfter, string waterBefore, string waterAfter)
        {
            List<string> parts = new List<string>();
            foreach (string name in after)
            {
                if (!before.Contains(name))
                {
                    parts.Add(name);
                }
            }
            foreach (string name in before)
            {
                if (!after.Contains(name))
                {
                    parts.Add("no longer " + name);
                }
            }
            if (foodAfter != foodBefore && foodAfter.Length > 0)
            {
                parts.Add(foodAfter);
            }
            if (waterAfter != waterBefore && waterAfter.Length > 0)
            {
                parts.Add(waterAfter);
            }
            return string.Join(", ", parts.ToArray());
        }

        /// <summary>The whole coating state, not the change to it (mirrored
        /// as compose_coating): every coating the player carries now, in the
        /// effect list's order, or an explicit empty state covering both
        /// liquid coatings and wading. Self-contained on purpose - a
        /// coating announcement replaces the pending and the speaking one of
        /// its own category, so the one that survives has to state the
        /// current state by itself; a delta would let a dropped step leave
        /// the listener believing a coating that is gone.</summary>
        public static string ComposeCoating(List<string> before, List<string> after)
        {
            if (after.Count > 0)
            {
                return string.Join(", ", after.ToArray());
            }
            // Earlier removals may have been supplanted. Naming only the
            // immediately previous set would leave those removals unstated.
            return before.Count == 0 ? "" : "No liquid coatings; not wading.";
        }
    }
}
