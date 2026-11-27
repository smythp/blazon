using System;
using System.Collections;
using System.Collections.Generic;
using Blazon.Source.Codec;
using static Blazon.Source.Wire;

namespace Blazon.Source
{
    // Supplied observation metadata only; session defaults are resolved when frozen.
    public sealed class Provenance
    {
        public string Hook { get; }
        public string Source { get; }
        public string Build { get; }

        public Provenance(string hook, string source = null, string build = null)
        {
            Hook = Required(hook, "hook");
            Source = source == null ? null : Required(source, "source");
            Build = build == null ? null : Required(build, "build");
        }
    }

    // Semantic values deliberately cannot accept arbitrary JSON, bool or null.
    public sealed class Value
    {
        internal readonly JsonValue Json;
        internal readonly bool IsText;
        internal readonly JsonValue SubjectJson;
        private Value(JsonValue json, bool isText, JsonValue subjectJson = null)
        { Json = json; IsText = isText; SubjectJson = subjectJson; }
        public static Value Text(string text)
        {
            return new Value(Obj(M("type", "text"), M("text", text), M("display", text)), true, Obj(M("type", "text"), M("text", text)));
        }
        public static Value Integer(long integer, string display)
        {
            return new Value(Obj(M("type", "integer"), M("integer", JsonValue.Integer(integer)),
                M("display", display)), false);
        }
        public static Value Enum(string code, string display)
        {
            return new Value(Obj(M("type", "enum"), M("code", Required(code, "code")),
                M("display", display)), false);
        }
    }

    public sealed class Subject
    {
        public string Id { get; private set; }
        public Lifetime Lifetime { get; private set; }
        internal readonly JsonValue Json;
        internal readonly string Definition;
        public Subject(string id, string kind, Lifetime lifetime, Value value, string origin,
            Provenance provenance)
        {
            if (lifetime == null) throw new ArgumentNullException("lifetime");
            if (value == null || !value.IsText) throw new ArgumentException("Subject name must be Text.");
            Id = Required(id, "id");
            Lifetime = lifetime;
            Json = Obj(M("id", Id), M("kind", Required(kind, "kind")), M("lifetime", lifetime.Json),
                M("origin", Required(origin, "origin")), M("authority", "game"), M("currency", "current"),
                M("provenance", Metadata(provenance, lifetime.Session)), M("value", value.SubjectJson));
            Definition = System.Text.Encoding.UTF8.GetString(JsonCodec.Encode(Json).ToArray());
        }
    }

    public sealed class Field
    {
        public string Id { get; private set; }
        public string Origin { get; private set; }
        public Value Value { get; private set; }
        private readonly Provenance provenance;
        public Field(string id, string origin, Value value, Provenance provenance = null)
        {
            Id = Required(id, "id");
            Origin = Required(origin, "origin");
            Value = value ?? throw new ArgumentNullException("value");
            this.provenance = provenance;
        }
        internal JsonValue Encode(string key, string collection, Subject subject, Lifetime lifetime,
            JsonValue defaultProvenance)
        {
            return Obj(M("id", Id), M("kind", "field"), M("lifetime", lifetime.Json),
                M("origin", Origin), M("authority", "game"), M("currency", "current"),
                M("provenance", provenance == null ? defaultProvenance : Metadata(provenance, lifetime.Session)),
                M("key", key), M("authority_scope", "collection"), M("relationships", Obj(
                    M("collection", collection), M("subject", subject.Id))), M("value", Value.Json));
        }
    }

    // C# collection initializer: Add rejects duplicate keys before any overwrite.
    // There is intentionally no setter/indexer. This builder is not a snapshot.
    public sealed class Fields : IEnumerable<KeyValuePair<string, Field>>
    {
        private readonly List<KeyValuePair<string, Field>> entries = new List<KeyValuePair<string, Field>>();
        private readonly HashSet<string> keys = new HashSet<string>(StringComparer.Ordinal);
        private readonly string collectionId;
        public Fields() { }
        internal Fields(string collectionId) { this.collectionId = collectionId; }

