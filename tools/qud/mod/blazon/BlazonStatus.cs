using System;
using System.Collections.Generic;
using System.Text;
using Qud.UI;
using XRL;
using XRL.Rules;
using XRL.UI;
using XRL.UI.Framework;
using XRL.World;
using XRL.World.Parts;

namespace Blazon
{
    /// <summary>
    /// Two on-demand readouts for the status and controls the game displays
    /// on screen.
    ///
    /// F10, vitals: the top bar's numbers from the same typed player state
    /// PlayerStatusBar renders (PlayerStatusBar.cs:321-451) - hit points,
    /// level and experience toward the next level, the hunger and thirst
    /// words, temperature, carried weight and drams, quickness, move speed,
    /// armor, dodge and mental armor, the zone, and the calendar.
    ///
    /// F11, hints: the current screen's own hint legend - the MenuOption
    /// descriptions every navigation context declares
    /// (NavigationController.GetMenuOptions walks the active context chain;
    /// the bottom bar of the character sheet, Options, pick lists and the
    /// book render exactly this list) - spoken as "key: action" pairs; on
    /// the map, where no context declares any, the ability hotbar instead,
    /// numbered as the bar numbers its slots, with a toggle's state and a
    /// cooldown when there is one.
    ///
    /// Both compose one body in C#, like the ring scan, and emit it as a
    /// fresh instance the map speaks at once; the maps' commands are not
    /// the read key's, so a stale readout never answers F4.
    /// </summary>
    public static class BlazonStatus
    {
        public static void Vitals(BlazonBridge bridge)
        {
            if (!bridge.Enabled)
            {
                return;
            }
            // Stats, liquids and the calendar are game state: read them on
            // the game thread (BlazonGameThread), emit from there.
            BlazonGameThread.Run("BlazonStatus.Vitals", delegate
            {
                string body = ComposeVitals(The.Player);
                if (body.Length > 0)
                {
                    bridge.EmitVitals(body);
                }
            });
            // On the character sheet the read above ran inline, so the
            // shown tab's saved point balance queues behind the vitals. It
            // was kept when the tab drew it, so nothing more is read from
            // the game here; off the sheet there is none to restate.
            BlazonSheet.Restate(bridge);
        }

        public static void Hints(BlazonBridge bridge, string screen)
        {
            if (!bridge.Enabled)
            {
                return;
            }
            // The legend is UI state (NavigationController and the
            // screens' hotkey bars) and is read here on the UI thread; the
            // ability list is game state and is read on the game thread,
            // which only drains its queue while a game is running and
            // waiting for input - so the map is the one place it is asked,
            // and every other screen without a legend answers at once.
            string legend = ComposeLegend();
            if (legend.Length > 0)
            {
                bridge.EmitHints(legend);
                return;
            }
            if (screen != "Stage" || The.Player == null)
            {
                bridge.EmitHints("No hints for this screen.");
                return;
            }
            // Unity's UI thread rewrites the hotbar page on resize or page turn.
            // Snapshot it here before queuing the game-thread read.
            int offset;
            int perPage;
            ReadAbilityPage(out offset, out perPage);
            BlazonGameThread.Run("BlazonStatus.Hints", delegate
            {
                string body = ComposeAbilities(The.Player, offset, perPage);
                bridge.EmitHints(body.Length > 0 ? body : "No hints for this screen.");
            });
        }

        public static string ComposeVitals(GameObject player)
        {
            if (player == null)
            {
                return "";
            }
            List<string> parts = new List<string>();
            try
            {
                parts.Add("HP " + player.hitpoints + " of " + player.baseHitpoints);
            }
            catch (Exception)
            {
            }
            try
            {
                int level = player.Stat("Level");
                int xp = player.Stat("XP");
                int next = Leveler.GetXPForLevel(level + 1);
                parts.Add("Level " + level + ", XP " + xp + " of " + next);
            }
            catch (Exception)
            {
            }
            try
            {
                Stomach stomach = player.GetPart<Stomach>();
                if (stomach != null)
                {
                    string food = BlazonMarkup.StripLabel(stomach.FoodStatus() ?? "");
                    string water = BlazonMarkup.StripLabel(stomach.WaterStatus() ?? "");
                    string status = (food + (food.Length > 0 && water.Length > 0 ? ", " : "") + water).Trim();
                    if (status.Length > 0)
                    {
                        parts.Add(status);
                    }
                }
            }
            catch (Exception)
            {
            }
            try
            {
                if (player.Physics != null)
                {
                    parts.Add("Temperature " + player.Physics.Temperature);
                }
            }
            catch (Exception)
            {
            }
            try
            {
                parts.Add("Weight " + player.GetCarriedWeight() + " of "
                    + player.GetMaxCarriedWeight() + " pounds, "
                    + player.GetFreeDrams() + " drams");
            }
            catch (Exception)
            {
            }
            try
            {
                // As the bar renders them (PlayerStatusBar.UpdateStat,
                // :183-193): Statistic.GetDisplayValue for quickness, move
                // speed (an inverse-benefit stat, shown as 200 minus the
                // value) and armor; DV and MA through Stats.GetCombatDV and
                // GetCombatMA, which add the base 6 and 4 and the Agility
                // and Willpower modifiers. For example, raw dodge, mental armor
                // and movement speed of 0, 0 and 80 may display as 7, 4 and 120.
                parts.Add("Quickness " + player.GetStat("Speed").GetDisplayValue()
                    + ", move speed " + player.GetStat("MoveSpeed").GetDisplayValue()
                    + ", armor " + player.GetStat("AV").GetDisplayValue()
                    + ", dodge " + Stats.GetCombatDV(player)
                    + ", mental armor " + Stats.GetCombatMA(player));
            }
            catch (Exception)
            {
            }
            try
            {
                Zone zone = player.CurrentZone;
                if (zone != null)
                {
                    string where = BlazonMarkup.StripLabel(zone.DisplayName ?? "");
                    if (where.Length > 0)
                    {
                        parts.Add(where);
                    }
                }
            }
            catch (Exception)
            {
            }
            try
            {
                parts.Add(BlazonMarkup.StripLabel(Calendar.GetTime() + ", " + Calendar.GetDay()
                    + " of " + Calendar.GetMonth()));
            }
            catch (Exception)
            {
            }
            return Join(parts, ". ") + (parts.Count > 0 ? "." : "");
        }

