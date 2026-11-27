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

sealed class Collection
{
    public string Kind;
    public string Lifetime;
    public Dictionary<string, JsonElement> Fields = new Dictionary<string, JsonElement>();

    public long Int(string key)
    {
        return Fields[key].GetProperty("integer").GetInt64();
    }

    public string Text(string key)
    {
        return Fields[key].GetProperty("text").GetString();
    }
}

sealed class Datagram
{
    public string Type;
    public bool Resync;
    public List<Collection> Replaced = new List<Collection>();
    public List<string> Ended = new List<string>();
}

/// <summary>Reads what the bridge actually sent over the socket.</summary>
sealed class Wire
{
    private readonly Socket receiver;

    public Wire(Socket receiver)
    {
        this.receiver = receiver;
    }

    public Datagram Next(string context)
    {
        if (!receiver.Poll(2000000, SelectMode.SelectRead))
        {
            throw new Exception(context + ": nothing was sent");
        }
        byte[] buffer = new byte[1 << 20];
        int length = receiver.Receive(buffer);
        Datagram datagram = new Datagram();
        using (JsonDocument document = JsonDocument.Parse(buffer.AsMemory(0, length)))
        {
            JsonElement root = document.RootElement;
            datagram.Type = root.GetProperty("type").GetString();
            JsonElement resync;
            datagram.Resync = root.TryGetProperty("resync", out resync) && resync.GetBoolean();
            JsonElement operations;
            if (!root.TryGetProperty("operations", out operations))
            {
                return datagram;
            }
            foreach (JsonElement operation in operations.EnumerateArray())
            {
                string op = operation.GetProperty("op").GetString();
                if (op == "end_lifetime")
                {
                    datagram.Ended.Add(operation.GetProperty("lifetime").GetProperty("id").GetString());
                    continue;
                }
                if (op != "replace")
                {
                    continue;
                }
                JsonElement meta = operation.GetProperty("collection");
                Collection collection = new Collection
                {
                    Kind = meta.GetProperty("kind").GetString(),
                    Lifetime = meta.GetProperty("lifetime").GetProperty("id").GetString(),
                };
                foreach (JsonElement piece in operation.GetProperty("pieces").EnumerateArray())
                {
                    collection.Fields.Add(piece.GetProperty("key").GetString(),
                        piece.GetProperty("value").Clone());
                }
                datagram.Replaced.Add(collection);
            }
        }
        return datagram;
    }

    /// <summary>The next datagram is one ordinary replace of this kind.</summary>
    public Collection Only(string kind, string context)
    {
        Datagram datagram = Next(context);
        CookingTest.Equal(false, datagram.Resync, context + " resync");
        CookingTest.Equal(1, datagram.Replaced.Count, context + " collections");
        CookingTest.Equal(kind, datagram.Replaced[0].Kind, context + " kind");
        return datagram.Replaced[0];
    }

    public string Ended(string context)
    {
        Datagram datagram = Next(context);
        CookingTest.Equal(0, datagram.Replaced.Count, context + " collections");
        CookingTest.Equal(1, datagram.Ended.Count, context + " ends");
        return datagram.Ended[0];
    }

    public void Quiet(string context)
    {
        if (receiver.Poll(150000, SelectMode.SelectRead))
        {
            Datagram datagram = Next(context);
            string kinds = string.Join(",", datagram.Replaced.ConvertAll(c => c.Kind));
            throw new Exception(context + ": unexpected " + datagram.Type + " " + kinds
                + " " + string.Join(",", datagram.Ended));
        }
    }
}

static class CookingTest
{
    const string Title = "Choose ingredients to cook with.";

    static int checks;

    public static void Equal<T>(T expected, T actual, string context)
    {
        checks++;
        if (!EqualityComparer<T>.Default.Equals(expected, actual))
        {
            throw new Exception(context + ": expected " + expected + ", got " + actual);
        }
    }

