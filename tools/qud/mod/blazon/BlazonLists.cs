using System;
using System.Collections.Generic;
using System.Text;
using HarmonyLib;
using Qud.API;
using Qud.UI;
using XRL.CharacterBuilds;
using XRL.CharacterBuilds.Qud.UI;
using XRL.CharacterBuilds.UI;
using XRL.UI;
using XRL.UI.Framework;
using XRL.Rules;
using XRL.World;
using XRL.World.Anatomy;
using XRL.World.Parts;
using XRL.World.Tinkering;

namespace Blazon
{
    /// <summary>
    /// One semantic list lifecycle for the FrameworkScroller surfaces, with
    /// typed adapters instead of raw UITextSkin authority or generic
    /// reflection. Observation point: a Harmony postfix on
    /// FrameworkScroller.Update. It runs after the scroller has settled an
    /// activation/focus change, and it also runs after UpdateSelections has
    /// rebuilt data without changing focus. The known overrides chain to
    /// base, so the one patch covers them.
    ///
    /// Admission is an explicit allowlist; anything else stays silent rather
    /// than claiming support it does not have:
    ///   - MainMenu.leftScroller and MainMenu.rightScroller, two distinct
    ///     logical lists (the hotkey bar is excluded by reference).
    ///   - PickGameObjectScreen.itemScrollerController, labels via the same
    ///     category/DisplayName logic PickGameObjectLine renders, headed by
    ///     the caller's showScreen Title argument.
    ///   - PickGameObjectScreen.hotkeyBar while it holds focus: the screen's
    ///     wrapping vertical navigator reaches it from either end of the
    ///     item list (AdmitPickActions).
    ///   - SaveManagement.savesScroller, with each SaveInfoData row composed
    ///     from the SaveGameInfo fields SaveManagementRow renders. Its
    ///     hotkey bar is excluded by reference.
    ///   - the FrameworkScroller/HorizontalScroller inside an Embark module
    ///     window (chartype, genotype, flat subtype, gamemode, starting
    ///     location, pregen, build library, customize and attributes),
    ///     heading from the window descriptor. The True Kin category subtype
    ///     window contributes only its selected arcology's exact nested child
    ///     scroller (BlazonCasteLists). Attribute rows include their value and
    ///     point cost. CategoryMenusScroller trees (mutations and cybernetics)
    ///     are flattened from their typed CategoryMenuData and
    ///     PrefixMenuOption rows; text inputs and other non-list controls stay
    ///     unsupported.
    ///   - the equipment tab of the character sheet
    ///     (InventoryAndEquipmentStatusScreen): its inventory scroller
    ///     (InventoryLineData category and item rows) and, in list mode,
    ///     its equipment scroller (EquipmentLineData slots); the default
    ///     paperdoll uses a PaperdollScroller. The ticker reads it via
    ///     SweepPaperdoll because the FrameworkScroller hook cannot see it.
    ///   - every other character-sheet FrameworkScroller whose rows have a
    ///     typed semantic model: attributes, mutations, effects, skills,
    ///     tinkering, quests, reputation, journal, and message log.
    ///   - AbilityManagerScreen.leftSideScroller, whose
    ///     AbilityManagerLineData rows carry category state or an
    ///     ActivatedAbilityEntry. Its hotkey bar is excluded by reference.
    ///   - the Options screen (OptionsScreen): its option rows and its
    ///     category list, labels from the typed OptionsDataRow subclasses
    ///     with the current value; and Control Mapping (KeybindsScreen):
    ///     its keybind rows with their bindings and its category list.
    ///     An OptionsComboBoxControl's own dropdown scroller is admitted
    ///     separately, headed by its owning option and labelled by its
    ///     MenuOption values.
    ///
    /// Exactly one list is live at a time (the runtime keeps one live
    /// collection per kind): activating another admitted scroller, or a
    /// content fingerprint change (PickGameObject rebuilds, category
    /// collapse), ends the old lifetime and begins a new one carrying the
    /// authoritative selection; a selection change inside an unchanged list
    /// is a focus update. The ticker's sweep retires the list when its
    /// scroller goes away without a successor.
    /// </summary>
    public static class BlazonLists
    {
        private static FrameworkScroller current;
        private static long currentNumber;
        private static string currentFingerprint;

        /// <summary>The live list is the Embark overlay's Back/Next button
        /// pair (SweepOverlay), not a scroller.</summary>
        private static bool currentIsOverlay;

        /// <summary>The live list is the equipment screen's paperdoll
        /// (SweepPaperdoll), not a scroller.</summary>
        private static bool currentIsPaperdoll;

        private static FrameworkScroller detailScroller;
        private static List<FrameworkDataElement> detailData;
        private static int detailIndex = -1;
        private static string detailBody;

        // PickGameObjectScreen.showScreen receives the caller's semantic
        // prompt before it assigns the visual titleText. Keep that typed
        // argument as the heading authority instead of reading rendered UI.
        private static PickGameObjectScreen pickHeadingOwner;
        private static string pickHeading;

        private const string OverlayWindowName = "Chargen/Overlay";
        private const string OverlayHeading = "Navigation buttons";

        /// <summary>Postfix observation of one settled scroller update.</summary>
        public static void Observe(FrameworkScroller scroller)
        {
            BlazonBridge bridge = BlazonBridge.Instance;
            if (!bridge.Enabled || scroller == null)
            {
                return;
            }
            string role;
            string heading;
            List<string> labels;
            int selected;
            string detail;
            bool settling;
            if (!Admit(scroller, out role, out heading, out labels,
                out selected, out detail, out settling))
            {
                // A settling surface still holds focus and its owner has
                // not rebuilt it for that focus yet (AdmitPickActions): it
                // is neither announced nor retired this frame.
                if (scroller == current && !settling)
                {
                    RetireLocked(bridge);
                }
                return;
            }
            string fingerprint = Fingerprint(role, heading, labels);
            if (scroller != current || fingerprint != currentFingerprint)
            {
                // Another logical list, or the same one rebuilt: a new
                // lifetime with a fresh authoritative selection.
                long number = bridge.BeginUiList(role, heading, labels, selected);
                current = scroller;
                currentIsOverlay = false;
                currentIsPaperdoll = false;
                currentNumber = number;
                currentFingerprint = fingerprint;
                // FrameworkScroller can reuse the same data list and index
                // for a new lifetime. Clear the cache to drop the old body.
                // Use the detail composed by AdmitCategoryTree from the
                // active child. Use the pickup action bar's composed detail
                // too, since its index skips unreachable entries in the
                // scroller's data.
                ClearDetailCache();
                // The tab's point balance follows its list announcement and
                // precedes the row detail (BlazonSheet).
                BlazonSheet.AfterListBegin(bridge, role, scroller);
                bridge.UpdateUiDetail(number, selected,
                    scroller is CategoryMenusScroller || role == PickActionsRole
                        ? detail : DetailFor(scroller, selected));
                bridge.UpdateQuest(number, selected,
                    role == QuestsRole ? QuestFor(scroller, selected) : null);
                return;
            }
            bridge.UpdateUiFocus(currentNumber, labels[selected], selected);
            bridge.UpdateUiDetail(currentNumber, selected, detail);
            bridge.UpdateQuest(currentNumber, selected,
                role == QuestsRole ? QuestFor(scroller, selected) : null);
        }

        /// <summary>
        /// The ticker sweeps the Embark overlay's Back and Next buttons.
        /// The arrow keys reach these contexts from the edge of a module
        /// list. They sit beside the module window and have no
        /// FrameworkScroller, so the scroller postfix cannot see them.
        /// When either has focus, report a two-entry list with labels from
        /// the buttons' own MenuOption descriptions. Space activates the
        /// focused button through the game's normal handling.
        /// </summary>
        public static void SweepOverlay(BlazonBridge bridge)
        {
            if (!bridge.Enabled)
            {
                return;
            }
            int selected = -1;
            EmbarkBuilderModuleBackButton back = null;
            EmbarkBuilderModuleBackButton next = null;
            try
            {
                EmbarkBuilderOverlayWindow overlay =
                    UIManager.getWindow(OverlayWindowName) as EmbarkBuilderOverlayWindow;
                if (overlay != null && overlay.isActiveAndEnabled)
                {
                    back = overlay.backButton;
                    next = overlay.nextButton;
                    NavigationContext active = NavigationController.instance.activeContext;
                    if (active != null)
                    {
                        if (back != null && active == back.navigationContext)
                        {
                            selected = 0;
                        }
                        else if (next != null && active == next.navigationContext)
                        {
                            selected = 1;
                        }
                    }
                }
            }
            catch (Exception)
            {
                // A window mid-teardown reads as no button focused, the same
                // as Sweep treats a dying scroller; the rest of the tick
                // must not pay for it.
                selected = -1;
            }
            if (selected < 0)
            {
                if (currentIsOverlay)
                {
                    RetireLocked(bridge);
                }
                return;
            }
            string backLabel = ButtonLabel(back != null ? back.menuOption : null, "Back");
            string nextLabel = ButtonLabel(next != null ? next.menuOption : null, "Next");
            List<string> labels = new List<string> { backLabel, nextLabel };
            string fingerprint = Fingerprint("embark-buttons", OverlayHeading, labels);
            if (!currentIsOverlay || fingerprint != currentFingerprint)
            {
                long number = bridge.BeginUiList("embark-buttons", OverlayHeading,
                    labels, selected);
                current = null;
                currentIsOverlay = true;
                currentIsPaperdoll = false;
                currentNumber = number;
                currentFingerprint = fingerprint;
                return;
            }
            bridge.UpdateUiFocus(currentNumber, labels[selected], selected);
        }

