using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using System.Threading;
using Blazon.UnixDatagrams;

namespace Blazon.Source.Tests
{
    // TEST ONLY: deterministic transport outcomes; the session and sender are production.
    internal static class SessionTests
    {
        private static int checks;
        private static void Check(bool ok, string message)
        { checks++; if (!ok) throw new Exception(message); }
        private static readonly BindingFlags Private = BindingFlags.NonPublic | BindingFlags.Instance;
        private static void Set(object target, string name, object value)
        { target.GetType().GetField(name, Private).SetValue(target, value); }
        private static object Get(object target, string name)
        { return target.GetType().GetField(name, Private).GetValue(target); }
        private sealed class Host : IBlazonSenderOpener, IBlazonSenderTransport
        {
            internal readonly Queue<FailureCode?> Outcomes = new Queue<FailureCode?>();
            internal readonly List<string> Messages = new List<string>();
            internal FailureCode? Default;
            internal TransportFailure OpenFailure, CleanupFailure;
            internal bool ThrowSend;
            internal int Opens, Closes;
            public BlazonSenderOpening Open(string path)
            { Opens++; return new BlazonSenderOpening(OpenFailure == null ? this : null, OpenFailure, CleanupFailure); }
            public SendResult Send(byte[] bytes)
            {
                Messages.Add(Encoding.UTF8.GetString(bytes));
                if (ThrowSend) { ThrowSend = false; throw new InvalidOperationException("scripted send fault"); }
                var code = Outcomes.Count == 0 ? Default : Outcomes.Dequeue();
                return new SendResult(code.HasValue ? SendStatus.Refused : SendStatus.Accepted, bytes.Length, true,
                    code.HasValue ? (int?)null : bytes.Length, code.HasValue ? Failure(code.Value, FailureStage.Send) : null);
            }
            public CloseResult Close() { Closes++; return new CloseResult(CleanupFailure); }
            public void Dispose() { Closes++; }
        }
        private static TransportFailure Failure(FailureCode code, FailureStage stage)
        { return new TransportFailure(code, stage, null, null); }
        private static SourceSession Session(Host host, params string[] order)
        { return new SourceSession("run", "Test", "build", new BlazonSender("/test-only", null, host), order); }
        private static CollectionSnapshot Snapshot(SourceSession session, Lifetime lifetime, string key, string kind, string text)
        {
            var subject = new Subject("game", "game", session.RunLifetime, Value.Text("Game"), "identity", new Provenance("Start"));
            return lifetime.Snapshot(key, kind, subject, new Provenance("Observe"), f => f.Text("body", text, "observed text"));
        }
        private static string Last(Host host) { return host.Messages[host.Messages.Count - 1]; }
        private static void Accepted(PublicationResult result) { Check(result.Accepted, result.Reason); }
        internal static void Run()
        {
            ReplayAndKindChanges(); PendingAndEndPreflight(); InputsAndHeartbeat(); LimitsAndClose();
            ConcurrentOrdering(); StructuredSender();
            Console.WriteLine("PASS: production session " + checks + " assertions.");
        }
        private static void ReplayAndKindChanges()
        {
            var host = new Host(); var session = Session(host, "first", "second");
            var one = session.BindLifetime("popup", "one"); var two = session.BindLifetime("dialogue", "two");
            Accepted(two.Replace(Snapshot(session, two, "body", "kind.two", "two"), "second"));
            Accepted(one.Replace(Snapshot(session, one, "body", "kind.old", "old"), "first"));
            host.Outcomes.Enqueue(FailureCode.WouldBlock);
            Check(!one.Replace(Snapshot(session, one, "body", "kind.rejected", "bad"), "first").Accepted, "replacement refused");
            var input = session.SendInput("read_collection"); Accepted(input.Recovery); Accepted(input.Input);
            string replay = host.Messages[host.Messages.Count - 2];
            Check(replay.Contains("kind.old") && !replay.Contains("kind.rejected") && replay.IndexOf("kind.old") < replay.IndexOf("kind.two"), "accepted replay in declared order");
            Accepted(one.Replace(Snapshot(session, one, "body", "kind.changed", "new"), "first"));
            session.SendInput("stop"); replay = host.Messages[host.Messages.Count - 2];
            Check(replay.Contains("kind.changed") && !replay.Contains("kind.old") && !replay.Contains("end_lifetime"), "kind changes replace only replay slot");
            Accepted(session.End("different_kind", "one"));
            Check(one.Replace(Snapshot(session, one, "body", "kind.old", "late"), "first").Reason == "lifetime_ended", "end retires identity regardless kind");
            session.SendInput("stop"); replay = host.Messages[host.Messages.Count - 2];
            Check(!replay.Contains("kind.changed") && replay.Contains("kind.two"), "end preserves separate lifetime");
            int before = host.Messages.Count;
            var mixed = new[] { Snapshot(session, two, "body", "kind.two", "two"), Snapshot(session, two, "focus", "kind.focus", "focus") };
            Accepted(two.Replace(mixed, "second")); mixed[0] = null;
            Check(host.Messages.Count == before + 1 && Count(Last(host), "\"op\":\"upsert\"") == 1 && Count(Last(host), "\"op\":\"replace\"") == 2, "batch atomic with one subject");
        }
        private static int Count(string text, string needle)
        { int count = 0, offset = 0; while ((offset = text.IndexOf(needle, offset, StringComparison.Ordinal)) >= 0) { count++; offset += needle.Length; } return count; }
        private static void PendingAndEndPreflight()
        {
            var host = new Host(); var session = Session(host, "body"); var life = session.BindLifetime("popup", "popup");
            var body = Snapshot(session, life, "body", "kind.body", "body"); Accepted(life.Replace(body, "body"));
            int before = host.Messages.Count;
            Check(session.End(null, "popup").Status == PublicationStatus.Refused, "invalid end refused");
            Check(session.End("popup", new string('x', 1048576)).Status == PublicationStatus.Refused, "unencodable end refused");
            Check(host.Messages.Count == before && !life.Retired, "end preflight nonmutating and unsent");
            host.Default = FailureCode.Unavailable;
            Check(life.End().Status == PublicationStatus.Queued && life.Retired, "transport refusal retires and queues");
            Check(session.End("popup", "unknown").Status == PublicationStatus.Queued, "unknown explicit end queues");
            var fresh = session.BindLifetime("popup", "fresh"); var next = Snapshot(session, fresh, "body", "kind.body", "next");
            host.Outcomes.Enqueue(null); host.Outcomes.Enqueue(FailureCode.WouldBlock);
            var blocked = fresh.Replace(next, "body");
            Check(blocked.Status == PublicationStatus.BlockedByPendingEnd && blocked.Attempts.Count == 2 && blocked.Attempts[0].Accepted, "accepted FIFO prefix retained on later failure");
            host.Default = null;
            before = host.Messages.Count; Accepted(fresh.Replace(next, "body"));
            Check(host.Messages.Count == before + 2 && host.Messages[before].Contains("unknown") && !host.Messages[before].Contains("\"id\":\"popup\""), "drain never repeats committed prefix");
            Check(Last(host).Contains("\"sequence\":4"), "only accepted end/state sends consume counter");
            Check(session.BindLifetime("popup", "popup").Replace(body, "body").Reason == "lifetime_ended", "aliases cannot resurrect");
        }
        private static void InputsAndHeartbeat()
        {
            var categoryHost = new Host(); var categorySession = Session(categoryHost);
            Accepted(categorySession.SendInput("stop", "cultist.interaction").Input);
            Check(Last(categoryHost).Contains("\"action\":\"stop\"") && Last(categoryHost).Contains("\"category\":\"cultist.interaction\""),
                "scoped stop carries category");
            int categoryBefore = categoryHost.Messages.Count;
            Accepted(categorySession.SendInput("read_collection", "cultist.interaction").Input);
            Check(Last(categoryHost).Contains("\"action\":\"read_collection\"") && Last(categoryHost).Contains("\"category\":\"cultist.interaction\""),
                "scoped read carries category");
            Check(categoryHost.Messages.Count == categoryBefore + 1, "scoped read sends once");
            categoryBefore = categoryHost.Messages.Count;
            Check(categorySession.SendInput("mark", "cultist.event").Input.Reason == "invalid_category" && categoryHost.Messages.Count == categoryBefore,
                "category is refused for unrelated input without sending");
            Check(categorySession.SendInput("stop", "").Input.Reason == "invalid_category" && categoryHost.Messages.Count == categoryBefore,
                "empty stop category is refused without sending");

            var host = new Host(); var session = Session(host, "body"); var life = session.BindLifetime("popup", "popup");
            Accepted(life.Replace(Snapshot(session, life, "body", "kind.body", "body"), "body"));
            host.Default = FailureCode.WouldBlock;
            var input = session.SendInput("stop");
            Check(input.Input.Status == PublicationStatus.NotAttempted && input.Recovery.Status == PublicationStatus.Refused, "stop suppressed by failed recovery");
            life.End(); int before = host.Messages.Count;
            host.Default = null; input = session.SendInput("stop");
            Check(input.Recovery.Status == PublicationStatus.NoWork && input.Input.Accepted && host.Messages.Count == before + 1, "empty replay skips pending drain");
            host.Outcomes.Enqueue(FailureCode.WouldBlock); host.Outcomes.Enqueue(null);
            var beat = session.Heartbeat(3, 2, "menu");
            Check(beat.Drain.Status == PublicationStatus.BlockedByPendingEnd && beat.Heartbeat.Accepted, "heartbeat sends after failed drain");
            Check(Last(host).Contains("\"transactions_sent\":1") && Last(host).Contains("\"inputs_sent\":1"), "heartbeat reads accepted counters");
            host.Outcomes.Enqueue(FailureCode.TooLarge); var raw = session.RawDraw("raw", null);
            Check(raw.Attempts[0].Failure.Code == FailureCode.TooLarge, "raw returns transport detail");
            Accepted(session.RawDraw("raw", null)); Check(Last(host).Contains("\"draw_sequence\":1"), "raw refusal does not consume number");
            Check(session.RawDraw(null, null).Reason == "codec.null_argument", "raw invalid value returns refusal");
            Accepted(session.Heartbeat(4, 3, null).Drain);
        }
        private static void LimitsAndClose()
        {
            var host = new Host(); var session = Session(host, "body"); var life = session.BindLifetime("popup", "popup");
            var body = Snapshot(session, life, "body", "kind.body", "body"); Accepted(life.Replace(body, "body"));
            Set(session, "transactionSequence", long.MaxValue);
            int before = host.Messages.Count;
            Check(life.End().Reason == "transaction_exhausted" && !life.Retired && host.Messages.Count == before, "exhausted end does not retire or send");
            Check(life.Replace(body, "body").Reason == "transaction_exhausted", "transaction never wraps");
            Set(session, "transactionSequence", long.MaxValue - 1); host.Default = FailureCode.WouldBlock;
            Check(life.End().Status == PublicationStatus.Queued, "last counter reserved for queued end");
            before = host.Messages.Count;
            Check(session.End("popup", "another").Reason == "transaction_exhausted" && host.Messages.Count == before, "preflight includes pending budget");
            var closed = session.Close();
            Check(closed.UnsentEnds.Count == 1 && closed.UnsentEnds[0].Id == "popup" && host.Closes == 1, "close reports unsent FIFO without flush");
            Check(Object.ReferenceEquals(closed, session.Close()) && host.Closes == 1, "close terminal and idempotent");
            Check(life.End().Reason == "closed" && session.SendInput("stop").Input.Status == PublicationStatus.NotAttempted, "closed refuses without reopening");
            Check(session.BeginLifetime("popup", "new").Reason == "closed", "closed refuses allocation");
            host = new Host(); session = Session(host, "body");
            Set(session, "allocation", long.MaxValue - 1);
            Check(session.AllocateNumber().Number == long.MaxValue && session.AllocateNumber().Reason == "allocation_exhausted", "allocation never wraps");
            Set(session, "inputSequence", long.MaxValue); Set(session, "rawSequence", long.MaxValue);
            Check(session.SendInput("stop").Input.Reason == "input_exhausted" && session.RawDraw("raw", "").Reason == "raw_exhausted" && host.Messages.Count == 0, "input/raw exhaustion unsent");
            var disabled = new SourceSession("run", "Test", "build", new BlazonSender("", null, host), new[] { "body" });
            Check(disabled.AllocateNumber().Reason == "disabled" && disabled.SendInput("stop").Input.Status == PublicationStatus.NotAttempted && host.Opens == 0, "disabled inert");
        }
        private static void ConcurrentOrdering()
        {
            var host = new Host(); var session = Session(host, "body"); var life = session.BindLifetime("popup", "popup");
            var body = Snapshot(session, life, "body", "kind.body", "body");
            var start = new ManualResetEvent(false); Exception fault = null;
            var threads = new List<Thread>();
            for (int t = 0; t < 4; t++)
            {
                var thread = new Thread(() => { try { start.WaitOne(); for (int i = 0; i < 30; i++) life.Replace(body, "body"); } catch (Exception e) { fault = e; } });
                threads.Add(thread); thread.Start();
            }
            start.Set(); foreach (var thread in threads) Check(thread.Join(5000), "concurrent caller completed");
            Check(fault == null && host.Messages.Count == 120, "concurrent sends serialized");
            for (int i = 0; i < 120; i++) Check(host.Messages[i].Contains("\"sequence\":" + (i + 1) + ","), "legal monotonic concurrent order");
            Accepted(life.End()); int before = host.Messages.Count;
            Check(!life.Replace(body, "body").Accepted && host.Messages.Count == before, "no late publication after concurrent end");
            host = new Host(); session = Session(host, "body"); life = session.BindLifetime("popup", "race");
            body = Snapshot(session, life, "body", "kind.body", "body");
            var race = new ManualResetEvent(false);
            var publisher = new Thread(() => { race.WaitOne(); for (int i = 0; i < 60; i++) life.Replace(body, "body"); });
            var ending = new Thread(() => { race.WaitOne(); life.End(); });
            publisher.Start(); ending.Start(); race.Set();
            Check(publisher.Join(5000) && ending.Join(5000), "end/publication race completed");
            Check(Last(host).Contains("end_lifetime") && Count(String.Join("", host.Messages.ToArray()), "end_lifetime") == 1,
                "racing publications linearize before end or refuse after it");
        }
        private static void StructuredSender()
        {
            var host = new Host(); int callbacks = 0;
            BlazonSender sender = null;
            sender = new BlazonSender("/test-only", message => {
                Check(!Monitor.IsEntered(Get(sender, "gate")), "compatibility sink outside sender lock");
                callbacks++; sender.PublishBytes(new byte[] { 1 }); throw new Exception("sink fault");
            }, host);
            host.Default = FailureCode.WouldBlock;
            var result = sender.PublishStructured(new byte[] { 1 });
            Check(callbacks == 0 && result.Failure.Code == FailureCode.WouldBlock && result.Diagnostics.Count == 1, "structured diagnostics never invoke sink");
            Check(sender.PublishStructured(new byte[] { 2 }).Diagnostics.Count == 0, "warning once per failure streak");
            host.Default = null; Check(sender.PublishBytes(new byte[] { 3 }), "accepted clears latch");
            host.Outcomes.Enqueue(FailureCode.Unavailable);
            Check(!sender.PublishBytes(new byte[] { 4 }) && callbacks == 1, "throwing/reentrant sink contained after unlock");
            host.ThrowSend = true; host.CleanupFailure = Failure(FailureCode.IoError, FailureStage.Close);
            result = sender.PublishStructured(new byte[] { 5 });
            Check(result.Exception.Contains("scripted send fault") && result.CleanupFailure.Code == FailureCode.IoError && host.Closes == 1, "terminal exception and cleanup detail retained");
            host.CleanupFailure = null;
            Check(sender.PublishStructured(new byte[] { 6 }).Accepted && host.Opens == 2, "next publication reopens exactly once");
            Set(sender, "committed", long.MaxValue);
            int attempted = host.Messages.Count;
            Check(!sender.PublishStructured(new byte[] { 6 }).Accepted && host.Messages.Count == attempted, "sender counter exhaustion is unsent");
            sender.CloseStructured(); int opens = host.Opens;
            Check(!sender.PublishStructured(new byte[] { 7 }).Accepted && host.Opens == opens, "closed sender never reopens");
            host = new Host { OpenFailure = Failure(FailureCode.Unavailable, FailureStage.CreateSocket), CleanupFailure = Failure(FailureCode.IoError, FailureStage.Close) };
            sender = new BlazonSender("/test-only", null, host); result = sender.PublishStructured(new byte[] { 1 });
            Check(result.Failure.Code == FailureCode.Unavailable && result.CleanupFailure.Code == FailureCode.IoError, "open and cleanup failures both retained");
        }
    }
}
