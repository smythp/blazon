using System;
using Blazon.Source.Codec;
using static Blazon.Source.Wire;

namespace Blazon.Source
{
    public sealed class Lifetime
    {
        public string Id { get; private set; }
        public string Kind { get; private set; }
        internal readonly SourceSession Session;
        internal readonly JsonValue Json;
        internal bool Retired;
        internal Lifetime(SourceSession session, string kind, string id)
        {
            Session = session; Kind = Required(kind, "kind"); Id = Required(id, "id");
            Json = Obj(M("kind", kind), M("id", id));
        }
        // Construction only: no allocation, publication, or retained builder.
        public CollectionSnapshot Snapshot(string key, string kind, Subject subject, Provenance provenance,
            Action<Fields> fields, string id = null)
        {
            Required(key, "key");
            if (fields == null) throw new ArgumentNullException("fields");
            string collectionId = id == null ? ChildId(Id, "collection", key) : Required(id, "id");
            var entries = new Fields(collectionId);
            fields(entries);
            return new CollectionSnapshot(collectionId, kind, this, subject, provenance, entries);
        }
        public PublicationResult Replace(CollectionSnapshot snapshot, string replay)
        { return Session.Replace(this, new[] { snapshot }, replay); }
        public PublicationResult Replace(CollectionSnapshot[] snapshots, string replay)
        { return Session.Replace(this, snapshots, replay); }
        public PublicationResult End() { return Session.End(this); }
    }

}
