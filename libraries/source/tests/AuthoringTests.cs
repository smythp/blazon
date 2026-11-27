using System;
using System.Text;
using Blazon.UnixDatagrams;

namespace Blazon.Source.Tests
{
    internal static class AuthoringTests
    {
        private static int assertions;
        internal static int Run()
        {
            OwnershipAndMetadata();
            ProvenanceDefaultsAndOverrides();
            ProvenanceReuseAcrossSessions();
            ProvenanceSubjectEquality();
            ConstructionRejections();
            SnapshotConstruction();
            SnapshotIdentityScopes();
            SnapshotExactOverrides();
            SnapshotConstructionFailures();
            AllocationAndBinding();
            ReplacementsAndBatch();
            BatchRefusals();
            RefusalAndEnd();
            SemanticValuesAndEncodingLimit();
            Console.WriteLine("PASS: 14 behavior groups, " + assertions + " assertions.");
            return 0;
        }
        private static void Check(bool condition, string message)
        {
            assertions++;
            if (!condition) throw new Exception("FAIL: " + message);
        }
        private static void Reject(Action action, string message)
        {
            try { action(); }
            catch (ArgumentException) { assertions++; return; }
            throw new Exception("FAIL: did not reject " + message);
        }
        private static Provenance Hook(string hook = "Test.Observe")
        { return new Provenance(hook: hook); }
        private static RecordingSourceHost CreateHost()
        { return new RecordingSourceHost("run", "TestGame", "test-build", new[] { "body", "focus", "batch" }); }
        private static Subject Game(SourceSession session, string id = "game", string text = "Game")
        { return new Subject(id, "game", session.RunLifetime, Value.Text(text), "identity", Hook("Test.Start")); }
        private static Field Text(string id, string text = "body")
        { return new Field(id, "Test.Text", Value.Text(text)); }
        private static CollectionSnapshot Snapshot(Lifetime lifetime, Subject subject, string id, string fieldId = null)
        { return new CollectionSnapshot(id, "test.body", lifetime, subject, Hook(), new Fields { { "body", Text(fieldId ?? id + "/field/body") } }); }
        private static string Message(RecordingSourceHost host, int index)
        { return Encoding.UTF8.GetString(host.Calls[index].Message.ToArray()); }
        private static void Recorded(PublicationResult result)
        { Check(result.Status == PublicationStatus.Accepted, "recorded: " + result.Reason); }
        private static void Refused(PublicationResult result, string reason)
        { Check(result.Status == PublicationStatus.Refused && result.Reason == reason, "refusal reason: " + reason); }
        private static int Occurrences(string text, string part)
        {
            int count = 0, position = 0;
            while ((position = text.IndexOf(part, position, StringComparison.Ordinal)) >= 0) { count++; position += part.Length; }
            return count;
        }

        private static void OwnershipAndMetadata()
        {
            var order = new[] { "body", "focus" };
            var host = new RecordingSourceHost("run", "TestGame", "build", order); var session = host.Session;
            order[0] = "mutated";
            var lifetime = session.BindLifetime("popup", "popup");
            var subjectMetadata = Hook("Subject.Observed");
            var subject = new Subject("game", "game", session.RunLifetime, Value.Text("Game"), "identity", subjectMetadata);
            var fieldMetadata = new Provenance(hook: "Field.Observed", build: "field-build");
            var custom = new Field("custom", "Field.Origin", Value.Text("first"), fieldMetadata);
            var collectionMetadata = Hook("Collection.Observed");
            var fields = new Fields { { "custom", custom }, { "default", Text("default") } };
            var snapshot = new CollectionSnapshot("body", "test.body", lifetime, subject, collectionMetadata, fields);
            fields.Add("later", Text("later"));
            Recorded(lifetime.Replace(snapshot, "body"));
            string json = Message(host, 0);
            Check(!json.Contains("later"), "snapshot detaches caller fields");
            Check(json.Contains("Subject.Observed") && json.Contains("Field.Observed") && json.Contains("Collection.Observed"), "honest separate provenance");
            Check(json.Contains("field-build") && json.Contains("TestGame"), "field override and source defaults");
            Check(json.IndexOf("\"key\":\"custom\"", StringComparison.Ordinal) < json.IndexOf("\"key\":\"default\"", StringComparison.Ordinal), "field insertion order");
            var bytes = host.Calls[0].Message.ToArray();
            bytes[0] = 0;
            Check(Message(host, 0) == json, "recorded bytes detached");
            Recorded(lifetime.Replace(snapshot, "body"));
            Check(!Message(host, 1).Contains("later"), "snapshot stays detached when reused");
            // Check the production session's copy, not a copy held by the test host.
            Recorded(lifetime.Replace(Snapshot(lifetime, subject, "focus"), "focus"));
            Recorded(session.SendInput("stop").Recovery);
            string replay = Message(host, 3);
            Check(replay.IndexOf("\"id\":\"body\"", StringComparison.Ordinal) >= 0 &&
                replay.IndexOf("\"id\":\"body\"", StringComparison.Ordinal) < replay.IndexOf("\"id\":\"focus\"", StringComparison.Ordinal),
                "replay order detached");
        }

