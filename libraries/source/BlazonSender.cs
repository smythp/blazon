using System;
using System.Text;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using Blazon.UnixDatagrams;

namespace Blazon
{
    /// <summary>
    /// One sender transport as the bridge uses it: the three library
    /// operations behind an interface, so the adapter contract harness
    /// (tests/unix-datagram/integration) can count the adapter's calls at
    /// this seam while the real library and the real adapter both execute.
    /// Production wraps UnixDatagramTransport (LibraryOpener below).
    /// </summary>
    internal interface IBlazonSenderTransport
    {
        SendResult Send(byte[] message);
        CloseResult Close();
        void Dispose();
    }

    /// <summary>
    /// TransportOpenResult over the seam: Transport or Failure, exactly one
    /// non-null; CleanupFailure only beside a Failure.
    /// </summary>
    internal sealed class BlazonSenderOpening
    {
        public readonly IBlazonSenderTransport Transport;
        public readonly TransportFailure Failure;
        public readonly TransportFailure CleanupFailure;

        public BlazonSenderOpening(IBlazonSenderTransport transport, TransportFailure failure, TransportFailure cleanupFailure)
        {
            Transport = transport;
            Failure = failure;
            CleanupFailure = cleanupFailure;
        }
    }

    /// <summary>
    /// Opens one transport for a path. May throw: the library propagates an
    /// unexpected Open exception (a failed platform-query initializer, for
    /// one), and so does this; the sender contains it.
    /// </summary>
    internal interface IBlazonSenderOpener
    {
        BlazonSenderOpening Open(string path);
    }

    /// <summary>The production opener: the library's public Open, wrapped for the seam.</summary>
    internal sealed class LibraryOpener : IBlazonSenderOpener
    {
        private readonly Func<string, TransportOpenResult> open;

        public LibraryOpener()
            : this(null)
        {
        }

        /// <summary>
        /// The adapter contract driver passes the library's internal injection
        /// overload here, so the real library's mapping still runs over a
        /// scripted host socket; production passes nothing.
        /// </summary>
        internal LibraryOpener(Func<string, TransportOpenResult> open)
        {
            this.open = open ?? new Func<string, TransportOpenResult>(UnixDatagramTransport.Open);
        }

        public BlazonSenderOpening Open(string path)
        {
            TransportOpenResult result = open(path);
            if (result.Transport != null)
            {
                return new BlazonSenderOpening(new LibraryTransport(result.Transport), null, null);
            }
            return new BlazonSenderOpening(null, result.Failure, result.CleanupFailure);
        }

        private sealed class LibraryTransport : IBlazonSenderTransport
        {
            private readonly UnixDatagramTransport transport;

            public LibraryTransport(UnixDatagramTransport transport)
            {
                this.transport = transport;
            }

            public SendResult Send(byte[] message)
            {
                return transport.Send(message);
            }

            public CloseResult Close()
            {
                return transport.Close();
            }

            public void Dispose()
            {
                transport.Dispose();
            }
        }
    }

    /// <summary>One immutable sender outcome; notification is explicit and deferred.</summary>
    public sealed class SenderResult
    {
        public bool Accepted { get; private set; }
        public SendResult Transport { get; private set; }
        public TransportFailure Failure { get; private set; }
        public TransportFailure CleanupFailure { get; private set; }
        public string Exception { get; private set; }
        public string CleanupException { get; private set; }
        public ReadOnlyCollection<string> Diagnostics { get; private set; }
        internal SenderResult(bool accepted, SendResult transport, TransportFailure failure,
            TransportFailure cleanup, string exception, string cleanupException, List<string> diagnostics)
        {
            Accepted = accepted; Transport = transport; Failure = failure;
            CleanupFailure = cleanup; Exception = exception; CleanupException = cleanupException;
            Diagnostics = Array.AsReadOnly(diagnostics.ToArray());
        }
        // Sinks are always invoked explicitly after the owner's locks release.
        public void Notify(Action<string> sink)
        {
            if (sink == null) return;
            foreach (string diagnostic in Diagnostics)
                try { sink(diagnostic); } catch (Exception) { }
        }
    }

