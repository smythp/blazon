using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Sockets;
using System.Text.Json;
using Blazon;

// The bridge uses Unity only for logging. No speech or game process runs here.
namespace UnityEngine
{
    public static class Debug
    {
        public static void Log(object message) { }
        public static void LogWarning(object message) { Console.Error.WriteLine(message); }
    }
}

// The composer and bridge report quest origins and objectives as well as
// point balances on the Skills and Attributes tabs.
static class SheetTest
{
    static Socket receiver;
    static int failures;

    sealed class Op
    {
        public string Name;
        public string Kind;
        public string CollectionId;
        public string LifetimeKind;
        public string LifetimeId;
        public List<string> Keys = new List<string>();
        public Dictionary<string, JsonElement> Fields = new Dictionary<string, JsonElement>();
    }

    static void Fail(string message)
    {
        failures++;
        Console.WriteLine("FAIL " + message);
    }

    static void Equal<T>(T expected, T actual, string context)
    {
        if (!EqualityComparer<T>.Default.Equals(expected, actual))
            Fail(context + ": expected <" + expected + ">, got <" + actual + ">");
    }

    /// <summary>The next datagram's collection operations, the subject
    /// upsert left out.</summary>
    static List<Op> Next(string context)
    {
        byte[] buffer = new byte[1 << 20];
        int length;
        try
        {
            length = receiver.Receive(buffer);
        }
        catch (SocketException)
        {
            Fail(context + ": no datagram arrived");
            return new List<Op>();
        }
        var ops = new List<Op>();
        using (JsonDocument document = JsonDocument.Parse(buffer.AsMemory(0, length)))
        {
            JsonElement operations;
            if (!document.RootElement.TryGetProperty("operations", out operations))
            {
                ops.Add(new Op { Name = document.RootElement.GetProperty("type").GetString() });
                return ops;
            }
            foreach (JsonElement operation in operations.EnumerateArray())
            {
                string name = operation.GetProperty("op").GetString();
                if (name == "upsert")
                    continue;
                var op = new Op { Name = name };
                if (name == "end_lifetime")
                {
                    op.LifetimeKind = operation.GetProperty("lifetime").GetProperty("kind").GetString();
                    op.LifetimeId = operation.GetProperty("lifetime").GetProperty("id").GetString();
                }
                else
                {
                    JsonElement collection = operation.GetProperty("collection");
                    op.Kind = collection.GetProperty("kind").GetString();
                    op.CollectionId = collection.GetProperty("id").GetString();
                    op.LifetimeKind = collection.GetProperty("lifetime").GetProperty("kind").GetString();
                    op.LifetimeId = collection.GetProperty("lifetime").GetProperty("id").GetString();
                    foreach (JsonElement piece in operation.GetProperty("pieces").EnumerateArray())
                    {
                        string key = piece.GetProperty("key").GetString();
                        op.Keys.Add(key);
                        op.Fields[key] = piece.GetProperty("value").Clone();
                    }
                }
                ops.Add(op);
            }
        }
        return ops;
    }

    static Op NextOne(string context)
    {
        List<Op> ops = Next(context);
        if (ops.Count != 1)
        {
            Fail(context + ": expected one operation, got " + ops.Count);
            return new Op { Name = "missing" };
        }
        return ops[0];
    }

    static Op Replace(string kind, string context)
    {
        Op op = NextOne(context);
        Equal("replace", op.Name, context + " op");
        Equal(kind, op.Kind, context + " kind");
        return op;
    }

    static Op End(string lifetimeKind, string context)
    {
        Op op = NextOne(context);
        Equal("end_lifetime", op.Name, context + " op");
        Equal(lifetimeKind, op.LifetimeKind, context + " lifetime kind");
        return op;
    }

    static void Silent(string context)
    {
        if (receiver.Poll(20000, SelectMode.SelectRead))
        {
            List<Op> ops = Next(context);
            Fail(context + ": expected silence, got " + (ops.Count > 0 ? ops[0].Name + " " + ops[0].Kind : "a datagram"));
        }
    }

