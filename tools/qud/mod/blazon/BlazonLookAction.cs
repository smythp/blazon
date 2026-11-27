using System;
using HarmonyLib;
using XRL.UI;
using XRL.World;
using XRL.World.Parts;

namespace Blazon
{
    [HarmonyPatch(typeof(Description), nameof(Description.HandleEvent),
        new Type[] { typeof(InventoryActionEvent) })]
    public static class BlazonLookAction
    {
        [ThreadStatic] private static BlazonLookActions.Token current;

        public sealed class Scope
        {
            internal BlazonLookActions.Token Token, Previous;
        }

        public static void Prefix(Description __instance, InventoryActionEvent E,
            out Scope __state)
        {
            __state = null;
            try
            {
                if (!BlazonBridge.Instance.Enabled || E == null || E.Command != "Look") return;
                __state = new Scope { Previous = current,
                    Token = BlazonLookActions.Begin(__instance.ParentObject) };
                current = __state.Token;
            }
            catch (Exception error) { BlazonBridge.CountError("Look action begin", error); }
        }

        // A void finalizer observes cleanup and leaves the game's exception
        // untouched. Description's .Result keeps the scope live until Hide.
        public static void Finalizer(Scope __state)
        {
            if (__state == null) return;
            try
            {
                BlazonLookActions.End(__state.Token);
                current = __state.Previous;
            }
            catch (Exception error) { BlazonBridge.CountError("Look action end", error); }
        }

        public static void Capture(GameObject go, Look.TooltipInformation text)
        {
            if (current == null) return;
            BlazonLookActions.Capture(current, go, new BlazonLookText(text.DisplayName,
                text.LongDescription, text.WoundLevel, text.FeelingText, text.DifficultyText));
        }

        public static BlazonLookText Claim(string body, string title)
        {
            return BlazonLookActions.Claim(body, title);
        }
    }
}
