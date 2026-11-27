// Permanent independent reference, TEST ONLY. No primary namespace/helper/table imports.
// Native delivery is independently checked by Python; this is not primary proof.
using System;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Runtime.InteropServices;
using System.Runtime.ExceptionServices;
namespace SenderSpec
{
    sealed class Shadow : ISubject
    {
        public string Mutation;
        internal static Failure Bad(string code, string stage, string reason = null) { return new Failure { Code = code, Stage = stage, Reason = reason }; }
        internal static Failure From(Exception e, string stage)
        {
            string code;
            SocketException s = e as SocketException;
            if (s != null)
            {
                switch (s.SocketErrorCode)
                {
                    case SocketError.ConnectionRefused: case SocketError.AddressNotAvailable: code = "Unavailable"; break;
                    case SocketError.WouldBlock: code = "WouldBlock"; break;
                    case SocketError.MessageSize: code = "TooLarge"; break;
                    case SocketError.AccessDenied: code = "PermissionDenied"; break;
                    case SocketError.ProtocolType: case SocketError.InvalidArgument: code = "InvalidEndpoint"; break;
                    case SocketError.AddressFamilyNotSupported: case SocketError.ProtocolFamilyNotSupported:
                    case SocketError.ProtocolNotSupported: case SocketError.SocketNotSupported: case SocketError.OperationNotSupported: code = "UnsupportedPlatform"; break;
                    default: code = "IoError"; break;
                }
            }
            else if (e is PlatformNotSupportedException) code = "UnsupportedPlatform";
            else if (e is ObjectDisposedException) code = stage == "Send" ? "Closed" : "IoError";
            else if (e is ArgumentException && stage == "Send") code = "InvalidEndpoint";
            else return null;
            return new Failure { Code = code, Stage = stage, Type = e.GetType().FullName, Message = e.Message,
                Error = s == null ? (SocketError?)null : s.SocketErrorCode, Native = s == null ? (int?)null : s.NativeErrorCode };
        }
        private string PathReason(string p)
        {
            if (p == null) return "NullPath";
            if (p.Length == 0) return "EmptyPath";
            if (p[0] != '/') return "RelativePath";
            if (Mutation != "allow-nul" && p.IndexOf('\0') >= 0) return "EmbeddedNul";
            int bytes = 0;
            for (int i = 0; i < p.Length; i++)
            {
                int c = p[i], width;
                if (c >= 0xD800 && c <= 0xDBFF)
                {
                    if (++i == p.Length || p[i] < 0xDC00 || p[i] > 0xDFFF) return "InvalidUnicode";
                    width = 4;
                }
                else if (c >= 0xDC00 && c <= 0xDFFF) return "InvalidUnicode";
                else width = c < 128 ? 1 : c < 2048 ? 2 : 3;
                bytes = Math.Min(107, bytes + width);
            }
            return bytes > 106 && Mutation != "allow-long" ? "PathTooLong" : null;
        }
        public Opened Open(string path, Rig rig)
        {
            string reason = PathReason(path);
            if (reason != null) return new Opened { Failure = Bad(reason == "NullPath" ? "InvalidArgument" : "InvalidEndpoint", "ValidatePath", reason) };
            rig = rig ?? new Rig { Real = true };
            string stage = "CheckPlatform";
            bool acquired = false;
            try
            {
                if (!rig.IsLinux || rig.Architecture != Architecture.X64) return new Opened { Failure = Bad("UnsupportedPlatform", stage) };
                var ep = new ReferenceEndpoint(new UTF8Encoding(false,true).GetBytes(path));
                stage = "CreateSocket";
                rig.Create(AddressFamily.Unix, SocketType.Dgram, ProtocolType.Unspecified); acquired = true;
                stage = "SetNonblocking";
                if (Mutation != "leave-blocking") rig.Blocking = false;
                if (rig.Blocking && Mutation != "leave-blocking")
                {
                    var failed = new Opened { Failure = Bad("IoError", stage) };
                    acquired = false;
                    try { rig.Dispose(); } catch (Exception c) { failed.Cleanup = From(c, "Close"); if (failed.Cleanup == null) throw; }
                    acquired = false; return failed;
                }
                return new Opened { Succeeded = true, Transport = new ReferenceTransport(rig, ep, Mutation) };
            }
            catch (Exception e)
            {
                Failure f = From(e, stage), cleanup = null;
                if (acquired)
                {
                    // Clear ownership before attempting cleanup, including throwing cleanup.
                    acquired = false;
                    try { rig.Dispose(); } catch (Exception c) { cleanup = From(c, "Close"); if (f != null && cleanup == null) throw; }
                }
                if (f == null) throw;
                return new Opened { Failure = f, Cleanup = cleanup };
            }
        }
        sealed class ReferenceEndpoint : EndPoint
        {
            readonly byte[] path;
            public ReferenceEndpoint(byte[] p) { path = p; }
            public override AddressFamily AddressFamily { get { return AddressFamily.Unix; } }
            public override SocketAddress Serialize()
            {
                var a = new SocketAddress(AddressFamily.Unix, path.Length + 3);
                for (int i=0; i<path.Length; i++) a[i+2] = path[i];
                a[path.Length+2] = 0; return a;
            }
        }
        sealed class ReferenceTransport : ITransport
        {
            readonly Rig rig;
            readonly EndPoint endpoint;
            readonly string mutation;
            readonly object sync = new object();
            bool terminal;
            Closed closeResult;
            ExceptionDispatchInfo closeException;
            object retained;
            public ReferenceTransport(Rig r, EndPoint e, string m) { rig=r; endpoint=e; mutation=m; }
            private void Terminate()
            {
                if (terminal && mutation != "close-twice") return;
                terminal = true;
                try { rig.Dispose(); closeResult = new Closed(); closeResult.Identity=closeResult; }
                catch (Exception e)
                {
                    Failure f = From(e,"Close");
                    if(f!=null && (e is PlatformNotSupportedException || e is ObjectDisposedException))
                    {
                        if(mutation=="recognized-close-code")f.Code="Unavailable";
                        if(mutation=="recognized-close-stage")f.Stage="Send";
                    }
                    if (f == null) closeException = ExceptionDispatchInfo.Capture(e);
                    else { closeResult = new Closed { Failure = f }; closeResult.Identity=closeResult; }
                }
            }
            public Sent Send(byte[] bytes)
            {
                lock(sync)
                {
                    if (bytes == null) return new Sent { Failure = LocalFailure("InvalidArgument","ValidateMessage","NullMessage") };
                    if (terminal) return new Sent { Requested=bytes.Length, Failure=LocalFailure("Closed","Send") };
                    if(mutation=="retain-copy")retained=(byte[])bytes.Clone();
                    if(mutation=="retain-wrapped-copy")retained=new object[]{new System.Collections.Generic.List<object>{(byte[])bytes.Clone()}};
                    if (mutation == "empty-noop" && bytes.Length == 0) return new Sent { Accepted=true, Requested=0, Returned=0 };
                    int n;
                    try { n=rig.Send(bytes,SocketFlags.None,endpoint); }
                    catch (Exception e)
                    {
                        Failure f=From(e,"Send");
                        if (f == null || e is ObjectDisposedException || (mutation=="terminal-on-pnse" && e is PlatformNotSupportedException)) Terminate();
                        if (f == null) throw;
                        if (mutation == "retry-wouldblock" && f.Code == "WouldBlock") { try { rig.Send(bytes,SocketFlags.None,endpoint); } catch {} }
                        return new Sent { Requested=bytes.Length, Attempted=true, Failure=f };
                    }
                    bool accepted=n==bytes.Length || (mutation == "accept-short" && n>=0 && n<bytes.Length);
                    return new Sent { Accepted=accepted, Requested=bytes.Length, Attempted=true, Returned=n,
                        Failure=accepted ? null : Bad(n>=0 && n<bytes.Length ? "ShortSend" : "IoError","Send") };
                }
            }
            public Closed Close() { lock(sync) { Terminate(); if (closeException!=null) closeException.Throw(); return closeResult; } }
            Failure LocalFailure(string code,string stage,string reason=null)
            {
                var f=Bad(code,stage,reason);
                if((mutation=="null-message-evidence" && reason=="NullMessage") || (mutation=="clean-closed-evidence" && code=="Closed"))
                { f.Type="Invented.Exception";f.Message="invented";f.Error=SocketError.AccessDenied;f.Native=13; }
                return f;
            }
            public void Dispose() { Close(); }
        }
    }
}