        // These test strings contain no JSON escapes; match provenance beside its
        // unique text value so swapping metadata between fields cannot pass.
        private static void ProvenanceForText(string json, string text, string source, string build, string hook)
        {
            string metadata = "\"provenance\":{\"source\":\"" + source + "\",\"build\":\"" + build +
                "\",\"hook\":\"" + hook + "\"}";
            int value = json.IndexOf("\"text\":\"" + text + "\"", StringComparison.Ordinal);
            int start = value < 0 ? -1 : json.LastIndexOf("\"provenance\":", value, StringComparison.Ordinal);
            Check(start >= 0 && json.Substring(start).StartsWith(metadata, StringComparison.Ordinal), "resolved provenance for " + text);
        }

        private static void ProvenanceDefaultsAndOverrides()
        {
            var host = new RecordingSourceHost("run", "DemoGame", "build-1", new[] { "body" }); var session = host.Session;
            var lifetime = session.BindLifetime("popup", "popup");
            var subject = new Subject("game", "game", session.RunLifetime, Value.Text("Game"), "identity", Hook("Subject.Read"));
            var snapshot = new CollectionSnapshot("body", "test.body", lifetime, subject,
                new Provenance(hook: "Snapshot.Read", source: "Pack", build: "build-2"), new Fields
                {
                    { "inherited", Text("inherited", "inherited") },
                    { "null", new Field("null", "Test.Text", Value.Text("null inherited"), provenance: null) },
                    { "own", new Field("own", "Test.Text", Value.Text("own hook"), Hook("Field.Read")) },
                    { "defaults", new Field("defaults", "Test.Text", Value.Text("explicit null defaults"),
                        new Provenance(hook: "Field.Read", source: null, build: null)) },
                    { "source", new Field("source", "Test.Text", Value.Text("own source"),
                        new Provenance(hook: "Field.Read", source: "Other")) },
                    { "build", new Field("build", "Test.Text", Value.Text("own build"),
                        new Provenance(hook: "Field.Read", build: "other-build")) },
                    { "both", new Field("both", "Test.Text", Value.Text("both overrides"),
                        new Provenance(hook: "Field.Read", source: "Pack", build: "build-2")) }
                });
            Recorded(lifetime.Replace(snapshot, "body"));
            string json = Message(host, 0);
            ProvenanceForText(json, "Game", "DemoGame", "build-1", "Subject.Read");
            ProvenanceForText(json, "inherited", "Pack", "build-2", "Snapshot.Read");
            ProvenanceForText(json, "null inherited", "Pack", "build-2", "Snapshot.Read");
            ProvenanceForText(json, "own hook", "DemoGame", "build-1", "Field.Read");
            ProvenanceForText(json, "explicit null defaults", "DemoGame", "build-1", "Field.Read");
            ProvenanceForText(json, "own source", "Other", "build-1", "Field.Read");
            ProvenanceForText(json, "own build", "DemoGame", "other-build", "Field.Read");
            ProvenanceForText(json, "both overrides", "Pack", "build-2", "Field.Read");
        }

