// Test-owned vocabulary. Shadow does not reference the primary assembly/types.
using System;
using System.Collections.Generic;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Runtime.ExceptionServices;
using System.Threading;
namespace SenderSpec
{
    sealed class Failure
    {
        public string Code, Stage, Reason, Type, Message;
        public SocketError? Error;
        public int? Native;
    }
    sealed class Sent { public object Identity; public bool Accepted, Attempted; public int? Requested, Returned; public Failure Failure; }
    sealed class Closed { public Failure Failure; public object Identity; }
    sealed class Opened { public ITransport Transport; public Failure Failure, Cleanup; public bool Succeeded; }
    interface ITransport : IDisposable { Sent Send(byte[] bytes); Closed Close(); }
    interface ISubject { Opened Open(string path, Rig rig); }
    sealed class MarkerException : Exception { public MarkerException(string name) : base(name) {} }
    sealed class AssertFailure : Exception { public AssertFailure(string message) : base(message) {} }
    static class Check
    {
        public static void That(bool condition, string id) { if (!condition) throw new AssertFailure(id); }
        public static void Equal<T>(T actual, T expected, string id) { That(EqualityComparer<T>.Default.Equals(actual, expected), id + " expected=" + expected + " actual=" + actual); }
        public static Exception Throws(Action action, Exception same, string id)
        {
            Exception caught = null; try { action(); } catch (Exception ex) { caught = ex; }
            if (Program.IsPrimaryAbsent(caught)) ExceptionDispatchInfo.Capture(caught).Throw();
            That(caught != null, id + ":missing-throw"); That(Object.ReferenceEquals(caught, same), id + ":exception-identity"); return caught;
        }
        public static void Bytes(byte[] actual, byte[] expected, string id)
        {
            Equal(actual.Length, expected.Length, id + ":length");
            for (int i = 0; i < actual.Length; i++) Equal(actual[i], expected[i], id + ":byte-" + i);
        }
        public static void Failure(Failure f, string code, string stage, string reason = null)
        {
            That(f != null, "failure-present"); Equal(f.Code, code, "failure-code"); Equal(f.Stage, stage, "failure-stage"); Equal(f.Reason, reason, "argument-reason");
        }
    }
    // Script controls only the host. It does not classify, terminalize, retry or validate.
    sealed class Rig
    {
        public bool Linux = true, StickyBlocking, Real;
        public Architecture Arch = Architecture.X64;
        public Exception PlatformError, CreateError, SetError, GetError, SendError, DisposeError;
        public int? Return;
        public int Creates, Sets, Gets, Sends, Disposals, Queries, Active, MaxActive;
        public EndPoint Endpoint;
        public SocketFlags Flags;
        public WeakReference Borrowed;
        public byte[] SeenCopy;
        public ManualResetEvent SendEntered, SendRelease, CloseEntered, CloseRelease;
        public readonly List<string> Log = new List<string>();
        private Socket socket;
        private bool blocking = true;
        public bool IsLinux { get { Queries++; Log.Add("platform-linux"); if (PlatformError != null) throw PlatformError; return Real ? RuntimeInformation.IsOSPlatform(OSPlatform.Linux) : Linux; } }
        public Architecture Architecture { get { Queries++; Log.Add("platform-arch"); if (PlatformError != null) throw PlatformError; return Real ? RuntimeInformation.ProcessArchitecture : Arch; } }
        public void Create(AddressFamily family, SocketType type, ProtocolType protocol)
        {
            Creates++; Log.Add("create"); Check.Equal(family, AddressFamily.Unix, "create-family"); Check.Equal(type, SocketType.Dgram, "create-type"); Check.Equal(protocol, ProtocolType.Unspecified, "create-protocol");
            if (CreateError != null) throw CreateError; if (Real) socket = new Socket(family, type, protocol);
        }
        public bool Blocking
        {
            get { Gets++; Log.Add("get-blocking"); if (GetError != null) throw GetError; return Real ? socket.Blocking : blocking; }
            set { Sets++; Log.Add("set-blocking:" + value); Check.That(!value, "set-nonblocking"); if (SetError != null) throw SetError; if (Real) socket.Blocking = value; if (!StickyBlocking) blocking = value; }
        }
        private void Enter() { int n = Interlocked.Increment(ref Active), previous; do { previous = MaxActive; if (n <= previous) break; } while (Interlocked.CompareExchange(ref MaxActive, n, previous) != previous); }
        public int Send(byte[] bytes, SocketFlags flags, EndPoint ep)
        {
            Enter(); try
            {
                Interlocked.Increment(ref Sends); lock(Log) Log.Add("send"); Endpoint = ep; Flags = flags; Borrowed = new WeakReference(bytes); SeenCopy = (byte[])bytes.Clone();
                if (SendEntered != null) { SendEntered.Set(); Check.That(SendRelease.WaitOne(3000), "barrier-send-timeout"); }
                if (SendError != null) throw SendError;
                return Real ? socket.SendTo(bytes, flags, ep) : Return ?? bytes.Length;
            } finally { Interlocked.Decrement(ref Active); }
        }
        public void Dispose()
        {
            Enter(); try
            {
                Interlocked.Increment(ref Disposals); lock(Log) Log.Add("dispose");
                if (CloseEntered != null) { CloseEntered.Set(); Check.That(CloseRelease.WaitOne(3000), "barrier-close-timeout"); }
                if (Real) socket.Dispose(); if (DisposeError != null) throw DisposeError;
            } finally { Interlocked.Decrement(ref Active); }
        }
    }
}
