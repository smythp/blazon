using System;
using System.Net;
using System.Net.Sockets;
using System.Runtime.CompilerServices;
using System.Runtime.ExceptionServices;
using System.Runtime.InteropServices;
using System.Text;

[assembly: InternalsVisibleTo("SenderContractTests")]

namespace Blazon.UnixDatagrams
{
    public enum SendStatus { Accepted, Refused }
    public enum FailureCode { InvalidArgument, InvalidEndpoint, UnsupportedPlatform, Unavailable, WouldBlock, TooLarge, PermissionDenied, Closed, ShortSend, IoError }
    public enum FailureStage { ValidatePath, CheckPlatform, CreateSocket, SetNonblocking, ValidateMessage, Send, Close }
    public enum ArgumentReason { NullPath, EmptyPath, RelativePath, EmbeddedNul, InvalidUnicode, PathTooLong, NullMessage }

    public sealed class PlatformEvidence
    {
        public string ExceptionType { get; private set; }
        public SocketError? SocketError { get; private set; }
        public int? ReportedNativeCode { get; private set; }
        public string Message { get; private set; }

        internal PlatformEvidence(string type, SocketError? error, int? native, string message)
        {
            ExceptionType = type;
            SocketError = error;
            ReportedNativeCode = native;
            Message = message;
        }
    }

    public sealed class TransportFailure
    {
        public FailureCode Code { get; private set; }
        public FailureStage Stage { get; private set; }
        public ArgumentReason? ArgumentReason { get; private set; }
        public PlatformEvidence PlatformEvidence { get; private set; }

        internal TransportFailure(FailureCode code, FailureStage stage, ArgumentReason? reason, PlatformEvidence evidence)
        {
            Code = code;
            Stage = stage;
            ArgumentReason = reason;
            PlatformEvidence = evidence;
        }
    }

    public sealed class TransportOpenResult
    {
        public UnixDatagramTransport Transport { get; private set; }
        public TransportFailure Failure { get; private set; }
        public TransportFailure CleanupFailure { get; private set; }
        public bool Succeeded { get { return Transport != null; } }

        internal TransportOpenResult(UnixDatagramTransport transport, TransportFailure failure, TransportFailure cleanup)
        {
            Transport = transport;
            Failure = failure;
            CleanupFailure = cleanup;
        }
    }

    public sealed class SendResult
    {
        public SendStatus Status { get; private set; }
        public int? RequestedBytes { get; private set; }
        public bool SendAttempted { get; private set; }
        public int? ReturnedBytes { get; private set; }
        public TransportFailure Failure { get; private set; }

        internal SendResult(SendStatus status, int? requested, bool attempted, int? returned, TransportFailure failure)
        {
            Status = status;
            RequestedBytes = requested;
            SendAttempted = attempted;
            ReturnedBytes = returned;
            Failure = failure;
        }
    }

    public sealed class CloseResult
    {
        public TransportFailure Failure { get; private set; }

        internal CloseResult(TransportFailure failure)
        {
            Failure = failure;
        }
    }

    // Internal observation/injection boundary. No test callback is public API.
    internal interface IPlatformQuery
    {
        bool IsLinux { get; }
        Architecture ProcessArchitecture { get; }
    }

    internal interface ISocketFactory
    {
        ISocketHandle Create(AddressFamily family, SocketType type, ProtocolType protocol);
    }

    internal interface ISocketHandle : IDisposable
    {
        bool Blocking { get; set; }
        int SendTo(byte[] bytes, SocketFlags flags, EndPoint endpoint);
    }

    public sealed class UnixDatagramTransport : IDisposable
    {
        const int MaximumPathBytes = 106;
        const int OverlongPathBytes = MaximumPathBytes + 1;

        sealed class RuntimePlatformQuery : IPlatformQuery
        {
            internal static readonly RuntimePlatformQuery Instance = new RuntimePlatformQuery();
            RuntimePlatformQuery() { }

