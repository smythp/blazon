using System;
using System.Collections.Generic;
using Blazon;
using XRL;
using XRL.World;
using XRL.World.Effects;
using XRL.World.Parts;

// Runs the mod's own BlazonConditions against stand-in game types
// (GameStubs.cs). The Python map tests replay wire traffic and prove what the
// runtime and the Speaker do with it; they cannot see which C# branch put a
// body on the wire. This does: it drives real polls and checks which of the
// bridge's two collections each change reached.
static class ConditionsTest
{
    static int failures;

    static void Fail(string message)
    {
        failures++;
        Console.WriteLine("FAIL " + message);
    }

    static void Equal(string what, string expected, string actual)
    {
        if (expected != actual)
        {
            Fail(what + ": expected \"" + expected + "\", got \"" + actual + "\"");
        }
    }

    static void True(string what, bool actual)
    {
        if (!actual)
        {
            Fail(what);
        }
    }

    /// <summary>One accepted poll: the ticker calls Check every frame and
    /// BlazonConditions acts on every PollFrames-th.</summary>
    static void Poll(BlazonBridge bridge, string screen)
    {
        for (int i = 0; i < BlazonConditions.PollFrames; i++)
        {
            BlazonConditions.Check(bridge, screen);
        }
    }

    static void Poll(BlazonBridge bridge)
    {
        Poll(bridge, BlazonGameThread.StageView);
    }

    static string Calls(BlazonBridge bridge)
    {
        return string.Join(" | ", bridge.Calls.ToArray());
    }

    static void Clear(BlazonBridge bridge)
    {
        bridge.Calls.Clear();
        bridge.Conditions.Clear();
        bridge.Coatings.Clear();
    }

    static Effect Plain(string description)
    {
        Effect effect = new Effect();
        effect.Description = description;
        return effect;
    }

    static T Coating<T>(string description) where T : Effect, new()
    {
        T effect = new T();
        effect.Description = description;
        return effect;
    }

    static GameObject Body(params Effect[] effects)
    {
        GameObject player = new GameObject();
        player.Effects.AddRange(effects);
        Stomach stomach = new Stomach();
        stomach.Food = "Sated";
        stomach.Water = "Quenched";
        player.AddPart(stomach);
        return player;
    }

    static int Main()
    {
        TypeDecidesThePool();
        BaselineIsSilent();
        CoatingsAndConditionsTravelSeparately();
        TheBarsFilterHoldsInBothPools();
        ACoatingBodyIsTheWholeState();
        NothingIsReadOffTheStage();
        ADisabledBridgeReadsNothing();
        PureCompositions();

        if (failures == 0)
        {
            Console.WriteLine("conditions: all cases pass");
            return 0;
        }
        Console.WriteLine("conditions: " + failures + " failure(s)");
        return 1;
    }

    // The classification is the effect's type. Named oddly so no reader takes
    // the English of a description for the thing being tested.
    static void TypeDecidesThePool()
    {
        True("LiquidCovered is a coating",
            BlazonConditions.IsCoating(Coating<LiquidCovered>("slimy wet")));
        True("LiquidStained is a coating",
            BlazonConditions.IsCoating(Coating<LiquidStained>("bloody")));
        True("Wading is a coating",
            BlazonConditions.IsCoating(Coating<Wading>("wading")));
        // The same English on an ordinary effect is not a coating: nothing
        // here reads the words.
        True("an ordinary effect named like a coating is not one",
            !BlazonConditions.IsCoating(Plain("slimy wet")));
        True("an ordinary effect is not a coating",
            !BlazonConditions.IsCoating(Plain("bleeding")));
    }

