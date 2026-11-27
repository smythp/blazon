using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Blazon;
using Blazon.UnixDatagrams;
using Blazon.Source;
using Blazon.Source.Codec;

// The production bridge names Unity only for logging. This harness scripts
// the sender beneath it and never opens a socket or starts the game.
namespace UnityEngine
{
    public static class Debug
    {
        public static void Log(object message) { }
        public static Action<string> Warning;
        public static void LogWarning(object message) { if (Warning != null) Warning((string)message); }
    }
}

static class CodecAdapterTest
{
    const BindingFlags Private = BindingFlags.NonPublic
        | BindingFlags.Instance | BindingFlags.Static;

    enum Outcome
    {
        Accepted,
        Refused,
        Closed
    }

    sealed class Host : IBlazonSenderTransport, IBlazonSenderOpener
    {
        public readonly Queue<Outcome> Outcomes = new Queue<Outcome>();
        public readonly List<byte[]> Payloads = new List<byte[]>();
        public Outcome DefaultOutcome = Outcome.Accepted;
        public int OpenCalls;
        public int SendCalls;
        public int CloseCalls;
        public int DisposeCalls;

        public BlazonSenderOpening Open(string path)
        {
            OpenCalls++;
            return new BlazonSenderOpening(this, null, null);
        }

        public SendResult Send(byte[] message)
        {
            SendCalls++;
            byte[] copy = new byte[message.Length];
            Array.Copy(message, copy, message.Length);
            Payloads.Add(copy);
            Outcome outcome = Outcomes.Count == 0 ? DefaultOutcome : Outcomes.Dequeue();
            if (outcome == Outcome.Accepted)
            {
                return new SendResult(SendStatus.Accepted, message.Length, true, message.Length, null);
            }
            FailureCode code = outcome == Outcome.Closed
                ? FailureCode.Closed : FailureCode.WouldBlock;
            return new SendResult(SendStatus.Refused, message.Length, true, null,
                new TransportFailure(code, FailureStage.Send, null, null));
        }

        public CloseResult Close()
        {
            CloseCalls++;
            return new CloseResult(null);
        }

        public void Dispose()
        {
            DisposeCalls++;
        }

        public string Text(int index)
        {
            return Encoding.UTF8.GetString(Payloads[index]);
        }
    }

    sealed class CustomDictionary : Dictionary<string, object> { }
    sealed class CustomList : List<object> { }

    static int checks;

    static void Check(bool condition, string name)
    {
        if (!condition)
        {
            throw new Exception(name);
        }
        checks++;
    }

    static void Equal<T>(T expected, T actual, string name)
    {
        Check(EqualityComparer<T>.Default.Equals(expected, actual),
            name + ": expected " + expected + ", got " + actual);
    }

    static void SameBytes(byte[] expected, byte[] actual, string name)
    {
        if (expected.Length != actual.Length)
        {
            throw new Exception(name + ": lengths " + expected.Length + " and " + actual.Length);
        }
        for (int i = 0; i < expected.Length; i++)
        {
            if (expected[i] != actual[i])
            {
                throw new Exception(name + ": byte " + i + " differs");
            }
        }
        checks++;
    }

    static object Get(object target, string name)
    {
        var field = target.GetType().GetField(name, Private);
        if (field != null) return field.GetValue(target);
        if (target is BlazonBridge)
        {
            var session = Get(target, "session");
            if (name.EndsWith("Ops", StringComparison.Ordinal))
                return ((Dictionary<string, JsonValue[]>)Get(session, "replay"))[name];
            return Get(session, name == "instanceSequence" ? "allocation" : name == "pendingEnds" ? "pending" : name);
        }
        throw new Exception("Missing field: " + name);
    }

    static void Set(object target, string name, object value)
    {
        target.GetType().GetField(name, Private).SetValue(target, value);
    }

    static object Call(object target, string name, params object[] arguments)
    {
        return typeof(BlazonBridge).GetMethod(name, Private).Invoke(target, arguments);
    }