    static string Text(Op op, string key)
    {
        JsonElement value;
        return op.Fields.TryGetValue(key, out value) ? value.GetProperty("text").GetString() : null;
    }

    static long Integer(Op op, string key)
    {
        JsonElement value;
        return op.Fields.TryGetValue(key, out value) ? value.GetProperty("integer").GetInt64() : long.MinValue;
    }

    static void Sweeps(BlazonBridge bridge, object active, int frames)
    {
        for (int i = 0; i < frames; i++)
            BlazonSheetPoints.Sweep(bridge, active);
    }

    // -- quest composition -------------------------------------------------

    const string SaltMarsh =
        "subterranean salt marsh, lair of Feethebeech, legendary glowpad, 1 stratum deep";

    static QuestSummary RecoverBoyOfUnion(bool expanded)
    {
        // The giver is unknown and the origin is a salt marsh. Both
        // objectives are open, and the second uses colored names.
        return BlazonQuestText.Compose("{{W|Recover Boy of Union, Crabsgift}}", null,
            SaltMarsh, expanded, new List<QuestStepText>
            {
                new QuestStepText { Name = "Locate Kimrivah Tavern",
                    Text = "Travel to the historical site of Kimrivah Tavern.", Ordinal = 0 },
                new QuestStepText { Name = "Recover Boy of Union, Crabsgift",
                    Text = "Recover {{M|Boy of Union}}, {{G|Crabsgift}} at Sur.", Ordinal = 1 },
            }, null);
    }

    static QuestSummary Canticle(bool expanded)
    {
        // Inserted out of display order; a finished step with Collapse set
        // shows its name only, one without shows its text; a hidden step is
        // never drawn; an optional step keeps the game's own prefix; the
        // level bonus follows the open steps as QuestLog appends it.
        return BlazonQuestText.Compose("{{W|A Canticle for Barathrum}}", "Argyve", "Joppa",
            expanded, new List<QuestStepText>
            {
                new QuestStepText { Name = "Speak with the Barathrumites",
                    Text = "Ask the Barathrumites about Argyve's strange signal.", Ordinal = 2 },
                new QuestStepText { Name = "Travel to Grit Gate",
                    Text = "Travel to the ruined, subterranean gate northeast of Joppa.",
                    Ordinal = 0, Finished = true, Collapse = true },
                new QuestStepText { Name = "Locate the Barathrumite Enclave",
                    Text = "Locate the Barathrumite enclave within Grit Gate",
                    Ordinal = 1, Finished = true, Collapse = false },
                new QuestStepText { Name = "Hidden step", Text = "Never drawn.",
                    Ordinal = 3, Hidden = true },
                new QuestStepText { Name = "Prepare Defenses",
                    Text = "Power laser emplacements.", Ordinal = 4, Optional = true },
            }, new List<string> { "12", "18" });
    }