    static void BaselineIsSilent()
    {
        BlazonBridge bridge = new BlazonBridge();
        GameObject player = Body(Coating<LiquidCovered>("slimy wet"), Plain("bleeding"));
        The.Player = player;
        Poll(bridge);
        Equal("the first read of a player seeds silently", "", Calls(bridge));

        // A new body seeds again, however different it is.
        The.Player = Body(Coating<LiquidStained>("bloody"), Plain("terrified"));
        Poll(bridge);
        Equal("a body swap seeds silently", "", Calls(bridge));

        // No player at all: nothing to compare, and the next one seeds.
        The.Player = null;
        Poll(bridge);
        Equal("no player reads nothing", "", Calls(bridge));
        The.Player = Body(Coating<LiquidCovered>("wet"));
        Poll(bridge);
        Equal("the player after a gap seeds silently", "", Calls(bridge));
    }

    static void CoatingsAndConditionsTravelSeparately()
    {
        BlazonBridge bridge = new BlazonBridge();
        LiquidCovered covering = Coating<LiquidCovered>("{{g|slimy wet}}");
        Effect bleeding = Plain("{{r|bleeding}}");
        GameObject player = Body(covering, bleeding);
        The.Player = player;
        Poll(bridge);
        Clear(bridge);

        // The covering's own text changes as its liquid mixture does. That is
        // one coating change, not a loss and a gain, and no condition at all.
        covering.Description = "{{r|bloody slimy wet}}";
        Poll(bridge);
        Equal("a renamed covering is one coating change, markup stripped",
            "coating:bloody slimy wet", Calls(bridge));
        Clear(bridge);

        // An ordinary effect changing touches only the condition pool.
        player.Effects.Add(Plain("terrified"));
        Poll(bridge);
        Equal("an ordinary effect is a condition", "condition:terrified", Calls(bridge));
        Clear(bridge);

        // One poll that changes both emits both, the condition first so a
        // coating arriving behind it never takes its place in the queue.
        player.Effects.Remove(bleeding);
        player.Effects.Add(Coating<Wading>("wading"));
        player.GetPart<Stomach>().Food = "Hungry";
        Poll(bridge);
        Equal("a mixed poll emits the condition first, then the whole coating state",
            "condition:no longer bleeding, Hungry | coating:bloody slimy wet, wading",
            Calls(bridge));
        Clear(bridge);

        // Nothing changed: nothing is sent, in either pool.
        Poll(bridge);
        Equal("an unchanged poll is silent", "", Calls(bridge));

        // The same coatings in another order are the same state.
        List<Effect> reordered = new List<Effect>(player.Effects);
        reordered.Reverse();
        player.Effects.Clear();
        player.Effects.AddRange(reordered);
        Poll(bridge);
        Equal("reordering the effects is not a change", "", Calls(bridge));
    }

    static void TheBarsFilterHoldsInBothPools()
    {
        BlazonBridge bridge = new BlazonBridge();
        GameObject player = Body();
        The.Player = player;
        Poll(bridge);
        Clear(bridge);

        // AbilityBar.cs:239-246. A covering the bar would not show does not
        // become a coating either: a LiquidStained concealed by a covering
        // answers null (LiquidStained.cs:87), an expired effect has no
        // duration, and a hidden one suppresses itself.
        LiquidStained concealed = Coating<LiquidStained>(null);
        LiquidCovered expired = Coating<LiquidCovered>("dry");
        expired.Duration = 0;
        LiquidCovered hidden = Coating<LiquidCovered>("secret");
        hidden.Suppressed = true;
        Effect quietCondition = Plain("");
        player.Effects.Add(concealed);
        player.Effects.Add(expired);
        player.Effects.Add(hidden);
        player.Effects.Add(quietCondition);
        Poll(bridge);
        Equal("the bar's filter holds in both pools", "", Calls(bridge));
        Clear(bridge);

        // The stain becoming visible is the coating arriving.
        concealed.Description = "{{r|bloody}}";
        Poll(bridge);
        Equal("a stain the bar starts showing is a coating",
            "coating:bloody", Calls(bridge));
        Clear(bridge);

        // Two coatings whose text is identical are one name, not two.
        player.Effects.Add(Coating<LiquidCovered>("bloody"));
        Poll(bridge);
        Equal("a repeated name is not repeated", "", Calls(bridge));
    }