    static BlazonBridge Bridge(Host host, List<string> warnings)
    {
        Environment.SetEnvironmentVariable("BLAZON_SOCKET", "/tmp/blazon-codec-test-unused.sock");
        Environment.SetEnvironmentVariable("BLAZON_HEARTBEAT_SECONDS", "1");
        BlazonBridge bridge = (BlazonBridge)Activator.CreateInstance(typeof(BlazonBridge), true);
        Set(bridge, "sourceRun", "codec-test:run");
        UnityEngine.Debug.Warning = warnings.Add;
        Set(bridge, "session", new SourceSession("codec-test:run", "CavesOfQud", (string)Get(bridge, "Build"),
            new BlazonSender("/tmp/blazon-codec-test-unused.sock", null, host), (string[])Get(bridge, "ReplayOrder")));
        return bridge;
    }

    static void Refuses(Action action, string code, string path, string name)
    {
        try
        {
            action();
        }
        catch (BlazonJsonConversionException error)
        {
            Equal(code, error.Code, name + " code");
            Check(error.Path == path || error.Path.StartsWith(path, StringComparison.Ordinal),
                name + " path " + error.Path);
            return;
        }
        throw new Exception(name + ": did not refuse");
    }

    static IEnumerable<object> LazyValues()
    {
        yield return 1;
    }

    static void AdapterVocabularyAndBytes()
    {
        var integers = new List<object>
        {
            sbyte.MinValue, byte.MaxValue, short.MinValue, ushort.MaxValue,
            int.MinValue, uint.MaxValue, long.MinValue, (ulong)long.MaxValue,
        };
        Equal("[-128,255,-32768,65535,-2147483648,4294967295,-9223372036854775808,9223372036854775807]",
            Encoding.UTF8.GetString(BlazonJsonCodec.Encode(integers)),
            "all eight integral CLR types");

        string odd = "\"\\\n\r\t\b\f/é\u2028\uD800\uD800\uDC00\uDC00";
        string expectedOdd = "\"\\\"\\\\\\n\\r\\t\\u0008\\u000c/é\u2028\uFFFD\uD800\uDC00\uFFFD\"";
        Equal(expectedOdd, Encoding.UTF8.GetString(BlazonJsonCodec.Encode(odd)),
            "Unicode and exact escape spelling");

        var ordered = new Dictionary<string, object>
        {
            { "id", "old" },
            { "z", 1 },
            { "a", 2 },
        };
        ordered["id"] = "new";
        Equal("{\"id\":\"new\",\"z\":1,\"a\":2}",
            Encoding.UTF8.GetString(BlazonJsonCodec.Encode(ordered)),
            "observed member order after id rewrite");

        Refuses(delegate { BlazonJsonCodec.Encode(null); },
            "codec.null_argument", "$", "root null");
        Refuses(delegate { BlazonJsonCodec.Encode(new List<object> { 1, null }); },
            "codec.null_argument", "$[1]", "nested null");
        Refuses(delegate { BlazonJsonCodec.Encode(ulong.MaxValue); },
            "codec.integer_range", "$", "unsigned range");
        Refuses(delegate
        {
            BlazonJsonCodec.Encode(new Dictionary<string, object> { { "\uD800", 1 } });
        }, "codec.key_unicode", "$.members[0].key", "non-scalar UTF-16 key");

        object[] unsupported =
        {
            '7', 1.25f, 1.25d, 1.25m, new byte[] { 1, 2 }, new object(),
            new object[] { 1 }, LazyValues(), new CustomDictionary(), new CustomList(),
        };
        for (int i = 0; i < unsupported.Length; i++)
        {
            object value = unsupported[i];
            Refuses(delegate { BlazonJsonCodec.Encode(value); },
                "codec.unsupported_type", "$", "unsupported host value " + i);
        }
    }

