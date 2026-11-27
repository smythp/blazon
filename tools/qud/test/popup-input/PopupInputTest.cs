using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Sockets;
using System.Text.Json;
using Blazon;
using Qud.UI;
using XRL.UI;

// The input popup's controls, end to end on the C# side: BlazonPopupControls
// reads real PopupMessage button shapes through a stand-in ControlManager,
// and the real BlazonBridge sends what it read over a private socket. The
// Python map tests replay the mirror's traffic through the runtime; this is
// what proves the bridge itself sends the controls once, keeps edits
// value-only, and names no control it has no key for.
static class PopupInputTest
{
    static int failures;

    static void Equal<T>(T expected, T actual, string context)
    {
        if (!EqualityComparer<T>.Default.Equals(expected, actual))
        {
            failures++;
            Console.WriteLine("FAIL " + context + ": expected " + expected + ", got " + actual);
        }
    }

    // --- PopupMessage's own button shapes (PopupMessage.cs:555-635) --------

    static QudMenuItem Bracketed(string command, string hotkey, string label)
    {
        // The desktop keyboard branch: "{{W|[" + description + "]}} {{y|label}}".
        return new QudMenuItem
        {
            text = "{{W|[" + ControlManager.getCommandInputDescription(hotkey, Options.ModernUI)
                + "]}} {{y|" + label + "}}",
            command = command,
            hotkey = hotkey,
        };
    }

    static QudMenuItem Unbracketed(string command, string hotkey, string label)
    {
        // The Hold sets: "{{W|" + description + "}} {{y|label}}".
        return new QudMenuItem
        {
            text = "{{W|" + ControlManager.getCommandInputDescription(hotkey, Options.ModernUI)
                + "}} {{y|" + label + "}}",
            command = command,
            hotkey = hotkey,
        };
    }

    static List<QudMenuItem> SubmitCancel()
    {
        return new List<QudMenuItem>
        {
            Bracketed("keep", "Submit", "Submit"),
            Bracketed("Cancel", "Cancel", "Cancel"),
        };
    }

    static void Bind(string submit, string cancel)
    {
        ControlManager.Descriptions.Clear();
        if (submit != null) ControlManager.Descriptions["Submit"] = submit;
        if (cancel != null) ControlManager.Descriptions["Cancel"] = cancel;
        ControlManager.Descriptions["CmdOptions"] = "Tab";
        ControlManager.Descriptions["CmdHelp"] = "F1";
        ControlManager.Descriptions["Accept"] = "Space";
    }

    static string Controls(BlazonPopupControls controls)
    {
        return controls.SubmitLabel + "|" + controls.SubmitKey + "|"
            + controls.CancelLabel + "|" + controls.CancelKey;
    }

    static string Identity(string key)
    {
        return key;
    }

    static void ReadsNativeButtons()
    {
        Options.ModernUI = true;
        Bind("Return", "Escape");
        ControlManager.Asked.Clear();
        Equal("Submit|Return|Cancel|Escape",
            Controls(BlazonPopupControls.Read(SubmitCancel(), Identity)), "SubmitCancelButton");
        // Asked for the buttons' own hotkey commands with the same glyph flag
        // the button text used.
        Equal(true, ControlManager.Asked.Contains("Submit:True"), "asked Submit with ModernUI");
        Equal(true, ControlManager.Asked.Contains("Cancel:True"), "asked Cancel with ModernUI");

        // Color is neither control.
        List<QudMenuItem> color = SubmitCancel();
        color.Add(Bracketed("Color", "CmdHelp", "Color"));
        Equal("Submit|Return|Cancel|Escape",
            Controls(BlazonPopupControls.Read(color, Identity)), "SubmitCancelColorButton");

        // SubmitCancelHoldButton draws its keys without brackets.
        List<QudMenuItem> hold = new List<QudMenuItem>
        {
            Unbracketed("keep", "Submit", "Submit"),
            Unbracketed("Cancel", "Cancel", "Cancel"),
            Unbracketed("CmdOptions", "CmdOptions", "Hold to Accept"),
        };
        Equal("Return Submit", BlazonMarkup.StripLabel(hold[0].text), "StripLabel keeps the bare key");
        Equal("Submit|Return|Cancel|Escape",
            Controls(BlazonPopupControls.Read(hold, Identity)), "SubmitCancelHoldButton");

        // CancelHoldButton: OnInputSubmit selects Hold to Accept (CmdOptions).
        List<QudMenuItem> cancelHold = new List<QudMenuItem>
        {
            Unbracketed("Cancel", "Cancel", "Cancel"),
            Unbracketed("CmdOptions", "CmdOptions", "Hold to Accept"),
        };
        Equal("Hold to Accept|Tab|Cancel|Escape",
            Controls(BlazonPopupControls.Read(cancelHold, Identity)), "CancelHoldButton");

        // SingleButton: command Accept, hotkey "Accept,Cancel" - no role.
        List<QudMenuItem> single = new List<QudMenuItem>
        {
            new QudMenuItem { text = "{{W|press [Space]}}", command = "Accept", hotkey = "Accept,Cancel" },
        };
        Equal("|||", Controls(BlazonPopupControls.Read(single, Identity)), "SingleButton");
        Equal("|||", Controls(BlazonPopupControls.Read(null, Identity)), "no buttons");

        // A comma list or char: hotkey is not one command: no key is guessed.
        List<QudMenuItem> odd = new List<QudMenuItem>
        {
            new QudMenuItem { text = "{{y|Yes}}", command = "Yes", hotkey = "Accept" },
            new QudMenuItem { text = "{{y|No}}", command = "Cancel", hotkey = "N,Cancel" },
        };
        Equal("Yes|Space|No|", Controls(BlazonPopupControls.Read(odd, Identity)), "comma hotkey");
    }

