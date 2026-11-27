using System;
using HarmonyLib;
using Qud.UI;
using XRL.UI;

namespace Blazon
{
    /// <summary>
    /// Typed access to world creation. Begin selects the quote actually
    /// visible on WorldGenerationScreen in Modern UI, with
    /// WorldCreationProgress.Page as the legacy fallback. NextStep owns the
    /// current StepEntry, and StepProgress owns its detail and count. Two
    /// typed collection slices are replaced atomically under
    /// one stable lifetime: the automatic map announces only a new normalized
    /// step/detail and
    /// supplants older generation speech, while the command-only map can read
    /// the latest counts and quote. Draw's animation glyphs are never read.
    /// </summary>
    public static class BlazonWorldGeneration
    {
        public const string WorldView = "WorldCreationProgress";

        private static bool active;
        private static string quote;

        public static void Begin()
        {
            BlazonBridge bridge = BlazonBridge.Instance;
            if (!bridge.Enabled)
            {
                return;
            }
            bridge.BeginWorldGeneration();
            quote = VisibleModernQuote();
            if (string.IsNullOrEmpty(quote))
            {
                quote = NormalizeQuote(WorldCreationProgress.Page);
            }
            active = true;
        }

        /// <summary>Modern world generation displays its own independently
        /// selected quote, with the last stored line rendered separately as
        /// attribution. Begin runs after that screen has finished showing, so
        /// read the values the player can actually see. Empty or hidden modern
        /// state falls back to WorldCreationProgress.Page for legacy UI.</summary>
        public static string VisibleModernQuote()
        {
            try
            {
                WorldGenerationScreen screen = WorldGenerationScreen.instance;
                if (screen == null || !screen.Visible || screen.quoteText == null)
                {
                    return "";
                }
                string body = BlazonBook.Normalize(screen.quoteText.text ?? "");
                if (string.IsNullOrEmpty(body))
                {
                    return "";
                }
                string attribution = screen.attributionText == null
                    ? ""
                    : BlazonBook.Normalize(screen.attributionText.text ?? "");
                return string.IsNullOrEmpty(attribution)
                    ? body
                    : body + "\n" + attribution;
            }
            catch (Exception)
            {
                return "";
            }
        }

        public static void ObserveNextStep()
        {
            Emit("XRL.UI.WorldCreationProgress.NextStep");
        }

        public static void ObserveStepProgress(string stepText)
        {
            // Qud ends generation with " " then "  " calls solely to pad the
            // progress bar. They change counts but carry no meaningful text.
            if (string.IsNullOrEmpty(Normalize(stepText)))
            {
                return;
            }
            Emit("XRL.UI.WorldCreationProgress.StepProgress");
        }

        private static void Emit(string hook)
        {
            if (!active || string.IsNullOrEmpty(quote)
                || WorldCreationProgress.Steps == null)
            {
                return;
            }
            int index = WorldCreationProgress.CurrentStep;
            if (index < 0 || index >= WorldCreationProgress.Steps.Count)
            {
                return;
            }
            StepEntry entry = WorldCreationProgress.Steps[index];
            if (entry == null || entry.MaxSteps < 1
                || WorldCreationProgress.MaxSteps < 1)
            {
                return;
            }
            string step = Normalize(entry.Text);
            string currentDetail = Normalize(entry.StepText);
            bool hasDetail = !string.IsNullOrEmpty(currentDetail);
            string detail = hasDetail ? currentDetail : step;
            if (string.IsNullOrEmpty(step) || string.IsNullOrEmpty(detail))
            {
                return;
            }
            BlazonBridge.Instance.UpdateWorldGeneration(
                step, detail, hasDetail ? 1 : 0,
                index + 1, WorldCreationProgress.MaxSteps,
                entry.CurrentStep, entry.MaxSteps, quote, hook);
        }

        public static void Sweep(BlazonBridge bridge, string screen)
        {
            if (!active || screen == WorldView)
            {
                return;
            }
            bridge.EndWorldGeneration();
            active = false;
            quote = null;
        }

        /// <summary>A progress label as one sentence, with markup and blank
        /// padding removed. Existing terminal punctuation is preserved.</summary>
        public static string Normalize(string text)
        {
            string normalized = BlazonLists.NormalizeDescription(text ?? "");
            return normalized ?? "";
        }

        /// <summary>The quote page as displayed: stored BookPage lines in
        /// order, markup stripped, wraps and deliberate breaks normalized by
        /// the same pure helpers as a book, without sharing the book
        /// lifetime.</summary>
        public static string NormalizeQuote(BookPage page)
        {
            return page == null
                ? ""
                : BlazonBook.Normalize(BlazonBook.JoinLines(page.Lines));
        }
    }

    [HarmonyPatch(typeof(WorldCreationProgress),
        nameof(WorldCreationProgress.Begin))]
    public static class BlazonPatchWorldGenerationBegin
    {
        public static void Postfix()
        {
            try
            {
                BlazonWorldGeneration.Begin();
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("WorldCreationProgress.Begin", error);
            }
        }
    }

    [HarmonyPatch(typeof(WorldCreationProgress),
        nameof(WorldCreationProgress.NextStep))]
    public static class BlazonPatchWorldGenerationNextStep
    {
        public static void Postfix()
        {
            try
            {
                BlazonWorldGeneration.ObserveNextStep();
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("WorldCreationProgress.NextStep", error);
            }
        }
    }

    [HarmonyPatch(typeof(WorldCreationProgress),
        nameof(WorldCreationProgress.StepProgress))]
    public static class BlazonPatchWorldGenerationStepProgress
    {
        public static void Postfix(string StepText)
        {
            try
            {
                BlazonWorldGeneration.ObserveStepProgress(StepText);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("WorldCreationProgress.StepProgress", error);
            }
        }
    }
}