        public void Text(string key, string text, string origin, string id = null, Provenance provenance = null)
        { AddValue(key, Value.Text(text), origin, id, provenance); }
        public void Integer(string key, long integer, string display, string origin, string id = null,
            Provenance provenance = null)
        { AddValue(key, Value.Integer(integer, display), origin, id, provenance); }
        public void Enum(string key, string code, string display, string origin, string id = null,
            Provenance provenance = null)
        { AddValue(key, Value.Enum(code, display), origin, id, provenance); }
        private void AddValue(string key, Value value, string origin, string id, Provenance provenance)
        {
            if (id == null && collectionId == null)
                throw new ArgumentException("Supply a field ID outside Lifetime.Snapshot.");
            Add(key, new Field(id ?? ChildId(collectionId, "field", key), origin, value, provenance));
        }
        public void Add(string key, Field field)
        {
            Required(key, "key");
            if (field == null) throw new ArgumentNullException("field");
            if (!keys.Add(key)) throw new ArgumentException("Duplicate field key: " + key);
            entries.Add(new KeyValuePair<string, Field>(key, field));
        }
        public IEnumerator<KeyValuePair<string, Field>> GetEnumerator() { return entries.GetEnumerator(); }
        IEnumerator IEnumerable.GetEnumerator() { return GetEnumerator(); }
    }

    public sealed class CollectionSnapshot
    {
        public string Id { get; private set; }
        public Lifetime Lifetime { get; private set; }
        public Subject Subject { get; private set; }
        internal readonly JsonValue Replacement;
        private readonly string[] fieldIds;

        public CollectionSnapshot(string id, string kind, Lifetime lifetime, Subject subject,
            Provenance provenance, Fields fields)
        {
            Id = Required(id, "id");
            Required(kind, "kind");
            Lifetime = lifetime ?? throw new ArgumentNullException("lifetime");
            Subject = subject ?? throw new ArgumentNullException("subject");
            if (subject.Lifetime.Session != lifetime.Session)
                throw new ArgumentException("Subject belongs to another session.");
            if (fields == null) throw new ArgumentNullException("fields");
            var metadata = Metadata(provenance, lifetime.Session);
            var ids = new HashSet<string>(StringComparer.Ordinal) { id, subject.Id };
            if (id == subject.Id) throw new ArgumentException("Collection and subject IDs collide.");
            var pieces = new List<JsonValue>();
            var members = new List<string>();
            foreach (var entry in fields)
            {
                if (!ids.Add(entry.Value.Id)) throw new ArgumentException("Duplicate identity: " + entry.Value.Id);
                members.Add(entry.Value.Id);
                pieces.Add(entry.Value.Encode(entry.Key, id, subject, lifetime, metadata));
            }
            if (pieces.Count == 0) throw new ArgumentException("A complete collection must have fields; use End to retire it.");
            fieldIds = members.ToArray();
            Replacement = Obj(M("op", "replace"), M("collection", Obj(M("id", id), M("kind", kind),
                M("complete", JsonValue.Boolean(true)), M("subject", subject.Id), M("lifetime", lifetime.Json))),
                M("pieces", JsonValue.Array(pieces.ToArray())));
        }

        internal bool AddIdentities(HashSet<string> ids)
        {
            if (!ids.Add(Id)) return false;
            foreach (string id in fieldIds) if (!ids.Add(id)) return false;
            return true;
        }
    }

    internal static class Wire
    {
        private static readonly System.Text.Encoding IdentityEncoding = new System.Text.UTF8Encoding(false, true);
        internal static string ChildId(string parent, string category, string key)
        {
            Required(parent, "parent");
            Required(key, "key");
            // Identity must not collapse when the codec replaces malformed text.
            IdentityEncoding.GetByteCount(parent);
            IdentityEncoding.GetByteCount(key);
            // Escape '%' first: a literal "%2F" must stay distinct from '/'.
            return parent + "/" + category + "/" + key.Replace("%", "%25").Replace("/", "%2F");
        }
        internal static string Required(string text, string name)
        {
            if (String.IsNullOrEmpty(text)) throw new ArgumentException(name + " must be nonempty.");
            return text;
        }
        internal static JsonMember M(string key, string value) { return JsonMember.Create(key, JsonValue.Text(value)); }
        internal static JsonMember M(string key, JsonValue value) { return JsonMember.Create(key, value); }
        internal static JsonValue Obj(params JsonMember[] members) { return JsonValue.Object(members); }
        internal static JsonValue Metadata(Provenance provenance, SourceSession session)
        {
            if (provenance == null) throw new ArgumentNullException("provenance");
            // Preserve the production Source member order and explicit session defaults.
            return Obj(M("source", provenance.Source ?? session.Source), M("build", provenance.Build ?? session.Build),
                M("hook", provenance.Hook));
        }
    }
}
