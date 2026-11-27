using System;
using System.Collections.Generic;
using System.Text;
using HarmonyLib;
using XRL.CharacterBuilds.Qud.UI;
using XRL.UI.Framework;

namespace Blazon
{
    /// <summary>
    /// Typed access to the character builder's final summary. The window
    /// renders SummaryBlockData returned by GetSelections in SortOrder, then
    /// SummaryBlockControl disables every block's navigation context. It is
    /// therefore one bounded reading surface, not a semantic list.
    ///
    /// BeforeShow is observed after the window has populated its typed blocks.
    /// Every entry path calls it, including breadcrumbs and "Last". The
    /// ticker emits them after the Embark overlay's active Back/Next context
    /// has settled, so that list announcement cannot immediately interrupt
    /// the complete summary. Leaving the window retires the separate
    /// build_summary_instance.
    /// </summary>
    public static class BlazonBuildSummary
    {
        private static QudBuildSummaryModuleWindow owner;
        private static string pendingBody;
        private static int pendingCount;
        private static bool live;

        public static void Observe(QudBuildSummaryModuleWindow window)
        {
            if (!BlazonBridge.Instance.Enabled || window == null)
            {
                return;
            }
            List<SummaryBlockData> blocks = new List<SummaryBlockData>(
                window.GetSelections());
            int count;
            string body = Compose(blocks, out count);
            if (count == 0 || string.IsNullOrEmpty(body))
            {
                return;
            }
            owner = window;
            pendingBody = body;
            pendingCount = count;
        }

        /// <summary>Titles and descriptions only, in the supplied order.
        /// Separators are punctuation; the spoken heading belongs to the
        /// map. An untitled overall block contributes its description.</summary>
        public static string Compose(IEnumerable<SummaryBlockData> blocks,
            out int count)
        {
            count = 0;
            StringBuilder joined = new StringBuilder();
            if (blocks == null)
            {
                return "";
            }
            foreach (SummaryBlockData block in blocks)
            {
                if (block == null)
                {
                    continue;
                }
                string title = BlazonMarkup.StripLabel(block.Title ?? "");
                string description = BlazonLists.NormalizeDescription(
                    block.Description ?? "");
                if (title.Length == 0 && string.IsNullOrEmpty(description))
                {
                    continue;
                }
                if (joined.Length > 0)
                {
                    char last = joined[joined.Length - 1];
                    joined.Append(last == '.' || last == '!' || last == '?'
                        ? " " : ". ");
                }
                if (title.Length > 0)
                {
                    joined.Append(title);
                    if (!string.IsNullOrEmpty(description))
                    {
                        joined.Append(": ");
                    }
                }
                if (!string.IsNullOrEmpty(description))
                {
                    joined.Append(description);
                }
                count++;
            }
            return joined.ToString();
        }

        public static void Sweep(BlazonBridge bridge)
        {
            bool visible = false;
            try
            {
                // WindowBase.Hide leaves the component active and disables
                // its Canvas. Visible is Qud's authoritative window state.
                visible = owner != null && owner.Visible;
            }
            catch (Exception)
            {
                visible = false;
            }
            if (!visible)
            {
                owner = null;
                pendingBody = null;
                pendingCount = 0;
                if (live)
                {
                    bridge.EndBuildSummary();
                    live = false;
                }
                return;
            }
            if (!string.IsNullOrEmpty(pendingBody) && pendingCount > 0)
            {
                bridge.EmitBuildSummary(pendingCount, pendingBody);
                pendingBody = null;
                pendingCount = 0;
                live = true;
            }
        }
    }

    [HarmonyPatch(typeof(QudBuildSummaryModuleWindow),
        nameof(QudBuildSummaryModuleWindow.BeforeShow))]
    public static class BlazonPatchBuildSummaryBeforeShow
    {
        public static void Postfix(QudBuildSummaryModuleWindow __instance)
        {
            try
            {
                BlazonBuildSummary.Observe(__instance);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("QudBuildSummaryModuleWindow.BeforeShow", error);
            }
        }
    }
}
