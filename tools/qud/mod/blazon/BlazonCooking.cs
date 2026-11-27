using System;
using Blazon.Source;
using Blazon.Source.Codec;
using FieldEntries = System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string, Blazon.Source.Field>>;
using System.Collections.Generic;
using System.Text;

namespace Blazon
{
    /// <summary>
    /// The campfire's ingredient picker ("Choose ingredients to cook with.").
    ///
    /// The game owns the selection, not the popup. Campfire.CookFromIngredients
    /// (Campfire.cs:898-977) keeps it in locals: the sorted (count, object,
    /// name) rows, one bool per row, and the limit (2, plus one with
    /// CookingAndGathering_Spicer). Each pass of its loop renders those into
    /// "[X]"/"[ ]" strings and blocks in Popup.PickOption. A chosen row toggles
    /// its bool and the loop shows a new PickOption with that row selected;
    /// Cook (option 0) with more rows selected than the limit shows the picker
    /// again unchanged, with the last toggled row selected. Cook within the
    /// limit leaves the loop, and cancel returns. The label stripper treats
    /// the rendered checkbox as a hotkey, which makes checked rows sound
    /// unchecked.
    ///
    /// BlazonCookingPatches hands the loop's own locals to Stage before each
    /// PickOption and its result to Picked after it. The presenting
    /// PopupMessage is claimed from the popup observer (Claim), which also
    /// supplies the window's title, polled for focus by the ticker (Poll) and
    /// released on Hide (Hidden). One cooking lifetime spans every
    /// presentation of one picker, so the prompt speaks once and each toggle
    /// speaks only what changed. The picker ends when PickOption returns a
    /// result that leaves the loop, or at the latest when
    /// CookFromIngredients exits (Close).
    ///
    /// No game types appear here, so the socket harness
    /// (tools/qud/test/cooking) runs this exact file. English lives in the
    /// maps: this class emits typed codes, counts and the game's names.
    /// </summary>
    public static class BlazonCooking
    {
        /// <summary>qud.cooking.event.state "event": what just happened.</summary>
        public const long EventOpened = 0;
        public const long EventSelected = 1;
        public const long EventSelectedOverLimit = 2;
        public const long EventDeselected = 3;
        public const long EventDeselectedOverLimit = 4;
        public const long EventCookRefused = 5;

        /// <summary>qud.cooking.selection/focus.state "role": what an entry is.</summary>
        public const long RoleIngredient = 0;
        public const long RoleSelectedIngredient = 1;
        public const long RoleCook = 2;
        public const long RoleCookOverLimit = 3;
        public const long RoleButton = 4;

        private const int NoChoice = int.MinValue;

        private static readonly object gate = new object();

        // One CookFromIngredients call, identified by its selection list.
        private static object picker;
        // This picker's window did not match its rows: the ordinary popup
        // surface speaks it and the cooking surface stays out of the way.
        private static bool refused;

        // The live cooking lifetime and the typed state it was last staged with.
        private static long surface;
        private static string[] names = new string[0];
        private static long[] quantities = new long[0];
        private static bool[] selected = new bool[0];
        private static long limit;
        private static long selectedCount;
        private static string title = "";
        private static long serial;
        private static bool opened;
        private static long presentations;

        // One PickOption call: staged by Stage, claimed by the window it
        // shows, answered by Picked.
        private static bool staged;
        private static string expectedTitle;
        private static string[] expectedMenu;
        private static int activated = NoChoice;
        private static int expected = NoChoice;

        // The presenting window and its entries.
        private static object window;
        private static List<string> labels = new List<string>();
        private static string focusKey;

        /// <summary>The PopupMessage presenting the picker, or null.</summary>
        public static object Window
        {
            get
            {
                lock (gate)
                {
                    return window;
                }
            }
        }

        /// <summary>The picker's rows for speech: markup stripped.</summary>
        public static string RowName(string name)
        {
            return BlazonMarkup.Strip(name ?? "").Trim();
        }