    static void ReadsCurrentBindings()
    {
        Options.ModernUI = true;
        // Remapped: the text the game drew and the key named both follow the
        // current binding.
        Bind("Ctrl+Enter", "Q");
        Equal("Submit|Ctrl+Enter|Cancel|Q",
            Controls(BlazonPopupControls.Read(SubmitCancel(), Identity)), "remapped");

        // The key is the current description, not a token parsed from text.
        Bind("Return", "Escape");
        List<QudMenuItem> drawn = SubmitCancel();
        Bind("Tab", "Escape");
        Equal("Submit|Tab|Cancel|Escape",
            Controls(BlazonPopupControls.Read(drawn, Identity)), "current binding");

        // Unbound Submit draws "[] Submit" and describes as nothing; the UI
        // context guard is not a key name.
        Bind(null, "NEEDUICONTEXT");
        List<QudMenuItem> unbound = SubmitCancel();
        Equal("[] Submit", BlazonMarkup.Strip(unbound[0].text), "unbound text");
        Equal("Submit||Cancel|", Controls(BlazonPopupControls.Read(unbound, Identity)), "unbound");
        Equal(0L, BlazonBridge.ControlsMask("Submit", "", "Cancel", ""), "unbound mask");

        // The speakable-key hook names the key; an empty answer is no key.
        Bind("+Enter", "");
        BlazonPopupControls named = BlazonPopupControls.Read(SubmitCancel(),
            key => key == "+Enter" ? "Ctrl+Enter" : "");
        Equal("Submit|Ctrl+Enter|Cancel|", Controls(named), "named keys");
        Equal(1L, BlazonBridge.ControlsMask(named.SubmitLabel, named.SubmitKey,
            named.CancelLabel, named.CancelKey), "glyph-only cancel is not spoken");
        Equal(2L, BlazonBridge.ControlsMask(" ", "Return", "Cancel", "Escape"), "blank label");
        Equal(3L, BlazonBridge.ControlsMask("Submit", "Return", "Cancel", "Escape"), "both");
    }

    // --- The bridge over a private socket ---------------------------------

    sealed class Datagram
    {
        public bool Resync;
        public string Type;
        public List<string> Kinds = new List<string>();
        public List<string> Ops = new List<string>();
        public Dictionary<string, Dictionary<string, JsonElement>> Fields =
            new Dictionary<string, Dictionary<string, JsonElement>>();
    }