    /// <summary>
    /// The bridge's sender: the standalone Unix datagram transport
    /// (libraries/unix-datagram, shared into the mod as UnixDatagrams.cs)
    /// behind the boolean the bridge's commit points expect. Owns at most
    /// one open transport, the warn-once latch, and the count of accepted
    /// publications; the session (run id, sequence counters, replay, pending
    /// ends, resync and input policy) lives in SourceSession.
    ///
    /// Publish, PublishBytes, Close and Dispose never throw. A publication returns true
    /// only when the host accepted the whole payload; that alone clears the
    /// latch. Open success, Close success and every refusal leave it alone.
    /// Cleanup cannot undo an accepted publication or its count.
    ///
    /// Recovery starts on the next publication after a terminal
    /// failure (Send threw, or the library reported Closed at stage Send)
    /// retires that transport with exactly one Close call and warns once;
    /// the next caller publication opens one fresh transport and sends only
    /// its own payload. The failed payload is never resent or queued, no
    /// counter is reset, and a successful Open clears nothing. An ordinary
    /// refusal keeps the transport and never reopens. A failed Open is
    /// retried by each later publication, as the old helper retried socket
    /// creation. After the owner's Close or Dispose, publications are
    /// dropped with one warning and nothing reopens.
    ///
    /// Deliberately not IDisposable: a using block's implicit Dispose runs
    /// outside any catch, and the library's Dispose rethrows a cached
    /// disposal exception. Close() reports a handled close failure as false;
    /// Dispose() uses the library's Dispose entry, which discards handled
    /// diagnostics, and is false only when cleanup threw. Both are contained
    /// and both are cached: a repeat returns the first outcome without
    /// touching the transport again. The bridge uses Close().
    /// </summary>
    public sealed class BlazonSender
    {
        private readonly object gate = new object();
        private readonly string path;
        private readonly Action<string> warn;
        private readonly IBlazonSenderOpener opener;

        private IBlazonSenderTransport transport;
        private bool closed;
        private bool? lastCleanupSucceeded;
        private bool warned;
        private long committed;
        private SendResult operationTransport;
        private TransportFailure operationFailure;
        private TransportFailure operationCleanup;
        private string operationException;
        private string operationCleanupException;
        private TransportFailure lastCleanupFailure;
        private string lastCleanupException;
        private readonly List<string> operationDiagnostics = new List<string>();

        private SenderResult Capture(Func<bool> operation)
        {
            lock (gate)
            {
                operationTransport = null; operationFailure = null;
                operationCleanup = null; operationException = null; operationCleanupException = null; operationDiagnostics.Clear();
                bool accepted = operation();
                return new SenderResult(accepted, operationTransport, operationFailure,
                    operationCleanup, operationException, operationCleanupException, operationDiagnostics);
            }
        }
        public SenderResult PublishStructured(byte[] payload)
        { return Capture(delegate { return PublishBytesCore(payload); }); }
        public SenderResult EncodingRefusal(string reason)
        { return Capture(delegate { return ReportEncodingRefusalCore(reason); }); }
        public SenderResult CloseStructured()
        { return Capture(delegate { return Shutdown(false); }); }
        private bool Notify(SenderResult result)
        { result.Notify(warn); return result.Accepted; }
        public bool Publish(string payload)
        { return Notify(Capture(delegate { return PublishCore(payload); })); }
        public bool PublishBytes(byte[] payload) { return Notify(PublishStructured(payload)); }
        internal bool ReportEncodingRefusal(string reason) { return Notify(EncodingRefusal(reason)); }
        public bool Close() { return Notify(CloseStructured()); }
        public bool Dispose() { return Notify(Capture(delegate { return Shutdown(true); })); }


        /// <param name="path">The socket path; null or empty disables the sender (no open, no warning).</param>
        /// <param name="warn">The warning sink, called at most once per failure streak.</param>
        public BlazonSender(string path, Action<string> warn)
            : this(path, warn, new LibraryOpener())
        {
        }

        internal BlazonSender(string path, Action<string> warn, IBlazonSenderOpener opener)
        {
            this.path = string.IsNullOrEmpty(path) ? null : path;
            this.warn = warn;
            this.opener = opener;
        }

        public string Path
        {
            get { return path; }
        }

        public bool Enabled
        {
            get { return path != null; }
        }