        /// <summary>"Space: Accept; Insert: Set Primary Limb; Tab: Display
        /// Options". Read the MenuOptions on the active navigation chain, then
        /// the screen's own hotkey bar. The main menu, load screen, Options,
        /// Control Mapping, books, pick lists and trade populate a hotkey
        /// scroller from a static list outside their navigation contexts.
        /// Return empty when neither source has entries.</summary>
        public static string ComposeLegend()
        {
            List<string> entries = new List<string>();
            HashSet<string> seen = new HashSet<string>();
            try
            {
                foreach (MenuOption option in NavigationController.GetMenuOptions())
                {
                    AddLegendEntry(entries, seen, option);
                }
            }
            catch (Exception)
            {
            }
            foreach (FrameworkScroller bar in HotkeyBars())
            {
                try
                {
                    if (bar == null || !bar.isActiveAndEnabled || bar.scrollContext == null
                        || bar.scrollContext.data == null)
                    {
                        continue;
                    }
                    foreach (FrameworkDataElement element in bar.scrollContext.data)
                    {
                        AddLegendEntry(entries, seen, element as MenuOption);
                    }
                }
                catch (Exception)
                {
                }
            }
            return Join(entries, "; ");
        }

        /// <summary>Identify each screen's hotkey bar by reference. An Options
        /// combo box also uses a MenuOption scroller, but its entries are values
        /// such as "None" and "Easy" rather than key bindings.</summary>
        private static IEnumerable<FrameworkScroller> HotkeyBars()
        {
            List<FrameworkScroller> bars = new List<FrameworkScroller>(8);
            try
            {
                // WindowBase.Hide disables only the canvas. A closed book's bar can
                // remain enabled and still hold "Previous Page", "Next Page" and
                // "Close", so check the window's visibility.
                MainMenu mainMenu = SingletonWindowBase<MainMenu>.instance;
                if (mainMenu != null && mainMenu.Visible) bars.Add(mainMenu.hotkeyBar);
                SaveManagement saves = SingletonWindowBase<SaveManagement>.instance;
                if (saves != null && saves.Visible) bars.Add(saves.hotkeyBar);
                StatusScreensScreen sheet = SingletonWindowBase<StatusScreensScreen>.instance;
                if (sheet != null && sheet.Visible) bars.Add(sheet.menuOptionScroller);
                OptionsScreen options = SingletonWindowBase<OptionsScreen>.instance;
                if (options != null && options.Visible) bars.Add(options.hotkeyBar);
                KeybindsScreen keybinds = SingletonWindowBase<KeybindsScreen>.instance;
                if (keybinds != null && keybinds.Visible) bars.Add(keybinds.hotkeyBar);
                BookScreen book = SingletonWindowBase<BookScreen>.instance;
                if (book != null && book.Visible) bars.Add(book.hotkeyBar);
                PickGameObjectScreen pick = SingletonWindowBase<PickGameObjectScreen>.instance;
                if (pick != null && pick.Visible) bars.Add(pick.hotkeyBar);
                TradeScreen trade = SingletonWindowBase<TradeScreen>.instance;
                if (trade != null && trade.Visible) bars.Add(trade.hotkeyBar);
            }
            catch (Exception)
            {
            }
            return bars;
        }

