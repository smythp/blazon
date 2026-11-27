using System;
using System.Reflection;
using HarmonyLib;
using Qud.UI;
using XRL.UI.Framework;

namespace Blazon
{
    /// <summary>
    /// The character sheet's saved point balances, fed to BlazonSheetPoints
    /// from the tabs' own render calls. The Skills tab draws "Skill Points
    /// (SP)" from GO.GetStat("SP").Value in UpdateData
    /// (SkillsAndPowersStatusScreen.cs:338), which ShowScreen and every
    /// purchase (SkillsAndPowersLine.Accept, :79) call on Unity's thread
    /// after the game thread's work has returned. The Attributes and Powers
    /// tab draws "Attribute Points" and "&lt;term&gt; Points" from
    /// GO.Stat("AP") and GO.Stat("MP") in UpdateViewFromData
    /// (CharacterStatusScreen.cs:253-261), which ShowScreen, raising an
    /// attribute, ranking a mutation and Buy Mutation all call the same way
    /// (:343-429). The postfixes read the values at that same moment
    /// so the spoken balance matches the header.
    ///
    /// Whether the tab offers mutations is the mutations panel's own state:
    /// ShowScreen disables mutationsPanelCanvas, and offers no Buy Mutation,
    /// for True Kin without mutations (:510-532). It is read through
    /// reflection so this file names no UIModule type.
    /// </summary>
    public static class BlazonSheet
    {
        private static readonly FieldInfo MutationsPanelField =
            AccessTools.Field(typeof(CharacterStatusScreen), "mutationsPanelCanvas");

        public static void Sweep(BlazonBridge bridge, string view)
        {
            if (!bridge.Enabled)
            {
                return;
            }
            BlazonSheetPoints.Sweep(bridge, BlazonTabs.ActiveTab(view));
        }

        /// <summary>A semantic list began: if it belongs to the shown tab,
        /// that tab's balance may speak behind it.</summary>
        public static void AfterListBegin(BlazonBridge bridge, string role,
            FrameworkScroller scroller)
        {
            if (!bridge.Enabled || scroller == null)
            {
                return;
            }
            object owner = null;
            if (role == "skills")
            {
                owner = scroller.GetComponentInParent<SkillsAndPowersStatusScreen>();
            }
            else if (role == "attributes-primary" || role == "attributes-secondary"
                || role == "attributes-resistances" || role == "mutations"
                || role == "effects")
            {
                owner = scroller.GetComponentInParent<CharacterStatusScreen>();
            }
            if (owner == null)
            {
                return;
            }
            BlazonSheetPoints.AfterListBegin(bridge, owner, BlazonTabs.ActiveTab(CurrentView()));
        }

        /// <summary>F10 on the sheet: the shown tab's balance again, after
        /// the vitals.</summary>
        public static void Restate(BlazonBridge bridge)
        {
            if (!bridge.Enabled)
            {
                return;
            }
            BlazonSheetPoints.Restate(bridge, BlazonTabs.ActiveTab(CurrentView()));
        }

        internal static void ObserveSkills(SkillsAndPowersStatusScreen screen, bool shown)
        {
            // Prewarm clears StatusScreensScreen.GO; a tab drawn then is not
            // the player's.
            if (screen == null || screen.GO == null || StatusScreensScreen.GO == null)
            {
                return;
            }
            XRL.World.Statistic stat = screen.GO.GetStat("SP");
            if (stat == null)
            {
                return;
            }
            SheetPoints points = SheetPoints.ForSkills(stat.Value);
            if (shown)
            {
                BlazonSheetPoints.Present(screen, points);
            }
            else
            {
                BlazonSheetPoints.Observe(screen, points);
            }
        }

        internal static void ObserveAttributes(CharacterStatusScreen screen, bool shown)
        {
            // ShowScreen hands the tab StatusScreensScreen.GO, the value its
            // private GO holds; Prewarm clears it first.
            XRL.World.GameObject player = StatusScreensScreen.GO;
            if (screen == null || player == null)
            {
                return;
            }
            bool offered = true;
            UnityEngine.Behaviour panel = MutationsPanelField == null
                ? null
                : MutationsPanelField.GetValue(screen) as UnityEngine.Behaviour;
            if (panel != null)
            {
                offered = panel.enabled;
            }
            SheetPoints points = SheetPoints.ForAttributes(player.Stat("AP"),
                player.Stat("MP"),
                BlazonMarkup.StripLabel(screen.mutationTermCapital ?? ""), offered);
            if (shown)
            {
                BlazonSheetPoints.Present(screen, points);
            }
            else
            {
                BlazonSheetPoints.Observe(screen, points);
            }
        }

        private static string CurrentView()
        {
            GameManager manager = GameManager.Instance;
            return manager == null ? null : manager.CurrentGameView;
        }
    }

    [HarmonyPatch(typeof(SkillsAndPowersStatusScreen),
        nameof(SkillsAndPowersStatusScreen.UpdateData))]
    public static class BlazonPatchSkillPointsDrawn
    {
        public static void Postfix(SkillsAndPowersStatusScreen __instance)
        {
            try
            {
                BlazonSheet.ObserveSkills(__instance, false);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("SkillsAndPowersStatusScreen.UpdateData", error);
            }
        }
    }

    [HarmonyPatch(typeof(SkillsAndPowersStatusScreen),
        nameof(SkillsAndPowersStatusScreen.ShowScreen))]
    public static class BlazonPatchSkillsShown
    {
        public static void Postfix(SkillsAndPowersStatusScreen __instance)
        {
            try
            {
                BlazonSheet.ObserveSkills(__instance, true);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("SkillsAndPowersStatusScreen.ShowScreen", error);
            }
        }
    }

    [HarmonyPatch(typeof(CharacterStatusScreen),
        nameof(CharacterStatusScreen.UpdateViewFromData))]
    public static class BlazonPatchAttributePointsDrawn
    {
        public static void Postfix(CharacterStatusScreen __instance)
        {
            try
            {
                BlazonSheet.ObserveAttributes(__instance, false);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("CharacterStatusScreen.UpdateViewFromData", error);
            }
        }
    }

    [HarmonyPatch(typeof(CharacterStatusScreen),
        nameof(CharacterStatusScreen.ShowScreen))]
    public static class BlazonPatchAttributesShown
    {
        public static void Postfix(CharacterStatusScreen __instance)
        {
            try
            {
                BlazonSheet.ObserveAttributes(__instance, true);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("CharacterStatusScreen.ShowScreen", error);
            }
        }
    }
}
