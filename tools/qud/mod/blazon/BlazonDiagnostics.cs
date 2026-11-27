using System;
using System.Collections.Generic;
using Blazon.Source;

namespace Blazon
{
    // A synchronous hook's nested cooking/bridge scopes share a thread-local
    // diagnostic batch. The outermost scope encloses (and outlives) every lock.
    internal sealed class BlazonDiagnostics : IDisposable
    {
        [ThreadStatic] private static int depth;
        [ThreadStatic] private static List<SenderResult> pending;
        private bool disposed;
        private BlazonDiagnostics() { depth++; }
        internal static BlazonDiagnostics Scope() { return new BlazonDiagnostics(); }
        internal static void Add(PublicationResult result)
        { foreach (var attempt in result.Attempts) Add(attempt); }
        internal static void Add(SenderResult result)
        {
            if (result.Diagnostics.Count == 0) return;
            if (depth == 0) throw new InvalidOperationException("Diagnostics require an outer hook scope.");
            if (pending == null) pending = new List<SenderResult>();
            pending.Add(result);
        }
        public void Dispose()
        {
            if (disposed) return;
            disposed = true;
            if (--depth != 0) return;
            var batch = pending;
            pending = null; // Detach before notifying: a sink may reenter a hook.
            if (batch != null)
                foreach (var result in batch)
                    result.Notify(message => UnityEngine.Debug.LogWarning("Blazon: " + message));
        }
    }
}
