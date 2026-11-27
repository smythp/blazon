using System;
using System.Collections.Generic;
using System.Text;

namespace Blazon
{
    /// <summary>
    /// One quest step as QuestLog.GetLinesForQuest reads it
    /// (QuestLog.cs:20-65): name, text, ordinal and the status flags. Plain
    /// values, so the composition below runs without the game.
    /// </summary>
    public sealed class QuestStepText
    {
        public string Name;
        public string Text;
        public int Ordinal;
        public bool Finished;
        public bool Failed;
        public bool Optional;
        public bool Collapse;
        public bool Hidden;
    }

    /// <summary>
    /// The highlighted quest row as typed fields: where the quest came from
    /// (the giver and the place it was given, which the native Quests tab
    /// labels "Quest Giver:" and pins on its map) kept apart from what is
    /// left to do. No English of Blazon's own: the text is the game's, the
    /// shape is integers, and the map words both.
    /// </summary>
    public sealed class QuestSummary
    {
        public string Title;
        public string Giver;
        public bool GiverKnown;
        public string Location;
        public bool LocationKnown;
        public bool Expanded;
        public long Form;
        public string Objectives;
        public long ObjectiveCount;
        public string Completed;
        public long CompletedCount;
        public string Failed;
        public long FailedCount;

        public string Key
        {
            get
            {
                return string.Join("", new string[]
                {
                    Title, Giver, GiverKnown ? "1" : "0", Location,
                    LocationKnown ? "1" : "0", Expanded ? "1" : "0",
                    Form.ToString(System.Globalization.CultureInfo.InvariantCulture),
                    Objectives, ObjectiveCount.ToString(System.Globalization.CultureInfo.InvariantCulture),
                    Completed, CompletedCount.ToString(System.Globalization.CultureInfo.InvariantCulture),
                    Failed, FailedCount.ToString(System.Globalization.CultureInfo.InvariantCulture),
                });
            }
        }
    }

    public static class BlazonQuestText
    {
        /// <summary>The origin alone: a collapsed row (its objectives are
        /// hidden, QuestsLine.cs:154) or one with no visible step.</summary>
        public const long FormOriginOnly = 0;
        /// <summary>Open objectives, nothing completed or failed.</summary>
        public const long FormObjectives = 1;
        /// <summary>Open and completed objectives, nothing failed.</summary>
        public const long FormObjectivesAndCompleted = 2;
        /// <summary>Only completed objectives remain visible.</summary>
        public const long FormCompletedOnly = 3;
        /// <summary>A failed objective: every group with its count.</summary>
        public const long FormEveryGroup = 4;

        /// <summary>The protocol has no empty text; an empty group carries
        /// this and its count of zero says why.</summary>
        public const string EmptyGroup = " ";

        // The game's own words, verbatim from the decompile. QuestsLine.setData
        // renders a missing giver or place as this placeholder
        // (QuestsLine.cs:183); QuestLog.GetLinesForQuest prefixes optional
        // steps (QuestLog.cs:42) and appends the level bonus (QuestLog.cs:70).
        private const string UnknownPlaceholder = "<unknown>";
        private const string OptionalPrefix = "Optional: ";
        private const string BonusPrefix = "Bonus reward for completing this quest by level ";

        /// <summary>
        /// The row's origin and objectives as the Quests tab shows them.
        /// The giver and place are what QuestsLine renders beside "Quest
        /// Giver:", its placeholder included, so a missing value is spoken
        /// the way it is drawn instead of vanishing; the known flags carry
        /// the difference. Steps are grouped by their typed status, in
        /// display order within each group: a failed step is failed before
        /// it is finished, as QuestLog tests them. A finished step whose
        /// Collapse flag is set shows its name only. A collapsed row shows
        /// no objectives at all.
        /// </summary>
        public static QuestSummary Compose(string title, string giverName,
            string locationName, bool expanded, IEnumerable<QuestStepText> steps,
            IEnumerable<string> bonusLevels)
        {
            QuestSummary summary = new QuestSummary();
            summary.Title = BlazonMarkup.StripLabel(title ?? "");
            summary.Giver = Origin(giverName, out summary.GiverKnown);
            summary.Location = Origin(locationName, out summary.LocationKnown);
            summary.Expanded = expanded;
            summary.Objectives = EmptyGroup;
            summary.Completed = EmptyGroup;
            summary.Failed = EmptyGroup;
            summary.Form = FormOriginOnly;
            if (!expanded)
            {
                return summary;
            }

            List<QuestStepText> ordered = new List<QuestStepText>();
            if (steps != null)
            {
                foreach (QuestStepText step in steps)
                {
                    if (step != null && !step.Hidden)
                    {
                        ordered.Add(step);
                    }
                }
            }
            // A stable ordinal sort, as Enumerable.OrderBy is.
            List<int> positions = new List<int>(ordered.Count);
            for (int i = 0; i < ordered.Count; i++)
            {
                positions.Add(i);
            }
            positions.Sort(delegate(int a, int b)
            {
                int byOrdinal = ordered[a].Ordinal.CompareTo(ordered[b].Ordinal);
                return byOrdinal != 0 ? byOrdinal : a.CompareTo(b);
            });

            List<string> open = new List<string>();
            List<string> completed = new List<string>();
            List<string> failed = new List<string>();
            foreach (int position in positions)
            {
                QuestStepText step = ordered[position];
                string sentence = StepSentence(step);
                if (sentence == null)
                {
                    continue;
                }
                if (step.Failed)
                {
                    failed.Add(sentence);
                }
                else if (step.Finished)
                {
                    completed.Add(sentence);
                }
                else
                {
                    open.Add(sentence);
                }
            }
            summary.ObjectiveCount = open.Count;
            summary.CompletedCount = completed.Count;
            summary.FailedCount = failed.Count;

            List<string> openLines = new List<string>(open);
            if (bonusLevels != null)
            {
                foreach (string level in bonusLevels)
                {
                    string plain = BlazonMarkup.Strip(level ?? "").Trim();
                    if (plain.Length > 0)
                    {
                        openLines.Add(BonusPrefix + plain + ".");
                    }
                }
            }
            string openText = Group(openLines);
            string completedText = Group(completed);
            string failedText = Group(failed);
            summary.Objectives = openText ?? EmptyGroup;
            summary.Completed = completedText ?? EmptyGroup;
            summary.Failed = failedText ?? EmptyGroup;

            if (failedText != null)
            {
                summary.Form = FormEveryGroup;
            }
            else if (openText != null && completedText != null)
            {
                summary.Form = FormObjectivesAndCompleted;
            }
            else if (openText != null)
            {
                summary.Form = FormObjectives;
            }
            else if (completedText != null)
            {
                summary.Form = FormCompletedOnly;
            }
            return summary;
        }