        /// <summary>
        /// The selected rows' names in the picker's order, comma-separated;
        /// empty when nothing is selected.
        /// </summary>
        public static string JoinSelected(IList<string> rowNames, IList<bool> rowSelected)
        {
            StringBuilder joined = new StringBuilder();
            for (int i = 0; i < rowNames.Count && i < rowSelected.Count; i++)
            {
                if (!rowSelected[i])
                {
                    continue;
                }
                if (joined.Length > 0)
                {
                    joined.Append(", ");
                }
                joined.Append(rowNames[i]);
            }
            return joined.ToString();
        }

        /// <summary>
        /// Game thread, immediately before the loop's PickOption. identity is
        /// the game's selection list: a new list is a new picker.
        /// </summary>
        public static void Stage(BlazonBridge bridge, object identity, IList<bool> nowSelected,
            long nowLimit, IList<string> rowNames, IList<long> rowQuantities)
        {
            if (bridge == null || !bridge.Enabled || identity == null || nowSelected == null
                || rowNames == null || rowQuantities == null)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (!ReferenceEquals(identity, picker))
                {
                    EndLocked(bridge);
                    picker = identity;
                    refused = false;
                }
                if (refused)
                {
                    return;
                }
                int rows = nowSelected.Count;
                bool usable = rowNames.Count == rows && rowQuantities.Count == rows;
                for (int i = 0; usable && i < rows; i++)
                {
                    usable = !string.IsNullOrEmpty(rowNames[i]);
                }
                if (!usable)
                {
                    RefuseLocked(bridge);
                    return;
                }
                bool[] previous = selected;
                string[] nextNames = new string[rows];
                long[] nextQuantities = new long[rows];
                bool[] nextSelected = new bool[rows];
                long count = 0;
                for (int i = 0; i < rows; i++)
                {
                    nextNames[i] = rowNames[i];
                    nextQuantities[i] = rowQuantities[i];
                    nextSelected[i] = nowSelected[i];
                    if (nextSelected[i])
                    {
                        count++;
                    }
                }
                bool begun = surface == 0;
                if (begun)
                {
                    surface = bridge.BeginCooking();
                    if (surface == 0)
                    {
                        return;
                    }
                    previous = null;
                }
                names = nextNames;
                quantities = nextQuantities;
                selected = nextSelected;
                limit = nowLimit;
                selectedCount = count;
                bridge.UpdateCookingState(surface, count, limit,
                    JoinSelected(names, selected), names, selected);
                long change;
                string subject;
                if (previous != null && ChangeLocked(previous, out change, out subject))
                {
                    bridge.EmitCookingEvent(surface, ++serial, change, subject, count, limit);
                }
                expected = activated;
                activated = NoChoice;
                expectedTitle = null;
                expectedMenu = null;
                staged = true;
            }
        }