    static void LimitsGraphsAndAliasing()
    {
        var exact = new Dictionary<string, object>
        {
            { "x", new string('x', 1048568) },
        };
        Equal(1048576, BlazonJsonCodec.Encode(exact).Length,
            "complete envelope exact byte ceiling");
        exact["x"] = new string('x', 1048569);
        Refuses(delegate { BlazonJsonCodec.Encode(exact); },
            "codec.size_limit", "$", "complete envelope one byte over");

        object deep = 0;
        for (int i = 0; i < 64; i++)
        {
            deep = new List<object> { deep };
        }
        Equal(129, BlazonJsonCodec.Encode(deep).Length, "depth 64 accepted");
        object tooDeep = new List<object> { deep };
        Refuses(delegate { BlazonJsonCodec.Encode(tooDeep); },
            "codec.depth_limit", "$[0][0]", "depth 65 refused before descent");

        var cycle = new List<object>();
        cycle.Add(cycle);
        Refuses(delegate { BlazonJsonCodec.Encode(cycle); },
            "codec.cycle", "$[0]", "ancestor cycle");

        var shared = new List<object> { "same" };
        var aliases = new List<object> { shared, shared };
        Equal("[[\"same\"],[\"same\"]]",
            Encoding.UTF8.GetString(BlazonJsonCodec.Encode(aliases)),
            "repeated acyclic child");

        byte[] detached = BlazonJsonCodec.Encode(aliases);
        shared[0] = "changed";
        Equal("[[\"same\"],[\"same\"]]", Encoding.UTF8.GetString(detached),
            "source mutation cannot alter output");
        byte[] second = BlazonJsonCodec.Encode(aliases);
        detached[0] = 0;
        Equal((byte)'[', second[0], "separate output ownership");
    }

    static byte[] ExpectedMessagePayload(BlazonBridge bridge, string body)
    {
        const string instance = "qud/message/1";
        const string collection = instance + "/state";
        const string hook = "XRL.Messages.MessageQueue.Add(string)";
        // Frozen pre-extraction wire builder, independent of production authoring.
        var lifetime = new Dictionary<string, object> { { "kind", "message_instance" }, { "id", instance } };
        Func<string, string, object, string, Dictionary<string, object>> piece = (id, kind, life, origin) =>
            new Dictionary<string, object> { { "id", id }, { "kind", kind }, { "lifetime", life }, { "origin", origin },
                { "authority", "game" }, { "currency", "current" }, { "provenance", new Dictionary<string, object> {
                    { "source", "CavesOfQud" }, { "build", (string)Get(bridge, "Build") }, { "hook", hook } } } };
        var subject = piece("qud/game", "game", new Dictionary<string, object> {
            { "kind", "game_session" }, { "id", "codec-test:run" } }, "XRLCore");
        subject.Add("value", new Dictionary<string, object> { { "type", "text" }, { "text", "Caves of Qud" } });
        var field = piece(instance + "/field/body", "field", lifetime, "MessageQueue.Messages");
        field.Add("key", "body"); field.Add("authority_scope", "collection");
        field.Add("relationships", new Dictionary<string, object> { { "collection", collection }, { "subject", "qud/game" } });
        field.Add("value", new Dictionary<string, object> { { "type", "text" }, { "text", body }, { "display", body } });
        var operations = new List<object> {
            new Dictionary<string, object> { { "op", "upsert" }, { "pieces", new List<object> { subject } } },
            new Dictionary<string, object> { { "op", "replace" }, { "collection", new Dictionary<string, object> {
                { "id", collection }, { "kind", "qud.message.state" }, { "complete", true },
                { "subject", "qud/game" }, { "lifetime", lifetime } } }, { "pieces", new List<object> { field } } } };
        var transaction = new Dictionary<string, object>
        {
            { "type", "transaction" },
            { "schema", "blazon.semantic-pieces/draft-1" },
            { "source_run", "codec-test:run" },
            { "sequence", 1L },
            { "transaction_id", "codec-test:run:transaction:1" },
            { "operations", operations },
        };
        return Encoding.UTF8.GetBytes(BlazonJson.Serialize(transaction));
    }