    static Datagram Next(Socket receiver)
    {
        byte[] buffer = new byte[1 << 20];
        int length = receiver.Receive(buffer);
        Datagram result = new Datagram();
        using (JsonDocument document = JsonDocument.Parse(buffer.AsMemory(0, length)))
        {
            JsonElement root = document.RootElement;
            result.Type = root.GetProperty("type").GetString();
            JsonElement resync;
            result.Resync = root.TryGetProperty("resync", out resync) && resync.GetBoolean();
            JsonElement operations;
            if (!root.TryGetProperty("operations", out operations))
            {
                return result;
            }
            foreach (JsonElement operation in operations.EnumerateArray())
            {
                string op = operation.GetProperty("op").GetString();
                result.Ops.Add(op);
                if (op != "replace")
                {
                    continue;
                }
                string kind = operation.GetProperty("collection").GetProperty("kind").GetString();
                result.Kinds.Add(kind);
                var fields = new Dictionary<string, JsonElement>();
                foreach (JsonElement piece in operation.GetProperty("pieces").EnumerateArray())
                {
                    fields[piece.GetProperty("key").GetString()] = piece.GetProperty("value").Clone();
                }
                result.Fields[kind] = fields;
            }
        }
        return result;
    }

    static string Kinds(Datagram datagram)
    {
        return string.Join(",", datagram.Kinds);
    }

    static void Silent(Socket receiver, string context)
    {
        Equal(false, receiver.Poll(200000, SelectMode.SelectRead), context);
    }

    static string Text(Datagram datagram, string kind, string key)
    {
        return datagram.Fields[kind][key].GetProperty("text").GetString();
    }

    static long Integer(Datagram datagram, string kind, string key)
    {
        return datagram.Fields[kind][key].GetProperty("integer").GetInt64();
    }

    static string Keys(Datagram datagram, string kind)
    {
        return string.Join(",", datagram.Fields[kind].Keys);
    }

    const string State = "qud.popup.input.state";
    const string Change = "qud.popup.input.change.state";
    const string ControlsKind = "qud.popup.input.controls.state";
    const string Prompt = "Add how many basic toolkit to trade.";

    static long Open(BlazonBridge bridge, Socket receiver)
    {
        long popup = bridge.BeginPopup(Prompt, "", null, 0, "input:0");
        Equal("qud.popup.state", Kinds(Next(receiver)), "popup body");
        return popup;
    }

    static void SendsControlsOnceAndEditsValueOnly(BlazonBridge bridge, Socket receiver)
    {
        long popup = Open(bridge, receiver);
        bridge.BeginPopupInput(popup, Prompt, "0", true, "Submit", "Return", "Cancel", "Escape");
        Datagram state = Next(receiver);
        Datagram opening = Next(receiver);
        Datagram controls = Next(receiver);
        Silent(receiver, "nothing after the opening controls");
        Equal(State, Kinds(state), "opening state");
        Equal("prompt,value,numeric,empty,controls,controls_if_empty,"
            + "submit_label,submit_key,cancel_label,cancel_key", Keys(state, State), "state fields");
        Equal(Prompt, Text(state, State, "prompt"), "prompt");
        Equal(1L, Integer(state, State, "numeric"), "number requested");
        Equal(3L, Integer(state, State, "controls"), "state controls");
        Equal(-1L, Integer(state, State, "controls_if_empty"), "nonempty value");
        Equal("Return", Text(state, State, "submit_key"), "state submit key");
        Equal(Change, Kinds(opening), "opening value");
        Equal("value,numeric,empty", Keys(opening, Change), "change fields");
        Equal("0", Text(opening, Change, "value"), "opening value text");
        Equal(ControlsKind, Kinds(controls), "opening controls");
        Equal("controls,submit_label,submit_key,cancel_label,cancel_key",
            Keys(controls, ControlsKind), "controls fields");
        Equal("Submit", Text(controls, ControlsKind, "submit_label"), "submit label");
        Equal("Escape", Text(controls, ControlsKind, "cancel_key"), "cancel key");

        bridge.UpdatePopupInput(popup, "0");
        Silent(receiver, "unchanged value");

        // The capture's field: a numeric request whose text keeps a letter
        // and a space. The value speaks as typed; nothing validates it.
        bridge.UpdatePopupInput(popup, "0o ");
        Datagram editState = Next(receiver);
        Datagram edit = Next(receiver);
        Silent(receiver, "an edit sends no controls");
        Equal(State, Kinds(editState), "edit state");
        Equal(3L, Integer(editState, State, "controls"), "controls retained");
        Equal("Cancel", Text(editState, State, "cancel_label"), "cancel retained");
        Equal(Change, Kinds(edit), "edit value");
        Equal("0o ", Text(edit, Change, "value"), "edit value text");

        bridge.UpdatePopupInput(popup, "");
        Datagram emptyState = Next(receiver);
        Datagram empty = Next(receiver);
        Silent(receiver, "an empty edit sends no controls");
        Equal(" ", Text(emptyState, State, "value"), "empty carrier");
        Equal(1L, Integer(emptyState, State, "empty"), "empty flag");
        Equal(3L, Integer(emptyState, State, "controls_if_empty"), "empty with controls");
        Equal(1L, Integer(empty, Change, "empty"), "empty change");

        // The read key's resync restates all three; it is not an opening.
        bridge.SendInput("read_collection");
        Datagram resync = Next(receiver);
        Equal(true, resync.Resync, "resync flag");
        Equal("qud.popup.state," + State + "," + Change + "," + ControlsKind, Kinds(resync),
            "resync order");
        Equal("input", Next(receiver).Type, "input after resync");

        bridge.EndPopup(popup);
        Datagram end = Next(receiver);
        Equal("end_lifetime", string.Join(",", end.Ops), "one end retires all");
        bridge.SendInput("read_collection");
        Equal("input", Next(receiver).Type, "nothing left to resync");
    }