        private static string Origin(string value, out bool known)
        {
            string plain = BlazonMarkup.StripLabel(value ?? "");
            known = value != null && plain.Length > 0;
            return known ? plain : BlazonMarkup.StripLabel(UnknownPlaceholder);
        }

        private static string StepSentence(QuestStepText step)
        {
            string name = BlazonMarkup.Strip(step.Name ?? "").Trim();
            if (name.Length == 0)
            {
                return null;
            }
            if (step.Optional)
            {
                name = OptionalPrefix + name;
            }
            List<string> lines = new List<string> { name };
            if (!step.Finished || !step.Collapse)
            {
                lines.AddRange(BlazonMarkup.Strip(step.Text ?? "").Split('\n'));
            }
            return BlazonMarkup.JoinSentences(lines);
        }

        /// <summary>Sentences joined, closed with a full stop so the map's
        /// next label starts a sentence of its own.</summary>
        private static string Group(List<string> sentences)
        {
            string joined = BlazonMarkup.JoinSentences(sentences);
            if (joined == null)
            {
                return null;
            }
            char last = joined[joined.Length - 1];
            return last == '.' || last == '!' || last == '?' ? joined : joined + ".";
        }
    }

    /// <summary>
    /// The point balance a character-sheet tab keeps in its header: the
    /// Skills tab's skill points (SkillsAndPowersStatusScreen.UpdateData,
    /// :338), or the Attributes and Powers tab's attribute and mutation
    /// points (CharacterStatusScreen.UpdateViewFromData, :253-261) with the
    /// mutation term the tab titles them with and whether the tab offers
    /// mutations at all (ShowScreen, :510-532, hides the panel and the Buy
    /// Mutation option for True Kin without mutations).
    /// </summary>
    public sealed class SheetPoints
    {
        public bool Skills;
        public long SkillPoints;
        public long AttributePoints;
        public long MutationPoints;
        public string MutationTerm;
        public bool MutationPointsShown;

        public static SheetPoints ForSkills(long skillPoints)
        {
            return new SheetPoints { Skills = true, SkillPoints = skillPoints };
        }

        public static SheetPoints ForAttributes(long attributePoints, long mutationPoints,
            string mutationTerm, bool mutationPointsShown)
        {
            return new SheetPoints
            {
                Skills = false,
                AttributePoints = attributePoints,
                MutationPoints = mutationPoints,
                MutationTerm = mutationTerm,
                MutationPointsShown = mutationPointsShown,
            };
        }

        public string Key
        {
            get
            {
                System.Globalization.CultureInfo invariant =
                    System.Globalization.CultureInfo.InvariantCulture;
                return Skills
                    ? "skills" + SkillPoints.ToString(invariant)
                    : "attributes" + AttributePoints.ToString(invariant)
                        + "" + MutationPoints.ToString(invariant)
                        + "" + (MutationTerm ?? "")
                        + "" + (MutationPointsShown ? "1" : "0");
            }
        }
    }