            public bool IsLinux { get { return RuntimeInformation.IsOSPlatform(OSPlatform.Create("LINUX")); } }
            public Architecture ProcessArchitecture { get { return RuntimeInformation.ProcessArchitecture; } }
        }

        sealed class RuntimeSocketFactory : ISocketFactory
        {
            internal static readonly RuntimeSocketFactory Instance = new RuntimeSocketFactory();
            RuntimeSocketFactory() { }

            public ISocketHandle Create(AddressFamily family, SocketType type, ProtocolType protocol)
            {
                return new RuntimeSocketHandle(new Socket(family, type, protocol));
            }
        }

        sealed class RuntimeSocketHandle : ISocketHandle
        {
            readonly Socket socket;

            internal RuntimeSocketHandle(Socket socket)
            {
                this.socket = socket;
            }

            public bool Blocking
            {
                get { return socket.Blocking; }
                set { socket.Blocking = value; }
            }

            public int SendTo(byte[] bytes, SocketFlags flags, EndPoint endpoint)
            {
                return socket.SendTo(bytes, flags, endpoint);
            }

            public void Dispose()
            {
                socket.Dispose();
            }
        }

        sealed class UnixPathEndPoint : EndPoint
        {
            readonly byte[] pathBytes;

            internal UnixPathEndPoint(byte[] pathBytes)
            {
                this.pathBytes = pathBytes;
            }

            public override AddressFamily AddressFamily { get { return AddressFamily.Unix; } }

            public override SocketAddress Serialize()
            {
                var address = new SocketAddress(AddressFamily.Unix, 2 + pathBytes.Length + 1);
                for (int i = 0; i < pathBytes.Length; i++)
                    address[2 + i] = pathBytes[i];
                address[address.Size - 1] = 0;
                return address;
            }
        }

        readonly object ownership = new object();
        readonly EndPoint destination;
        ISocketHandle socket;
        bool closed;
        CloseResult closeResult;
        ExceptionDispatchInfo closeException;

        private UnixDatagramTransport() { }

        UnixDatagramTransport(ISocketHandle socket, EndPoint destination)
        {
            this.socket = socket;
            this.destination = destination;
        }

        public static TransportOpenResult Open(string destinationPath)
        {
            return Open(destinationPath, RuntimePlatformQuery.Instance, RuntimeSocketFactory.Instance);
        }

        internal static TransportOpenResult Open(string destinationPath, IPlatformQuery platform, ISocketFactory factory)
        {
            TransportFailure validationFailure;
            byte[] pathBytes = ValidatePath(destinationPath, out validationFailure);
            if (validationFailure != null)
                return FailedOpen(validationFailure, null);
            var endpoint = new UnixPathEndPoint(pathBytes);

            bool isLinux;
            Architecture architecture;
            try
            {
                isLinux = platform.IsLinux;
                architecture = platform.ProcessArchitecture;
            }
            catch (Exception error)
            {
                TransportFailure failure = MapException(error, FailureStage.CheckPlatform, false);
                if (failure != null)
                    return FailedOpen(failure, null);
                throw;
            }

            if (!isLinux || architecture != Architecture.X64)
                return FailedOpen(Failure(FailureCode.UnsupportedPlatform, FailureStage.CheckPlatform), null);

            ISocketHandle owned;
            try
            {
                owned = factory.Create(AddressFamily.Unix, SocketType.Dgram, ProtocolType.Unspecified);
            }
            catch (Exception error)
            {
                TransportFailure failure = MapException(error, FailureStage.CreateSocket, false);
                if (failure != null)
                    return FailedOpen(failure, null);
                throw;
            }

            bool remainsBlocking;
            try
            {
                owned.Blocking = false;
                remainsBlocking = owned.Blocking;
            }
            catch (Exception primary)
            {
                TransportFailure failure = MapException(primary, FailureStage.SetNonblocking, false);
                if (failure != null)
                    return FinishHandledOpenFailure(owned, failure);

                try
                {
                    owned.Dispose();
                }
                catch (Exception)
                {
                    // An unexpected setup exception is primary. Cleanup is still
                    // attempted once, but cannot replace it.
                }
                throw;
            }

            if (remainsBlocking)
                return FinishHandledOpenFailure(
                    owned,
                    Failure(FailureCode.IoError, FailureStage.SetNonblocking));

            return new TransportOpenResult(new UnixDatagramTransport(owned, endpoint), null, null);
        }