        /// <summary>
        /// Ticker sweep for the equipment screen's paperdoll: the body-part
        /// grid on the left of the character sheet's equipment tab is a
        /// PaperdollScroller (XRL.UI.Framework, a MonoBehaviour with its
        /// own scroll context, not a FrameworkScroller), so the scroller
        /// postfix never sees it. While its context is active it is the
        /// live list - one entry per body part, "Left Hand, primary: bronze
        /// dagger", "Body: empty" - and Left/Right cross to the inventory
        /// scroller, which the postfix admits in the ordinary way.
        /// </summary>
        public static void SweepPaperdoll(BlazonBridge bridge)
        {
            if (!bridge.Enabled)
            {
                return;
            }
            List<FrameworkDataElement> data = null;
            int selected = -1;
            try
            {
                // The tab screens are children of the character sheet and
                // never register as their own singleton (the live sheet
                // logged a null instance), so the sheet's current tab is
                // the way in.
                InventoryAndEquipmentStatusScreen screen = CurrentEquipmentTab();
                if (screen != null && screen.isActiveAndEnabled && screen.IsPaperdollMode)
                {
                    PaperdollScroller paperdoll = screen.equipmentPaperdollController;
                    if (paperdoll != null && paperdoll.isActiveAndEnabled
                        && paperdoll.scrollContext != null
                        && paperdoll.scrollContext.IsActive())
                    {
                        data = paperdoll.scrollContext.data;
                        selected = paperdoll.scrollContext.selectedPosition;
                    }
                }
            }
            catch (Exception)
            {
                // A screen mid-teardown reads as no paperdoll focused, the
                // same as Sweep treats a dying scroller.
                data = null;
            }
            if (data == null || data.Count == 0 || selected < 0)
            {
                if (currentIsPaperdoll)
                {
                    RetireLocked(bridge);
                }
                return;
            }
            List<string> labels = new List<string>(data.Count);
            bool cybernetics = false;
            foreach (FrameworkDataElement element in data)
            {
                string label = LabelFor(element);
                if (label == null)
                {
                    if (currentIsPaperdoll)
                    {
                        RetireLocked(bridge);
                    }
                    return;
                }
                EquipmentLineData line = element as EquipmentLineData;
                cybernetics = line != null && line.showCybernetics;
                labels.Add(label);
            }
            if (selected >= labels.Count)
            {
                selected = labels.Count - 1;
            }
            string heading = EquipmentHeading(cybernetics);
            string fingerprint = Fingerprint(EquipmentRole, heading, labels);
            if (!currentIsPaperdoll || fingerprint != currentFingerprint)
            {
                long number = bridge.BeginUiList(EquipmentRole, heading, labels, selected);
                current = null;
                currentIsOverlay = false;
                currentIsPaperdoll = true;
                currentNumber = number;
                currentFingerprint = fingerprint;
                return;
            }
            bridge.UpdateUiFocus(currentNumber, labels[selected], selected);
        }

        /// <summary>The equipment tab while the character sheet shows it,
        /// else null: StatusScreensScreen keeps its tabs as child
        /// transforms and CurrentScreen indexes them.</summary>
        private static InventoryAndEquipmentStatusScreen CurrentEquipmentTab()
        {
            StatusScreensScreen sheet = SingletonWindowBase<StatusScreensScreen>.instance;
            if (sheet == null || !sheet.isActiveAndEnabled || sheet.Screens == null
                || sheet.Screens.Count == 0)
            {
                return null;
            }
            int index = sheet.CurrentScreen % sheet.Screens.Count;
            if (index < 0)
            {
                index += sheet.Screens.Count;
            }
            UnityEngine.Transform tab = sheet.Screens[index];
            return tab == null ? null : tab.GetComponent<InventoryAndEquipmentStatusScreen>();
        }

        private const string InventoryRole = "inventory";
        private const string EquipmentRole = "equipment";
        private const string TradeTraderRole = "trade-trader";
        private const string TradePlayerRole = "trade-player";
        private const string OptionsRole = "options";
        private const string OptionCategoriesRole = "option-categories";
        private const string OptionValuesRole = "option-values";
        private const string KeybindsRole = "keybinds";
        private const string KeybindCategoriesRole = "keybind-categories";
        private const string SavesRole = "saves";

        public static void ObservePickHeading(PickGameObjectScreen screen, string title)
        {
            pickHeadingOwner = screen;
            pickHeading = BlazonMarkup.StripLabel(title ?? "");
        }

        /// <summary>The innermost scroller on the active chain is the live
        /// list. NavigationContext.IsActive walks parents, so both an open
        /// combo box and its enclosing Options list can be active. Reporting
        /// both would keep replacing the live list every frame. Any
        /// ScrollContext between the active context and this one belongs to
        /// the nested scroller, whose list takes precedence.</summary>
        private static bool NestedScrollerIsActive(
            ScrollContext<FrameworkDataElement, NavigationContext> context)
        {
            NavigationController controller = NavigationController.instance;
            NavigationContext node = controller == null ? null : controller.activeContext;
            while (node != null && node != context)
            {
                if (node is ScrollContext<FrameworkDataElement, NavigationContext>)
                {
                    return true;
                }
                node = node.parentContext;
            }
            return false;
        }

        private const string PrimaryAttributesRole = "attributes-primary";
        private const string SecondaryAttributesRole = "attributes-secondary";
        private const string ResistancesRole = "attributes-resistances";
        private const string MutationsRole = "mutations";
        private const string EffectsRole = "effects";
        private const string SkillsRole = "skills";
        private const string TinkeringRole = "tinkering";
        private const string QuestsRole = "quests";
        private const string ReputationRole = "reputation";
        private const string JournalRole = "journal";
        private const string MessageLogRole = "message-log";
        private const string AbilitiesRole = "abilities";

        private static string StatusHeading(IStatusScreen screen, string fallback)
        {
            try
            {
                string heading = screen == null
                    ? ""
                    : BlazonMarkup.StripLabel(screen.GetTabString() ?? "");
                return heading.Length > 0 ? heading : fallback;
            }
            catch (Exception)
            {
                return fallback;
            }
        }

        private static string TinkeringHeading(TinkeringStatusScreen screen)
        {
            string heading = StatusHeading(screen, "Tinkering");
            if (screen.categoryInfos != null && screen.CurrentCategory >= 0
                && screen.CurrentCategory < screen.categoryInfos.Count)
            {
                string mode = BlazonMarkup.StripLabel(
                    screen.categoryInfos[screen.CurrentCategory].Name ?? "");
                if (mode.Length > 0)
                {
                    heading += ", " + mode;
                }
            }
            return heading;
        }

        private static string JournalHeading(JournalStatusScreen screen)
        {
            string heading = StatusHeading(screen, "Journal");
            try
            {
                // FilterBar.CategoryLeft/Right updates enabledCategories
                // before filtersUpdated rebuilds the journal. That bar is
                // therefore the category-selection authority even on the
                // FrameworkScroller update that previously still observed
                // currentInfo from the old category.
                string categoryName = "";
                if (screen.categoryBar != null
                    && screen.categoryBar.enabledCategories != null
                    && screen.categoryBar.enabledCategories.Count > 0)
                {
                    categoryName = screen.categoryBar.enabledCategories[0] ?? "";
                }
                else if (screen.currentInfo != null)
                {
                    categoryName = screen.currentInfo.Name ?? "";
                }
                string category = BlazonMarkup.StripLabel(
                    JournalScreen.GetTabDisplayName(categoryName) ?? "");
                if (category.Length > 0)
                {
                    heading += ", " + category;
                }
            }
            catch (Exception)
            {
            }
            return heading;
        }
        private const string EmbarkMutationsRole = "embark-mutations";
        private const string EmbarkCyberneticsRole = "embark-cybernetics";
        private const string EmbarkAttributesRole = "embark-attributes";

        /// <summary>"Inventory, 40 of 349 pounds, 32 drams": the totals the
        /// screen's header renders, from the same typed player state
        /// (InventoryAndEquipmentStatusScreen.cs:597-598), so a pickup or a
        /// drop reannounces the list with its new weight.</summary>
        private static string InventoryHeading(XRL.World.GameObject player)
        {
            if (player == null)
            {
                return "Inventory";
            }
            try
            {
                return "Inventory, " + player.GetCarriedWeight() + " of "
                    + player.GetMaxCarriedWeight() + " pounds, "
                    + player.GetFreeDrams() + " drams";
            }
            catch (Exception)
            {
                return "Inventory";
            }
        }

        private static string EquipmentHeading(bool cybernetics)
        {
            return cybernetics ? "Cybernetics" : "Equipment";
        }

        private static string ButtonLabel(MenuOption option, string fallback)
        {
            string label = option != null
                ? BlazonMarkup.StripLabel(option.Description ?? "")
                : "";
            return label.Length > 0 ? label : fallback;
        }

        /// <summary>Ticker sweep: retire the live list when its scroller was
        /// destroyed, deactivated, or left the navigation context and nothing
        /// admitted took its place.</summary>
        public static void Sweep(BlazonBridge bridge)
        {
            if (currentNumber == 0 || currentIsOverlay || currentIsPaperdoll)
            {
                return;
            }
            FrameworkScroller scroller = current;
            bool alive = false;
            try
            {
                alive = scroller != null && scroller.isActiveAndEnabled
                    && scroller.scrollContext != null
                    && scroller.scrollContext.IsActive();
            }
            catch (Exception)
            {
                alive = false;
            }
            if (!alive)
            {
                RetireLocked(bridge);
            }
        }

        private static void RetireLocked(BlazonBridge bridge)
        {
            long number = currentNumber;
            current = null;
            currentIsOverlay = false;
            currentIsPaperdoll = false;
            currentNumber = 0;
            currentFingerprint = null;
            ClearDetailCache();
            if (number != 0)
            {
                bridge.EndUiList(number);
            }
        }

