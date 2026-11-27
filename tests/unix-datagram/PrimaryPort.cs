// Only this adapter translates primary carriers into the test vocabulary.
using System;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using Blazon.UnixDatagrams;
namespace SenderSpec
{
    sealed class Primary : ISubject
    {
        sealed class Boundary : IPlatformQuery, ISocketFactory, ISocketHandle
        {
            readonly Rig rig;
            public Boundary(Rig rig) { this.rig = rig; }
            public bool IsLinux { get { return rig.IsLinux; } }
            public Architecture ProcessArchitecture { get { return rig.Architecture; } }
            public ISocketHandle Create(AddressFamily f, SocketType t, ProtocolType p) { rig.Create(f,t,p); return this; }
            public bool Blocking { get { return rig.Blocking; } set { rig.Blocking = value; } }
            public int SendTo(byte[] b, SocketFlags f, EndPoint e) { return rig.Send(b,f,e); }
            public void Dispose() { rig.Dispose(); }
        }
        internal static Failure View(TransportFailure f)
        {
            if (f == null) return null;
            var e = f.PlatformEvidence;
            return new Failure { Code = f.Code.ToString(), Stage = f.Stage.ToString(), Reason = f.ArgumentReason.HasValue ? f.ArgumentReason.ToString() : null,
                Type = e == null ? null : e.ExceptionType, Error = e == null ? null : e.SocketError, Native = e == null ? null : e.ReportedNativeCode, Message = e == null ? null : e.Message };
        }
        public Opened Open(string path, Rig rig)
        {
            // null Rig selects public Open: real-host checks MUST use the actual factory.
            TransportOpenResult o;
            if (rig == null) o = UnixDatagramTransport.Open(path);
            else { var b = new Boundary(rig); o = UnixDatagramTransport.Open(path, b, b); }
            return new Opened { Succeeded = o.Succeeded, Transport = o.Transport == null ? null : new Port(o.Transport), Failure = View(o.Failure), Cleanup = View(o.CleanupFailure) };
        }
        sealed class Port : ITransport
        {
            readonly UnixDatagramTransport t;
            public Port(UnixDatagramTransport t) { this.t = t; }
            public Sent Send(byte[] bytes) { var s = t.Send(bytes); return new Sent { Identity = s, Accepted = s.Status == SendStatus.Accepted, Requested = s.RequestedBytes, Attempted = s.SendAttempted, Returned = s.ReturnedBytes, Failure = View(s.Failure) }; }
            public Closed Close() { var c = t.Close(); return new Closed { Failure = View(c.Failure), Identity = c }; }
            public void Dispose() { t.Dispose(); }
        }
    }
}
