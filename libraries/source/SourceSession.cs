using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Globalization;
using Blazon.Source.Codec;
using static Blazon.Source.Wire;

namespace Blazon.Source
{
    public enum AllocationStatus { Allocated, Refused }
    public sealed class AllocationResult
    {
        public AllocationStatus Status { get; private set; }
        public Lifetime Lifetime { get; private set; }
        public long Number { get; private set; }
        public string Reason { get; private set; }
        internal AllocationResult(long number, Lifetime lifetime, string reason)
        { Number = number; Lifetime = lifetime; Reason = reason;
          Status = number > 0 ? AllocationStatus.Allocated : AllocationStatus.Refused; }
    }

    public enum PublicationStatus { Accepted, Refused, BlockedByPendingEnd, Queued, NotAttempted, NoWork }
    public sealed class PublicationResult
    {
        public PublicationStatus Status { get; private set; }
        public string Reason { get; private set; }
        public bool Accepted { get { return Status == PublicationStatus.Accepted; } }
        // In attempt order, including any committed end prefix. No external sink is called by a session.
        public ReadOnlyCollection<SenderResult> Attempts { get; private set; }
        internal PublicationResult(PublicationStatus status, string reason, List<SenderResult> attempts = null)
        { Status = status; Reason = reason;
          Attempts = Array.AsReadOnly(attempts == null ? new SenderResult[0] : attempts.ToArray()); }
        internal static PublicationResult Refuse(string reason)
        { return new PublicationResult(PublicationStatus.Refused, reason); }
        public void Notify(Action<string> sink)
        { foreach (var attempt in Attempts) attempt.Notify(sink); }
    }
    public sealed class InputResult
    {
        public PublicationResult Recovery { get; private set; }
        public PublicationResult Input { get; private set; }
        internal InputResult(PublicationResult recovery, PublicationResult input)
        { Recovery = recovery; Input = input; }
    }
    public sealed class HeartbeatResult
    {
        public PublicationResult Drain { get; private set; }
        public PublicationResult Heartbeat { get; private set; }
        internal HeartbeatResult(PublicationResult drain, PublicationResult heartbeat)
        { Drain = drain; Heartbeat = heartbeat; }
    }
    public sealed class PendingEnd
    {
        public string Kind { get; private set; }
        public string Id { get; private set; }
        internal readonly JsonValue Operation;
        internal PendingEnd(string kind, string id)
        { Kind = kind; Id = id; Operation = Obj(M("op", "end_lifetime"),
            M("lifetime", Obj(M("kind", kind), M("id", id)))); }
    }
    public sealed class SessionCloseResult
    {
        public ReadOnlyCollection<PendingEnd> UnsentEnds { get; private set; }
        public SenderResult Sender { get; private set; }
        internal SessionCloseResult(PendingEnd[] ends, SenderResult sender)
        { UnsentEnds = Array.AsReadOnly(ends); Sender = sender; }
    }