        private static void ProvenanceReuseAcrossSessions()
        {
            var shared = Hook("Shared.Observe");
            var field = new Field("field", "Test.Text", Value.Text("shared field"), shared);
            var first = new RecordingSourceHost("first", "Alpha", "a-build", new[] { "body" });
            var second = new RecordingSourceHost("second", "Beta", "b-build", new[] { "body" });
            var firstLife = first.Session.BindLifetime("popup", "popup");
            var secondLife = second.Session.BindLifetime("popup", "popup");
            var firstSubject = new Subject("game", "game", first.Session.RunLifetime, Value.Text("Game"), "identity", shared);
            var firstSnapshot = new CollectionSnapshot("body", "test.body", firstLife, firstSubject, shared,
                new Fields { { "field", field }, { "inherited", Text("inherited", "inherited") } });
            Recorded(firstLife.Replace(firstSnapshot, "body"));
            string frozen = Message(first, 0);

            var secondSubject = new Subject("game", "game", second.Session.RunLifetime, Value.Text("Game"), "identity", shared);
            var secondSnapshot = new CollectionSnapshot("body", "test.body", secondLife, secondSubject, shared,
                new Fields { { "field", field }, { "inherited", Text("inherited", "inherited") } });
            Recorded(secondLife.Replace(secondSnapshot, "body"));
            foreach (string text in new[] { "Game", "shared field", "inherited" })
            {
                ProvenanceForText(frozen, text, "Alpha", "a-build", "Shared.Observe");
                ProvenanceForText(Message(second, 0), text, "Beta", "b-build", "Shared.Observe");
            }
            Check(Message(first, 0) == frozen, "resolving in another session preserves frozen bytes");
            Recorded(firstLife.Replace(firstSnapshot, "body"));
            ProvenanceForText(Message(first, 1), "shared field", "Alpha", "a-build", "Shared.Observe");
            // Resolve again in the first session after using the same value in the second.
            Recorded(firstLife.Replace(new CollectionSnapshot("body", "test.body", firstLife, firstSubject, shared,
                new Fields { { "field", field }, { "inherited", Text("inherited", "inherited") } }), "body"));
            ProvenanceForText(Message(first, 2), "shared field", "Alpha", "a-build", "Shared.Observe");
            ProvenanceForText(Message(first, 2), "inherited", "Alpha", "a-build", "Shared.Observe");
        }

        private static void ProvenanceSubjectEquality()
        {
            var host = CreateHost(); var session = host.Session; var lifetime = session.BindLifetime("popup", "popup");
            var inherited = Game(session);
            var explicitDefaults = new Subject("game", "game", session.RunLifetime, Value.Text("Game"), "identity",
                new Provenance(hook: "Test.Start", source: "TestGame", build: "test-build"));
            var body = Snapshot(lifetime, inherited, "body");
            Recorded(lifetime.Replace(new[] { body, Snapshot(lifetime, explicitDefaults, "focus") }, "batch"));
            foreach (var conflicting in new[]
            {
                Hook("Different.Hook"),
                new Provenance(hook: "Test.Start", source: "OtherGame"),
                new Provenance(hook: "Test.Start", build: "other-build")
            })
            {
                var subject = new Subject("game", "game", session.RunLifetime, Value.Text("Game"), "identity", conflicting);
                Refused(lifetime.Replace(new[] { body, Snapshot(lifetime, subject, "focus") }, "batch"), "conflicting_subjects");
            }
            Check(host.Calls.Count == 1, "conflicting provenance adds no batch prefix or recording");
        }