    static void CheckComposition()
    {
        QuestSummary recover = RecoverBoyOfUnion(true);
        Equal("Recover Boy of Union, Crabsgift", recover.Title, "recover title");
        Equal("unknown", recover.Giver, "a missing giver speaks as the tab draws it");
        Equal(false, recover.GiverKnown, "recover giver known");
        Equal(SaltMarsh, recover.Location, "recover location");
        Equal(true, recover.LocationKnown, "recover location known");
        Equal(BlazonQuestText.FormObjectives, recover.Form, "recover form");
        Equal("Locate Kimrivah Tavern. Travel to the historical site of Kimrivah Tavern. "
            + "Recover Boy of Union, Crabsgift. Recover Boy of Union, Crabsgift at Sur.",
            recover.Objectives, "recover objectives");
        Equal(2L, recover.ObjectiveCount, "recover objective count");
        Equal(BlazonQuestText.EmptyGroup, recover.Completed, "recover completed");
        Equal(0L, recover.CompletedCount, "recover completed count");
        Equal(BlazonQuestText.EmptyGroup, recover.Failed, "recover failed");
        Equal(0L, recover.FailedCount, "recover failed count");

        QuestSummary canticle = Canticle(true);
        Equal("Argyve", canticle.Giver, "canticle giver");
        Equal(true, canticle.GiverKnown, "canticle giver known");
        Equal("Joppa", canticle.Location, "canticle location");
        Equal(BlazonQuestText.FormObjectivesAndCompleted, canticle.Form, "canticle form");
        Equal("Speak with the Barathrumites. Ask the Barathrumites about Argyve's strange signal. "
            + "Optional: Prepare Defenses. Power laser emplacements. "
            + "Bonus reward for completing this quest by level 12. "
            + "Bonus reward for completing this quest by level 18.",
            canticle.Objectives, "canticle objectives");
        Equal(2L, canticle.ObjectiveCount, "the bonus is not a step");
        Equal("Travel to Grit Gate. Locate the Barathrumite Enclave. "
            + "Locate the Barathrumite enclave within Grit Gate.",
            canticle.Completed, "canticle completed");
        Equal(2L, canticle.CompletedCount, "canticle completed count");

        QuestSummary collapsed = Canticle(false);
        Equal(BlazonQuestText.FormOriginOnly, collapsed.Form, "a collapsed row speaks its origin only");
        Equal(false, collapsed.Expanded, "collapsed flag");
        Equal("Argyve", collapsed.Giver, "collapsed giver");
        Equal(BlazonQuestText.EmptyGroup, collapsed.Objectives, "collapsed objectives hidden");
        Equal(0L, collapsed.ObjectiveCount, "collapsed objective count");
        Equal(0L, collapsed.CompletedCount, "collapsed completed count");
        if (collapsed.Key == canticle.Key)
            Fail("collapsing a row must change its key");

        QuestSummary failed = BlazonQuestText.Compose("Love and Fear", "Neelahind", "Bey Lah", true,
            new List<QuestStepText>
            {
                new QuestStepText { Name = "Rescue an Imperiled Love",
                    Text = "Intervene before the fate of the lovers is sealed.",
                    Ordinal = 0, Failed = true, Finished = true, Collapse = true, Optional = true },
                new QuestStepText { Name = "Speak to Warden Neelahind",
                    Text = "Speak to Warden Neelahind, who was close friends with Eskhind.",
                    Ordinal = 1 },
            }, null);
        Equal(BlazonQuestText.FormEveryGroup, failed.Form, "a failed step names every group");
        Equal("Optional: Rescue an Imperiled Love.", failed.Failed,
            "a failed step is failed before it is finished");
        Equal(1L, failed.FailedCount, "failed count");
        Equal(1L, failed.ObjectiveCount, "failed quest open count");
        Equal(BlazonQuestText.EmptyGroup, failed.Completed, "failed quest completed group");

        QuestSummary done = BlazonQuestText.Compose("Fetch", "{{K|}}", null, true,
            new List<QuestStepText>
            {
                new QuestStepText { Name = "Find it", Text = "Somewhere.", Finished = true, Collapse = true },
            }, null);
        Equal(BlazonQuestText.FormCompletedOnly, done.Form, "only completed steps");
        Equal("Find it.", done.Completed, "a group closes its last sentence");
        Equal("unknown", done.Giver, "a giver that strips to nothing is unknown");
        Equal(false, done.GiverKnown, "blank giver is not known");
        Equal("unknown", done.Location, "a missing place is unknown");
        Equal(false, done.LocationKnown, "missing place is not known");

        QuestSummary hidden = BlazonQuestText.Compose("Secret", "Mehmet", "Joppa", true,
            new List<QuestStepText> { new QuestStepText { Name = "Hush", Hidden = true } }, null);
        Equal(BlazonQuestText.FormOriginOnly, hidden.Form, "no visible step leaves the origin alone");
    }