        public SendResult Send(byte[] message)
        {
            if (message == null)
            {
                return Refused(
                    null,
                    false,
                    null,
                    new TransportFailure(
                        FailureCode.InvalidArgument,
                        FailureStage.ValidateMessage,
                        ArgumentReason.NullMessage,
                        null));
            }

            lock (ownership)
            {
                if (closed)
                    return Refused(message.Length, false, null, Failure(FailureCode.Closed, FailureStage.Send));

                try
                {
                    int returned = socket.SendTo(message, SocketFlags.None, destination);
                    if (returned == message.Length)
                        return new SendResult(SendStatus.Accepted, message.Length, true, returned, null);
                    if (returned >= 0 && returned < message.Length)
                        return Refused(message.Length, true, returned, Failure(FailureCode.ShortSend, FailureStage.Send));
                    return Refused(message.Length, true, returned, Failure(FailureCode.IoError, FailureStage.Send));
                }
                catch (Exception primary)
                {
                    bool terminal = primary is ObjectDisposedException;
                    TransportFailure failure = MapException(primary, FailureStage.Send, true);
                    if (failure != null)
                    {
                        if (terminal)
                            TerminalizeInsideOwnership();
                        return Refused(message.Length, true, null, failure);
                    }

                    TerminalizeInsideOwnership();
                    throw;
                }
            }
        }

        public CloseResult Close()
        {
            lock (ownership)
            {
                if (!closed)
                    TerminalizeInsideOwnership();

                if (closeException != null)
                    closeException.Throw();
                return closeResult;
            }
        }

        public void Dispose()
        {
            Close();
        }

        static byte[] ValidatePath(string path, out TransportFailure failure)
        {
            if (path == null)
            {
                failure = ValidationFailure(FailureCode.InvalidArgument, ArgumentReason.NullPath);
                return null;
            }
            if (path.Length == 0)
            {
                failure = ValidationFailure(FailureCode.InvalidEndpoint, ArgumentReason.EmptyPath);
                return null;
            }
            if (path[0] != '/')
            {
                failure = ValidationFailure(FailureCode.InvalidEndpoint, ArgumentReason.RelativePath);
                return null;
            }
            if (path.IndexOf('\0') >= 0)
            {
                failure = ValidationFailure(FailureCode.InvalidEndpoint, ArgumentReason.EmbeddedNul);
                return null;
            }

            int byteCount = 0;
            for (int i = 0; i < path.Length; i++)
            {
                char current = path[i];
                int width;
                if (current <= 0x7f)
                    width = 1;
                else if (current <= 0x7ff)
                    width = 2;
                else if (Char.IsHighSurrogate(current))
                {
                    if (i + 1 >= path.Length || !Char.IsLowSurrogate(path[i + 1]))
                    {
                        failure = ValidationFailure(FailureCode.InvalidEndpoint, ArgumentReason.InvalidUnicode);
                        return null;
                    }
                    i++;
                    width = 4;
                }
                else if (Char.IsLowSurrogate(current))
                {
                    failure = ValidationFailure(FailureCode.InvalidEndpoint, ArgumentReason.InvalidUnicode);
                    return null;
                }
                else
                    width = 3;

                if (byteCount < OverlongPathBytes)
                {
                    byteCount += width;
                    if (byteCount > OverlongPathBytes)
                        byteCount = OverlongPathBytes;
                }
            }

            if (byteCount > MaximumPathBytes)
            {
                failure = ValidationFailure(FailureCode.InvalidEndpoint, ArgumentReason.PathTooLong);
                return null;
            }

            failure = null;
            return new UTF8Encoding(false, true).GetBytes(path);
        }