        private static void ConstructionRejections()
        {
            var host = CreateHost(); var session = host.Session; var lifetime = session.BindLifetime("popup", "popup"); var subject = Game(session);
            Reject(() => new Fields { { "body", Text("one") }, { "body", Text("two") } }, "duplicate keys");
            Reject(() => new CollectionSnapshot("body", "test", lifetime, subject, Hook(), new Fields()), "empty collection");
            Reject(() => new CollectionSnapshot("body", "test", lifetime, subject, Hook(),
                new Fields { { "one", Text("same") }, { "two", Text("same") } }), "duplicate field IDs");
            Reject(() => Snapshot(lifetime, subject, "body", "game"), "field/subject ID collision");
            Reject(() => Snapshot(lifetime, subject, "body", "body"), "field/collection ID collision");
            Reject(() => Snapshot(lifetime, subject, "game"), "collection/subject ID collision");
            Reject(() => Snapshot(lifetime, Game(CreateHost().Session), "foreign"), "foreign subject session");
            Reject(() => new Field("field", "", Value.Text("x")), "missing origin");
            Reject(() => new Provenance(hook: null), "null observed hook");
            Reject(() => new Provenance(hook: ""), "empty observed hook");
            Reject(() => new Provenance(hook: "Test.Read", source: ""), "empty source override");
            Reject(() => new Provenance(hook: "Test.Read", build: ""), "empty build override");
            Reject(() => new Subject("game", "game", session.RunLifetime, Value.Text("Game"), "identity", null), "null subject provenance");
            Reject(() => new CollectionSnapshot("body", "test", lifetime, subject, null,
                new Fields { { "body", Text("one") } }), "null snapshot provenance");
            Reject(() => Value.Integer(1, null), "missing display");
            Reject(() => new RecordingSourceHost("run", "game", "build", new[] { "same", "same" }), "duplicate replay keys");
            Check(host.Calls.Count == 0, "construction never records");
        }

        private static void SnapshotConstruction()
        {
            var host = CreateHost(); var session = host.Session; var lifetime = session.BindLifetime("popup", "popup"); var subject = Game(session);
            Fields captured = null;
            string observed = "First body";
            var snapshot = lifetime.Snapshot("body", "test.body", subject, Hook("Popup.Show"), f =>
            {
                captured = f;
                f.Text("title", "Title", "Popup.Title");
                f.Text("body", observed, "Popup.Message");
                f.Integer("count", long.MinValue, "observed count", "Popup.Count");
                f.Enum("mode", "travel", "Travel", "Popup.Mode");
            });
            Check(snapshot.Id == "popup/collection/body" && snapshot.Lifetime == lifetime && snapshot.Subject == subject,
                "construction derives identity and carries ownership");
            Check(host.Calls.Count == 0, "construction does not publish");
            Check(session.BeginLifetime("popup", "allocated").Lifetime.Id == "allocated/1", "construction consumes no lifetime number");
            // Compare to the explicit authoring route, including IDs, field order,
            // semantic types, origins, relationships and resolved metadata.
            var explicitSnapshot = new CollectionSnapshot("popup/collection/body", "test.body", lifetime, subject, Hook("Popup.Show"),
                new Fields
                {
                    { "title", new Field("popup/collection/body/field/title", "Popup.Title", Value.Text("Title")) },
                    { "body", new Field("popup/collection/body/field/body", "Popup.Message", Value.Text("First body")) },
                    { "count", new Field("popup/collection/body/field/count", "Popup.Count", Value.Integer(long.MinValue, "observed count")) },
                    { "mode", new Field("popup/collection/body/field/mode", "Popup.Mode", Value.Enum("travel", "Travel")) }
                });
            captured.Text("late", "must not leak", "Popup.Late");
            observed = "Second body";
            Check(Encoding.UTF8.GetString(Blazon.Source.Codec.JsonCodec.Encode(snapshot.Replacement).ToArray()) ==
                Encoding.UTF8.GetString(Blazon.Source.Codec.JsonCodec.Encode(explicitSnapshot.Replacement).ToArray()),
                "convenience freezes exactly the explicit snapshot bytes");
            Recorded(lifetime.Replace(snapshot, "body"));
            Check(!Message(host, 0).Contains("must not leak") && !Message(host, 0).Contains("Second body"),
                "captured builder and changed local cannot mutate snapshot");
            var update = lifetime.Snapshot("body", "test.body", subject, Hook("Popup.Refresh"),
                f => f.Text("body", observed, "Popup.Message"));
            Check(update.Id == snapshot.Id, "new version keeps collection identity");
            Recorded(lifetime.Replace(update, "body"));
            Check(Message(host, 1).Contains("popup/collection/body/field/body") && Message(host, 1).Contains("Second body") &&
                !Message(host, 1).Contains("\"key\":\"title\""), "update preserves field identity and completely replaces membership");
            Recorded(lifetime.End());
            var late = lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Text("body", "late", "Popup.Message"));
            Refused(lifetime.Replace(late, "body"), "lifetime_ended");
        }