    static void CheckQuestEmission(BlazonBridge bridge)
    {
        var labels = new List<string>
        {
            "Visit the Garrisons of Dakesh", "A Canticle for Barathrum",
            "Visit Kimrivah Tavern", "Recover Boy of Union, Crabsgift",
        };
        long list = bridge.BeginUiList("quests", "Quests", labels, 3);
        Replace("qud.ui-list.state", "quest list");

        bridge.UpdateQuest(list, 3, RecoverBoyOfUnion(true));
        Op quest = Replace("qud.quest.state", "quest row");
        Equal("quest_instance", quest.LifetimeKind, "quest lifetime kind");
        Equal(string.Join(",", new[]
            {
                "title", "giver", "giver_known", "location", "location_known",
                "expanded", "form", "objectives", "objective_count", "completed",
                "completed_count", "failed", "failed_count",
            }), string.Join(",", quest.Keys), "quest field order");
        Equal("unknown", Text(quest, "giver"), "wire giver");
        Equal(0L, Integer(quest, "giver_known"), "wire giver known");
        Equal(SaltMarsh, Text(quest, "location"), "wire location");
        Equal(1L, Integer(quest, "location_known"), "wire location known");
        Equal(1L, Integer(quest, "expanded"), "wire expanded");
        Equal(BlazonQuestText.FormObjectives, Integer(quest, "form"), "wire form");
        Equal(2L, Integer(quest, "objective_count"), "wire objective count");
        Equal(" ", Text(quest, "completed"), "an empty group is whitespace on the wire");

        bridge.UpdateQuest(list, 3, RecoverBoyOfUnion(true));
        Silent("the per-frame observation of one quest row");

        bridge.UpdateQuest(list, 1, Canticle(true));
        Op ended = End("quest_instance", "moving off a quest ends it");
        Equal(quest.LifetimeId, ended.LifetimeId, "the previous quest ends");
        Op canticle = Replace("qud.quest.state", "the next quest row");
        Equal("Argyve", Text(canticle, "giver"), "next giver");
        Equal(BlazonQuestText.FormObjectivesAndCompleted, Integer(canticle, "form"), "next form");

        bridge.UpdateQuest(list + 1000, 0, RecoverBoyOfUnion(true));
        Silent("a stale list emits no quest");

        bridge.UpdateQuest(list, 0, null);
        End("quest_instance", "a row that is not a quest ends the quest");
        bridge.UpdateQuest(list, 0, null);
        Silent("nothing live, nothing to end");

        bridge.UpdateQuest(list, 1, Canticle(false));
        Op origin = Replace("qud.quest.state", "a collapsed row");
        Equal(BlazonQuestText.FormOriginOnly, Integer(origin, "form"), "collapsed form");
        Equal(0L, Integer(origin, "expanded"), "collapsed on the wire");

        bridge.EndUiList(list);
        Op first = NextOne("the list's end");
        Equal("end_lifetime", first.Name, "list end first op");
        Equal("quest_instance", first.LifetimeKind, "the quest ends before its list");
        End("ui_list_instance", "then the list");
        bridge.UpdateQuest(list, 1, Canticle(true));
        Silent("no quest after its list ended");
    }

    // -- saved point balances ------------------------------------------------