    static void ACoatingBodyIsTheWholeState()
    {
        BlazonBridge bridge = new BlazonBridge();
        LiquidCovered covering = Coating<LiquidCovered>("slimy wet");
        Wading wading = Coating<Wading>("wading");
        GameObject player = Body(covering, wading);
        The.Player = player;
        Poll(bridge);
        Clear(bridge);

        // Losing one of two says what remains, never "no longer" alone: the
        // announcement that survives a replacement has to state the state.
        player.Effects.Remove(wading);
        Poll(bridge);
        Equal("one coating leaving states what is left", "coating:slimy wet",
            Calls(bridge));
        Clear(bridge);

        // Losing the last one explicitly clears the whole pool.
        player.Effects.Remove(covering);
        Poll(bridge);
        Equal("the last coating leaving says so", "coating:No liquid coatings; not wading.",
            Calls(bridge));
        Clear(bridge);

        // And bare again is not a change.
        Poll(bridge);
        Equal("no coatings twice over is silent", "", Calls(bridge));
    }

    static void NothingIsReadOffTheStage()
    {
        BlazonBridge bridge = new BlazonBridge();
        GameObject player = Body(Coating<LiquidCovered>("slimy wet"));
        The.Player = player;
        Poll(bridge);
        Clear(bridge);

        player.Effects.Add(Plain("bleeding"));
        Poll(bridge, "CharacterSheet");
        Equal("a poll off the Stage reads nothing", "", Calls(bridge));
        Poll(bridge);
        Equal("the change is still there when the Stage returns",
            "condition:bleeding", Calls(bridge));
    }

    static void ADisabledBridgeReadsNothing()
    {
        BlazonBridge bridge = new BlazonBridge();
        bridge.Enabled = false;
        GameObject player = Body(Coating<LiquidCovered>("slimy wet"));
        The.Player = player;
        Poll(bridge);
        player.Effects.Add(Plain("bleeding"));
        Poll(bridge);
        Equal("a disabled bridge is never used", "", Calls(bridge));
    }

    static void PureCompositions()
    {
        List<string> none = new List<string>();
        List<string> one = new List<string>(new string[] { "slimy wet" });
        List<string> two = new List<string>(new string[] { "slimy wet", "wading" });
        List<string> flipped = new List<string>(new string[] { "wading", "slimy wet" });

        Equal("the whole state, gained", "slimy wet, wading",
            BlazonConditions.ComposeCoating(none, two));
        Equal("the whole state, reduced", "slimy wet",
            BlazonConditions.ComposeCoating(two, one));
        Equal("the end clears the whole pool", "No liquid coatings; not wading.",
            BlazonConditions.ComposeCoating(two, none));
        Equal("nothing to nothing composes nothing", "",
            BlazonConditions.ComposeCoating(none, none));

        True("the same names in another order are the same state",
            BlazonConditions.SameNames(two, flipped));
        True("a different count is a change", !BlazonConditions.SameNames(one, two));
        True("a different name is a change",
            !BlazonConditions.SameNames(one,
                new List<string>(new string[] { "bloody slimy wet" })));

        // The ordinary conditions keep their delta wording: they are queued
        // and retained, so each says only what changed.
        Equal("conditions stay a delta", "terrified, no longer bleeding, Hungry",
            BlazonConditions.ComposeChanges(
                new List<string>(new string[] { "bleeding" }),
                new List<string>(new string[] { "terrified" }),
                "Sated", "Hungry", "Quenched", "Quenched"));
        Equal("an unchanged condition composes nothing", "",
            BlazonConditions.ComposeChanges(one, one, "Sated", "Sated",
                "Quenched", "Quenched"));
    }
}