        private static void SnapshotIdentityScopes()
        {
            var host = CreateHost(); var session = host.Session; var lifetime = session.BindLifetime("popup", "popup"); var subject = Game(session);
            var body = lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Integer("index", 1, "1", "Popup.Index"));
            var focus = lifetime.Snapshot("focus", "test.focus", subject, Hook(), f => f.Integer("index", 2, "2", "Popup.Index"));
            var slash = lifetime.Snapshot("body/field/index", "test.body", subject, Hook(), f =>
            {
                f.Text("a/b", "slash", "Test.Slash");
                f.Text("a%2Fb", "percent", "Test.Percent");
                f.Text("é😀", "unicode", "Test.Unicode");
            });
            var percent = lifetime.Snapshot("body%2Ffield%2Findex", "test.body", subject, Hook(),
                f => f.Text("index", "percent collection", "Test.Text"));
            Recorded(lifetime.Replace(new[] { body, focus, slash, percent }, "batch"));
            string json = Message(host, 0);
            Check(json.Contains("popup/collection/body/field/index") && json.Contains("popup/collection/focus/field/index"),
                "same field key in different collections has separate identity");
            Check(slash.Id == "popup/collection/body%2Ffield%2Findex" && percent.Id == "popup/collection/body%252Ffield%252Findex",
                "slash and literal percent escape are distinct collection keys");
            Check(json.Contains(slash.Id + "/field/a%2Fb") && json.Contains(slash.Id + "/field/a%252Fb"),
                "slash and literal percent escape are distinct field keys");
            Check(json.Contains("\"key\":\"a/b\"") && json.Contains("\"key\":\"a%2Fb\"") && json.Contains("/field/é😀"),
                "field keys and valid Unicode remain intact");
            // An arbitrary lifetime prefix cannot turn a collection into another
            // lifetime's field, or hide the boundary between lifetime and key.
            var nested = session.BindLifetime("popup", "popup/collection/body/field");
            var nestedSnapshot = nested.Snapshot("index", "test.body", subject, Hook(), f => f.Text("index", "nested", "Test.Text"));
            Check(nestedSnapshot.Id != "popup/collection/body/field/index", "generated collection and field namespaces differ");
            var child = session.BindLifetime("popup", "popup/collection/body");
            var childSnapshot = child.Snapshot("index", "test.body", subject, Hook(), f => f.Text("index", "child", "Test.Text"));
            var pathKey = lifetime.Snapshot("body/collection/index", "test.body", subject, Hook(), f => f.Text("index", "path", "Test.Text"));
            Check(childSnapshot.Id != pathKey.Id, "lifetime prefix and collection key cannot trade path segments");
        }

        private static void SnapshotExactOverrides()
        {
            var host = CreateHost(); var session = host.Session; var lifetime = session.BindLifetime("popup", "popup"); var subject = Game(session);
            var metadata = new Provenance("Snapshot.Read", source: "Pack", build: "pack-build");
            var snapshot = lifetime.Snapshot("body", "test.body", subject, metadata, f =>
            {
                f.Text("body", "inherited", "Popup.Message", id: "legacy/text");
                f.Text("own", "own hook", "Popup.Other", id: "legacy/other", provenance: Hook("Field.Read"));
                f.Integer("count", 2, "two", "Popup.Count", id: "legacy/count");
                f.Enum("mode", "travel", "Travel", "Popup.Mode", id: "legacy/mode");
                f.Add("explicit", new Field("legacy/explicit", "Popup.Explicit", Value.Text("explicit")));
            }, id: "legacy/body");
            var explicitSnapshot = new CollectionSnapshot("legacy/body", "test.body", lifetime, subject, metadata, new Fields
            {
                { "body", new Field("legacy/text", "Popup.Message", Value.Text("inherited")) },
                { "own", new Field("legacy/other", "Popup.Other", Value.Text("own hook"), Hook("Field.Read")) },
                { "count", new Field("legacy/count", "Popup.Count", Value.Integer(2, "two")) },
                { "mode", new Field("legacy/mode", "Popup.Mode", Value.Enum("travel", "Travel")) },
                { "explicit", new Field("legacy/explicit", "Popup.Explicit", Value.Text("explicit")) }
            });
            Check(Encoding.UTF8.GetString(Blazon.Source.Codec.JsonCodec.Encode(snapshot.Replacement).ToArray()) ==
                Encoding.UTF8.GetString(Blazon.Source.Codec.JsonCodec.Encode(explicitSnapshot.Replacement).ToArray()),
                "exact overrides preserve explicit construction bytes");
            Recorded(lifetime.Replace(snapshot, "body"));
            ProvenanceForText(Message(host, 0), "inherited", "Pack", "pack-build", "Snapshot.Read");
            ProvenanceForText(Message(host, 0), "own hook", "TestGame", "test-build", "Field.Read");
            var mixed = lifetime.Snapshot("ignored-for-id", "test.body", subject, Hook(),
                f => f.Text("body", "mixed", "Popup.Message"), id: "legacy/body");
            Recorded(lifetime.Replace(mixed, "body"));
            Check(Message(host, 1).Contains("legacy/body/field/body"), "field default uses exact collection override");
        }

        private static void SnapshotConstructionFailures()
        {
            var host = CreateHost(); var session = host.Session; var lifetime = session.BindLifetime("popup", "popup"); var subject = Game(session);
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f =>
            { f.Text("same", "one", "Test.Text"); f.Integer("same", 2, "2", "Test.Integer"); }), "duplicate convenience keys");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f =>
            { f.Text("same", "one", "Test.Text"); f.Add("same", Text("explicit")); }), "mixed Add/convenience duplicate keys");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f =>
            { f.Text("one", "one", "Test.Text"); f.Text("two", "two", "Test.Text", id: "popup/collection/body/field/one"); }),
                "explicit ID collides with derived ID");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Text("body", "body", "Test.Text", id: "game")),
                "field override collides with subject");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Text("body", "body", "Test.Text", id: "popup/collection/body")),
                "field override collides with collection");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Text("body", "body", "Test.Text"), id: "game"),
                "collection override collides with subject");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f => { }), "empty callback result");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), null), "null callback");
            Reject(() => lifetime.Snapshot("", "test.body", subject, Hook(), f => f.Text("body", "body", "Test.Text")), "empty collection key");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Text("", "body", "Test.Text")), "empty field key");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Text("body", "body", "Test.Text", id: "")), "empty field override");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Text("body", "body", "Test.Text"), id: ""), "empty collection override");
            Reject(() => lifetime.Snapshot("body", "test.body", Game(CreateHost().Session), Hook(), f => f.Text("body", "body", "Test.Text")), "foreign subject");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Text("body", "body", "")), "missing observed origin");
            Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Integer("count", 1, null, "Test.Count")), "missing integer display");
            Reject(() => new Fields().Text("body", "body", "Test.Text"), "unbound Fields cannot infer field ID");
            foreach (string malformed in new[] { "\ud800", "\udc00" })
            {
                Reject(() => lifetime.Snapshot(malformed, "test.body", subject, Hook(), f => f.Text("body", "body", "Test.Text")),
                    "malformed Unicode collection identity");
                Reject(() => lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Text(malformed, "body", "Test.Text")),
                    "malformed Unicode field identity");
                var badParent = session.BindLifetime("popup", malformed);
                Reject(() => badParent.Snapshot("body", "test.body", subject, Hook(), f => f.Text("body", "body", "Test.Text")),
                    "malformed Unicode parent identity");
            }
            var failure = new InvalidOperationException("observation failed");
            bool propagated = false;
            try
            {
                lifetime.Snapshot("body", "test.body", subject, Hook(), f =>
                { f.Text("body", "partial", "Test.Text"); throw failure; });
            }
            catch (InvalidOperationException error) { propagated = Object.ReferenceEquals(error, failure); }
            Check(propagated, "callback failure is propagated without substitution");
            Check(host.Calls.Count == 0, "construction failures record no partial message");
            Check(session.BeginLifetime("popup", "new").Lifetime.Id == "new/1", "construction failures consume no allocation");
            var body = lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Text("body", "body", "Test.Text"));
            var duplicate = lifetime.Snapshot("body", "test.body", subject, Hook(), f => f.Text("other", "other", "Test.Text"));
            Refused(lifetime.Replace(new[] { body, duplicate }, "batch"), "duplicate_identity");
            Check(host.Calls.Count == 0, "duplicate generated collections add no batch prefix");
        }

        private static void AllocationAndBinding()
        {
            var host = CreateHost(); var session = host.Session;
            var bound = session.BindLifetime("popup", "given/41");
            Check(Object.ReferenceEquals(bound, session.BindLifetime("popup", "given/41")), "aliases share identity");
            Reject(() => session.BindLifetime("other-kind", "given/41"), "conflicting lifetime kind");
            var allocation = session.BeginLifetime("popup", "new");
            Check(allocation.Status == AllocationStatus.Allocated && allocation.Lifetime.Id == "new/1", "bind consumes no allocation");
            Check(host.Calls.Count == 0, "bind/allocation do not publish");
            var second = session.BeginLifetime("popup", "new");
            Check(second.Lifetime.Id == "new/2", "independent allocation counter");
            session.BindLifetime("popup", "new/3");
            var collision = session.BeginLifetime("popup", "new");
            Check(collision.Status == AllocationStatus.Refused && collision.Reason == "identity_already_bound", "allocation collision explicit");
            Check(session.BeginLifetime("popup", "another").Lifetime.Id == "another/3", "refused allocation consumes no number");
            Check(session.BeginLifetime("", "new").Status == AllocationStatus.Refused, "invalid allocation explicit");
        }

        private static void ReplacementsAndBatch()
        {
            var host = CreateHost(); var session = host.Session; var lifetime = session.BindLifetime("popup", "popup"); var subject = Game(session);
            var body = Snapshot(lifetime, subject, "body");
            var focus = Snapshot(lifetime, Game(session), "focus"); // equal definition, separate Subject instance
            Recorded(lifetime.Replace(body, "body"));
            Recorded(lifetime.Replace(Snapshot(lifetime, subject, "body", "new-field"), "body"));
            Check(Message(host, 1).Contains("new-field") && !Message(host, 1).Contains("body/field/body"), "complete replacement omits old fields");
            Recorded(lifetime.Replace(focus, "focus"));
            Check(Message(host, 2).Contains("\"id\":\"focus\"") && !Message(host, 2).Contains("body/field/body"), "focus has independent collection/group");
            var batch = new[] { body, focus };
            Recorded(lifetime.Replace(batch, "batch"));
            batch[0] = null;
            string json = Message(host, 3);
            Check(host.Calls.Count == 4 && Occurrences(json, "\"op\":\"upsert\"") == 1 && Occurrences(json, "\"op\":\"replace\"") == 2, "one batch, one subject, two replaces");
            Check(json.IndexOf("\"id\":\"body\"", StringComparison.Ordinal) < json.IndexOf("\"id\":\"focus\"", StringComparison.Ordinal), "batch order stable after caller mutation");
            Check(json.Contains("\"lifetime\":{\"kind\":\"game_session\",\"id\":\"run\"}") &&
                json.Contains("\"lifetime\":{\"kind\":\"popup\",\"id\":\"popup\"}"), "subject run lifetime differs from collection lifetime");
        }

        private static void BatchRefusals()
        {
            var host = CreateHost(); var session = host.Session; var lifetime = session.BindLifetime("popup", "popup"); var subject = Game(session);
            var body = Snapshot(lifetime, subject, "body");
            Refused(lifetime.Replace(new[] { body, Snapshot(lifetime, Game(session, "other"), "focus") }, "batch"), "conflicting_subjects");
            Refused(lifetime.Replace(new[] { body, Snapshot(lifetime, Game(session, text: "different"), "focus") }, "batch"), "conflicting_subjects");
            Refused(lifetime.Replace(new[] { body, body }, "batch"), "duplicate_identity");
            Refused(lifetime.Replace(new[] { body, Snapshot(lifetime, subject, "focus", "body/field/body") }, "batch"), "duplicate_identity");
            Refused(lifetime.Replace(new[] { body, Snapshot(lifetime, subject, "body/field/body") }, "batch"), "duplicate_identity");
            Refused(lifetime.Replace(new CollectionSnapshot[0], "batch"), "empty_batch");
            Refused(lifetime.Replace(new[] { body, null }, "batch"), "null_snapshot");
            Refused(lifetime.Replace(body, "unknown"), "unknown_replay_key");
            var other = session.BindLifetime("popup", "other");
            Refused(other.Replace(body, "body"), "wrong_lifetime");
            var foreign = CreateHost(); var foreignLife = foreign.Session.BindLifetime("popup", "popup");
            Refused(lifetime.Replace(Snapshot(foreignLife, Game(foreign.Session), "foreign"), "body"), "wrong_lifetime");
            Check(host.Calls.Count == 0, "invalid batch has no recorded prefix");
        }

        private static void RefusalAndEnd()
        {
            var host = CreateHost(); var session = host.Session; var lifetime = session.BindLifetime("popup", "popup"); var subject = Game(session);
            var body = Snapshot(lifetime, subject, "body");
            host.RefuseNextRecording(FailureCode.WouldBlock);
            var failed = lifetime.Replace(new[] { body, Snapshot(lifetime, subject, "focus") }, "batch");
            Refused(failed, "transport_refused");
            var transport = failed.Attempts[0].Transport;
            Check(transport.Status == SendStatus.Refused && transport.Failure.Code == FailureCode.WouldBlock &&
                !transport.SendAttempted, "scripted refusal retains transport details");
            Check(host.Calls.Count == 1 && Occurrences(Message(host, 0), "\"op\":\"replace\"") == 2, "refused batch remains one attempt");
            Recorded(lifetime.Replace(body, "body"));
            Check(Message(host, 1).Contains("\"sequence\":1"), "refusal consumes no sequence");
            host.RefuseNextRecording(FailureCode.Unavailable);
            Check(lifetime.End().Status == PublicationStatus.Queued, "transport-refused end queues");
            Refused(lifetime.Replace(body, "body"), "lifetime_ended");
            Recorded(lifetime.End()); // explicit repeated end drains old then publishes new
            Check(Message(host, 4).Contains("\"op\":\"end_lifetime\""), "encoded repeated end");
            var alias = session.BindLifetime("popup", "popup");
            Refused(alias.Replace(body, "body"), "lifetime_ended");
            Check(host.Calls.Count == 5, "retired aliases cannot publish state");
            var separate = session.BindLifetime("dialogue", "dialogue");
            Recorded(separate.Replace(Snapshot(separate, subject, "dialogue-body"), "body"));
            Recorded(session.RunLifetime.End());
            Refused(separate.Replace(Snapshot(separate, subject, "dialogue-body"), "body"), "lifetime_ended");
            Check(session.BeginLifetime("popup", "new").Reason == "run_ended", "ended run refuses allocation");
        }

        private static void SemanticValuesAndEncodingLimit()
        {
            var host = CreateHost(); var session = host.Session; var lifetime = session.BindLifetime("popup", "popup"); var subject = Game(session);
            var snapshot = new CollectionSnapshot("values", "test.values", lifetime, subject, Hook(), new Fields
            {
                { "text", new Field("text", "Test.Text", Value.Text("Line\n\"quoted\"")) },
                { "integer", new Field("integer", "Test.Integer", Value.Integer(long.MinValue, "observed number")) },
                { "enum", new Field("enum", "Test.Enum", Value.Enum("north", "North road")) }
            });
            Recorded(lifetime.Replace(snapshot, "body"));
            string json = Message(host, 0);
            Check(json.Contains("\"integer\":-9223372036854775808") && json.Contains("\"display\":\"observed number\""), "signed integer and supplied display");
            Check(json.Contains("\"type\":\"enum\",\"code\":\"north\",\"display\":\"North road\""), "semantic enum");
            Check(json.Contains("Line\\n\\\"quoted\\\""), "canonical codec escaping");
            string large = new string('x', 280000);
            var first = new CollectionSnapshot("large1", "test", lifetime, subject, Hook(), new Fields { { "text", Text("large1-field", large) } });
            var second = new CollectionSnapshot("large2", "test", lifetime, subject, Hook(), new Fields { { "text", Text("large2-field", large) } });
            Refused(lifetime.Replace(new[] { first, second }, "batch"), "codec.size_limit");
            Check(host.Calls.Count == 1, "oversized envelope records nothing");
        }
    }
}