    static void CheckSheetPoints(BlazonBridge bridge)
    {
        BlazonSheetPoints.Reset();
        object skills = new object();
        object attributes = new object();
        object equipment = new object();

        // ShowScreen draws the header inside (UpdateData) and then finishes.
        BlazonSheetPoints.Observe(skills, SheetPoints.ForSkills(304));
        BlazonSheetPoints.Present(skills, SheetPoints.ForSkills(304));
        Sweeps(bridge, skills, 10);
        Silent("the entry waits for the tab's list, which would flush it");
        BlazonSheetPoints.AfterListBegin(bridge, skills, skills);
        Op entry = Replace("qud.skill-points.state", "skills entry after its list");
        Equal("sheet_points_instance", entry.LifetimeKind, "points lifetime kind");
        Equal(304L, Integer(entry, "skill_points"), "capture input 61's 304 SP");
        Equal("skill_points", string.Join(",", entry.Keys), "skill point fields");

        bridge.SendInput("read_collection");
        List<Op> resync = Next("resync");
        bool restated = false;
        foreach (Op op in resync)
            restated |= op.Kind == "qud.skill-points.state";
        Equal(true, restated, "the resync restates the live balance");
        Next("input datagram");

        BlazonSheetPoints.AfterListBegin(bridge, skills, skills);
        Sweeps(bridge, skills, 100);
        Silent("an unchanged balance is not said again on a rebuild or a cursor move");

        // A purchase: UpdateData redraws the header, then the list rebuilds.
        BlazonSheetPoints.Observe(skills, SheetPoints.ForSkills(4));
        Silent("a change waits for its rebuild");
        BlazonSheetPoints.AfterListBegin(bridge, skills, skills);
        Op spent = Replace("qud.skill-points.state", "balance after a purchase");
        Equal(entry.LifetimeId, spent.LifetimeId, "a change replaces within the presentation");
        Equal(4L, Integer(spent, "skill_points"), "Berserk! at 300 leaves 4");

        // A change that rebuilds nothing falls back to the ticker.
        BlazonSheetPoints.Observe(skills, SheetPoints.ForSkills(3));
        Sweeps(bridge, skills, BlazonSheetPoints.ChangeWaitFrames - 1);
        Silent("the change still waits");
        Sweeps(bridge, skills, 1);
        Op fallback = Replace("qud.skill-points.state", "balance change without a rebuild");
        Equal(entry.LifetimeId, fallback.LifetimeId, "same presentation");
        Equal(3L, Integer(fallback, "skill_points"), "fallback value");

        // F10 asks again: a new occurrence of the same balance.
        BlazonSheetPoints.Restate(bridge, skills);
        Equal(entry.LifetimeId, End("sheet_points_instance", "F10 retires the spoken balance").LifetimeId,
            "F10 ends the old occurrence");
        Op again = Replace("qud.skill-points.state", "F10 restates");
        if (again.LifetimeId == entry.LifetimeId)
            Fail("F10 must begin a new lifetime so the unchanged balance speaks");
        Equal(3L, Integer(again, "skill_points"), "restated value");

        // Another tab is shown: the balance retires and F10 has none.
        BlazonSheetPoints.Sweep(bridge, equipment);
        End("sheet_points_instance", "leaving the Skills tab");
        BlazonSheetPoints.Restate(bridge, equipment);
        BlazonSheetPoints.AfterListBegin(bridge, skills, equipment);
        Sweeps(bridge, equipment, 100);
        Silent("no balance on a tab without one");

        // A tab drawn but never shown (the mod also ignores Prewarm's draw).
        BlazonSheetPoints.Observe(attributes, SheetPoints.ForAttributes(0, 5, "Mutation", true));
        Sweeps(bridge, attributes, 100);
        BlazonSheetPoints.AfterListBegin(bridge, attributes, attributes);
        Silent("a drawn tab that was not presented says nothing");

        // Attributes and Powers: no list began, so the entry falls back. The
        // tab was already the active one above, so the bound counts from
        // this presentation.
        BlazonSheetPoints.Present(attributes, SheetPoints.ForAttributes(0, 5, "Mutation", true));
        Sweeps(bridge, attributes, BlazonSheetPoints.EntryWaitFrames - 1);
        Silent("the entry waits its bound");
        Sweeps(bridge, attributes, 1);
        Op mutant = Replace("qud.attribute-points.state", "attribute entry fallback");
        Equal("attribute_points,mutation_points,mutation_term,mutation_points_shown",
            string.Join(",", mutant.Keys), "attribute point fields");
        Equal(0L, Integer(mutant, "attribute_points"), "attribute points");
        Equal(5L, Integer(mutant, "mutation_points"), "mutation points");
        Equal("Mutation", Text(mutant, "mutation_term"), "mutation term");
        Equal(1L, Integer(mutant, "mutation_points_shown"), "mutations offered");

        // Buy Mutation spends 4 while the attribute list keeps focus.
        BlazonSheetPoints.Observe(attributes, SheetPoints.ForAttributes(0, 1, "Mutation", true));
        Sweeps(bridge, attributes, BlazonSheetPoints.ChangeWaitFrames);
        Op bought = Replace("qud.attribute-points.state", "after Buy Mutation");
        Equal(mutant.LifetimeId, bought.LifetimeId, "same presentation");
        Equal(1L, Integer(bought, "mutation_points"), "4 of 5 spent");

        // Moving between the tab's lists says nothing new.
        BlazonSheetPoints.AfterListBegin(bridge, attributes, attributes);
        Silent("the mutation list after the attribute list");

        // Shown again (a True Kin without mutations): a new presentation.
        BlazonSheetPoints.Present(attributes, SheetPoints.ForAttributes(2, 0, "Mutation", false));
        BlazonSheetPoints.AfterListBegin(bridge, attributes, attributes);
        End("sheet_points_instance", "a new presentation ends the old one");
        Op kin = Replace("qud.attribute-points.state", "re-shown tab");
        if (kin.LifetimeId == mutant.LifetimeId)
            Fail("a new presentation must be a new lifetime");
        Equal(0L, Integer(kin, "mutation_points_shown"), "no mutations offered");
        Equal(2L, Integer(kin, "attribute_points"), "True Kin attribute points");

        // Page to Skills: the attribute balance retires before Skills speaks.
        BlazonSheetPoints.Observe(skills, SheetPoints.ForSkills(3));
        BlazonSheetPoints.Present(skills, SheetPoints.ForSkills(3));
        BlazonSheetPoints.AfterListBegin(bridge, skills, skills);
        End("sheet_points_instance", "the attributes balance retires");
        Equal(3L, Integer(Replace("qud.skill-points.state", "skills again"), "skill_points"),
            "skills balance on return");

        // A confirmation popup pushes its own view: the balance retires with
        // the tab and list, and the tab's return is a new entry that waits
        // for the list again, however long ago the tab was first shown.
        Sweeps(bridge, skills, 200);
        BlazonSheetPoints.Sweep(bridge, null);
        End("sheet_points_instance", "a popup's view retires the balance");
        BlazonSheetPoints.Observe(skills, SheetPoints.ForSkills(1));
        Sweeps(bridge, skills, 5);
        Silent("the return waits for the list it would otherwise be flushed by");
        BlazonSheetPoints.AfterListBegin(bridge, skills, skills);
        Op returned = Replace("qud.skill-points.state", "the balance after the popup");
        Equal(1L, Integer(returned, "skill_points"), "the purchase's balance");

        // A popup that leaves the list unannounced: the return falls back.
        BlazonSheetPoints.Sweep(bridge, null);
        End("sheet_points_instance", "a second popup");
        Sweeps(bridge, skills, BlazonSheetPoints.EntryWaitFrames);
        Silent("counted from the return, not from the draw");
        Sweeps(bridge, skills, 1);
        Equal(1L, Integer(Replace("qud.skill-points.state", "fallback after a popup"),
            "skill_points"), "unchanged balance restated as an entry");

        // The sheet closes.
        BlazonSheetPoints.Sweep(bridge, null);
        End("sheet_points_instance", "closing the sheet");
        Sweeps(bridge, null, 100);
        Silent("nothing after the sheet closed");
    }

    static int Main()
    {
        string directory = Path.Combine(Path.GetTempPath(), "blazon-sheet-" + Guid.NewGuid().ToString("N").Substring(0, 8));
        Directory.CreateDirectory(directory);
        string priorSocket = Environment.GetEnvironmentVariable("BLAZON_SOCKET");
        try
        {
            string path = Path.Combine(directory, "bridge.sock");
            using (receiver = new Socket(AddressFamily.Unix, SocketType.Dgram, ProtocolType.Unspecified))
            {
                receiver.Bind(new UnixDomainSocketEndPoint(path));
                receiver.ReceiveTimeout = 2000;
                Environment.SetEnvironmentVariable("BLAZON_SOCKET", path);
                BlazonBridge bridge = BlazonBridge.Instance;
                CheckComposition();
                CheckQuestEmission(bridge);
                CheckSheetPoints(bridge);
            }
        }
        finally
        {
            Environment.SetEnvironmentVariable("BLAZON_SOCKET", priorSocket);
            Directory.Delete(directory, true);
        }
        if (failures > 0)
        {
            Console.WriteLine("sheet: " + failures + " failure(s)");
            return 1;
        }
        Console.WriteLine("sheet: all cases pass");
        return 0;
    }
}
