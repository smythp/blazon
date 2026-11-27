using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Sockets;
using System.Text.Json;
using System.Threading;
using Blazon;

namespace UnityEngine
{
    public static class Debug
    {
        public static void Log(object message) { }
        public static void LogWarning(object message) { Console.Error.WriteLine(message); }
    }
}

static class LookTest
{
    static int checks;
    static void Equal<T>(T expected, T actual, string context)
    {
        checks++;
        if (!EqualityComparer<T>.Default.Equals(expected, actual))
            throw new Exception(context + ": expected " + expected + ", got " + actual);
    }

    static JsonElement Read(Socket receiver)
    {
        byte[] bytes = new byte[65536];
        int length = receiver.Receive(bytes);
        using (var json = JsonDocument.Parse(bytes.AsMemory(0, length)))
            return json.RootElement.Clone();
    }

    static Dictionary<string, JsonElement> Fields(Socket receiver, string kind)
    {
        for (int i = 0; i < 12; i++)
        {
            JsonElement message = Read(receiver), operations;
            if (!message.TryGetProperty("operations", out operations)) continue;
            foreach (JsonElement op in operations.EnumerateArray())
            {
                JsonElement collection;
                if (!op.TryGetProperty("collection", out collection)
                    || collection.GetProperty("kind").GetString() != kind) continue;
                var fields = new Dictionary<string, JsonElement>();
                foreach (JsonElement field in op.GetProperty("pieces").EnumerateArray())
                    fields[field.GetProperty("key").GetString()] = field.GetProperty("value");
                return fields;
            }
        }
        throw new Exception("Missing " + kind);
    }

    static void CheckSummary(Dictionary<string, JsonElement> fields, int mask)
    {
        Equal("R&D", fields["name"].GetProperty("text").GetString(), "literal ampersand stripped once");
        Equal("A robot.", fields["body"].GetProperty("text").GetString(), "body");
        Equal((mask & 1) != 0 ? "Wounded" : " ", fields["health"].GetProperty("text").GetString(), "health");
        Equal((mask & 2) != 0 ? "Hostile" : " ", fields["attitude"].GetProperty("text").GetString(), "attitude");
        Equal((mask & 4) != 0 ? "Tough" : " ", fields["difficulty"].GetProperty("text").GetString(), "difficulty");
        Equal((long)mask, fields["summary_mask"].GetProperty("integer").GetInt64(), "mask");
    }

    static void Recognition()
    {
        var owner = new object();
        var data = new BlazonLookText("{{W|R&&D}}", "{{y|A robot.}}", "{{R|Wounded}}", "{{R|Hostile}}", "Tough");
        const string body = "A robot.\n\nWounded", title = "R&D\nHostile, Tough";
        Equal(null, BlazonLookActions.Claim(body, title), "outside action");
        var token = BlazonLookActions.Begin(owner);
        Equal(null, BlazonLookActions.Claim(body, title), "before tooltip");
        BlazonLookActions.Capture(token, new object(), data);
        Equal(null, BlazonLookActions.Claim(body, title), "another object's tooltip");
        BlazonLookActions.Capture(token, owner, data);
        BlazonLookActions.Capture(token, owner, new BlazonLookText("wrong", "wrong", "", "", ""));
        foreach (var pair in new[] { new[] { "wrong", title }, new[] { body, "wrong" },
            new[] { "A robot.\n\nPerfect", title }, new[] { body, "R&D\nFriendly, Tough" } })
            Equal(null, BlazonLookActions.Claim(pair[0], pair[1]), "unrelated popup");
        var nested = BlazonLookActions.Begin(new object());
        Equal(null, BlazonLookActions.Claim(body, title), "nested action cannot steal parent");
        BlazonLookActions.End(nested);
        BlazonLookText claimed = null;
        var ui = new Thread(() => claimed = BlazonLookActions.Claim(body, title));
        ui.Start(); ui.Join();
        Equal(data, claimed, "UI claims game-thread snapshot");
        Equal(null, BlazonLookActions.Claim(body, title), "one claim");
        BlazonLookActions.End(token);
        Equal(null, BlazonLookActions.Claim(body, title), "ended action");
        token = BlazonLookActions.Begin(owner);
        BlazonLookActions.Capture(token, owner, data);
        BlazonLookActions.End(token);
        Equal(null, BlazonLookActions.Claim(body, title), "cancel or exception cleans pending snapshot");
    }

    static int Main()
    {
        string directory = Path.Combine(Path.GetTempPath(), "blazon-look-" + Guid.NewGuid().ToString("N").Substring(0, 8));
        Directory.CreateDirectory(directory);
        string prior = Environment.GetEnvironmentVariable("BLAZON_SOCKET");
        try
        {
            Recognition();
            using (var receiver = new Socket(AddressFamily.Unix, SocketType.Dgram, ProtocolType.Unspecified))
            {
                string path = Path.Combine(directory, "bridge.sock");
                receiver.Bind(new UnixDomainSocketEndPoint(path));
                receiver.ReceiveTimeout = 2000;
                Environment.SetEnvironmentVariable("BLAZON_SOCKET", path);
                var bridge = BlazonBridge.Instance;
                for (int mask = 0; mask < 8; mask++)
                {
                    string health = (mask & 1) != 0 ? "{{R|Wounded}}" : "";
                    string attitude = (mask & 2) != 0 ? "{{R|Hostile}}" : "";
                    string difficulty = (mask & 4) != 0 ? "{{W|Tough}}" : "";
                    bridge.EmitLook("{{W|R&&D}}", "A robot.", health, attitude, difficulty);
                    CheckSummary(Fields(receiver, "qud.look.state"), mask);
                    bridge.SendInput("read_collection");
                    CheckSummary(Fields(receiver, "qud.look.state"), mask);
                    Read(receiver); // input after resync
                    bridge.EndLook();
                    Read(receiver); // end look
                    long popup = bridge.BeginPopup("native body", "native title",
                        new List<string> { "press [Space]", "Recall Story" }, 0, null,
                        new BlazonLookText("{{W|R&&D}}", "A robot.", health, attitude, difficulty));
                    CheckSummary(Fields(receiver, "qud.popup.look.state"), mask);
                    var options = Fields(receiver, "qud.popup.option.state");
                    Equal(2L, options["count"].GetProperty("integer").GetInt64(), "popup controls retained");
                    bridge.SendInput("read_collection");
                    CheckSummary(Fields(receiver, "qud.popup.look.state"), mask);
                    Read(receiver); // input after resync
                    bridge.EndPopup(popup);
                    Read(receiver);
                }
                bridge.BeginPopup("Ordinary message", "Title", null, 0, null);
                var normal = Fields(receiver, "qud.popup.state");
                Equal("Ordinary message", normal["body"].GetProperty("text").GetString(), "ordinary popup after Look");
                Equal(false, normal.ContainsKey("health"), "no leaked Look fields");
            }
            Console.WriteLine("look: all " + checks + " checks pass");
            return 0;
        }
        finally
        {
            Environment.SetEnvironmentVariable("BLAZON_SOCKET", prior);
            Directory.Delete(directory, true);
        }
    }
}