    /// <summary>
    /// When the sheet's point balance speaks. The balance is not a row, so
    /// a cursor move never says it; it speaks once when its tab is shown,
    /// once for each change, and when F10 asks. Every emission is ordered
    /// behind the tab's list announcement, which interrupts: a balance sent
    /// first would be flushed by it. So an entry or a change waits for the
    /// owning tab's list to begin (AfterListBegin) and falls back to the
    /// ticker only after a bound, for a change that rebuilds no list
    /// (Buy Mutation while the attribute list holds focus).
    ///
    /// A popup over the sheet pushes its own game view, so the tab, its list
    /// and its balance all retire while it is open; when the tab is shown
    /// again the balance is a new entry, announced behind the list again
    /// with whatever the purchase left. The bounds are therefore counted
    /// from the later of the last draw and the tab's return, never from a
    /// presentation the popup interrupted.
    ///
    /// Owners are the tab screens, compared by reference. Nothing here
    /// touches the game; BlazonSheet feeds it from the tab's own render
    /// calls and the active tab, on Unity's thread.
    /// </summary>
    public static class BlazonSheetPoints
    {
        /// <summary>Ticker frames an entry waits for its tab's list.
        /// The list can open several frames after the tab.</summary>
        public const int EntryWaitFrames = 60;

        /// <summary>Ticker frames a change waits for a list rebuild; a
        /// purchase that changes a row rebuilds on the next update.</summary>
        public const int ChangeWaitFrames = 30;

        private static object stashOwner;
        private static SheetPoints stash;
        private static long stashFrame;
        private static object presentedOwner;
        private static long presentation;
        private static long frame;
        private static object sweptOwner;
        private static long activeFrame;

        private static bool live;
        private static object liveOwner;
        private static long livePresentation;
        private static string liveKey;

        /// <summary>The tab rendered its balance (the postfix on the
        /// method that draws it).</summary>
        public static void Observe(object owner, SheetPoints values)
        {
            if (owner == null || values == null)
            {
                return;
            }
            if (!ReferenceEquals(owner, stashOwner))
            {
                stashOwner = owner;
                stash = values;
                stashFrame = frame;
                return;
            }
            if (stash == null || stash.Key != values.Key)
            {
                stash = values;
                stashFrame = frame;
            }
        }

        /// <summary>The tab was shown (its ShowScreen finished): a new
        /// presentation, announced afresh.</summary>
        public static void Present(object owner, SheetPoints values)
        {
            if (owner == null || values == null)
            {
                return;
            }
            stashOwner = owner;
            stash = values;
            presentedOwner = owner;
            presentation++;
            stashFrame = frame;
        }

        /// <summary>A list of listOwner's just began (BlazonLists.Observe,
        /// after BeginUiList): the balance may follow it now.</summary>
        public static void AfterListBegin(BlazonBridge bridge, object listOwner,
            object activeOwner)
        {
            if (listOwner == null || !ReferenceEquals(listOwner, activeOwner))
            {
                return;
            }
            RetireStale(bridge, activeOwner);
            bool entry;
            if (Pending(activeOwner, out entry))
            {
                Emit(bridge, entry);
            }
        }

        /// <summary>Once per ticker frame, with the tab the sheet shows (null
        /// off the sheet).</summary>
        public static void Sweep(BlazonBridge bridge, object activeOwner)
        {
            frame++;
            if (!ReferenceEquals(activeOwner, sweptOwner))
            {
                sweptOwner = activeOwner;
                activeFrame = frame;
            }
            RetireStale(bridge, activeOwner);
            bool entry;
            if (!Pending(activeOwner, out entry))
            {
                return;
            }
            long since = Math.Max(stashFrame, activeFrame);
            if (frame - since >= (entry ? EntryWaitFrames : ChangeWaitFrames))
            {
                Emit(bridge, entry);
            }
        }

        /// <summary>F10 on a tab with a balance: say it again as a new
        /// occurrence.</summary>
        public static void Restate(BlazonBridge bridge, object activeOwner)
        {
            RetireStale(bridge, activeOwner);
            if (!Ready(activeOwner))
            {
                return;
            }
            Emit(bridge, true);
        }

        /// <summary>Forget everything (the stand-alone harness runs several
        /// sheets in one process).</summary>
        public static void Reset()
        {
            stashOwner = null;
            stash = null;
            stashFrame = 0;
            presentedOwner = null;
            presentation = 0;
            frame = 0;
            sweptOwner = null;
            activeFrame = 0;
            live = false;
            liveOwner = null;
            livePresentation = 0;
            liveKey = null;
        }

        private static bool Ready(object activeOwner)
        {
            return activeOwner != null && stash != null
                && ReferenceEquals(activeOwner, stashOwner)
                && ReferenceEquals(activeOwner, presentedOwner);
        }

        private static bool Pending(object activeOwner, out bool entry)
        {
            entry = false;
            if (!Ready(activeOwner))
            {
                return false;
            }
            entry = !live || livePresentation != presentation;
            return entry || liveKey != stash.Key;
        }

        private static void RetireStale(BlazonBridge bridge, object activeOwner)
        {
            if (live && (!ReferenceEquals(activeOwner, liveOwner)
                || !ReferenceEquals(activeOwner, presentedOwner)))
            {
                live = false;
                liveOwner = null;
                liveKey = null;
                bridge.EndSheetPoints();
            }
        }

        private static void Emit(BlazonBridge bridge, bool restart)
        {
            bridge.EmitSheetPoints(stash, restart);
            live = true;
            liveOwner = stashOwner;
            livePresentation = presentation;
            liveKey = stash.Key;
        }
    }
}