        private static void AddLegendEntry(List<string> entries, HashSet<string> seen,
            MenuOption option)
        {
            // MenuOption.disabled excludes the rendered widget from navigation.
            // The command can still work. An Options checkbox declares
            // "Accept: Toggle Option" disabled while its handler handles the
            // toggle (OptionsCheckboxControl.cs:26).
            if (option == null)
            {
                return;
            }
            string action = BlazonMarkup.StripLabel(option.Description ?? "");
            if (action.Length == 0 || !seen.Add(action))
            {
                return;
            }
            string key = "";
            try
            {
                key = BlazonTutorial.Normalize(option.getKeyDescription() ?? "");
            }
            catch (Exception)
            {
                key = "";
            }
            key = BlazonTutorial.NameKeyTokens(key);
            entries.Add(key.Length > 0 ? key + ": " + action : action);
        }

        /// <summary>"1: Sprint, off; 2: Freezing Ray; 3: Make Camp" in the
        /// hotbar's order (ActivatedAbilities.GetAbilityListOrderedByPreference,
        /// AbilityBar.cs:334), numbered as the bar numbers its current page
        /// (CmdAbility1.. is j - offset + 1, AbilityBar.cs:587; MovePage
        /// moves offset, :738), the other pages' entries unnumbered after
        /// them, with a toggle's state and a cooldown in rounds when one
        /// is running.</summary>
        public static string ComposeAbilities(GameObject player, int offset, int perPage)
        {
            if (player == null)
            {
                return "";
            }
            List<string> entries = new List<string>();
            List<string> elsewhere = new List<string>();
            try
            {
                ActivatedAbilities abilities = player.ActivatedAbilities;
                if (abilities == null)
                {
                    return "";
                }
                int index = -1;
                foreach (ActivatedAbilityEntry entry in abilities.GetAbilityListOrderedByPreference())
                {
                    index++;
                    if (entry == null)
                    {
                        continue;
                    }
                    string name = BlazonMarkup.StripLabel(entry.DisplayName ?? "");
                    if (name.Length == 0)
                    {
                        continue;
                    }
                    // Only ten CmdAbility commands exist (AbilityBar.cs:168);
                    // a wide bar shows more slots than have keys.
                    bool onPage = index >= offset && index < offset + perPage;
                    bool keyed = onPage && index - offset < 10;
                    StringBuilder line = new StringBuilder();
                    if (keyed)
                    {
                        line.Append(index - offset + 1).Append(": ");
                    }
                    line.Append(name);
                    if (entry.Toggleable)
                    {
                        line.Append(entry.ToggleState ? ", on" : ", off");
                    }
                    // Cooldown is in segments, ten to a round; the bar shows
                    // rounds (AbilityBar.cs:571, ActivatedAbilityEntry.cs:286).
                    int cooldown = entry.CooldownRounds;
                    if (cooldown > 0)
                    {
                        line.Append(", cooldown ").Append(cooldown);
                    }
                    if (!entry.Enabled)
                    {
                        line.Append(", disabled");
                    }
                    (onPage ? entries : elsewhere).Add(line.ToString());
                }
            }
            catch (Exception)
            {
                entries.Clear();
                elsewhere.Clear();
            }
            if (entries.Count == 0 && elsewhere.Count == 0)
            {
                return "";
            }
            string body = "Abilities: " + Join(entries, "; ");
            if (elsewhere.Count > 0)
            {
                body += (entries.Count > 0 ? "; " : "") + "on other pages: " + Join(elsewhere, "; ");
            }
            return body;
        }

        private static readonly System.Reflection.FieldInfo AbilityOffsetField =
            HarmonyLib.AccessTools.Field(typeof(AbilityBar), "offset");
        private static readonly System.Reflection.FieldInfo AbilityPerPageField =
            HarmonyLib.AccessTools.Field(typeof(AbilityBar), "numPerPage");

        /// <summary>The hotbar's current page: its private offset and
        /// numPerPage (AbilityBar.cs:154-156), read through AccessTools on
        /// the UI thread that owns them; the first page of nine when the
        /// bar is not there.</summary>
        private static void ReadAbilityPage(out int offset, out int perPage)
        {
            offset = 0;
            perPage = 9;
            try
            {
                AbilityBar bar = SingletonWindowBase<AbilityBar>.instance;
                if (bar == null || AbilityOffsetField == null || AbilityPerPageField == null)
                {
                    return;
                }
                int readOffset = (int)AbilityOffsetField.GetValue(bar);
                int readPerPage = (int)AbilityPerPageField.GetValue(bar);
                if (readPerPage > 0)
                {
                    perPage = readPerPage;
                }
                if (readOffset >= 0)
                {
                    offset = readOffset;
                }
            }
            catch (Exception)
            {
                offset = 0;
                perPage = 9;
            }
        }

        private static string Join(List<string> parts, string separator)
        {
            StringBuilder joined = new StringBuilder();
            foreach (string part in parts)
            {
                if (string.IsNullOrEmpty(part))
                {
                    continue;
                }
                if (joined.Length > 0)
                {
                    joined.Append(separator);
                }
                joined.Append(part);
            }
            return joined.ToString();
        }
    }
}