        /// <summary>
        /// The highlighted entry's description, as the game's description
        /// panel shows it (HorizontalScroller.descriptionText renders
        /// scrollContext.data[selectedPosition].Description). Typed like the
        /// labels: the Embark choices (ChoiceWithColorIcon) and starting
        /// locations carry one; PrefixMenuOption's Description is its value
        /// and already in the label; main-menu and pick-item entries have
        /// none. Cached per (scroller, index) so the per-frame observation
        /// does not re-normalize the same text.
        /// </summary>
        private static string DetailFor(FrameworkScroller scroller, int selected)
        {
            List<FrameworkDataElement> data = scroller.scrollContext.data;
            if (scroller == detailScroller && data == detailData && selected == detailIndex)
            {
                return detailBody;
            }
            string body = null;
            if (data != null && selected >= 0 && selected < data.Count)
            {
                ChoiceWithColorIcon choice = data[selected] as ChoiceWithColorIcon;
                StartingLocationData location = data[selected] as StartingLocationData;
                if (choice != null)
                {
                    body = NormalizeDescription(choice.Description);
                }
                else if (location != null)
                {
                    body = NormalizeDescription(location.Description);
                }
                else if (data[selected] is CharacterAttributeLineData)
                {
                    body = CharacterAttributeDetail(
                        data[selected] as CharacterAttributeLineData);
                }
                else if (data[selected] is CharacterMutationLineData)
                {
                    body = CharacterMutationDetail(
                        data[selected] as CharacterMutationLineData);
                }
                else if (data[selected] is CharacterEffectLineData)
                {
                    body = CharacterEffectDetail(
                        data[selected] as CharacterEffectLineData);
                }
                else if (data[selected] is SkillsAndPowersLineData)
                {
                    SkillsAndPowersLineData line =
                        data[selected] as SkillsAndPowersLineData;
                    body = line.entry == null
                        ? null
                        : NormalizeDescription(line.entry.Description);
                }
                else if (data[selected] is AbilityManagerLineData)
                {
                    AbilityManagerLineData line =
                        data[selected] as AbilityManagerLineData;
                    body = line.ability == null
                        ? null
                        : NormalizeDescription(line.ability.Description);
                }
                else if (data[selected] is TinkeringLineData)
                {
                    body = TinkeringDetail(data[selected] as TinkeringLineData);
                }
                else if (data[selected] is FactionsLineData)
                {
                    body = FactionDetail(data[selected] as FactionsLineData);
                }
                else if (data[selected] is JournalLineData)
                {
                    body = JournalDetail(data[selected] as JournalLineData);
                }
                else if (data[selected] is AttributeDataElement attribute)
                {
                    body = NormalizeDescription(attribute.Description);
                }
            }
            detailScroller = scroller;
            detailData = data;
            detailIndex = selected;
            detailBody = body;
            return body;
        }

        private static void ClearDetailCache()
        {
            detailScroller = null;
            detailData = null;
            detailIndex = -1;
            detailBody = null;
            questScroller = null;
            questData = null;
            questIndex = -1;
            questSummary = null;
        }

        private static FrameworkScroller questScroller;
        private static List<FrameworkDataElement> questData;
        private static int questIndex = -1;
        private static QuestSummary questSummary;

        /// <summary>
        /// A Quests-tab row in place of a description: the quest's origin
        /// (QuestsLine.cs:183 draws QuestGiverName and
        /// QuestGiverLocationName after "Quest Giver:", and
        /// QuestsStatusScreen pins that place on its map, :85-168) and its
        /// steps grouped by typed status, from the same QuestStep values
        /// QuestLog.GetLinesForQuest draws (QuestLog.cs:20-72). A collapsed
        /// row hides its steps (QuestsLine.cs:154), so it carries the origin
        /// alone. Destinations are not invented: the quest has none of its
        /// own, only its steps' text. Cached per (scroller, index) like the
        /// description.
        /// </summary>
        private static QuestSummary QuestFor(FrameworkScroller scroller, int selected)
        {
            List<FrameworkDataElement> data = scroller.scrollContext.data;
            if (scroller == questScroller && data == questData && selected == questIndex)
            {
                return questSummary;
            }
            QuestSummary summary = null;
            QuestsLineData line = data != null && selected >= 0 && selected < data.Count
                ? data[selected] as QuestsLineData
                : null;
            if (line != null && line.quest != null)
            {
                try
                {
                    Quest quest = line.quest;
                    List<QuestStepText> steps = new List<QuestStepText>();
                    if (quest.StepsByID != null)
                    {
                        foreach (QuestStep step in quest.StepsByID.Values)
                        {
                            if (step == null)
                            {
                                continue;
                            }
                            steps.Add(new QuestStepText
                            {
                                Name = step.Name,
                                Text = step.Text,
                                Ordinal = step.Ordinal,
                                Finished = step.Finished,
                                Failed = step.Failed,
                                Optional = step.Optional,
                                Collapse = step.Collapse,
                                Hidden = step.Hidden,
                            });
                        }
                    }
                    List<string> bonus = string.IsNullOrEmpty(quest.BonusAtLevel)
                        ? null
                        : quest.BonusAtLevel.CachedCommaExpansion();
                    summary = BlazonQuestText.Compose(quest.DisplayName,
                        quest.QuestGiverName, quest.QuestGiverLocationName,
                        line.expanded, steps, bonus);
                }
                catch (Exception)
                {
                    summary = null;
                }
            }
            questScroller = scroller;
            questData = data;
            questIndex = selected;
            questSummary = summary;
            return summary;
        }

        private static string CharacterAttributeDetail(CharacterAttributeLineData line)
        {
            if (line == null)
            {
                return null;
            }
            if (line.stat == "CP")
            {
                // CharacterStatusScreen.HandleHighlightAttribute supplies
                // this game-authored explanation because the CP row has no
                // Statistic from which GetHelpText could be read.
                return NormalizeDescription(
                    "Your {{W|Compute Power (CP)}} scales the bonuses of certain "
                    + "compute-enabled items and cybernetic implants. "
                    + "Your base compute power is 0.");
            }
            if (line.data == null)
            {
                return null;
            }
            try
            {
                return NormalizeDescription(line.data.GetHelpText());
            }
            catch (Exception)
            {
                return null;
            }
        }

        private static string CharacterMutationDetail(CharacterMutationLineData line)
        {
            if (line == null || line.mutation == null)
            {
                return null;
            }
            try
            {
                XRL.World.Parts.Mutation.BaseMutation mutation = line.mutation;
                string description = mutation.GetDescription() ?? "";
                // Follow CharacterStatusScreen.cs:270-315. A levelable mutation
                // below its cap on a mutant shows the current and next ranks,
                // with the panel's labels. Other mutations and the private
                // psychic-glimmer proxy show only the current rank.
                bool mutant = StatusScreen.TreatAsMutant(XRL.The.Player)
                    && mutation.BaseLevel > 0;
                bool capped = !mutation.CanLevel()
                    || mutation.BaseLevel >= mutation.GetMaxLevel();
                bool proxy = mutation.GetType().Name == "PsychicGlimmerProxyBaseMutation";
                string level = mutation.GetLevelText(mutation.Level) ?? "";
                if (!mutant || capped || proxy)
                {
                    return NormalizeDescription(description + "\n" + level);
                }
                string next = mutation.GetLevelText(mutation.Level + 1) ?? "";
                StringBuilder body = new StringBuilder(description);
                if (level.Length > 0)
                {
                    body.Append("\nThis rank:\n").Append(level);
                }
                if (next.Length > 0)
                {
                    body.Append("\nNext rank:\n").Append(next);
                }
                return NormalizeDescription(body.ToString());
            }
            catch (Exception)
            {
                return null;
            }
        }

        private static string CharacterEffectDetail(CharacterEffectLineData line)
        {
            if (line == null || line.effect == null)
            {
                return null;
            }
            try
            {
                return NormalizeDescription(
                    Campfire.ProcessEffectDescription(
                        line.effect.GetDetails(), XRL.The.Player));
            }
            catch (Exception)
            {
                return null;
            }
        }

        private static string TinkeringDetail(TinkeringLineData line)
        {
            if (line == null || line.category || line.data == null)
            {
                return null;
            }
            try
            {
                if (line.data.Type == "Build")
                {
                    return NormalizeDescription(line.data.UnclippedDescription);
                }
                if (line.data.Type == "Mod" && line.modObject != null)
                {
                    string item = null;
                    Description description = line.modObject.GetPart<Description>();
                    if (description != null)
                    {
                        item = description.GetShortDescription(
                            AsIfKnown: true, NoConfusion: true, "Tinkering");
                    }
                    string modification = ItemModding.GetModificationDescription(
                        line.data.Blueprint, line.modObject);
                    return NormalizeDescription(
                        (item ?? "") + "\n" + (modification ?? ""));
                }
            }
            catch (Exception)
            {
            }
            return null;
        }

        private static string FactionDetail(FactionsLineData line)
        {
            // FactionsLine.cs:144: the details section follows line.expanded.
            if (line == null || string.IsNullOrEmpty(line.id) || !line.expanded)
            {
                return null;
            }
            try
            {
                Faction faction = Factions.Get(line.id);
                if (faction == null)
                {
                    return null;
                }
                StringBuilder detail = new StringBuilder();
                detail.Append(faction.GetFeelingText());
                detail.Append("\n").Append(faction.GetRankText());
                detail.Append("\n").Append(faction.GetPetText());
                detail.Append("\n").Append(faction.GetHolyPlaceText());
                detail.Append("\n").Append(
                    Faction.GetPreferredSecretDescription(line.id));
                return NormalizeDescription(detail.ToString());
            }
            catch (Exception)
            {
                return null;
            }
        }

        private static string JournalDetail(JournalLineData line)
        {
            JournalRecipeNote note = line == null
                ? null
                : line.entry as JournalRecipeNote;
            if (note == null || note.Recipe == null)
            {
                return null;
            }
            try
            {
                return NormalizeDescription(
                    "Ingredients: " + note.Recipe.GetIngredients()
                    + "\nEffects: " + note.Recipe.GetDescription());
            }
            catch (Exception)
            {
                return null;
            }
        }