    static List<string> Labels(IList<bool> selected)
    {
        int count = 0;
        foreach (bool chosen in selected)
        {
            count += chosen ? 1 : 0;
        }
        // What the observer strips from the game's rendered rows: the
        // checkbox is gone, which is the defect this surface answers.
        return new List<string>
        {
            "Cook with the " + count + " selected ingredients.",
            "bear jerky x14", "beetle jerky x15", "boar jerky x9",
            "eyeless crab's head x1", "worm jerky x12", "Cancel",
        };
    }

    static int Main()
    {
        string directory = Path.Combine(Path.GetTempPath(),
            "blazon-cooking-" + Guid.NewGuid().ToString("N").Substring(0, 8));
        Directory.CreateDirectory(directory);
        string priorSocket = Environment.GetEnvironmentVariable("BLAZON_SOCKET");
        try
        {
            string path = Path.Combine(directory, "bridge.sock");
            using (Socket receiver = new Socket(AddressFamily.Unix, SocketType.Dgram,
                ProtocolType.Unspecified))
            {
                receiver.Bind(new UnixDomainSocketEndPoint(path));
                Environment.SetEnvironmentVariable("BLAZON_SOCKET", path);
                Run(BlazonBridge.Instance, new Wire(receiver));
            }
            Console.WriteLine("cooking picker: all " + checks + " checks pass");
            return 0;
        }
        finally
        {
            Environment.SetEnvironmentVariable("BLAZON_SOCKET", priorSocket);
            Directory.Delete(directory, true);
        }
    }

