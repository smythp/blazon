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

static class DialogueTest
{
    static void Equal<T>(T expected, T actual, string context)
    {
        if (!EqualityComparer<T>.Default.Equals(expected, actual))
            throw new Exception(context + ": expected " + expected + ", got " + actual);
    }

    static Dictionary<string, JsonElement> ReadFields(Socket receiver, string kind)
    {
        byte[] buffer = new byte[65536];
        // Page changes may first retire the previous lifetime; resync and
        // input datagrams also share the socket. Inspect actual collections.
        for (int attempt = 0; attempt < 16; attempt++)
        {
            int length = receiver.Receive(buffer);
            using (JsonDocument document = JsonDocument.Parse(buffer.AsMemory(0, length)))
            {
                JsonElement operations;
                if (!document.RootElement.TryGetProperty("operations", out operations))
                    continue;
                foreach (JsonElement operation in operations.EnumerateArray())
                {
                    JsonElement collection;
                    if (!operation.TryGetProperty("collection", out collection)
                        || collection.GetProperty("kind").GetString() != kind)
                        continue;
                    var fields = new Dictionary<string, JsonElement>();
                    foreach (JsonElement piece in operation.GetProperty("pieces").EnumerateArray())
                        fields.Add(piece.GetProperty("key").GetString(), piece.GetProperty("value").Clone());
                    return fields;
                }
            }
        }
        throw new Exception("No collection received: " + kind);
    }

    static void CheckLabel(Dictionary<string, JsonElement> fields, string key, string label)
    {
        Equal(label, fields[key].GetProperty("text").GetString(), key + " text");
        Equal(label, fields[key].GetProperty("display").GetString(), key + " display");
    }

    static int Main()
    {
        string directory = Path.Combine(Path.GetTempPath(), "blazon-talk-" + Guid.NewGuid().ToString("N").Substring(0, 8));
        Directory.CreateDirectory(directory);
        string priorSocket = Environment.GetEnvironmentVariable("BLAZON_SOCKET");
        try
        {
            string path = Path.Combine(directory, "bridge.sock");
            using (var receiver = new Socket(AddressFamily.Unix, SocketType.Dgram, ProtocolType.Unspecified))
            {
                receiver.Bind(new UnixDomainSocketEndPoint(path));
                receiver.ReceiveTimeout = 2000;
                Environment.SetEnvironmentVariable("BLAZON_SOCKET", path);
                BlazonBridge bridge = BlazonBridge.Instance;
                foreach (bool classic in new[] { false, true })
                foreach (string label in new[] { "...", "…", "Wait..." })
                foreach (int count in new[] { 1, 2 })
                {
                    long expectedFlag = label == "Wait..." ? 0 : 1;
                    var options = new List<string> { label };
                    if (count == 2) options.Add("Let's trade.");
                    long talk = bridge.BeginTalkPage("Argyve", "Wait...", options, classic);
                    var fields = ReadFields(receiver, "qud.talk.option.state");
                    Equal((long)count, fields["count"].GetProperty("integer").GetInt64(), "count");
                    Equal(expectedFlag, fields["first_is_ellipsis"].GetProperty("integer").GetInt64(), "first flag");
                    Equal(count == 1 ? expectedFlag : 0, fields["sole_is_ellipsis"].GetProperty("integer").GetInt64(), "sole flag");
                    CheckLabel(fields, "option_0", label);
                    bridge.UpdateTalkFocus(talk, label, 0, "test");
                    Equal(false, receiver.Poll(1000, SelectMode.SelectRead), "silent baseline");
                    bridge.UpdateTalkFocus(talk, "Trade", -1, "test");
                    fields = ReadFields(receiver, "qud.talk.focus.state");
                    Equal(0L, fields["label_is_ellipsis"].GetProperty("integer").GetInt64(), "button flag");
                    bridge.UpdateTalkFocus(talk, label, 0, "test");
                    fields = ReadFields(receiver, "qud.talk.focus.state");
                    Equal(expectedFlag, fields["label_is_ellipsis"].GetProperty("integer").GetInt64(), "focus flag");
                    CheckLabel(fields, "label", label);
                    bridge.UpdateTalkFocus(talk, label, 0, "test");
                    Equal(false, receiver.Poll(1000, SelectMode.SelectRead), "unchanged focus");
                    bridge.SendInput("read_collection");
                    fields = ReadFields(receiver, "qud.talk.focus.state");
                    Equal(expectedFlag, fields["label_is_ellipsis"].GetProperty("integer").GetInt64(), "resync flag");
                    CheckLabel(fields, "label", label);
                    // Drain the input datagram after its resync.
                    receiver.Receive(new byte[65536]);
                }
            }
            Console.WriteLine("dialogue bridge: all cases pass");
            return 0;
        }
        finally
        {
            Environment.SetEnvironmentVariable("BLAZON_SOCKET", priorSocket);
            Directory.Delete(directory, true);
        }
    }
}