        /// <summary>A description panel's lines as sentences
        /// (BlazonMarkup.NormalizeDescription, which the game-free quest
        /// composer shares).</summary>
        public static string NormalizeDescription(string text)
        {
            return BlazonMarkup.NormalizeDescription(text);
        }

        private static string Fingerprint(string role, string heading, List<string> labels)
        {
            StringBuilder key = new StringBuilder();
            key.Append(role).Append('\u0001').Append(heading);
            foreach (string label in labels)
            {
                key.Append('\u0001').Append(label);
            }
            return key.ToString();
        }

        private static bool Admit(FrameworkScroller scroller, out string role,
            out string heading, out List<string> labels, out int selected,
            out string detail, out bool settling)
        {
            role = null;
            heading = null;
            labels = null;
            selected = -1;
            detail = null;
            settling = false;

            CategoryMenusScroller categoryTree = scroller as CategoryMenusScroller;
            CategoryMenusScroller parentTree =
                scroller.GetComponentInParent<CategoryMenusScroller>();
            if (parentTree != null)
            {
                // Only the owning tree emits. Its child FrameworkScrollers
                // also run Update every frame; admitting both would make two
                // logical lists displace each other continuously.
                if (categoryTree == null || categoryTree != parentTree)
                {
                    return false;
                }
                return AdmitCategoryTree(categoryTree, out role, out heading,
                    out labels, out selected, out detail);
            }
            ScrollContext<FrameworkDataElement, NavigationContext> context =
                scroller.scrollContext;
            if (context == null || !context.IsActive())
            {
                return false;
            }
            if (NestedScrollerIsActive(context))
            {
                return false;
            }
            List<FrameworkDataElement> data = context.data;
            if (data == null || data.Count == 0)
            {
                return false;
            }

            AbilityManagerScreen abilityManager =
                scroller.GetComponentInParent<AbilityManagerScreen>();
            if (abilityManager != null)
            {
                if (scroller != abilityManager.leftSideScroller)
                {
                    // AbilityManagerScreen.hotkeyBar is a legend, not the
                    // typed ability list.
                    return false;
                }
                role = AbilitiesRole;
                heading = "Abilities";
            }
            else if (scroller.GetComponentInParent<MainMenu>() != null)
            {
                MainMenu menu = scroller.GetComponentInParent<MainMenu>();
                if (scroller == menu.leftScroller)
                {
                    role = "main-menu";
                    heading = "Main menu";
                }
                else if (scroller == menu.rightScroller)
                {
                    role = "main-menu";
                    heading = "Main menu extras";
                }
                else
                {
                    return false;
                }
            }
            else
            {
                PickGameObjectScreen pick =
                    scroller.GetComponentInParent<PickGameObjectScreen>();
                if (pick != null)
                {
                    if (scroller == pick.hotkeyBar)
                    {
                        return AdmitPickActions(pick, context, out role,
                            out heading, out labels, out selected, out settling);
                    }
                    if (scroller != pick.itemScrollerController)
                    {
                        return false;
                    }
                    role = "pick-item";
                    // PickItem.ShowPickerInternal passes the caller's prompt to
                    // showScreen as Title. titleText only renders that value.
                    // A missing Title (the default is null) still gets a list
                    // headed "Item list".
                    heading = pick == pickHeadingOwner && !string.IsNullOrEmpty(pickHeading)
                        ? pickHeading
                        : "Item list";
                }
                else if (scroller.GetComponentInParent<InventoryAndEquipmentStatusScreen>() != null)
                {
                    // The character sheet's equipment tab: the inventory
                    // scroller on the right, and the equipment scroller
                    // when the left pane is in list mode (the paperdoll
                    // default is swept from the ticker). The tab bar, the
                    // search field and the filter buttons are not lists.
                    InventoryAndEquipmentStatusScreen screen =
                        scroller.GetComponentInParent<InventoryAndEquipmentStatusScreen>();
                    if (scroller == screen.inventoryController)
                    {
                        role = InventoryRole;
                        heading = InventoryHeading(screen.GO);
                    }
                    else if (scroller == screen.equipmentListController)
                    {
                        role = EquipmentRole;
                        heading = EquipmentHeading(screen.showCybernetics);
                    }
                    else
                    {
                        return false;
                    }
                }
                else if (scroller.GetComponentInParent<CharacterStatusScreen>() != null)
                {
                    CharacterStatusScreen screen =
                        scroller.GetComponentInParent<CharacterStatusScreen>();
                    heading = StatusHeading(screen, "Attributes");
                    if (scroller == screen.primaryAttributesController)
                    {
                        role = PrimaryAttributesRole;
                    }
                    else if (scroller == screen.secondaryAttributesController)
                    {
                        role = SecondaryAttributesRole;
                    }
                    else if (scroller == screen.resistanceAttributesController)
                    {
                        role = ResistancesRole;
                    }
                    else if (scroller == screen.mutationsController)
                    {
                        role = MutationsRole;
                    }
                    else if (scroller == screen.effectsController)
                    {
                        role = EffectsRole;
                    }
                    else
                    {
                        return false;
                    }
                }
                else if (scroller.GetComponentInParent<SkillsAndPowersStatusScreen>() != null)
                {
                    SkillsAndPowersStatusScreen screen =
                        scroller.GetComponentInParent<SkillsAndPowersStatusScreen>();
                    if (scroller != screen.controller)
                    {
                        return false;
                    }
                    role = SkillsRole;
                    heading = StatusHeading(screen, "Skills");
                }
                else if (scroller.GetComponentInParent<TinkeringStatusScreen>() != null)
                {
                    TinkeringStatusScreen screen =
                        scroller.GetComponentInParent<TinkeringStatusScreen>();
                    if (scroller != screen.controller)
                    {
                        return false;
                    }
                    role = TinkeringRole;
                    heading = TinkeringHeading(screen);
                }
                else if (scroller.GetComponentInParent<QuestsStatusScreen>() != null)
                {
                    QuestsStatusScreen screen =
                        scroller.GetComponentInParent<QuestsStatusScreen>();
                    if (scroller != screen.controller)
                    {
                        return false;
                    }
                    role = QuestsRole;
                    heading = StatusHeading(screen, "Quests");
                }
                else if (scroller.GetComponentInParent<FactionsStatusScreen>() != null)
                {
                    FactionsStatusScreen screen =
                        scroller.GetComponentInParent<FactionsStatusScreen>();
                    if (scroller != screen.controller)
                    {
                        return false;
                    }
                    role = ReputationRole;
                    heading = StatusHeading(screen, "Reputation");
                }
                else if (scroller.GetComponentInParent<JournalStatusScreen>() != null)
                {
                    JournalStatusScreen screen =
                        scroller.GetComponentInParent<JournalStatusScreen>();
                    if (scroller != screen.controller)
                    {
                        return false;
                    }
                    role = JournalRole;
                    heading = JournalHeading(screen);
                }
                else if (scroller.GetComponentInParent<MessageLogStatusScreen>() != null)
                {
                    MessageLogStatusScreen screen =
                        scroller.GetComponentInParent<MessageLogStatusScreen>();
                    if (scroller != screen.controller)
                    {
                        return false;
                    }
                    role = MessageLogRole;
                    heading = StatusHeading(screen, "Message log");
                }
                else if (scroller.GetComponentInParent<TradeScreen>() != null)
                {
                    // Trade: the trader's goods (index 0, traderInventory)
                    // and yours (index 1), each its own list, headed by
                    // whose they are and their drams. Exclude the hotkey bar
                    // by reference.
                    TradeScreen trade = scroller.GetComponentInParent<TradeScreen>();
                    FrameworkScroller[] sides = trade.scrollerControllers;
                    if (sides == null || sides.Length < 2)
                    {
                        return false;
                    }
                    if (scroller == sides[0])
                    {
                        role = TradeTraderRole;
                        heading = TradeHeading(TradeScreen.Trader, true);
                    }
                    else if (scroller == sides[1])
                    {
                        role = TradePlayerRole;
                        heading = TradeHeading(XRL.The.Player, false);
                    }
                    else
                    {
                        return false;
                    }
                }
                else if (scroller.GetComponentInParent<SaveManagement>() != null)
                {
                    SaveManagement saves = scroller.GetComponentInParent<SaveManagement>();
                    if (scroller == saves.savesScroller)
                    {
                        role = SavesRole;
                        // SaveManagement carries no title member; this is the
                        // stable screen heading paired with its typed role.
                        heading = "Saved games";
                    }
                    else
                    {
                        // SaveManagement.hotkeyBar is a hint legend, not a
                        // second save list (BlazonStatus admits it for F11).
                        return false;
                    }
                }
                else if (scroller.GetComponentInParent<OptionsComboBoxControl>() != null)
                {
                    OptionsComboBoxControl combo =
                        scroller.GetComponentInParent<OptionsComboBoxControl>();
                    if (scroller == combo.optionsScroller && combo.data != null)
                    {
                        role = OptionValuesRole;
                        heading = BlazonMarkup.StripLabel(combo.data.Title ?? "");
                        if (heading.Length == 0)
                        {
                            return false;
                        }
                    }
                    else
                    {
                        return false;
                    }
                }
                else if (scroller.GetComponentInParent<OptionsScreen>() != null)
                {
                    // The Options screen: the rows and the category list.
                    // The hotkey bar is excluded by reference; the search
                    // field and the Back button are not scrollers.
                    OptionsScreen options = scroller.GetComponentInParent<OptionsScreen>();
                    if (scroller == options.optionsScroller)
                    {
                        role = OptionsRole;
                        heading = "Options";
                    }
                    else if (scroller == options.categoryScroller)
                    {
                        role = OptionCategoriesRole;
                        heading = "Option categories";
                    }
                    else
                    {
                        return false;
                    }
                }
                else if (scroller.GetComponentInParent<KeybindsScreen>() != null)
                {
                    // Control Mapping: the keybind rows (a
                    // VisibleWindowScroller, still a FrameworkScroller)
                    // and the category list.
                    KeybindsScreen keybinds = scroller.GetComponentInParent<KeybindsScreen>();
                    if (scroller == keybinds.keybindsScroller)
                    {
                        role = KeybindsRole;
                        heading = "Control mapping";
                    }
                    else if (scroller == keybinds.categoryScroller)
                    {
                        role = KeybindCategoriesRole;
                        heading = "Control mapping categories";
                    }
                    else
                    {
                        return false;
                    }
                }
                else if (scroller.GetComponentInParent<EmbarkBuilderOverlayWindow>() != null)
                {
                    // The overlay's own bars: Down from the bottom of a
                    // module list lands on the action bar ("Randomize
                    // Selection", "Reset Selection"), Up from its top on
                    // the breadcrumbs (the steps so far). Skip the key legend
                    // because its navigation context is disabled.
                    EmbarkBuilderOverlayWindow overlay =
                        scroller.GetComponentInParent<EmbarkBuilderOverlayWindow>();
                    if (scroller == overlay.menuBar)
                    {
                        role = "embark-actions";
                        heading = "Actions";
                    }
                    else if (scroller == overlay.breadcrumbs)
                    {
                        role = "embark-steps";
                        heading = "Steps";
                    }
                    else
                    {
                        return false;
                    }
                }
                else
                {
                    AbstractBuilderModuleWindowBase window =
                        scroller.GetComponentInParent<AbstractBuilderModuleWindowBase>();
                    CategoryIcons casteCategory;
                    if (window == null || window.descriptor == null
                        || !IsSupportedEmbarkScroller(window, scroller,
                            out casteCategory))
                    {
                        return false;
                    }
                    QudAttributesModuleWindow attributes =
                        window as QudAttributesModuleWindow;
                    role = attributes == null
                        ? "embark-module"
                        : EmbarkAttributesRole;
                    // EmbarkModules.xml wraps every module title in colons
                    // (":choose genotype:") as visual decoration; a screen
                    // reader would voice them.
                    heading = EmbarkHeading(window.descriptor, "");
                    if (heading.Length == 0)
                    {
                        return false;
                    }
                    if (casteCategory != null)
                    {
                        string arcology =
                            BlazonMarkup.StripLabel(casteCategory.Title ?? "");
                        if (arcology.Length == 0)
                        {
                            return false;
                        }
                        heading += ", " + arcology;
                    }
                    if (attributes != null)
                    {
                        heading += ", " + attributes.apRemaining
                            + " points remaining";
                    }
                }
            }

            List<string> resolved = new List<string>(data.Count);
            foreach (FrameworkDataElement element in data)
            {
                string label = LabelFor(element);
                if (label == null)
                {
                    // One unlabelable entry makes the whole surface
                    // unsupported: a list with silent holes misleads.
                    return false;
                }
                resolved.Add(label);
            }
            labels = resolved;
            selected = context.selectedPosition;
            if (selected < 0)
            {
                selected = 0;
            }
            if (selected >= labels.Count)
            {
                selected = labels.Count - 1;
            }
            detail = DetailFor(scroller, selected);
            return true;
        }