    static void Run(BlazonBridge bridge, Wire wire)
    {
        List<string> rows = new List<string>
        {
            BlazonCooking.RowName("{{w|bear jerky}}"), "beetle jerky", "boar jerky",
            "eyeless crab's head", "worm jerky",
        };
        Equal("bear jerky", rows[0], "row names are stripped of markup");
        List<long> quantities = new List<long> { 14, 15, 9, 1, 12 };
        object window = new object();
        List<bool> selected = new List<bool> { false, false, false, false, false };

        // Opening: the state travels before the window; the window claims
        // the picker, opens it once and announces its settled selection.
        Stage(bridge, selected, selected, 2, rows, quantities);
        Collection state = wire.Only("qud.cooking.state", "open state");
        string lifetime = state.Lifetime;
        Equal(0L, state.Int("selected_count"), "open count");
        Equal(2L, state.Int("limit"), "open limit");
        Equal(0L, state.Int("over_limit"), "open over");
        Equal(0L, state.Int("excess"), "open excess");
        Equal(" ", state.Text("selected_names"), "open names placeholder");
        Equal(5L, state.Int("count"), "open rows");
        Equal("eyeless crab's head", state.Text("option_3"), "row name");
        for (int i = 0; i < 5; i++)
        {
            Equal(0L, state.Int("checked_" + i), "open checked " + i);
        }
        wire.Quiet("staging emits only the state before the window shows");
        Equal(true, BlazonCooking.Claim(bridge, window, Title, 6, Labels(selected), 0),
            "the staged window is claimed");
        Collection opened = wire.Only("qud.cooking.event.state", "opened");
        Equal(0L, opened.Int("event"), "opened code");
        Equal(Title, opened.Text("name"), "opened subject");
        Equal(2L, opened.Int("limit"), "opened limit");
        Collection selection = wire.Only("qud.cooking.selection.state", "opening selection");
        Equal(BlazonCooking.RoleCook, selection.Int("role"), "cook role");
        Equal(0L, selection.Int("index"), "selection index");
        Equal(1L, selection.Int("position"), "selection position");
        Equal(7L, selection.Int("count"), "entries");
        Equal(1L, selection.Int("presentation"), "first presentation");
        Equal(lifetime, selection.Lifetime, "one lifetime");
        wire.Quiet("nothing else opens the picker");
        Equal(window, BlazonCooking.Window, "the ticker polls the claimed window");
        Equal(true, BlazonCooking.Claim(bridge, window, Title, 6, Labels(selected), 0),
            "observing the same window again stays claimed");
        Equal(false, BlazonCooking.Claim(bridge, new object(), Title, 6, Labels(selected), 0),
            "an unstaged popup is not the picker");
        wire.Quiet("re-observation is silent");

        BlazonCooking.Poll(bridge, window, 0);
        wire.Quiet("the settled selection is the focus baseline");
        BlazonCooking.Poll(bridge, new object(), 1);
        wire.Quiet("another window's highlight is not the picker's");
        BlazonCooking.Poll(bridge, window, 1);
        Collection focus = wire.Only("qud.cooking.focus.state", "move to bear jerky");
        Equal(BlazonCooking.RoleIngredient, focus.Int("role"), "unselected role");
        Equal("bear jerky", focus.Text("label"), "typed row name, not the rendered row");
        Equal(14L, focus.Int("quantity"), "quantity");
        Equal(1L, focus.Int("index"), "focus index");
        BlazonCooking.Poll(bridge, window, 1);
        wire.Quiet("an unchanged highlight is silent");

        // Selecting: the game toggles its own bool and presents again on
        // that row; the event names the row, nothing repeats the prompt.
        Toggle(bridge, wire, window, selected, rows, quantities, 2, 1);
        Collection toggled = LastState;
        Equal(1L, toggled.Int("checked_0"), "the game's bool is spoken as checked");
        Equal("bear jerky", toggled.Text("selected_names"), "selected names");
        Equal(BlazonCooking.EventSelected, LastEvent.Int("event"), "selected");
        Equal("bear jerky", LastEvent.Text("name"), "selected row");
        Equal(1L, LastEvent.Int("selected_count"), "count after one");
        BlazonCooking.Poll(bridge, window, 2);
        Equal("beetle jerky", wire.Only("qud.cooking.focus.state", "beetle").Text("label"),
            "beetle focus");
        Toggle(bridge, wire, window, selected, rows, quantities, 2, 2);
        Equal(BlazonCooking.EventSelected, LastEvent.Int("event"), "second selected");
        Toggle(bridge, wire, window, selected, rows, quantities, 2, 4);
        Equal(BlazonCooking.EventSelectedOverLimit, LastEvent.Int("event"), "over the limit");
        Equal(3L, LastEvent.Int("selected_count"), "three selected");
        Equal(1L, LastEvent.Int("excess"), "one too many");
        Equal(1L, LastState.Int("over_limit"), "state over");
        Equal("bear jerky, beetle jerky, eyeless crab's head", LastState.Text("selected_names"),
            "selected names in row order");

        BlazonCooking.Poll(bridge, window, 0);
        focus = wire.Only("qud.cooking.focus.state", "cook over the limit");
        Equal(BlazonCooking.RoleCookOverLimit, focus.Int("role"), "cook over role");
        Equal(3L, focus.Int("selected_count"), "cook count");
        Equal(4L, focus.Int("presentation"), "fourth window");
        BlazonCooking.Poll(bridge, window, 6);
        focus = wire.Only("qud.cooking.focus.state", "cancel");
        Equal(BlazonCooking.RoleButton, focus.Int("role"), "button role");
        Equal("Cancel", focus.Text("label"), "button label");
        BlazonCooking.Poll(bridge, window, 7);
        wire.Quiet("an index past the entries is ignored");
        BlazonCooking.Poll(bridge, window, 0);
        wire.Only("qud.cooking.focus.state", "back to cook");

        // The read key's resync restates the cooking surface with the truth.
        bridge.SendInput("read_collection");
        Datagram resync = wire.Next("resync");
        Equal(true, resync.Resync, "resync flag");
        Equal("qud.cooking.state,qud.cooking.event.state,qud.cooking.selection.state,"
            + "qud.cooking.focus.state",
            string.Join(",", resync.Replaced.ConvertAll(c => c.Kind)), "resync order");
        Collection restated = resync.Replaced[0];
        long[] expectedChecked = { 1, 1, 0, 1, 0 };
        for (int i = 0; i < 5; i++)
        {
            Equal(expectedChecked[i], restated.Int("checked_" + i), "restated checked " + i);
        }
        Equal("input", wire.Next("read input").Type, "input follows its resync");

        // Cook over the limit: the game shows the picker again on the last
        // toggled row. The refusal is said, and the jumped selection too,
        // every time.
        for (int round = 0; round < 2; round++)
        {
            BlazonCooking.Hidden(window);
            BlazonCooking.Picked(bridge, 0);
            wire.Quiet("an over-limit Cook does not end the picker");
            Stage(bridge, selected, selected, 2, rows, quantities);
            wire.Only("qud.cooking.state", "refused state");
            Collection refused = wire.Only("qud.cooking.event.state", "refused");
            Equal(BlazonCooking.EventCookRefused, refused.Int("event"), "refused code");
            Equal(Title, refused.Text("name"), "refused subject");
            Equal(1L, refused.Int("excess"), "refused excess");
            Equal(true, BlazonCooking.Claim(bridge, window, Title, 6, Labels(selected), 4),
                "re-presented window");
            selection = wire.Only("qud.cooking.selection.state", "jumped selection");
            Equal(BlazonCooking.RoleSelectedIngredient, selection.Int("role"), "selected role");
            Equal("eyeless crab's head", selection.Text("label"), "jumped row");
            Equal(5L, selection.Int("position"), "jumped position");
            Equal(5L + round, selection.Int("presentation"), "presentation numbers the window");
            BlazonCooking.Poll(bridge, window, 0);
            focus = wire.Only("qud.cooking.focus.state", "cook again");
            Equal(5L + round, focus.Int("presentation"), "same entry, new window");
        }

        Toggle(bridge, wire, window, selected, rows, quantities, 2, 4);
        Equal(BlazonCooking.EventDeselected, LastEvent.Int("event"), "deselected");
        Equal(2L, LastEvent.Int("selected_count"), "back within the limit");
        Equal(0L, LastState.Int("over_limit"), "not over");
        BlazonCooking.Poll(bridge, window, 0);
        Equal(BlazonCooking.RoleCook, wire.Only("qud.cooking.focus.state", "cook").Int("role"),
            "cook within the limit");

        // Cook within the limit leaves the loop: the picker ends before the
        // meal's own popups, and nothing of it answers afterwards.
        BlazonCooking.Hidden(window);
        BlazonCooking.Picked(bridge, 0);
        Equal(lifetime, wire.Ended("cook ends the picker"), "cooking lifetime ended");
        Equal(null, BlazonCooking.Window, "no window after the loop");
        BlazonCooking.Poll(bridge, window, 1);
        Equal(false, BlazonCooking.Claim(bridge, window, "", 0, new List<string> { "Continue" }, 0),
            "the meal popup is an ordinary popup");
        BlazonCooking.Close(bridge);
        wire.Quiet("the method exit has nothing left to end");
        bridge.SendInput("read_collection");
        Equal("input", wire.Next("nothing live").Type, "no resync with nothing live");

        // A Spicer's picker: the limit is the game's, and cancel ends it.
        List<bool> spicer = new List<bool> { false, false, false, false, false };
        Stage(bridge, spicer, spicer, 3, rows, quantities);
        state = wire.Only("qud.cooking.state", "spicer state");
        Equal(3L, state.Int("limit"), "spicer limit");
        CookingTest.Equal(false, state.Lifetime == lifetime, "a new picker is a new lifetime");
        BlazonCooking.Claim(bridge, window, Title, 6, Labels(spicer), 0);
        Equal(3L, wire.Only("qud.cooking.event.state", "spicer opened").Int("limit"),
            "spicer opened limit");
        wire.Only("qud.cooking.selection.state", "spicer selection");
        Toggle(bridge, wire, window, spicer, rows, quantities, 3, 1);
        Toggle(bridge, wire, window, spicer, rows, quantities, 3, 2);
        Toggle(bridge, wire, window, spicer, rows, quantities, 3, 3);
        Equal(BlazonCooking.EventSelected, LastEvent.Int("event"), "three within a limit of three");
        BlazonCooking.Hidden(window);
        BlazonCooking.Picked(bridge, -1);
        Equal(state.Lifetime, wire.Ended("cancel ends the picker"), "cancelled lifetime");

        // A different selection list is a different call: the old surface ends.
        List<bool> first = new List<bool> { false, false, false, false, false };
        Stage(bridge, first, first, 2, rows, quantities);
        string firstLifetime = wire.Only("qud.cooking.state", "first call").Lifetime;
        List<bool> second = new List<bool> { false, false, false, false, false };
        Stage(bridge, second, second, 2, rows, quantities);
        Equal(firstLifetime, wire.Ended("a new call ends the old picker"), "replaced lifetime");
        state = wire.Only("qud.cooking.state", "second call");

        // A toggle that is not the one answered changes the state silently.
        BlazonCooking.Claim(bridge, window, Title, 6, Labels(second), 0);
        wire.Only("qud.cooking.event.state", "second opened");
        wire.Only("qud.cooking.selection.state", "second selection");
        BlazonCooking.Hidden(window);
        BlazonCooking.Picked(bridge, 1);
        second[0] = true;
        second[1] = true;
        Stage(bridge, second, second, 2, rows, quantities);
        Equal(2L, wire.Only("qud.cooking.state", "unexpected change").Int("selected_count"),
            "state follows the game");
        wire.Quiet("no event is guessed for a change that was not the answer");

        // The method's exit ends whatever is live, exception or not.
        BlazonCooking.Close(bridge);
        Equal(state.Lifetime, wire.Ended("exit"), "exit ends the picker");

        // A window that does not match the staged rows falls back to the
        // ordinary popup, and the picker stays out of the way until it exits.
        List<bool> odd = new List<bool> { false, false, false, false, false };
        Stage(bridge, odd, odd, 2, rows, quantities);
        string oddLifetime = wire.Only("qud.cooking.state", "odd state").Lifetime;
        Equal(false, BlazonCooking.Claim(bridge, window, Title, 4, Labels(odd), 0),
            "mismatched window");
        Equal(oddLifetime, wire.Ended("mismatch retires the surface"), "retired");
        wire.Quiet("nothing of the refused picker spoke");
        Equal(null, BlazonCooking.Window, "no claimed window");
        BlazonCooking.Picked(bridge, 1);
        odd[0] = true;
        Stage(bridge, odd, odd, 2, rows, quantities);
        Equal(false, BlazonCooking.Claim(bridge, window, Title, 6, Labels(odd), 1),
            "a refused picker is never claimed");
        wire.Quiet("a refused picker stays silent");
        BlazonCooking.Close(bridge);
        wire.Quiet("nothing to end");

        // Same-sized windows must match the exact native title and every
        // menu label. These cases previously suppressed ordinary popup speech.
        foreach (string mismatch in new[] { "title", "row", "order", "quantity", "cook" })
        {
            List<bool> fresh = new List<bool> { false, false, false, false, false };
            Stage(bridge, fresh, fresh, 2, rows, quantities);
            string pending = wire.Only("qud.cooking.state", mismatch + " staged").Lifetime;
            List<string> observed = Labels(fresh);
            string observedTitle = mismatch == "title" ? "Unrelated popup" : Title;
            if (mismatch == "row") observed[1] = "alpha";
            if (mismatch == "quantity") observed[1] = "bear jerky x99";
            if (mismatch == "cook") observed[0] = "Continue";
            if (mismatch == "order")
            {
                string firstLabel = observed[1];
                observed[1] = observed[2];
                observed[2] = firstLabel;
            }
            // A nested PickOption cannot overwrite the pending native snapshot.
            BlazonCooking.ExpectPopup(observedTitle, observed.GetRange(0, 6));
            Equal(false, BlazonCooking.Claim(bridge, window, observedTitle, 6, observed, 0),
                mismatch + " is not the staged window");
            Equal(pending, wire.Ended(mismatch + " fallback"), mismatch + " retires");
            wire.Quiet(mismatch + " emits no cooking narration");
            Equal(null, BlazonCooking.Window, mismatch + " owns no popup");
            BlazonCooking.Close(bridge);
        }
        // A missing prefix observation fails open instead of inventing a match.
        List<bool> uncaptured = new List<bool> { false, false, false, false, false };
        BlazonCooking.Stage(bridge, uncaptured, uncaptured, 2, rows, quantities);
        string uncapturedLifetime = wire.Only("qud.cooking.state", "uncaptured").Lifetime;
        Equal(false, BlazonCooking.Claim(bridge, window, Title, 6, Labels(uncaptured), 0),
            "missing native snapshot falls back");
        Equal(uncapturedLifetime, wire.Ended("uncaptured fallback"), "uncaptured retires");
        wire.Quiet("uncaptured emits no narration");
        BlazonCooking.Close(bridge);

        // Rows the surface cannot name are refused before anything is sent.
        List<bool> unnamed = new List<bool> { false, false };
        Stage(bridge, unnamed, unnamed, 2, new List<string> { "bear jerky", "" },
            new List<long> { 14, 1 });
        wire.Quiet("an unnamed row");
        BlazonCooking.Close(bridge);
        List<bool> uneven = new List<bool> { false, false };
        Stage(bridge, uneven, uneven, 2, new List<string> { "bear jerky" },
            new List<long> { 14 });
        wire.Quiet("rows that do not line up");
        BlazonCooking.Close(bridge);
    }

