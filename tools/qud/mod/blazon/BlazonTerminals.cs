using System;
using System.Collections.Generic;
using System.Text;
using HarmonyLib;
using Qud.UI;
using XRL.UI;
using XRL.UI.Framework;

namespace Blazon
{
    /// <summary>
    /// Semantic surface for CyberneticsTerminalScreen. The screen's scroller
    /// is not an ordinary row list: GetMenuItems yields the rendered terminal
    /// text first (OptionID -1), then the actionable TerminalScreen.Options.
    /// Qud selects row 1 when it shows the page, so the spoken option index is
    /// selectedPosition - 1. A later move to row 0 therefore remains index -1
    /// and reports the body text as the focused row rather than aliasing option
    /// 0. TerminalScreen subclasses mutate CurrentScreen and Options on
    /// activation, and CyberneticsTerminalScreen.Show rebuilds the scroller
    /// after each transition; a content fingerprint makes those rebuilds new
    /// lifetimes while pure selection changes emit focus only.
    /// </summary>
    public static class BlazonTerminals
    {
        private const string View = "CyberneticsTerminalScreen";

        private static CyberneticsTerminalScreen current;
        private static long currentNumber;
        private static string currentFingerprint;

        public static void Observe(CyberneticsTerminalScreen screen)
        {
            // Show() has finished rebuilding the scroller, footer, and
            // selection, so this hook is authoritative for content changes.
            Observe(BlazonBridge.Instance, screen, true);
        }

        public static void Sweep(BlazonBridge bridge, string view)
        {
            if (!bridge.Enabled)
            {
                return;
            }
            if (view != View)
            {
                Retire(bridge);
                return;
            }
            CyberneticsTerminalScreen screen = SingletonWindowBase<CyberneticsTerminalScreen>.instance;
            if (screen == null || !screen.isActiveAndEnabled)
            {
                Retire(bridge);
                return;
            }
            // A page transition mutates CurrentScreen on a worker before
            // Show() rebuilds the rows. The ticker may update stable focus,
            // but it must not publish a changed content fingerprint from that
            // half-transitioned interval.
            Observe(bridge, screen, false);
        }

        public static void Retire(BlazonBridge bridge)
        {
            long number = currentNumber;
            current = null;
            currentNumber = 0;
            currentFingerprint = null;
            if (number != 0)
            {
                bridge.EndTerminal(number);
            }
        }

        private static void Observe(BlazonBridge bridge,
            CyberneticsTerminalScreen screen, bool acceptContentChange)
        {
            if (!bridge.Enabled || screen == null)
            {
                return;
            }
            string body;
            string footer;
            List<string> options;
            int selected;
            if (!Resolve(screen, out body, out footer, out options, out selected))
            {
                // A ticker read may fail while Qud is rebuilding these
                // objects on its worker. Only the completed Show() hook may
                // interpret invalid content as retirement.
                if (acceptContentChange && screen == current)
                {
                    Retire(bridge);
                }
                return;
            }
            string fingerprint = Fingerprint(body, footer, options);
            if (screen != current || fingerprint != currentFingerprint)
            {
                if (!acceptContentChange)
                {
                    return;
                }
                // A terminal is modal. Retire any hover tooltip and look-mode
                // cursor before its collections begin so neither can shadow
                // the terminal on the read command.
                bridge.EndLook();
                bridge.EndCursor();
                currentNumber = bridge.BeginTerminal(body, footer, options, selected);
                current = screen;
                currentFingerprint = fingerprint;
                return;
            }
            if (currentNumber == 0)
            {
                return;
            }
            if (selected == -1)
            {
                bridge.UpdateTerminalFocus(currentNumber, body, -1);
            }
            else if (selected >= 0 && selected < options.Count)
            {
                bridge.UpdateTerminalFocus(currentNumber, options[selected], selected);
            }
        }

        private static bool Resolve(CyberneticsTerminalScreen screen, out string body,
            out string footer, out List<string> options, out int selected)
        {
            body = null;
            footer = null;
            options = null;
            selected = -1;
            if (screen.displayScroller == null)
            {
                return false;
            }
            List<string> labels = new List<string>();
            try
            {
                foreach (FrameworkDataElement element in screen.GetMenuItems())
                {
                    CyberneticsTerminalLineData line =
                        element as CyberneticsTerminalLineData;
                    if (line == null)
                    {
                        continue;
                    }
                    string text = BlazonMarkup.Strip(line.Text ?? "").Trim();
                    if (line.OptionID < 0)
                    {
                        if (body == null && text.Length > 0)
                        {
                            body = text;
                        }
                        continue;
                    }
                    string label = BlazonMarkup.StripLabel(line.Text ?? "");
                    if (label.Length == 0)
                    {
                        return false;
                    }
                    labels.Add(label);
                }
            }
            catch (Exception)
            {
                return false;
            }
            if (string.IsNullOrEmpty(body))
            {
                return false;
            }
            footer = BlazonMarkup.Strip(screen.FooterText ?? "").Trim();
            options = labels;
            if (labels.Count == 0)
            {
                return true;
            }
            int row = SelectedRow(screen);
            selected = row - 1;
            return true;
        }

        private static int SelectedRow(CyberneticsTerminalScreen screen)
        {
            try
            {
                if (screen.displayScroller.scrollContext != null)
                {
                    return screen.displayScroller.scrollContext.selectedPosition;
                }
            }
            catch (Exception)
            {
            }
            return screen.displayScroller.selectedPosition;
        }

        private static string Fingerprint(string body, string footer, List<string> options)
        {
            StringBuilder key = new StringBuilder();
            key.Append(body).Append('\u0001').Append(footer ?? "");
            foreach (string option in options)
            {
                key.Append('\u0001').Append(option);
            }
            return key.ToString();
        }
    }

    [HarmonyPatch(typeof(CyberneticsTerminalScreen), nameof(CyberneticsTerminalScreen.Show))]
    public static class BlazonPatchCyberneticsTerminalShow
    {
        public static void Postfix(CyberneticsTerminalScreen __instance)
        {
            try
            {
                BlazonTerminals.Observe(__instance);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("CyberneticsTerminalScreen.Show", error);
            }
        }
    }

    [HarmonyPatch(typeof(CyberneticsTerminalScreen), nameof(CyberneticsTerminalScreen.Hide))]
    public static class BlazonPatchCyberneticsTerminalHide
    {
        public static void Postfix()
        {
            try
            {
                BlazonTerminals.Retire(BlazonBridge.Instance);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("CyberneticsTerminalScreen.Hide", error);
            }
        }
    }
}
