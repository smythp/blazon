using System;
using Qud.UI;
using XRL.UI.Framework;

namespace Blazon
{
    /// <summary>
    /// Reconciles the character sheet's active tab from typed sheet state.
    /// The tab strip is a ButtonBar, not the active tab's FrameworkScroller,
    /// and fighting for qud.ui-list.state would retire that list. A distinct
    /// collection therefore announces the tab on sheet entry and change and
    /// retires when the sheet is no longer the current game view.
    /// </summary>
    public static class BlazonTabs
    {
        private const string SheetView = "StatusScreensScreen";

        private static StatusScreensScreen currentSheet;
        private static int currentScreen = -1;
        private static string currentLabel;
        private static int currentIndex;
        private static int currentCount;
        private static long currentNumber;

        /// <summary>The tab the sheet shows while it is the current view,
        /// else null.</summary>
        public static IStatusScreen ActiveTab(string view)
        {
            StatusScreensScreen sheet;
            int screen;
            int position;
            int count;
            IStatusScreen tab;
            Resolve(view, out sheet, out screen, out position, out count, out tab);
            return tab;
        }

        private static void Resolve(string view, out StatusScreensScreen sheet,
            out int screen, out int position, out int count, out IStatusScreen tab)
        {
            sheet = null;
            screen = -1;
            position = 0;
            count = 0;
            tab = null;
            try
            {
                sheet = SingletonWindowBase<StatusScreensScreen>.instance;
                if (view == SheetView && sheet != null && sheet.isActiveAndEnabled
                    && sheet.Screens != null && sheet.Screens.Count > 0)
                {
                    screen = sheet.CurrentScreen % sheet.Screens.Count;
                    if (screen < 0)
                    {
                        screen += sheet.Screens.Count;
                    }
                    for (int i = 0; i < sheet.Screens.Count; i++)
                    {
                        UnityEngine.Transform transform = sheet.Screens[i];
                        if (transform == null)
                        {
                            continue;
                        }
                        count++;
                        if (i == screen)
                        {
                            position = count;
                            tab = transform.GetComponent<IStatusScreen>();
                        }
                    }
                }
            }
            catch (Exception)
            {
                tab = null;
            }
        }

        public static void Sweep(BlazonBridge bridge, string view)
        {
            if (!bridge.Enabled)
            {
                return;
            }
            StatusScreensScreen sheet;
            string label = null;
            int screen;
            int position;
            int count;
            IStatusScreen tab;
            Resolve(view, out sheet, out screen, out position, out count, out tab);
            try
            {
                label = tab == null ? null
                    : BlazonMarkup.StripLabel(tab.GetTabString() ?? "");
            }
            catch (Exception)
            {
                label = null;
            }
            if (string.IsNullOrEmpty(label) || position < 1 || count < 1)
            {
                Retire(bridge);
                return;
            }
            if (sheet == currentSheet && screen == currentScreen
                && label == currentLabel && position == currentIndex
                && count == currentCount)
            {
                return;
            }
            currentNumber = bridge.EmitTab(label, position, count);
            currentSheet = sheet;
            currentScreen = screen;
            currentLabel = label;
            currentIndex = position;
            currentCount = count;
        }

        private static void Retire(BlazonBridge bridge)
        {
            long number = currentNumber;
            currentSheet = null;
            currentScreen = -1;
            currentLabel = null;
            currentIndex = 0;
            currentCount = 0;
            currentNumber = 0;
            if (number != 0)
            {
                bridge.EndTab(number);
            }
        }
    }
}