        private const string PickActionsRole = "pick-actions";

        /// <summary>
        /// PickGameObjectScreen's hotkey bar is the second stop of the
        /// screen's wrapping vertical navigator (PickGameObjectScreen.cs:
        /// 166-169, 208), and the item list itself does not wrap (:406), so
        /// Down from the last row and Up from the first land on the hotkey
        /// bar. Treat it as a list so it gets announced and cuts off the
        /// previous row's speech.
        ///
        /// The screen rebuilds the bar from yieldMenuOptions whenever the
        /// active context changes (:628-632, :437-443). While a row holds
        /// focus the bar also carries that row's own entries (:427-434), and
        /// the rebuild drops them once the bar takes focus; Unity does not
        /// order the screen's Update against the bar's. A bar whose entries
        /// are not yet the screen's current entries is settling: neither
        /// announced nor retired until the rebuild lands. Left and Right then
        /// rebuild it with the same entries, so they stay focus moves.
        ///
        /// Only entries the bar's navigation can reach are spoken: a disabled
        /// child context ("navigate") is skipped by NextEnabledContext
        /// (AbstractScrollContext.cs:287), so it is left out and the selection
        /// is translated past it. A selection resting on an unreachable entry
        /// claims nothing.
        /// </summary>
        private static bool AdmitPickActions(PickGameObjectScreen pick,
            ScrollContext<FrameworkDataElement, NavigationContext> context,
            out string role, out string heading, out List<string> labels,
            out int selected, out bool settling)
        {
            role = null;
            heading = null;
            labels = null;
            selected = -1;
            settling = false;
            List<FrameworkDataElement> data = context.data;
            int position = 0;
            foreach (FrameworkDataElement entry in pick.yieldMenuOptions())
            {
                if (position >= data.Count || !ReferenceEquals(data[position], entry))
                {
                    settling = true;
                    return false;
                }
                position++;
            }
            if (position != data.Count)
            {
                settling = true;
                return false;
            }
            List<string> resolved = new List<string>(data.Count);
            for (int index = 0; index < data.Count; index++)
            {
                NavigationContext entryContext = context.GetContextAt(index);
                if (entryContext == null)
                {
                    return false;
                }
                if (entryContext.disabled)
                {
                    continue;
                }
                string label = LabelFor(data[index]);
                if (label == null)
                {
                    return false;
                }
                if (index == context.selectedPosition)
                {
                    selected = resolved.Count;
                }
                resolved.Add(label);
            }
            if (selected < 0)
            {
                return false;
            }
            role = PickActionsRole;
            heading = "Actions";
            labels = resolved;
            return true;
        }

        /// <summary>
        /// Mutations and cybernetics are a CategoryMenusScroller whose outer
        /// rows proxy navigation into one child FrameworkScroller per
        /// CategoryMenuData. They have no collapse field or collapse action:
        /// every category is rendered expanded. Flatten the visible semantic
        /// tree as category heading then option rows, and translate the active
        /// child's selection into that same index space. Category headings
        /// are context, never claimed as the selected actionable row.
        /// </summary>
        private static bool AdmitCategoryTree(CategoryMenusScroller tree,
            out string role, out string heading, out List<string> labels,
            out int selected, out string detail)
        {
            role = null;
            heading = null;
            labels = null;
            selected = -1;
            detail = null;
            if (tree.scrollContext == null || !tree.scrollContext.IsActive()
                || tree.scrollContext.data == null
                || tree.scrollContext.data.Count == 0)
            {
                return false;
            }

            QudMutationsModuleWindow mutations =
                tree.GetComponentInParent<QudMutationsModuleWindow>();
            QudCyberneticsModuleWindow cybernetics =
                tree.GetComponentInParent<QudCyberneticsModuleWindow>();
            if (mutations != null && tree == mutations.prefabComponent)
            {
                if (mutations.module == null || mutations.module.data == null)
                {
                    return false;
                }
                role = EmbarkMutationsRole;
                heading = EmbarkHeading(mutations.windowDescriptor ?? mutations.descriptor,
                    "Mutations") + ", " + mutations.module.data.mp
                    + " points remaining";
            }
            else if (cybernetics != null && tree == cybernetics.prefabComponent)
            {
                role = EmbarkCyberneticsRole;
                heading = EmbarkHeading(cybernetics.windowDescriptor
                    ?? cybernetics.descriptor, "Cybernetics");
            }
            else
            {
                return false;
            }

            int activeCategory = tree.scrollContext.selectedPosition;
            if (activeCategory < 0 || activeCategory >= tree.scrollContext.data.Count)
            {
                return false;
            }
            FrameworkScroller activeChild = CategoryChild(tree, activeCategory);
            if (activeChild == null || activeChild.scrollContext == null
                || !activeChild.scrollContext.IsActive())
            {
                return false;
            }
            int activeOption = activeChild.scrollContext.selectedPosition;

            List<string> resolved = new List<string>();
            int cyberneticIndex = 0;
            for (int categoryIndex = 0;
                categoryIndex < tree.scrollContext.data.Count; categoryIndex++)
            {
                CategoryMenuData category =
                    tree.scrollContext.data[categoryIndex] as CategoryMenuData;
                if (category == null || category.menuOptions == null
                    || category.menuOptions.Count == 0)
                {
                    return false;
                }
                string categoryName = BlazonMarkup.StripLabel(category.Title ?? "");
                if (categoryName.Length == 0)
                {
                    return false;
                }
                resolved.Add(CategoryLabel(categoryName, category.menuOptions.Count));
                for (int optionIndex = 0;
                    optionIndex < category.menuOptions.Count; optionIndex++)
                {
                    PrefixMenuOption option = category.menuOptions[optionIndex];
                    string label = mutations != null
                        ? MutationLabel(option)
                        : CyberneticsLabel(cybernetics, option, cyberneticIndex);
                    if (label == null)
                    {
                        return false;
                    }
                    int flatIndex = resolved.Count;
                    resolved.Add(label);
                    if (categoryIndex == activeCategory && optionIndex == activeOption)
                    {
                        selected = flatIndex;
                        detail = NormalizeDescription(option.LongDescription);
                    }
                    cyberneticIndex++;
                }
            }
            if (selected < 0 || selected >= resolved.Count)
            {
                return false;
            }
            labels = resolved;
            return true;
        }

        private static FrameworkScroller CategoryChild(CategoryMenusScroller tree,
            int categoryIndex)
        {
            if (tree.selectionClones == null || categoryIndex < 0
                || categoryIndex >= tree.selectionClones.Count)
            {
                return null;
            }
            FrameworkUnityScrollChild child = tree.selectionClones[categoryIndex];
            CategoryMenuController controller = child == null
                ? null
                : child.FrameworkControl as CategoryMenuController;
            return controller == null ? null : controller.scroller;
        }

        private static string CategoryLabel(string title, int count)
        {
            return title + ", expanded, " + count
                + (count == 1 ? " option" : " options");
        }