        /// <summary>The warn-once latch: set by a failure, cleared only by an accepted publication.</summary>
        public bool Warned
        {
            get { lock (gate) { return warned; } }
        }

        /// <summary>Publications the host accepted in full.</summary>
        public long Committed
        {
            get { lock (gate) { return committed; } }
        }

        /// <summary>The owner has closed or disposed the sender.</summary>
        public bool Closed
        {
            get { lock (gate) { return closed; } }
        }

        /// <summary>
        /// One datagram: the payload's UTF-8 bytes, to the configured path.
        /// True only for whole-payload acceptance.
        /// </summary>
        private bool PublishCore(string payload)
        {
            lock (gate)
            {
                if (path == null)
                {
                    return false;
                }
                if (closed)
                {
                    operationFailure = new TransportFailure(FailureCode.Closed, FailureStage.Send, null, null);
                    WarnLocked("datagram to " + path + " dropped: sender shut down");
                    return false;
                }
                if (committed == long.MaxValue)
                {
                    WarnLocked("datagram to " + path + " dropped: publication counter exhausted");
                    return false;
                }
                if (transport == null && !OpenLocked())
                {
                    return false;
                }
                byte[] bytes;
                try
                {
                    bytes = Encoding.UTF8.GetBytes(payload);
                }
                catch (Exception error)
                {
                    operationException = Describe(error);
                    WarnLocked("datagram to " + path + " not encoded: " + Describe(error));
                    return false;
                }
                return SendBytesLocked(bytes);
            }
        }

        /// <summary>
        /// One already encoded datagram. The caller owns the byte array and
        /// must not mutate it during this synchronous call. True only for
        /// whole-payload acceptance.
        /// </summary>
        private bool PublishBytesCore(byte[] payload)
        {
            lock (gate)
            {
                if (path == null)
                {
                    return false;
                }
                if (closed)
                {
                    operationFailure = new TransportFailure(FailureCode.Closed, FailureStage.Send, null, null);
                    WarnLocked("datagram to " + path + " dropped: sender shut down");
                    return false;
                }
                if (payload == null)
                {
                    WarnLocked("datagram to " + path + " not encoded: null byte payload");
                    return false;
                }
                if (committed == long.MaxValue)
                {
                    WarnLocked("datagram to " + path + " dropped: publication counter exhausted");
                    return false;
                }
                if (transport == null && !OpenLocked())
                {
                    return false;
                }
                return SendBytesLocked(payload);
            }
        }

        /// <summary>
        /// Report a codec/domain refusal through this sender's existing
        /// warning latch without opening, sending or retiring a transport.
        /// </summary>
        private bool ReportEncodingRefusalCore(string reason)
        {
            lock (gate)
            {
                if (path == null)
                {
                    return false;
                }
                if (closed)
                {
                    operationFailure = new TransportFailure(FailureCode.Closed, FailureStage.Send, null, null);
                    WarnLocked("datagram to " + path + " dropped: sender shut down");
                    return false;
                }
                WarnLocked("datagram to " + path + " not encoded: "
                    + (string.IsNullOrEmpty(reason) ? "unspecified codec refusal" : reason));
                return false;
            }
        }

        private bool SendBytesLocked(byte[] payload)
        {
            SendResult result;
            try
            {
                result = transport.Send(payload);
                operationTransport = result;
                operationFailure = result == null ? null : result.Failure;
            }
            catch (Exception error)
            {
                operationException = Describe(error);
                // The library terminalizes its transport before rethrowing an
                // unexpected Send exception; retire it on this side too.
                RetireLocked("datagram to " + path + " failed: " + Describe(error));
                return false;
            }
            if (result == null)
            {
                WarnLocked("datagram to " + path + " refused: no result");
                return false;
            }
            if (result.Status == SendStatus.Accepted)
            {
                committed++;
                warned = false;
                return true;
            }
            TransportFailure failure = result.Failure;
            if (failure != null && failure.Code == FailureCode.Closed)
            {
                RetireLocked("datagram to " + path + " failed: " + Describe(failure));
                return false;
            }
            WarnLocked("datagram to " + path + " refused: " + Describe(failure));
            return false;
        }