    static void BridgeBytesNullsAndSentinels()
    {
        var host = new Host();
        var warnings = new List<string>();
        BlazonBridge bridge = Bridge(host, warnings);
        string representativeBody = "You hit the snapjaw for 3 damage. café 😀 \uD800";
        byte[] expected = ExpectedMessagePayload(bridge, representativeBody);
        bridge.EmitMessage(representativeBody);
        Equal(1, host.OpenCalls, "bridge byte path opens once");
        Equal(1, host.SendCalls, "bridge byte path sends once");
        SameBytes(expected, host.Payloads[0], "actual bridge matches independent legacy bytes");
        Equal(1L, (long)Get(bridge, "transactionSequence"), "transaction commits on bytes");

        host = new Host();
        warnings = new List<string>();
        bridge = Bridge(host, warnings);
        bridge.SendInput(null);
        Equal(0, host.OpenCalls, "null input does not open");
        Equal(0, host.SendCalls, "null input does not send");
        Equal(0L, (long)Get(bridge, "inputSequence"), "null input does not commit");
        Equal(1, warnings.Count, "null input warns once");
        Check(warnings[0].Contains("codec.null_argument")
            && warnings[0].Contains(" at $"), "null input diagnostic path");
        bridge.SendInput(null);
        Equal(1, warnings.Count, "repeated null input stays latched");
        bridge.SendInput("stop");
        Equal(1, host.OpenCalls, "valid input opens after refusal");
        Equal(1, host.SendCalls, "valid input sends after refusal");
        Equal(1L, (long)Get(bridge, "inputSequence"), "valid input commits");
        Check(!((BlazonSender)Get(bridge, "sender")).Warned,
            "Accepted alone clears encoding warning");
        bridge.SendInput(null);
        Equal(2, warnings.Count, "new refusal warns after acceptance");

        host = new Host();
        warnings = new List<string>();
        bridge = Bridge(host, warnings);
        // Typed authoring rejects invalid construction before publication. The
        // production caller cases below still exercise contained refusal and allocation.
        try { Value.Text(null); throw new Exception("null text accepted"); }
        catch (CodecException) { checks++; }
        try { new Subject("game", "game", ((SourceSession)Get(bridge, "session")).RunLifetime,
            Value.Integer(1, "1"), "test", new Provenance("test")); throw new Exception("integer subject accepted"); }
        catch (ArgumentException) { checks++; }
        Equal(0, host.OpenCalls, "invalid authoring does not open");
        Equal(0, host.SendCalls, "invalid authoring does not send");

        long list = bridge.BeginUiList("quests", "Quests", new List<string> { "A quest" }, 0);
        int sent = host.SendCalls;
        bridge.UpdateQuest(list, 0, new QuestSummary());
        Equal(sent, host.SendCalls, "default QuestSummary refuses before send");
        Check((long)Get(bridge, "questNumber") != 0 && Get(bridge, "questOps") == null,
            "default QuestSummary keeps allocation without replay commit");

        host = new Host();
        warnings = new List<string>();
        bridge = Bridge(host, warnings);
        long cooking = bridge.BeginCooking();
        Equal(false, bridge.UpdateCookingState(cooking, 0, 2, "",
            new List<string> { null }, new List<bool> { false }),
            "null cooking row refused");
        Equal(0, host.OpenCalls, "null cooking row does not open");
        Equal(0, host.SendCalls, "null cooking row does not send");

        host = new Host();
        warnings = new List<string>();
        bridge = Bridge(host, warnings);
        bridge.BeginPopup(null, "Prompt", new List<string> { null, "" }, 0, null);
        cooking = bridge.BeginCooking();
        Equal(true, bridge.UpdateCookingState(cooking, 0, 2, "",
            new List<string> { "apple" }, new List<bool> { false }),
            "empty popup values and cooking sentinel remain valid");
        string traffic = host.Text(0) + host.Text(1) + host.Text(2);
        Check(traffic.Contains("\"key\":\"body\"") && traffic.Contains("\"text\":\"Prompt\"")
            && traffic.Contains("\"key\":\"selected_label\"") && traffic.Contains("\"text\":\"\"")
            && traffic.Contains("\"key\":\"selected_names\"") && traffic.Contains("\"text\":\" \""),
            "empty strings and space sentinel preserve bytes");
    }