        private static string MutationLabel(PrefixMenuOption option)
        {
            if (option == null)
            {
                return null;
            }
            string title = BlazonMarkup.StripLabel(option.Description ?? "");
            string prefix = BlazonMarkup.StripLabel(option.Prefix ?? "");
            if (title.Length == 0 || prefix.Length < 6 || prefix[0] != '[')
            {
                return null;
            }
            int selectedEnd = prefix.IndexOf(']');
            int pointStart = selectedEnd < 0 ? -1 : prefix.IndexOf('[', selectedEnd + 1);
            int pointEnd = pointStart < 0 ? -1 : prefix.IndexOf(']', pointStart + 1);
            if (selectedEnd < 0 || pointStart != selectedEnd + 1 || pointEnd < 0)
            {
                return null;
            }
            string selectedText = prefix.Substring(1, selectedEnd - 1).Trim();
            string pointText =
                prefix.Substring(pointStart + 1, pointEnd - pointStart - 1).Trim();
            int points;
            if (!int.TryParse(pointText, out points))
            {
                return null;
            }
            int count;
            if (selectedText.Length == 0)
            {
                count = 0;
            }
            else if (selectedText == "■")
            {
                count = 1;
            }
            else if (!int.TryParse(selectedText, out count))
            {
                return null;
            }
            return title + ", " + PointCount(points) + ", " + SelectionState(count);
        }

        private static string CyberneticsLabel(QudCyberneticsModuleWindow window,
            PrefixMenuOption option, int optionIndex)
        {
            if (option == null || window == null || window.module == null
                || window.module.cybernetics == null || optionIndex < 0
                || optionIndex >= window.module.cybernetics.Count)
            {
                return null;
            }
            string title = BlazonMarkup.StripLabel(option.Description ?? "");
            if (title.Length == 0)
            {
                return null;
            }
            bool selected = window.module.IsSelected(
                window.module.cybernetics[optionIndex]);
            return title + (selected ? ", selected" : ", not selected");
        }

        private static string SelectionState(int count)
        {
            if (count <= 0)
            {
                return "not selected";
            }
            return count == 1 ? "selected" : count + " selected";
        }

        private static string PointCount(int count)
        {
            return count + (Math.Abs(count) == 1 ? " point" : " points");
        }

        private static string EmbarkHeading(
            EmbarkBuilderModuleWindowDescriptor descriptor, string fallback)
        {
            string title = descriptor == null
                ? ""
                : BlazonMarkup.StripLabel(descriptor.title ?? "").Trim(':').Trim();
            if (title.Length == 0 && descriptor != null)
            {
                title = BlazonMarkup.StripLabel(descriptor.name ?? "");
            }
            return title.Length > 0 ? title : fallback;
        }

        /// <summary>
        /// Typed label authority, mirroring what each surface renders:
        /// MainMenuOptionData.Text, ChoiceWithColorIcon.Title,
        /// StartingLocationData.Name, MenuOption.Description plus its key,
        /// PrefixMenuOption.Prefix + Description,
        /// PickGameObjectLine's category/DisplayName logic,
        /// InventoryLine's category/displayName logic with the weights it
        /// renders, EquipmentLine's cardinal slot description and the
        /// equipped object it draws.
        /// Never the rendered UITextSkin text and never the element Id.
        /// </summary>
        private static string LabelFor(FrameworkDataElement element)
        {
            if (element == null)
            {
                return null;
            }
            CharacterAttributeLineData attributeLine =
                element as CharacterAttributeLineData;
            AbilityManagerLineData abilityLine =
                element as AbilityManagerLineData;
            if (abilityLine != null)
            {
                return AbilityLabel(abilityLine);
            }
            if (attributeLine != null)
            {
                return CharacterAttributeLabel(attributeLine);
            }
            CharacterMutationLineData mutationLine =
                element as CharacterMutationLineData;
            if (mutationLine != null)
            {
                return CharacterMutationLabel(mutationLine);
            }
            CharacterEffectLineData effectLine = element as CharacterEffectLineData;
            if (effectLine != null)
            {
                return effectLine.effect == null ? null
                    : NonEmpty(BlazonMarkup.StripLabel(
                        effectLine.effect.DisplayName ?? ""));
            }
            SkillsAndPowersLineData skillLine = element as SkillsAndPowersLineData;
            if (skillLine != null)
            {
                return SkillLabel(skillLine);
            }
            TinkeringLineData tinkeringLine = element as TinkeringLineData;
            if (tinkeringLine != null)
            {
                return TinkeringLabel(tinkeringLine);
            }
            QuestsLineData questLine = element as QuestsLineData;
            if (questLine != null)
            {
                return QuestLabel(questLine);
            }
            FactionsLineData factionLine = element as FactionsLineData;
            if (factionLine != null)
            {
                return FactionLabel(factionLine);
            }
            JournalLineData journalLine = element as JournalLineData;
            if (journalLine != null)
            {
                return JournalLabel(journalLine);
            }
            MessageLogLineData messageLine = element as MessageLogLineData;
            if (messageLine != null)
            {
                return NonEmpty(BlazonMarkup.StripLabel(messageLine.text ?? ""));
            }
            InventoryLineData inventoryLine = element as InventoryLineData;
            if (inventoryLine != null)
            {
                return InventoryLabel(inventoryLine);
            }
            SaveInfoData saveInfo = element as SaveInfoData;
            if (saveInfo != null)
            {
                return SaveLabel(saveInfo);
            }
            OptionsDataRow optionRow = element as OptionsDataRow;
            if (optionRow != null)
            {
                return OptionLabel(optionRow);
            }
            TradeLineData tradeLine = element as TradeLineData;
            if (tradeLine != null)
            {
                return TradeLabel(tradeLine);
            }
            KeybindDataRow keybindRow = element as KeybindDataRow;
            if (keybindRow != null)
            {
                return KeybindLabel(keybindRow);
            }
            KeybindCategoryRow keybindCategory = element as KeybindCategoryRow;
            if (keybindCategory != null)
            {
                string category = BlazonMarkup.StripLabel(
                    keybindCategory.CategoryDescription ?? "");
                if (category.Length == 0)
                {
                    return null;
                }
                return keybindCategory.Collapsed ? category + ", collapsed" : category;
            }
            EquipmentLineData equipmentLine = element as EquipmentLineData;
            if (equipmentLine != null)
            {
                return EquipmentLabel(equipmentLine);
            }
            MainMenuOptionData mainOption = element as MainMenuOptionData;
            if (mainOption != null)
            {
                return NonEmpty(BlazonMarkup.StripLabel(mainOption.Text ?? ""));
            }
            ChoiceWithColorIcon choice = element as ChoiceWithColorIcon;
            if (choice != null)
            {
                return NonEmpty(BlazonMarkup.StripLabel(choice.Title ?? ""));
            }
            StartingLocationData location = element as StartingLocationData;
            if (location != null)
            {
                return NonEmpty(BlazonMarkup.StripLabel(location.Name ?? ""));
            }
            AttributeDataElement attribute = element as AttributeDataElement;
            if (attribute != null)
            {
                string name = BlazonMarkup.StripLabel(attribute.Attribute ?? "");
                if (name.Length == 0)
                {
                    return null;
                }
                return name + ": " + attribute.Value + ", "
                    + PointCount(attribute.APToRaise) + " to raise";
            }
            PickGameObjectLineData line = element as PickGameObjectLineData;
            if (line != null)
            {
                if (line.type == PickGameObjectLineDataType.Category)
                {
                    string category = BlazonMarkup.StripLabel(line.category ?? "");
                    if (category.Length == 0)
                    {
                        return null;
                    }
                    return line.collapsed ? category + ", collapsed" : category;
                }
                if (line.go == null)
                {
                    // PickGameObjectScreen frees and refills pooled rows when a
                    // popup opens over it. An item row without an object is still
                    // being rebuilt. Leave it silent until the object is available
                    // so it cannot be announced by its category alone.
                    return null;
                }
                string name = BlazonMarkup.StripLabel(line.go.DisplayName);
                if (name.Length == 0)
                {
                    return null;
                }
                if (PickGameObjectScreen.NotePlayerOwned && line.go.OwnedByPlayer)
                {
                    name += " [owned by you]";
                }
                if (PickGameObjectScreen.ShowContext)
                {
                    string where = BlazonMarkup.StripLabel(
                        line.go.GetListDisplayContext(XRL.The.Player) ?? "");
                    if (where.Length > 0)
                    {
                        name += " [" + where + "]";
                    }
                }
                return name;
            }
            MenuOption option = element as MenuOption;
            if (option != null)
            {
                // The overlay action bar renders "[R] Randomize Selection"
                // (MenuOption.getMenuText); spoken as the action, then its
                // key, so the listener learns the shortcut.
                string action = BlazonMarkup.StripLabel(option.Description ?? "");
                if (action.Length == 0)
                {
                    return null;
                }
                string key = "";
                try
                {
                    key = BlazonMarkup.StripLabel(option.getKeyDescription() ?? "");
                }
                catch (Exception)
                {
                    key = "";
                }
                return key.Length > 0 ? action + ", " + key : action;
            }
            PrefixMenuOption prefix = element as PrefixMenuOption;
            if (prefix != null)
            {
                // The prefix names the control ("Name: ", "Pet: "). A value
                // like "Guy" or "<none>" alone does not identify it.
                return NonEmpty(BlazonMarkup.StripLabel(
                    (prefix.Prefix ?? "") + (prefix.Description ?? "")));
            }
            return null;
        }