        static TransportOpenResult FinishHandledOpenFailure(ISocketHandle owned, TransportFailure primary)
        {
            try
            {
                owned.Dispose();
                return FailedOpen(primary, null);
            }
            catch (Exception cleanup)
            {
                TransportFailure cleanupFailure = MapException(cleanup, FailureStage.Close, false);
                if (cleanupFailure != null)
                    return FailedOpen(primary, cleanupFailure);
                throw;
            }
        }

        void TerminalizeInsideOwnership()
        {
            if (closed)
                return;

            closed = true;
            ISocketHandle owned = socket;
            socket = null;
            try
            {
                owned.Dispose();
                closeResult = new CloseResult(null);
            }
            catch (Exception error)
            {
                TransportFailure failure = MapException(error, FailureStage.Close, false);
                if (failure != null)
                    closeResult = new CloseResult(failure);
                else
                    closeException = ExceptionDispatchInfo.Capture(error);
            }
        }

        static TransportFailure MapException(Exception error, FailureStage stage, bool mapSendArgument)
        {
            var socketError = error as SocketException;
            if (socketError != null)
                return Failure(MapSocketError(socketError.SocketErrorCode), stage, Evidence(error));
            if (error is PlatformNotSupportedException)
                return Failure(FailureCode.UnsupportedPlatform, stage, Evidence(error));
            if (error is ObjectDisposedException)
                return Failure(stage == FailureStage.Send ? FailureCode.Closed : FailureCode.IoError, stage, Evidence(error));
            if (mapSendArgument && error is ArgumentException)
                return Failure(FailureCode.InvalidEndpoint, stage, Evidence(error));
            return null;
        }

        static FailureCode MapSocketError(SocketError error)
        {
            switch (error)
            {
                case SocketError.ConnectionRefused:
                case SocketError.AddressNotAvailable:
                    return FailureCode.Unavailable;
                case SocketError.WouldBlock:
                    return FailureCode.WouldBlock;
                case SocketError.MessageSize:
                    return FailureCode.TooLarge;
                case SocketError.AccessDenied:
                    return FailureCode.PermissionDenied;
                case SocketError.ProtocolType:
                case SocketError.InvalidArgument:
                    return FailureCode.InvalidEndpoint;
                case SocketError.AddressFamilyNotSupported:
                case SocketError.ProtocolFamilyNotSupported:
                case SocketError.ProtocolNotSupported:
                case SocketError.SocketNotSupported:
                case SocketError.OperationNotSupported:
                    return FailureCode.UnsupportedPlatform;
                default:
                    return FailureCode.IoError;
            }
        }

        static PlatformEvidence Evidence(Exception error)
        {
            var socketError = error as SocketException;
            return new PlatformEvidence(
                error.GetType().FullName,
                socketError == null ? (SocketError?)null : socketError.SocketErrorCode,
                socketError == null ? (int?)null : socketError.ErrorCode,
                error.Message);
        }

        static TransportFailure ValidationFailure(FailureCode code, ArgumentReason reason)
        {
            return new TransportFailure(code, FailureStage.ValidatePath, reason, null);
        }

        static TransportFailure Failure(FailureCode code, FailureStage stage)
        {
            return new TransportFailure(code, stage, null, null);
        }

        static TransportFailure Failure(FailureCode code, FailureStage stage, PlatformEvidence evidence)
        {
            return new TransportFailure(code, stage, null, evidence);
        }

        static TransportOpenResult FailedOpen(TransportFailure failure, TransportFailure cleanup)
        {
            return new TransportOpenResult(null, failure, cleanup);
        }

        static SendResult Refused(int? requested, bool attempted, int? returned, TransportFailure failure)
        {
            return new SendResult(SendStatus.Refused, requested, attempted, returned, failure);
        }

        // The copied API controls use this marker to detect a missing
        // implementation. Production operations never call it.
        private static NotImplementedException Missing()
        {
            return new NotImplementedException("PHASE3_PRIMARY_ABSENT: UnixDatagramTransport");
        }
    }
}