    static void CommitReplayPendingEndAndRawTiming()
    {
        var host = new Host();
        var warnings = new List<string>();
        BlazonBridge bridge = Bridge(host, warnings);
        long popup = bridge.BeginPopup("old", null, null, 0, null);
        host.DefaultOutcome = Outcome.Refused;
        bridge.EndPopup(popup);
        Equal(1, ((System.Collections.IList)Get(bridge, "pendingEnds")).Count,
            "refused end remains pending");
        Check(Get(bridge, "popupOps") == null, "end caller clears replay on refusal");
        Equal(1L, (long)Get(bridge, "transactionSequence"),
            "refused end does not commit");

        host.DefaultOutcome = Outcome.Accepted;
        int before = host.SendCalls;
        bridge.EmitMessage(new string('x', 530000));
        Equal(before + 1, host.SendCalls,
            "accepted pending prefix sends but oversized replacement does not");
        Equal(0, ((System.Collections.IList)Get(bridge, "pendingEnds")).Count,
            "accepted end prefix is removed");
        Equal(2L, (long)Get(bridge, "transactionSequence"),
            "accepted end prefix commits independently");
        Equal(2L, (long)Get(bridge, "instanceSequence"),
            "refused replacement retains allocation");
        Check(Get(bridge, "messageOps") == null,
            "refused replacement does not commit replay");
        Equal(2, warnings.Count,
            "accepted end prefix clears latch before codec refusal starts a new streak");

        host = new Host();
        warnings = new List<string>();
        bridge = Bridge(host, warnings);
        string raw = new string('r', 1048576);
        bridge.RawDraw(raw, null);
        bridge.RawDraw(raw, null);
        Equal(0, host.OpenCalls, "oversized raw never opens");
        Equal(0, host.SendCalls, "oversized raw never sends");
        Equal(0L, (long)Get(bridge, "rawSequence"), "oversized raw does not commit");
        Equal(1, ((Dictionary<string, long>)Get(bridge, "rawSeen")).Count,
            "refused raw still enters refractory cache");
    }

    static void RecoveryAndHeartbeatTiming()
    {
        var host = new Host();
        var warnings = new List<string>();
        BlazonBridge bridge = Bridge(host, warnings);
        bridge.EmitMessage(new string('m', 300000));
        bridge.BeginPopup(new string('p', 300000), null, null, 0, null);
        int before = host.SendCalls;
        bridge.SendInput("stop");
        Equal(before, host.SendCalls,
            "oversized combined resync opens or sends nothing new");
        Equal(0L, (long)Get(bridge, "inputSequence"),
            "codec-refused resync suppresses input");
        Equal(2L, (long)Get(bridge, "transactionSequence"),
            "individually encodable replay transactions stay committed");

        host = new Host();
        warnings = new List<string>();
        bridge = Bridge(host, warnings);
        bridge.EmitMessage("live");
        host.DefaultOutcome = Outcome.Refused;
        foreach (string action in new[] { "stop", "read_collection", "mark", "capture" })
        {
            before = host.SendCalls;
            bridge.SendInput(action);
            Equal(before + 1, host.SendCalls, "failed recovery attempts one resync for " + action);
            Check(host.Text(host.Payloads.Count - 1).Contains("\"resync\":true"),
                "failed recovery payload is resync for " + action);
            Equal(0L, (long)Get(bridge, "inputSequence"),
                "failed recovery suppresses " + action);
        }

        host = new Host();
        warnings = new List<string>();
        bridge = Bridge(host, warnings);
        long popup = bridge.BeginPopup("old", null, null, 0, null);
        host.DefaultOutcome = Outcome.Refused;
        bridge.EndPopup(popup);
        host.DefaultOutcome = Outcome.Accepted;
        before = host.SendCalls;
        bridge.SendInput("stop");
        Equal(before + 1, host.SendCalls,
            "empty resync sends input without draining pending end");
        Check(host.Text(host.Payloads.Count - 1).Contains("\"type\":\"input\""),
            "empty resync publication is input");
        Equal(1, ((System.Collections.IList)Get(bridge, "pendingEnds")).Count,
            "empty resync preserves pending end");

        host = new Host();
        warnings = new List<string>();
        bridge = Bridge(host, warnings);
        popup = bridge.BeginPopup("old", null, null, 0, null);
        host.DefaultOutcome = Outcome.Refused;
        bridge.EndPopup(popup);
        host.DefaultOutcome = Outcome.Accepted;
        host.Outcomes.Enqueue(Outcome.Refused);
        host.Outcomes.Enqueue(Outcome.Accepted);
        before = host.SendCalls;
        bridge.Tick(null);
        Equal(before + 2, host.SendCalls,
            "heartbeat follows refused pending-end drain");
        string heartbeat = host.Text(host.Payloads.Count - 1);
        Check(heartbeat.Contains("\"type\":\"heartbeat\"")
            && heartbeat.Contains("\"screen\":\"\"")
            && heartbeat.Contains("\"transactions_sent\":1"),
            "heartbeat uses optional empty screen and post-refusal counters");
        Equal(1, ((System.Collections.IList)Get(bridge, "pendingEnds")).Count,
            "heartbeat refusal leaves end pending");
        Equal(1L, (long)Get(bridge, "frame"), "heartbeat frame commits timing");
        Set(bridge, "lastHeartbeat", DateTime.MinValue);
        bridge.Tick(null);
        Equal(0, ((System.Collections.IList)Get(bridge, "pendingEnds")).Count,
            "later heartbeat accepts pending end");
        Equal(2L, (long)Get(bridge, "transactionSequence"),
            "later heartbeat commits accepted end prefix");
        Equal(2L, (long)Get(bridge, "frame"), "later heartbeat advances frame");
    }