        private bool OpenLocked()
        {
            BlazonSenderOpening opening;
            try
            {
                opening = opener.Open(path);
            }
            catch (Exception error)
            {
                operationException = Describe(error);
                WarnLocked("sender for " + path + " not opened: " + Describe(error));
                return false;
            }
            operationFailure = opening == null ? null : opening.Failure;
            operationCleanup = opening == null ? null : opening.CleanupFailure;
            if (opening == null || opening.Transport == null)
            {
                string why = opening == null ? "no result" : Describe(opening.Failure);
                if (opening != null && opening.CleanupFailure != null)
                {
                    why += "; cleanup " + Describe(opening.CleanupFailure);
                }
                WarnLocked("sender for " + path + " not opened: " + why);
                return false;
            }
            transport = opening.Transport;
            return true;
        }

        /// <summary>
        /// Terminal transport failure: exactly one Close on the retired
        /// transport, one warning for the publication and its cleanup
        /// together, and no transport until the next publication opens one.
        /// </summary>
        private void RetireLocked(string message)
        {
            IBlazonSenderTransport retired = transport;
            transport = null;
            string cleanup = retired == null ? "" : CleanupLocked(retired, false);
            WarnLocked(message + cleanup);
        }

        private bool Shutdown(bool dispose)
        {
            lock (gate)
            {
                if (closed)
                {
                    operationCleanup = lastCleanupFailure;
                    operationCleanupException = lastCleanupException;
                    return lastCleanupSucceeded ?? true;
                }
                closed = true;
                IBlazonSenderTransport retired = transport;
                transport = null;
                if (retired == null)
                {
                    // Nothing open: the cached outcome of a terminal
                    // retirement's cleanup, if there was one, is the answer.
                    operationCleanup = lastCleanupFailure;
                    operationCleanupException = lastCleanupException;
                    return lastCleanupSucceeded ?? true;
                }
                string note = CleanupLocked(retired, dispose);
                if (note.Length != 0)
                {
                    WarnLocked("sender for " + path + " shutdown" + note);
                }
                return lastCleanupSucceeded == true;
            }
        }

        /// <summary>
        /// One public cleanup call on a transport, contained. Records the
        /// outcome and returns the note to append to a warning, empty on
        /// success.
        /// </summary>
        private string CleanupLocked(IBlazonSenderTransport retired, bool dispose)
        {
            lastCleanupFailure = null; lastCleanupException = null;
            try
            {
                if (dispose)
                {
                    retired.Dispose();
                    lastCleanupSucceeded = true;
                    return "";
                }
                CloseResult result = retired.Close();
                operationCleanup = result == null ? null : result.Failure;
                lastCleanupFailure = operationCleanup;
                if (result == null || result.Failure == null)
                {
                    lastCleanupSucceeded = true;
                    return "";
                }
                lastCleanupSucceeded = false;
                return "; close reported " + Describe(result.Failure);
            }
            catch (Exception error)
            {
                operationCleanupException = Describe(error);
                lastCleanupException = operationCleanupException;
                lastCleanupSucceeded = false;
                return "; cleanup threw " + Describe(error);
            }
        }

        private void WarnLocked(string message)
        {
            if (warned)
            {
                return;
            }
            warned = true;
            operationDiagnostics.Add(message);
        }

        private static string Describe(TransportFailure failure)
        {
            if (failure == null)
            {
                return "unspecified failure";
            }
            StringBuilder text = new StringBuilder();
            text.Append(failure.Code).Append(" at ").Append(failure.Stage);
            if (failure.ArgumentReason.HasValue)
            {
                text.Append(" (").Append(failure.ArgumentReason.Value).Append(")");
            }
            PlatformEvidence evidence = failure.PlatformEvidence;
            if (evidence != null)
            {
                text.Append(": ").Append(evidence.ExceptionType);
                if (evidence.SocketError.HasValue)
                {
                    text.Append(" ").Append(evidence.SocketError.Value);
                }
                if (evidence.ReportedNativeCode.HasValue)
                {
                    text.Append(" native ").Append(evidence.ReportedNativeCode.Value);
                }
                if (!string.IsNullOrEmpty(evidence.Message))
                {
                    text.Append(": ").Append(evidence.Message);
                }
            }
            return text.ToString();
        }

        private static string Describe(Exception error)
        {
            return error.GetType().FullName + ": " + error.Message;
        }
    }
}