        /// <summary>Capture the exact native PickOption arguments before its
        /// window opens. These strings identify the window only; selection,
        /// quantities and limits still come from Stage's typed locals.</summary>
        public static void ExpectPopup(string popupTitle, IReadOnlyList<string> options)
        {
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (!staged || refused || surface == 0 || expectedMenu != null || options == null)
                {
                    return;
                }
                string[] snapshot = new string[options.Count];
                for (int i = 0; i < options.Count; i++)
                {
                    snapshot[i] = BlazonMarkup.StripLabel(options[i] ?? "");
                }
                expectedTitle = BlazonMarkup.Strip(popupTitle ?? "");
                expectedMenu = snapshot;
            }
        }

        private static bool MatchesPopup(string popupTitle, int menuCount, IList<string> entries)
        {
            if (expectedMenu == null || popupTitle != expectedTitle
                || menuCount != names.Length + 1 || menuCount != expectedMenu.Length
                || entries.Count < menuCount)
            {
                return false;
            }
            for (int i = 0; i < menuCount; i++)
            {
                if (entries[i] != expectedMenu[i])
                {
                    return false;
                }
            }
            return true;
        }

        /// <summary>
        /// What the previous PickOption's answer did, read from the staged
        /// state rather than predicted: the one row whose bool changed, or,
        /// for Cook, an unchanged selection over the limit.
        /// </summary>
        private static bool ChangeLocked(bool[] previous, out long change, out string subject)
        {
            change = 0;
            subject = null;
            if (activated == NoChoice || previous.Length != selected.Length)
            {
                return false;
            }
            int changed = -1;
            int differences = 0;
            for (int i = 0; i < selected.Length; i++)
            {
                if (previous[i] != selected[i])
                {
                    differences++;
                    changed = i;
                }
            }
            bool over = selectedCount > limit;
            if (activated > 0 && differences == 1 && changed == activated - 1)
            {
                subject = names[changed];
                if (selected[changed])
                {
                    change = over ? EventSelectedOverLimit : EventSelected;
                }
                else
                {
                    change = over ? EventDeselectedOverLimit : EventDeselected;
                }
                return true;
            }
            if (activated == 0 && differences == 0 && over && title.Length > 0)
            {
                subject = title;
                change = EventCookRefused;
                return true;
            }
            return false;
        }

        /// <summary>
        /// UI thread: a popup settled. Returns true when it is the staged
        /// picker's window (or that window observed again), so the ordinary
        /// popup surface does not speak it. popupTitle is the window's
        /// stripped title (PickOption's Title); entries are its stripped
        /// labels, menu items then bottom buttons; selectedIndex is the
        /// controller's settled selection in that index space. A window that
        /// does not match the staged rows is left to the popup surface, and
        /// nothing of the picker has spoken yet.
        /// </summary>
        public static bool Claim(BlazonBridge bridge, object popup, string popupTitle,
            int menuCount, IList<string> entries, int selectedIndex)
        {
            if (bridge == null || !bridge.Enabled || popup == null || entries == null)
            {
                return false;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (!staged)
                {
                    return ReferenceEquals(popup, window) && surface != 0;
                }
                if (refused || surface == 0)
                {
                    return false;
                }
                if (!MatchesPopup(popupTitle, menuCount, entries))
                {
                    RefuseLocked(bridge);
                    return false;
                }
                staged = false;
                window = popup;
                labels = new List<string>(entries);
                if (!string.IsNullOrEmpty(popupTitle))
                {
                    title = popupTitle;
                }
                if (!opened && title.Length > 0)
                {
                    opened = true;
                    bridge.EmitCookingEvent(surface, ++serial, EventOpened, title,
                        selectedCount, limit);
                }
                long role;
                string label;
                long quantity;
                if (!EntryLocked(selectedIndex, out role, out label, out quantity))
                {
                    focusKey = null;
                    return true;
                }
                focusKey = FocusKey(selectedIndex, role, label, quantity);
                // A toggle reopens on the toggled row, which its change
                // already named. The first presentation, and one whose
                // selection is not where the player acted (a refused Cook
                // returns to the last toggled row), announce the selection.
                bool first = presentations == 0;
                presentations++;
                if (first || selectedIndex != expected)
                {
                    bridge.EmitCookingSelection(surface, presentations, role, label, quantity,
                        selectedIndex, labels.Count, selectedCount, limit);
                }
                return true;
            }
        }

        /// <summary>UI thread, each ticker frame: the claimed window's highlight.</summary>
        public static void Poll(BlazonBridge bridge, object popup, long index)
        {
            if (bridge == null || !bridge.Enabled || popup == null)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (surface == 0 || !ReferenceEquals(popup, window))
                {
                    return;
                }
                long role;
                string label;
                long quantity;
                if (index > int.MaxValue || !EntryLocked((int)index, out role, out label, out quantity))
                {
                    return;
                }
                string key = FocusKey(index, role, label, quantity);
                if (key == focusKey)
                {
                    return;
                }
                if (bridge.EmitCookingFocus(surface, presentations, role, label, quantity,
                    index, selectedCount, limit))
                {
                    focusKey = key;
                }
            }
        }

        /// <summary>UI thread: a popup hid. The picker may present again.</summary>
        public static void Hidden(object popup)
        {
            lock (gate)
            {
                if (popup != null && ReferenceEquals(popup, window))
                {
                    window = null;
                    focusKey = null;
                }
            }
        }

        /// <summary>
        /// Game thread, immediately after the loop's PickOption. A negative
        /// answer returns from CookFromIngredients; Cook within the limit
        /// leaves the loop (Campfire.cs:963-975). Both end the picker before
        /// the meal's own popups.
        /// </summary>
        public static void Picked(BlazonBridge bridge, int choice)
        {
            if (bridge == null || !bridge.Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (picker == null)
                {
                    return;
                }
                staged = false;
                if (refused || surface == 0)
                {
                    return;
                }
                activated = choice;
                if (choice < 0 || (choice == 0 && selectedCount <= limit))
                {
                    EndLocked(bridge);
                    picker = null;
                }
            }
        }

        /// <summary>CookFromIngredients exited, normally or not.</summary>
        public static void Close(BlazonBridge bridge)
        {
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndLocked(bridge);
                picker = null;
                refused = false;
            }
        }

        private static void RefuseLocked(BlazonBridge bridge)
        {
            EndLocked(bridge);
            refused = true;
        }

        private static void EndLocked(BlazonBridge bridge)
        {
            if (surface != 0 && bridge != null)
            {
                bridge.EndCooking(surface);
            }
            surface = 0;
            names = new string[0];
            quantities = new long[0];
            selected = new bool[0];
            limit = 0;
            selectedCount = 0;
            title = "";
            serial = 0;
            opened = false;
            presentations = 0;
            staged = false;
            expectedTitle = null;
            expectedMenu = null;
            activated = NoChoice;
            expected = NoChoice;
            window = null;
            labels = new List<string>();
            focusKey = null;
        }

        /// <summary>
        /// Entry 0 is Cook, entries 1..rows the ingredient rows in the game's
        /// order, then the bottom buttons. Ingredient names and quantities
        /// are the staged typed rows; Cook and the buttons carry the window's
        /// own label as evidence, and the maps speak Cook from the typed
        /// count and limit.
        /// </summary>
        private static bool EntryLocked(int index, out long role, out string label,
            out long quantity)
        {
            role = RoleButton;
            label = null;
            quantity = 0;
            if (index < 0 || index >= labels.Count)
            {
                return false;
            }
            if (index == 0)
            {
                role = selectedCount > limit ? RoleCookOverLimit : RoleCook;
                label = labels[0];
                if (string.IsNullOrEmpty(label))
                {
                    label = title;
                }
            }
            else if (index <= names.Length)
            {
                int row = index - 1;
                role = selected[row] ? RoleSelectedIngredient : RoleIngredient;
                label = names[row];
                quantity = quantities[row];
            }
            else
            {
                label = labels[index];
            }
            return !string.IsNullOrEmpty(label);
        }

        private static string FocusKey(long index, long role, string label, long quantity)
        {
            return index + ":" + role + ":" + quantity + ":" + label;
        }
    }

    /// <summary>
    /// Emission for BlazonCooking. Four collections share one
    /// cooking_instance lifetime per picker, and their field keys overlap,
    /// so every field takes its identity from its collection.
    /// </summary>
    public sealed partial class BlazonBridge
    {
        private const string CookingHook = "XRL.World.Parts.Campfire.CookFromIngredients";
        private const string CookingOrigin = "Campfire.CookFromIngredients";

        private long cookingNumber;

        /// <summary>Opens a cooking lifetime, ending any still live.</summary>
        public long BeginCooking()
        {
            if (!Enabled)
            {
                return 0;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                EndCookingLocked();
                if (!AllocateNumber(out cookingNumber)) return 0;
                return cookingNumber;
            }
        }

        /// <summary>
        /// The whole selection as the game holds it: count, limit, how far over
        /// it is, the selected names, and every row's name and checked state.
        /// The read key answers with it.
        /// </summary>
        public bool UpdateCookingState(long cooking, long count, long cookingLimit,
            string selectedNames, IList<string> rowNames, IList<bool> rowSelected)
        {
            if (!Enabled)
            {
                return false;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (cooking == 0 || cooking != cookingNumber)
                    {
                        return false;
                    }
                    string inst = "qud/cooking/" + cooking;
                    string collection = inst + "/state";
                    const string selection = "Campfire.CookFromIngredients selected rows";
                    const string cap = "Campfire.CookFromIngredients ingredient limit";
                    FieldEntries fields = new FieldEntries
                    {
                        CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                            "selected_count", selection, CookingHook, count),
                        CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                            "limit", cap, CookingHook, cookingLimit),
                        CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                            "over_limit", cap, CookingHook, count > cookingLimit ? 1 : 0),
                        CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                            "excess", cap, CookingHook,
                            count > cookingLimit ? count - cookingLimit : 0),
                        // Protocol text cannot be empty; the maps speak
                        // selected_count 0 without this field.
                        CollectionTextField(inst, collection, "cooking_instance", GameSubjectId,
                            "selected_names", selection, CookingHook,
                            string.IsNullOrEmpty(selectedNames) ? " " : selectedNames),
                        CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                            "count", "Campfire.CookFromIngredients rows", CookingHook, rowNames.Count),
                    };
                    for (int i = 0; i < rowNames.Count; i++)
                    {
                        fields.Add(CollectionTextField(inst, collection, "cooking_instance",
                            GameSubjectId, "option_" + i, "Campfire.CookFromIngredients row name",
                            CookingHook, rowNames[i]));
                        fields.Add(CollectionIntegerField(inst, collection, "cooking_instance",
                            GameSubjectId, "checked_" + i, selection, CookingHook,
                            i < rowSelected.Count && rowSelected[i] ? 1 : 0));
                    }
                    List<CollectionSnapshot> ops = CollectionOps(inst, collection, "cooking_instance",
                        "qud.cooking.state", GameSubjectId, "game", "Caves of Qud",
                        CookingOrigin, CookingHook, fields);
                    if (!SendTransaction(ops, "cookingOps"))
                    {
                        return false;
                    }

                    return true;


                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return false;
                }
            }
        }

        /// <summary>
        /// The picker opened (subject: its title), a row was toggled (subject:
        /// the row), or Cook was refused over the limit (subject: the title).
        /// serial makes every event its own occurrence.
        /// </summary>
        public bool EmitCookingEvent(long cooking, long serial, long cookingEvent,
            string subject, long count, long cookingLimit)
        {
            if (!Enabled || string.IsNullOrEmpty(subject))
            {
                return false;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (cooking == 0 || cooking != cookingNumber)
                    {
                        return false;
                    }
                    string inst = "qud/cooking/" + cooking;
                    string collection = inst + "/event/state";
                    FieldEntries fields = new FieldEntries
                    {
                        CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                            "event", "BlazonCooking staged change", CookingHook, cookingEvent),
                        CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                            "serial", "BlazonCooking event sequence", CookingHook, serial),
                        CollectionTextField(inst, collection, "cooking_instance", GameSubjectId,
                            "name", "Campfire.CookFromIngredients row name or Popup.PickOption Title",
                            CookingHook, subject),
                    };
                    AddCookingCounts(fields, inst, collection, count, cookingLimit);
                    List<CollectionSnapshot> ops = CollectionOps(inst, collection, "cooking_instance",
                        "qud.cooking.event.state", GameSubjectId, "game", "Caves of Qud",
                        "BlazonCooking", CookingHook, fields);
                    if (!SendTransaction(ops, "cookingEventOps"))
                    {
                        return false;
                    }

                    return true;


                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return false;
                }
            }
        }

        /// <summary>The settled selection of a presentation that announces it;
        /// presentation numbers the picker's windows, so a selection announced
        /// again after another refused Cook is its own occurrence.</summary>
        public bool EmitCookingSelection(long cooking, long presentation, long role, string label,
            long quantity, long index, long total, long count, long cookingLimit)
        {
            if (!Enabled || string.IsNullOrEmpty(label))
            {
                return false;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (cooking == 0 || cooking != cookingNumber)
                    {
                        return false;
                    }
                    string inst = "qud/cooking/" + cooking;
                    string collection = inst + "/selection/state";
                    const string hook = "Qud.UI.PopupMessage.ShowPopup";
                    FieldEntries fields = CookingEntryFields(inst, collection, hook,
                        role, label, quantity, index, count, cookingLimit);
                    fields.Add(CollectionIntegerField(inst, collection, "cooking_instance",
                        GameSubjectId, "position", "QudBaseMenuController.selectedOption", hook,
                        index + 1));
                    fields.Add(CollectionIntegerField(inst, collection, "cooking_instance",
                        GameSubjectId, "count", "QudTextMenuController.menuData + bottomContextOptions",
                        hook, total));
                    fields.Add(CollectionIntegerField(inst, collection, "cooking_instance",
                        GameSubjectId, "presentation", "BlazonCooking claimed windows", hook,
                        presentation));
                    List<CollectionSnapshot> ops = CollectionOps(inst, collection, "cooking_instance",
                        "qud.cooking.selection.state", GameSubjectId, "game", "Caves of Qud",
                        "Qud.UI.PopupMessage", hook, fields);
                    if (!SendTransaction(ops, "cookingSelectionOps"))
                    {
                        return false;
                    }

                    return true;


                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return false;
                }
            }
        }

        /// <summary>The claimed window's highlight changed. presentation is
        /// the window it moved in: a later window starts from its own settled
        /// selection, so a move back to an entry announced in an earlier
        /// window is a new occurrence.</summary>
        public bool EmitCookingFocus(long cooking, long presentation, long role, string label,
            long quantity, long index, long count, long cookingLimit)
        {
            if (!Enabled || string.IsNullOrEmpty(label))
            {
                return false;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                try
                {
                    if (cooking == 0 || cooking != cookingNumber)
                    {
                        return false;
                    }
                    string inst = "qud/cooking/" + cooking;
                    string collection = inst + "/focus/state";
                    const string hook = "BlazonTicker.Update selectedOption poll";
                    FieldEntries fields = CookingEntryFields(inst, collection, hook,
                        role, label, quantity, index, count, cookingLimit);
                    fields.Add(CollectionIntegerField(inst, collection, "cooking_instance",
                        GameSubjectId, "presentation", "BlazonCooking claimed windows", hook,
                        presentation));
                    List<CollectionSnapshot> ops = CollectionOps(inst, collection, "cooking_instance",
                        "qud.cooking.focus.state", GameSubjectId, "game", "Caves of Qud",
                        "Qud.UI.PopupMessage", hook, fields);
                    if (!SendTransaction(ops, "cookingFocusOps"))
                    {
                        return false;
                    }

                    return true;


                }
                catch (CodecException error)
                {
                    BlazonDiagnostics.Add(session.RefuseState(error));
                    return false;
                }
            }
        }

        public void EndCooking(long cooking)
        {
            if (!Enabled)
            {
                return;
            }
            using (BlazonDiagnostics.Scope())
            lock (gate)
            {
                if (cooking != 0 && cooking == cookingNumber)
                {
                    EndCookingLocked();
                }
            }
        }

        private void EndCookingLocked()
        {
            if (cookingNumber == 0)
            {
                return;
            }
            EndLifetimeLocked("cooking_instance", "qud/cooking/" + cookingNumber);
            cookingNumber = 0;

        }

        private FieldEntries CookingEntryFields(string inst, string collection, string hook,
            long role, string label, long quantity, long index, long count, long cookingLimit)
        {
            FieldEntries fields = new FieldEntries
            {
                CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                    "role", "BlazonCooking entry role", hook, role),
                CollectionTextField(inst, collection, "cooking_instance", GameSubjectId,
                    "label", "Campfire.CookFromIngredients row name or QudMenuItem.text",
                    hook, label),
                CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                    "quantity", "Campfire.CookFromIngredients row count", hook, quantity),
                CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                    "index", "QudBaseMenuController.selectedOption", hook, index),
            };
            AddCookingCounts(fields, inst, collection, count, cookingLimit);
            return fields;
        }

        private static void AddCookingCounts(FieldEntries fields, string inst,
            string collection, long count, long cookingLimit)
        {
            fields.Add(CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                "selected_count", "Campfire.CookFromIngredients selected rows", CookingHook,
                count));
            fields.Add(CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                "limit", "Campfire.CookFromIngredients ingredient limit", CookingHook,
                cookingLimit));
            fields.Add(CollectionIntegerField(inst, collection, "cooking_instance", GameSubjectId,
                "excess", "Campfire.CookFromIngredients ingredient limit", CookingHook,
                count > cookingLimit ? count - cookingLimit : 0));
        }
    }
}