    static void DiagnosticsAfterAllLocks()
    {
        var host = new Host(); var warnings = new List<string>(); var bridge = Bridge(host, warnings);
        long cooking = bridge.BeginCooking();
        bridge.UpdateCookingState(cooking, 0, 2, "", new List<string> { "apple" }, new[] { false });
        typeof(BlazonCooking).GetField("surface", Private).SetValue(null, cooking);
        int notifications = 0;
        UnityEngine.Debug.Warning = message =>
        {
            notifications++;
            foreach (object gate in new[] { Get(bridge, "gate"), Get(Get(bridge, "session"), "gate"),
                Get(Get(bridge, "sender"), "gate"), typeof(BlazonCooking).GetField("gate", Private).GetValue(null) })
                Check(!System.Threading.Monitor.IsEntered(gate), "diagnostic sink outside every cooking/game/session/sender lock");
            host.DefaultOutcome = Outcome.Accepted;
            bridge.SendInput("stop"); // Real hook reentry; empty replay skips the queued end.
            throw new InvalidOperationException("diagnostic sink failure");
        };
        host.DefaultOutcome = Outcome.Refused;
        BlazonCooking.Close(bridge);
        Equal(1, notifications, "one deferred warning and throwing sink contained");
        Check(host.Text(host.Payloads.Count - 1).Contains("\"type\":\"input\""), "diagnostic hook can reenter after locks release");
        UnityEngine.Debug.Warning = warnings.Add;
    }

    static int Main()
    {
        string priorSocket = Environment.GetEnvironmentVariable("BLAZON_SOCKET");
        string priorHeartbeat = Environment.GetEnvironmentVariable("BLAZON_HEARTBEAT_SECONDS");
        try
        {
            DiagnosticsAfterAllLocks();
            AdapterVocabularyAndBytes();
            LimitsGraphsAndAliasing();
            BridgeBytesNullsAndSentinels();
            CommitReplayPendingEndAndRawTiming();
            RecoveryAndHeartbeatTiming();
            Console.WriteLine("Qud codec adapter: " + checks + " checks pass; no socket opened.");
            return 0;
        }
        finally
        {
            Environment.SetEnvironmentVariable("BLAZON_SOCKET", priorSocket);
            Environment.SetEnvironmentVariable("BLAZON_HEARTBEAT_SECONDS", priorHeartbeat);
        }
    }
}