        /// <summary>A save row as SaveManagementRow renders it: character
        /// name and description (which carries level and game mode), then
        /// location and last-save time. The size and internal save ID are
        /// diagnostic text, not the row's semantic label.</summary>
        private static string SaveLabel(SaveInfoData row)
        {
            if (row.SaveGame == null)
            {
                return null;
            }
            string name = BlazonMarkup.StripLabel(row.SaveGame.Name ?? "");
            string description = BlazonMarkup.StripLabel(row.SaveGame.Description ?? "");
            string location = BlazonMarkup.StripLabel(row.SaveGame.Info ?? "");
            string saved = BlazonMarkup.StripLabel(row.SaveGame.SaveTime ?? "");
            if (name.Length == 0 || description.Length == 0
                || location.Length == 0 || saved.Length == 0)
            {
                return null;
            }
            // The row draws "Name :: Description"; a comma reads, "::" does
            // not.
            return name + ", " + description + ". Location: " + location
                + ". Last saved: " + saved;
        }

        private static string CharacterAttributeLabel(CharacterAttributeLineData line)
        {
            if (line.stat == "CP")
            {
                return "CP: " + CharacterStatusScreen.CP;
            }
            if (line.data == null)
            {
                return null;
            }
            string name = BlazonMarkup.StripLabel(
                line.data.GetShortDisplayName() ?? "");
            if (name.Length == 0)
            {
                return null;
            }
            if ((name == "AV" || name == "DV" || name == "MA") && line.go == null)
            {
                return null;
            }
            int value;
            if (name == "MS")
            {
                value = 200 - line.data.Value;
            }
            else if (name == "AV")
            {
                value = Stats.GetCombatAV(line.go);
            }
            else if (name == "DV")
            {
                value = Stats.GetCombatDV(line.go);
            }
            else if (name == "MA")
            {
                value = Stats.GetCombatMA(line.go);
            }
            else
            {
                value = line.data.Value;
            }
            return name + ": " + value;
        }

        private static string AbilityLabel(AbilityManagerLineData line)
        {
            if (line == null)
            {
                return null;
            }
            if (line.category != null)
            {
                string category = BlazonMarkup.StripLabel(line.category);
                if (category.Length == 0)
                {
                    return null;
                }
                return category + (line.collapsed ? ", collapsed" : ", expanded");
            }
            ActivatedAbilityEntry ability = line.ability;
            if (ability == null)
            {
                return null;
            }
            string name = BlazonMarkup.StripLabel(ability.DisplayName ?? "");
            if (name.Length == 0)
            {
                return null;
            }
            StringBuilder label = new StringBuilder(name);
            if (ability.Toggleable)
            {
                label.Append(ability.ToggleState ? ", on" : ", off");
            }
            if (ability.Cooldown > 0)
            {
                int rounds = ability.CooldownRounds;
                label.Append(", cooldown ").Append(rounds)
                    .Append(rounds == 1 ? " round" : " rounds");
            }
            if (!ability.Enabled)
            {
                string reason = BlazonMarkup.StripLabel(
                    ability.DisabledMessage ?? "");
                label.Append(reason.Length > 0 ? ", " + reason : ", disabled");
            }
            else if (ability.IsRealityDistortionBased && !line.realityIsWeak)
            {
                label.Append(", astrally tethered");
            }
            return label.ToString();
        }

        private static string CharacterMutationLabel(CharacterMutationLineData line)
        {
            if (line.mutation == null)
            {
                return null;
            }
            string name = BlazonMarkup.StripLabel(
                line.mutation.GetDisplayName() ?? "");
            if (name.Length == 0)
            {
                return null;
            }
            return line.mutation.ShouldShowLevel()
                ? name + ", rank " + line.mutation.GetUIDisplayLevel()
                : name;
        }

        private static string SkillLabel(SkillsAndPowersLineData line)
        {
            if (line.entry == null || line.go == null)
            {
                return null;
            }
            string name = BlazonMarkup.StripLabel(line.entry.Name ?? "");
            if (name.Length == 0)
            {
                return null;
            }
            SPNode.LearnedStatus learned = line.entry.IsLearned(line.go);
            StringBuilder label = new StringBuilder(name);
            if (learned == SPNode.LearnedStatus.Learned)
            {
                label.Append(", learned");
            }
            else if (learned == SPNode.LearnedStatus.Partial)
            {
                label.Append(", partially learned");
            }
            else
            {
                label.Append(", unlearned");
            }
            if (line.entry.Skill != null)
            {
                if (!line.entry.Expand)
                {
                    label.Append(", collapsed");
                }
                int total = 0;
                int known = 0;
                foreach (SPNode power in line.entry.powers)
                {
                    total++;
                    if (power.IsLearned(line.go) == SPNode.LearnedStatus.Learned)
                    {
                        known++;
                    }
                }
                if (learned != SPNode.LearnedStatus.Learned)
                {
                    label.Append(", ").Append(line.entry.Skill.Cost).Append(" SP");
                }
                if (total > 0)
                {
                    label.Append(", ").Append(known).Append(" of ")
                        .Append(total).Append(" powers");
                }
            }
            else if (line.entry.Power != null
                && learned != SPNode.LearnedStatus.Learned)
            {
                label.Append(", ").Append(line.entry.Power.Cost).Append(" SP");
            }
            return label.ToString();
        }

        private static string TinkeringLabel(TinkeringLineData line)
        {
            if (line.category)
            {
                if (line.categoryName == "~<none>")
                {
                    return "You don't have any schematics";
                }
                string category = BlazonMarkup.StripLabel(line.categoryName ?? "");
                if (category.Length == 0)
                {
                    return null;
                }
                StringBuilder heading = new StringBuilder(category);
                if (!line.categoryExpanded)
                {
                    heading.Append(", collapsed");
                }
                heading.Append(", ").Append(line.categoryCount).Append(" entries");
                return heading.ToString();
            }
            if (line.data == null)
            {
                return null;
            }
            string name;
            if (line.mode == 1)
            {
                if (line.modObject == null)
                {
                    return "No applicable items";
                }
                name = BlazonMarkup.StripLabel(line.modObject.DisplayName ?? "");
            }
            else
            {
                name = BlazonMarkup.StripLabel(line.data.DisplayName ?? "");
            }
            if (name.Length == 0)
            {
                return null;
            }
            string cost = BitCostLabel(line.cost);
            return cost.Length > 0 ? name + ", " + cost : name;
        }

        private static string BitCostLabel(BitCost cost)
        {
            if (cost == null || cost.Count == 0)
            {
                return "";
            }
            List<string> parts = new List<string>();
            foreach (char bit in BitType.BitOrder)
            {
                int amount;
                BitType type;
                if (!cost.TryGetValue(bit, out amount) || amount < 1
                    || !BitType.BitMap.TryGetValue(bit, out type) || type == null)
                {
                    continue;
                }
                string description = BlazonMarkup.StripLabel(type.Description ?? "");
                if (description.Length == 0)
                {
                    description = BitType.CharTranslateBit(bit).ToString();
                }
                parts.Add(amount + " " + description
                    + (amount == 1 ? " bit" : " bits"));
            }
            return string.Join(", ", parts.ToArray());
        }

        /// <summary>The quest title and whether its row is collapsed. In
        /// qud.quest.state (QuestFor), label the giver and where the quest
        /// was given so the location cannot be mistaken for the destination.</summary>
        private static string QuestLabel(QuestsLineData line)
        {
            if (line.quest == null)
            {
                return "You have no active quests";
            }
            string name = BlazonMarkup.StripLabel(line.quest.DisplayName ?? "");
            if (name.Length == 0)
            {
                return null;
            }
            return line.expanded ? name : name + ", collapsed";
        }

        private static string FactionLabel(FactionsLineData line)
        {
            if (string.IsNullOrEmpty(line.id))
            {
                return null;
            }
            string name = BlazonMarkup.StripLabel(line.label ?? line.name ?? "");
            if (name.Length == 0)
            {
                return null;
            }
            string reputation = BlazonMarkup.StripLabel(
                FactionsScreen.FormatFactionReputation(line.id) ?? "");
            StringBuilder label = new StringBuilder(name);
            if (reputation.Length > 0)
            {
                label.Append(", reputation ").Append(reputation);
            }
            if (!line.expanded)
            {
                label.Append(", collapsed");
            }
            return label.ToString();
        }

        private static string JournalLabel(JournalLineData line)
        {
            if (line.category)
            {
                string category = BlazonMarkup.StripLabel(line.categoryName ?? "");
                if (category.Length == 0)
                {
                    return null;
                }
                // JournalStatusScreen uses this category row as its empty
                // sentinel. JournalLine deliberately draws no expander for
                // it, so do not invent a collapsed state.
                if (line.categoryName == JournalStatusScreen.NO_ENTRIES_TEXT)
                {
                    return category;
                }
                return line.categoryExpanded ? category : category + ", collapsed";
            }
            if (line.entry == null)
            {
                return null;
            }
            JournalRecipeNote recipe = line.entry as JournalRecipeNote;
            string text = recipe != null && recipe.Recipe != null
                ? recipe.Recipe.GetDisplayName()
                : line.entry.GetDisplayText();
            text = BlazonMarkup.StripLabel(text ?? "");
            if (text.Length == 0)
            {
                return null;
            }
            JournalMapNote map = line.entry as JournalMapNote;
            return map != null
                ? text + (map.Tracked ? ", tracked" : ", not tracked")
                : text;
        }