    // Stage the typed locals, then simulate PickOption's exact argument
    // snapshot. The native-method harness exercises the production prefix.
    static void Stage(BlazonBridge bridge, object identity, IList<bool> selected,
        long limit, IList<string> names, IList<long> quantities)
    {
        BlazonCooking.Stage(bridge, identity, selected, limit, names, quantities);
        List<string> menu = Labels(selected);
        menu.RemoveAt(menu.Count - 1); // the Cancel button is not a menu option
        BlazonCooking.ExpectPopup(Title, menu);
    }

    static Collection LastState;
    static Collection LastEvent;

    /// <summary>One chosen row: the window hides, PickOption answers, the
    /// game flips its bool and presents again on that row.</summary>
    static void Toggle(BlazonBridge bridge, Wire wire, object window, List<bool> selected,
        List<string> rows, List<long> quantities, long limit, int choice)
    {
        BlazonCooking.Hidden(window);
        BlazonCooking.Poll(bridge, window, choice);
        wire.Quiet("a hidden window is not polled");
        BlazonCooking.Picked(bridge, choice);
        wire.Quiet("a toggle does not end the picker");
        selected[choice - 1] = !selected[choice - 1];
        Stage(bridge, selected, selected, limit, rows, quantities);
        LastState = wire.Only("qud.cooking.state", "toggle state " + choice);
        LastEvent = wire.Only("qud.cooking.event.state", "toggle event " + choice);
        Equal(rows[choice - 1], LastEvent.Text("name"), "toggled row");
        Equal(selected[choice - 1] ? 1L : 0L, LastState.Int("checked_" + (choice - 1)),
            "checked follows the game's bool");
        Equal(true, BlazonCooking.Claim(bridge, window, Title, 6, Labels(selected), choice),
            "the re-presented window");
        wire.Quiet("the toggled row was already named");
        BlazonCooking.Poll(bridge, window, choice);
        wire.Quiet("the toggled row is the new baseline");
    }
}