    /// <summary>One run, one owned sender, one serial publication history. No game callbacks.</summary>
    public sealed class SourceSession
    {
        private readonly object gate = new object();
        private readonly BlazonSender sender;
        private readonly string[] replayOrder;
        private readonly Dictionary<string, JsonValue[]> replay = new Dictionary<string, JsonValue[]>(StringComparer.Ordinal);
        private readonly Dictionary<string, HashSet<string>> replayLifetimes = new Dictionary<string, HashSet<string>>(StringComparer.Ordinal);
        private readonly Dictionary<string, Lifetime> lifetimes = new Dictionary<string, Lifetime>(StringComparer.Ordinal);
        private readonly HashSet<string> retired = new HashSet<string>(StringComparer.Ordinal);
        private readonly List<PendingEnd> pending = new List<PendingEnd>();
        private long allocation, transactionSequence, inputSequence, rawSequence;
        private SessionCloseResult closeResult;
        public string RunId { get; private set; }
        public string Source { get; private set; }
        public string Build { get; private set; }
        public Lifetime RunLifetime { get; private set; }
        public bool Enabled { get { return sender.Enabled; } }
        public bool Closed { get { lock (gate) { return closeResult != null; } } }
        public SourceSession(string runId, string source, string build, BlazonSender sender, string[] replayOrder)
        {
            RunId = Required(runId, "runId"); Source = Required(source, "source"); Build = Required(build, "build");
            this.sender = sender ?? throw new ArgumentNullException("sender");
            if (replayOrder == null) throw new ArgumentNullException("replayOrder");
            this.replayOrder = (string[])replayOrder.Clone();
            foreach (string key in this.replayOrder)
            {
                Required(key, "replay key");
                if (replay.ContainsKey(key)) throw new ArgumentException("Duplicate replay key: " + key);
                replay.Add(key, null);
                replayLifetimes.Add(key, null);
            }
            RunLifetime = BindLifetime("game_session", runId);
        }
        private string Unavailable()
        { return !Enabled ? "disabled" : closeResult != null ? "closed" : null; }
        public Lifetime BindLifetime(string kind, string id)
        {
            Required(kind, "kind"); Required(id, "id");
            lock (gate)
            {
                Lifetime existing;
                if (lifetimes.TryGetValue(id, out existing))
                {
                    if (existing.Kind != kind) throw new ArgumentException("Lifetime ID already has another kind.");
                    return existing;
                }
                var lifetime = new Lifetime(this, kind, id);
                lifetime.Retired = retired.Contains(id);
                lifetimes.Add(id, lifetime);
                return lifetime;
            }
        }
        public AllocationResult AllocateNumber()
        {
            lock (gate)
            {
                string reason = Unavailable();
                if (reason != null || RunLifetime.Retired || allocation == long.MaxValue)
                    return new AllocationResult(0, null, reason ?? (RunLifetime.Retired ? "run_ended" : "allocation_exhausted"));
                return new AllocationResult(++allocation, null, "allocated_locally");
            }
        }
        public AllocationResult BeginLifetime(string kind, string prefix)
        {
            lock (gate)
            {
                if (String.IsNullOrEmpty(kind) || String.IsNullOrEmpty(prefix))
                    return new AllocationResult(0, null, "invalid_identity");
                string reason = Unavailable();
                if (reason != null || RunLifetime.Retired || allocation == long.MaxValue)
                    return new AllocationResult(0, null, reason ?? (RunLifetime.Retired ? "run_ended" : "allocation_exhausted"));
                string id = prefix + "/" + (allocation + 1).ToString(CultureInfo.InvariantCulture);
                if (lifetimes.ContainsKey(id) || retired.Contains(id)) return new AllocationResult(0, null, "identity_already_bound");
                var lifetime = BindLifetime(kind, id);
                return new AllocationResult(++allocation, lifetime, "allocated_locally");
            }
        }
        // Explicit adapter policy: forget a group without ending its lifetime (e.g. replaced controls).
        public void ForgetReplay(string key)
        {
            lock (gate)
            {
                if (closeResult != null) return;
                if (!replay.ContainsKey(key)) throw new ArgumentException("Unknown replay key.");
                replay[key] = null; replayLifetimes[key] = null;
            }
        }
        internal PublicationResult Replace(Lifetime lifetime, CollectionSnapshot[] snapshots, string key)
        {
            lock (gate)
            {
                string reason = Unavailable();
                if (reason != null) return PublicationResult.Refuse(reason);
                if (lifetime == null || lifetime.Session != this) return PublicationResult.Refuse("foreign_lifetime");
                if (lifetime.Retired || RunLifetime.Retired) return PublicationResult.Refuse("lifetime_ended");
                if (key == null || !replay.ContainsKey(key)) return PublicationResult.Refuse("unknown_replay_key");
                if (snapshots == null || snapshots.Length == 0) return PublicationResult.Refuse("empty_batch");
                var batch = (CollectionSnapshot[])snapshots.Clone();
                Subject subject = null;
                var identities = new HashSet<string>(StringComparer.Ordinal);
                var lifetimeIds = new HashSet<string>(StringComparer.Ordinal) { lifetime.Id };
                var operations = new List<JsonValue>();
                foreach (var snapshot in batch)
                {
                    if (snapshot == null) return PublicationResult.Refuse("null_snapshot");
                    if (snapshot.Lifetime != lifetime) return PublicationResult.Refuse("wrong_lifetime");
                    if (snapshot.Subject.Lifetime.Retired) return PublicationResult.Refuse("subject_lifetime_ended");
                    lifetimeIds.Add(snapshot.Subject.Lifetime.Id);
                    if (subject == null)
                    {
                        subject = snapshot.Subject; identities.Add(subject.Id);
                        operations.Add(Obj(M("op", "upsert"), M("pieces", JsonValue.Array(subject.Json))));
                    }
                    else if (subject.Definition != snapshot.Subject.Definition) return PublicationResult.Refuse("conflicting_subjects");
                    if (!snapshot.AddIdentities(identities)) return PublicationResult.Refuse("duplicate_identity");
                    operations.Add(snapshot.Replacement);
                }
                var attempts = new List<SenderResult>();
                if (!Drain(attempts)) return new PublicationResult(PublicationStatus.BlockedByPendingEnd, "pending_end", attempts);
                var frozen = operations.ToArray();
                var result = Transaction(frozen, false, attempts);
                if (result.Accepted) { replay[key] = frozen; replayLifetimes[key] = lifetimeIds; }
                return result;
            }
        }
        internal PublicationResult End(Lifetime lifetime)
        {
            if (lifetime == null || lifetime.Session != this) return PublicationResult.Refuse("foreign_lifetime");
            return End(lifetime.Kind, lifetime.Id);
        }
        public PublicationResult End(string kind, string id)
        {
            lock (gate)
            {
                string reason = Unavailable();
                if (reason != null) return PublicationResult.Refuse(reason);
                if (String.IsNullOrEmpty(kind) || String.IsNullOrEmpty(id)) return PublicationResult.Refuse("invalid_identity");
                if (long.MaxValue - transactionSequence <= pending.Count) return PublicationResult.Refuse("transaction_exhausted");
                PendingEnd end;
                try
                {
                    end = new PendingEnd(kind, id);
                    // Refuse an unencodable end before retirement or queue mutation.
                    JsonCodec.Encode(TransactionEnvelope(new[] { end.Operation }, false, transactionSequence + pending.Count + 1));
                }
                catch (CodecException) { return PublicationResult.Refuse("invalid_end"); }
                retired.Add(id);
                Lifetime handle;
                if (lifetimes.TryGetValue(id, out handle)) handle.Retired = true;
                foreach (string key in replayOrder)
                    if (replayLifetimes[key] != null && replayLifetimes[key].Contains(id))
                    { replay[key] = null; replayLifetimes[key] = null; }
                pending.Add(end);
                var attempts = new List<SenderResult>();
                bool drained = Drain(attempts);
                return new PublicationResult(drained ? PublicationStatus.Accepted : PublicationStatus.Queued,
                    drained ? "accepted" : "end_queued", attempts);
            }
        }
        private bool Drain(List<SenderResult> attempts)
        {
            while (pending.Count != 0)
            {
                if (!Transaction(new[] { pending[0].Operation }, false, attempts).Accepted) return false;
                pending.RemoveAt(0);
            }
            return true;
        }
        private PublicationResult Recover()
        {
            var operations = new List<JsonValue>();
            foreach (string key in replayOrder) if (replay[key] != null) operations.AddRange(replay[key]);
            // This is intentionally before Drain: preserve Qud's empty-replay behavior.
            if (operations.Count == 0) return new PublicationResult(PublicationStatus.NoWork, "empty_replay");
            var attempts = new List<SenderResult>();
            if (!Drain(attempts)) return new PublicationResult(PublicationStatus.BlockedByPendingEnd, "pending_end", attempts);
            return Transaction(operations.ToArray(), true, attempts);
        }
        public InputResult SendInput(string action, string category = null)
        {
            lock (gate)
            {
                string reason = Unavailable();
                var recovery = reason == null ? Recover() : PublicationResult.Refuse(reason);
                if (recovery.Status != PublicationStatus.Accepted && recovery.Status != PublicationStatus.NoWork)
                    return new InputResult(recovery, new PublicationResult(PublicationStatus.NotAttempted, "recovery_failed"));
                if (inputSequence == long.MaxValue) return new InputResult(recovery, PublicationResult.Refuse("input_exhausted"));
                if (category != null && ((action != "stop" && action != "read_collection") || category.Length == 0))
                    return new InputResult(recovery, PublicationResult.Refuse("invalid_category"));
                try
                {
                    var members = new List<JsonMember> { M("type", "input"), M("action", action), M("source_run", RunId),
                        M("input_id", RunId + ":input:" + (inputSequence + 1).ToString(CultureInfo.InvariantCulture)) };
                    if (category != null) members.Add(M("category", category));
                    var result = Publish(JsonValue.Object(members.ToArray()), new List<SenderResult>());
                    if (result.Accepted) inputSequence++;
                    return new InputResult(recovery, result);

                }
                catch (CodecException error) { return new InputResult(recovery, EncodingRefusal(error, new List<SenderResult>())); }
            }
        }
        public HeartbeatResult Heartbeat(long uptimeSeconds, long frame, string screen)
        {
            lock (gate)
            {
                string reason = Unavailable();
                if (reason != null) return new HeartbeatResult(PublicationResult.Refuse(reason), PublicationResult.Refuse(reason));
                var attempts = new List<SenderResult>();
                bool drained = Drain(attempts);
                var drain = new PublicationResult(drained ? PublicationStatus.Accepted : PublicationStatus.BlockedByPendingEnd,
                    drained ? "drained" : "pending_end", attempts);
                try
                {
                    var result = Publish(Obj(M("type", "heartbeat"), M("source_run", RunId),
                        M("uptime_seconds", JsonValue.Integer(uptimeSeconds)), M("frame", JsonValue.Integer(frame)), M("screen", screen ?? ""),
                        M("transactions_sent", JsonValue.Integer(transactionSequence)), M("raw_draws_sent", JsonValue.Integer(rawSequence)),
                        M("inputs_sent", JsonValue.Integer(inputSequence))), new List<SenderResult>());
                    return new HeartbeatResult(drain, result);

                }
                catch (CodecException error) { return new HeartbeatResult(drain, EncodingRefusal(error, new List<SenderResult>())); }
            }
        }
        public PublicationResult RawDraw(string text, string screen)
        {
            lock (gate)
            {
                string reason = Unavailable();
                if (reason != null) return PublicationResult.Refuse(reason);
                if (rawSequence == long.MaxValue) return PublicationResult.Refuse("raw_exhausted");
                try
                {
                    var result = Publish(Obj(M("type", "raw_draw"), M("source_run", RunId), M("screen", screen ?? ""),
                        M("text", text), M("draw_sequence", JsonValue.Integer(rawSequence + 1))), new List<SenderResult>());
                    if (result.Accepted) rawSequence++;
                    return result;

                }
                catch (CodecException error) { return EncodingRefusal(error, new List<SenderResult>()); }
            }
        }
        private JsonValue TransactionEnvelope(JsonValue[] operations, bool resync, long sequence)
        {
            var members = new List<JsonMember> { M("type", "transaction"), M("schema", "blazon.semantic-pieces/draft-1"),
                M("source_run", RunId), M("sequence", JsonValue.Integer(sequence)),
                M("transaction_id", RunId + ":transaction:" + sequence.ToString(CultureInfo.InvariantCulture)),
                M("operations", JsonValue.Array(operations)) };
            if (resync) members.Add(M("resync", JsonValue.Boolean(true)));
            return JsonValue.Object(members.ToArray());
        }
        private PublicationResult Transaction(JsonValue[] operations, bool resync, List<SenderResult> attempts)
        {
            if (transactionSequence == long.MaxValue)
                return new PublicationResult(PublicationStatus.Refused, "transaction_exhausted", attempts);
            PublicationResult result;
            try { result = Publish(TransactionEnvelope(operations, resync, transactionSequence + 1), attempts); }
            catch (CodecException error) { return EncodingRefusal(error, attempts); }
            if (result.Accepted) transactionSequence++;
            return result;
        }
        private PublicationResult Publish(JsonValue envelope, List<SenderResult> attempts)
        {
            byte[] bytes;
            try { bytes = JsonCodec.Encode(envelope).ToArray(); }
            catch (CodecException error) { return EncodingRefusal(error, attempts); }
            var result = sender.PublishStructured(bytes);
            attempts.Add(result);
            return new PublicationResult(result.Accepted ? PublicationStatus.Accepted : PublicationStatus.Refused,
                result.Accepted ? "accepted" : "transport_refused", attempts);
        }
        // A host which constructs typed snapshots eagerly can preserve drain-before-
        // encoding-refusal ordering without passing a callback into the session lock.
        public PublicationResult RefuseState(CodecException error)
        {
            if (error == null) throw new ArgumentNullException("error");
            lock (gate)
            {
                string reason = Unavailable();
                if (reason != null) return PublicationResult.Refuse(reason);
                var attempts = new List<SenderResult>();
                if (!Drain(attempts)) return new PublicationResult(PublicationStatus.BlockedByPendingEnd, "pending_end", attempts);
                return EncodingRefusal(error, attempts);
            }
        }
        private PublicationResult EncodingRefusal(CodecException error, List<SenderResult> attempts)
        {
            attempts.Add(sender.EncodingRefusal(error.Code + " at " + error.Path + ": " + error.Message));
            return new PublicationResult(PublicationStatus.Refused, error.Code, attempts);
        }
        public SessionCloseResult Close()
        {
            lock (gate)
            {
                if (closeResult == null) closeResult = new SessionCloseResult(pending.ToArray(), sender.CloseStructured());
                return closeResult;
            }
        }
    }
}