        /// <summary>The supported Embark list modules and their owning
        /// scroller. Summary and nested controls do not qualify merely
        /// because they live below an Embark window; the True Kin caste child
        /// is resolved from the selected root prefab, and mutation/cybernetics
        /// trees are admitted separately by exact owning-window reference.
        /// </summary>
        private static bool IsSupportedEmbarkScroller(
            AbstractBuilderModuleWindowBase window, FrameworkScroller scroller,
            out CategoryIcons casteCategory)
        {
            casteCategory = null;
            QudChartypeModuleWindow chartype = window as QudChartypeModuleWindow;
            if (chartype != null)
            {
                return scroller == chartype.prefabComponent;
            }
            QudGenotypeModuleWindow genotype = window as QudGenotypeModuleWindow;
            if (genotype != null)
            {
                return scroller == genotype.prefabComponent;
            }
            QudSubtypeModuleCategoryWindow casteWindow =
                window as QudSubtypeModuleCategoryWindow;
            int casteSelected;
            if (casteWindow != null)
            {
                if (!BlazonCasteLists.TryResolve(casteWindow, scroller,
                    out casteCategory, out casteSelected))
                {
                    return false;
                }
                return casteSelected == scroller.scrollContext.selectedPosition;
            }
            QudSubtypeModuleWindow subtype = window as QudSubtypeModuleWindow;
            if (subtype != null)
            {
                // Mutant callings remain the ordinary flat subtype list.
                return scroller == subtype.prefabComponent;
            }
            QudGamemodeModuleWindow gamemode = window as QudGamemodeModuleWindow;
            if (gamemode != null)
            {
                return scroller == gamemode.prefabComponent;
            }
            QudChooseStartingLocationModuleWindow location =
                window as QudChooseStartingLocationModuleWindow;
            if (location != null)
            {
                return scroller == location.prefabComponent;
            }
            QudPregenModuleWindow pregen = window as QudPregenModuleWindow;
            if (pregen != null)
            {
                return scroller == pregen.prefabComponent;
            }
            QudBuildLibraryModuleWindow library = window as QudBuildLibraryModuleWindow;
            if (library != null)
            {
                return scroller == library.prefabComponent;
            }
            QudAttributesModuleWindow attributes = window as QudAttributesModuleWindow;
            if (attributes != null)
            {
                return scroller == attributes.prefabComponent;
            }
            QudCustomizeCharacterModuleWindow customize =
                window as QudCustomizeCharacterModuleWindow;
            return customize != null && scroller == customize.prefabComponent;
        }

        /// <summary>A category row as InventoryLine renders it (name,
        /// "[+]" when collapsed, the weight it shows, InventoryLine.cs
        /// :220-230) or an item row (displayName and its weight, :250-251).
        /// An item row whose object is gone is unlabelable, as in the pick
        /// list.</summary>
        private static string InventoryLabel(InventoryLineData line)
        {
            if (line.category)
            {
                string category = BlazonMarkup.StripLabel(line.categoryName ?? "");
                if (category.Length == 0)
                {
                    return null;
                }
                // No item count: InventoryLineData.set never assigns
                // categoryAmount (InventoryLineData.cs:62-74), so the game
                // never shows one either.
                StringBuilder label = new StringBuilder(category);
                if (!line.categoryExpanded)
                {
                    label.Append(", collapsed");
                }
                label.Append(", ").Append(line.categoryWeight).Append(" pounds");
                return label.ToString();
            }
            if (line.go == null)
            {
                return null;
            }
            string name = BlazonMarkup.StripLabel(line.displayName ?? line.go.DisplayName);
            if (name.Length == 0)
            {
                return null;
            }
            return name + ", " + line.go.Weight + " pounds";
        }

        /// <summary>A body part slot as EquipmentLine renders it: the
        /// cardinal description, the primary marker, and the equipped
        /// object (or the part's default behavior, or the cybernetic
        /// implant in cybernetics mode) it draws, "-" spoken as
        /// "empty" (EquipmentLine.cs:303-340).</summary>
        private static string EquipmentLabel(EquipmentLineData line)
        {
            BodyPart part = line.bodyPart;
            if (part == null)
            {
                return null;
            }
            string slot = BlazonMarkup.StripLabel(part.GetCardinalDescription() ?? "");
            if (slot.Length == 0)
            {
                return null;
            }
            XRL.World.GameObject worn = line.showCybernetics
                ? part.Cybernetics
                : (part.Equipped ?? part.DefaultBehavior);
            string item = worn == null ? "" : BlazonMarkup.StripLabel(worn.DisplayName);
            if (item.Length == 0)
            {
                item = "empty";
            }
            return slot + (part.Primary ? ", primary" : "") + ": " + item;
        }

        /// <summary>"snapjaw merchant, 12 drams" or "Your items, 96 drams":
        /// the trade screen's title bars from the same typed state
        /// (TradeScreen.UpdateTitleBars).</summary>
        private static string TradeHeading(XRL.World.GameObject who, bool trader)
        {
            string name = trader
                ? (who == null ? "" : BlazonMarkup.StripLabel(who.DisplayName ?? ""))
                : "Your items";
            if (name.Length == 0)
            {
                name = trader ? "Trader" : "Your items";
            }
            try
            {
                if (who != null)
                {
                    return name + ", " + who.GetFreeDrams() + " drams";
                }
            }
            catch (Exception)
            {
            }
            return name;
        }

        /// <summary>A trade row as TradeLine renders it: a category with
        /// its collapsed state, or an item with its price in drams
        /// (TradeUI.GetValue, the "[$0.03]" the line draws) and how many
        /// of it are selected for the trade (TradeLine.cs:440-482).</summary>
        private static string TradeLabel(TradeLineData line)
        {
            if (line.type == TradeLineDataType.Category)
            {
                string category = BlazonMarkup.StripLabel(line.category ?? "");
                if (category.Length == 0)
                {
                    return null;
                }
                return line.collapsed ? category + ", collapsed" : category;
            }
            if (line.go == null)
            {
                return null;
            }
            string name = BlazonMarkup.StripLabel(line.go.DisplayName ?? "");
            if (name.Length == 0)
            {
                return null;
            }
            StringBuilder label = new StringBuilder(name);
            try
            {
                double value = XRL.UI.TradeUI.GetValue(line.go, line.traderInventory);
                label.Append(", ").Append(FormatDrams(value)).Append(" drams");
            }
            catch (Exception)
            {
            }
            if (line.numberSelected > 0)
            {
                label.Append(", ").Append(line.numberSelected).Append(" selected");
            }
            return label.ToString();
        }

        private static string FormatDrams(double value)
        {
            if (Math.Abs(value - Math.Round(value)) < 0.005)
            {
                return ((long)Math.Round(value)).ToString();
            }
            return value.ToString("0.00");
        }

        /// <summary>An Options row as the screen renders it: the option's
        /// display text and its current value - a checkbox as on/off, a
        /// combo by its display value, a slider by its number, a button by
        /// its title alone; a category row with its collapsed state
        /// (OptionsDataRow subclasses, OptionsScreen.GetMenuItems).</summary>
        private static string OptionLabel(OptionsDataRow row)
        {
            string title = BlazonMarkup.StripLabel(row.Title ?? "");
            if (title.Length == 0)
            {
                return null;
            }
            OptionsCategoryRow category = row as OptionsCategoryRow;
            if (category != null)
            {
                return category.categoryExpanded ? title : title + ", collapsed";
            }
            OptionsCheckboxRow checkbox = row as OptionsCheckboxRow;
            if (checkbox != null)
            {
                return title + ": " + (checkbox.Value ? "on" : "off");
            }
            OptionsComboBoxRow combo = row as OptionsComboBoxRow;
            if (combo != null)
            {
                return title + ": " + ComboDisplay(combo);
            }
            OptionsSliderRow slider = row as OptionsSliderRow;
            if (slider != null)
            {
                return title + ": " + slider.Value;
            }
            OptionsUnknownTypeRow unknown = row as OptionsUnknownTypeRow;
            if (unknown != null)
            {
                string value = BlazonMarkup.StripLabel(unknown.Value ?? "");
                return value.Length > 0 ? title + ": " + value : title;
            }
            // OptionsMenuButtonRow and any future row type: the title is
            // the whole of what the screen shows.
            return title;
        }

        /// <summary>The combo's value as the screen displays it
        /// (GameOption.DisplayValues aligned with Values), else the raw
        /// value.</summary>
        private static string ComboDisplay(OptionsComboBoxRow combo)
        {
            string value = combo.Value ?? "";
            try
            {
                string[] values = combo.Options;
                string[] display = combo.DisplayOptions;
                if (values != null && display != null)
                {
                    int index = Array.IndexOf(values, value);
                    if (index >= 0 && index < display.Length
                        && !string.IsNullOrEmpty(display[index]))
                    {
                        return BlazonMarkup.StripLabel(display[index]);
                    }
                }
            }
            catch (Exception)
            {
            }
            return BlazonMarkup.StripLabel(value);
        }

        /// <summary>A Control Mapping row: the command's display text and
        /// its bindings for the current input device, binding glyphs
        /// spoken as words, "unbound" when there are none
        /// (KeybindsScreen.cs:696-704).</summary>
        private static string KeybindLabel(KeybindDataRow row)
        {
            string key = BlazonMarkup.StripLabel(row.KeyDescription ?? "");
            if (key.Length == 0)
            {
                return null;
            }
            List<string> binds = new List<string>(4);
            foreach (string bind in new[] { row.Bind1, row.Bind2, row.Bind3, row.Bind4 })
            {
                string spoken = BlazonTutorial.NameKeyTokens(BlazonTutorial.Normalize(bind ?? ""));
                if (spoken.Length > 0)
                {
                    binds.Add(spoken);
                }
            }
            return key + ": " + (binds.Count == 0 ? "unbound" : string.Join(", ", binds.ToArray()));
        }

        private static string NonEmpty(string label)
        {
            return label.Length > 0 ? label : null;
        }
    }

    [HarmonyPatch(typeof(FrameworkScroller), nameof(FrameworkScroller.Update))]
    public static class BlazonPatchScrollerUpdate
    {
        public static void Postfix(FrameworkScroller __instance)
        {
            try
            {
                BlazonLists.Observe(__instance);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("FrameworkScroller.Update", error);
            }
        }
    }

    [HarmonyPatch(typeof(PickGameObjectScreen), "showScreen")]
    public static class BlazonPatchPickGameObjectHeading
    {
        public static void Prefix(PickGameObjectScreen __instance, string Title)
        {
            try
            {
                BlazonLists.ObservePickHeading(__instance, Title);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("PickGameObjectScreen.showScreen", error);
            }
        }
    }
}