    static void NamesNoControlWithoutAKey(BlazonBridge bridge, Socket receiver)
    {
        // No control at all: the read is prompt and value, nothing queued.
        long popup = Open(bridge, receiver);
        bridge.BeginPopupInput(popup, "Enter name:", "Yyukat", false, "", "", "", "");
        Datagram state = Next(receiver);
        Equal(Change, Kinds(Next(receiver)), "value without controls");
        Silent(receiver, "no controls collection");
        Equal(0L, Integer(state, State, "numeric"), "text field");
        Equal(0L, Integer(state, State, "controls"), "no controls");
        Equal(" ", Text(state, State, "submit_label"), "absent label carrier");
        Equal(" ", Text(state, State, "cancel_key"), "absent key carrier");
        bridge.UpdatePopupInput(popup, "");
        Datagram emptyState = Next(receiver);
        Next(receiver);
        Equal(0L, Integer(emptyState, State, "controls_if_empty"), "empty, no controls");
        bridge.EndPopup(popup);
        Next(receiver);

        // Submit unbound: only Cancel is named, once.
        popup = Open(bridge, receiver);
        bridge.BeginPopupInput(popup, Prompt, "5", true, "Submit", " ", "Cancel", "Escape");
        state = Next(receiver);
        Next(receiver);
        Datagram controls = Next(receiver);
        Silent(receiver, "cancel-only opening");
        Equal(2L, Integer(state, State, "controls"), "cancel only");
        Equal("Submit", Text(state, State, "submit_label"), "keyless label kept as evidence");
        Equal(" ", Text(state, State, "submit_key"), "keyless key carrier");
        Equal(2L, Integer(controls, ControlsKind, "controls"), "cancel-only controls");
        bridge.EndPopup(popup);
        Next(receiver);
    }

    static int Main()
    {
        string directory = Path.Combine(Path.GetTempPath(),
            "blazon-popup-input-" + Guid.NewGuid().ToString("N").Substring(0, 8));
        Directory.CreateDirectory(directory);
        string priorSocket = Environment.GetEnvironmentVariable("BLAZON_SOCKET");
        try
        {
            ReadsNativeButtons();
            ReadsCurrentBindings();
            string path = Path.Combine(directory, "bridge.sock");
            using (var receiver = new Socket(AddressFamily.Unix, SocketType.Dgram, ProtocolType.Unspecified))
            {
                receiver.Bind(new UnixDomainSocketEndPoint(path));
                receiver.ReceiveTimeout = 2000;
                Environment.SetEnvironmentVariable("BLAZON_SOCKET", path);
                BlazonBridge bridge = BlazonBridge.Instance;
                SendsControlsOnceAndEditsValueOnly(bridge, receiver);
                NamesNoControlWithoutAKey(bridge, receiver);
            }
        }
        finally
        {
            Environment.SetEnvironmentVariable("BLAZON_SOCKET", priorSocket);
            Directory.Delete(directory, true);
        }
        if (failures > 0)
        {
            Console.WriteLine("popup input: " + failures + " failure(s)");
            return 1;
        }
        Console.WriteLine("popup input: all cases pass");
        return 0;
    }
}
