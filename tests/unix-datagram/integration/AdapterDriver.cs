// Drives the real Qud sender adapter (tools/qud/mod/blazon/BlazonSender.cs)
// over the real library (libraries/unix-datagram/Contract.cs, compiled here
// through the mod's UnixDatagrams.cs symlink) for adapter_contract.py.
//
// Only the host boundary the library's own specification scripts is scripted
// here: IPlatformQuery, ISocketFactory and ISocketHandle, internal to this
// single assembly. The library's result mapping and the adapter's policy both
// execute unchanged. The adapter's public Close/Dispose calls are counted at
// the adapter's own opener/transport seam. Line protocol on stdin/stdout,
// base64 for free text; see adapter_driver.py.
using System;
using System.Collections.Generic;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using Blazon;
using Blazon.UnixDatagrams;

namespace AdapterContract
{
    sealed class TransportScript
    {
        public int Id;
        public readonly Queue<string> Sends = new Queue<string>();
        public string CloseFault = "none";
        public readonly List<byte[]> Sent = new List<byte[]>();
        public int CloseCalls;
        public int DisposeCalls;
        public int HandleDisposals;
    }

    sealed class Driver
    {
        readonly List<string> extra = new List<string>();
        readonly List<string> warnings = new List<string>();
        readonly List<string> opens = new List<string>();
        readonly Queue<string[]> openScript = new Queue<string[]>();
        readonly Dictionary<int, TransportScript> transports = new Dictionary<int, TransportScript>();
        readonly List<int> order = new List<int>();
        string path;
        BlazonSender sender;

        static string Decode(string base64)
        {
            return Encoding.UTF8.GetString(Convert.FromBase64String(base64));
        }

        static byte[] DecodeBytes(string base64)
        {
            return Convert.FromBase64String(base64);
        }

        static string Encode(string text)
        {
            return Convert.ToBase64String(Encoding.UTF8.GetBytes(text));
        }

        sealed class Platform : IPlatformQuery
        {
            readonly bool linux;
            readonly Exception error;

            public Platform(bool linux, Exception error)
            {
                this.linux = linux;
                this.error = error;
            }

            public bool IsLinux
            {
                get
                {
                    if (error != null)
                        throw error;
                    return linux;
                }
            }

            public Architecture ProcessArchitecture { get { return Architecture.X64; } }
        }

        sealed class Factory : ISocketFactory
        {
            readonly Driver driver;
            readonly TransportScript script;
            readonly Exception createError;

            public Factory(Driver driver, TransportScript script, Exception createError)
            {
                this.driver = driver;
                this.script = script;
                this.createError = createError;
            }

            public ISocketHandle Create(AddressFamily family, SocketType type, ProtocolType protocol)
            {
                if (createError != null)
                    throw createError;
                return new Handle(driver, script);
            }
        }

        sealed class Handle : ISocketHandle
        {
            readonly Driver driver;
            readonly TransportScript script;
            bool blocking = true;

            public Handle(Driver driver, TransportScript script)
            {
                this.driver = driver;
                this.script = script;
            }

            public bool Blocking
            {
                get { return blocking; }
                set { blocking = value; }
            }

            public int SendTo(byte[] bytes, SocketFlags flags, EndPoint endpoint)
            {
                if (script.Sends.Count == 0)
                {
                    driver.extra.Add("send");
                    throw new InvalidOperationException("unexpected-extra-send-or-retry");
                }
                string outcome = script.Sends.Dequeue();
                switch (outcome)
                {
                    case "Accepted": return bytes.Length;
                    case "ShortSend": return bytes.Length - 1;
                    case "Closed": throw new ObjectDisposedException("owned socket");
                    case "Unavailable": throw new SocketException((int)SocketError.ConnectionRefused);
                    case "WouldBlock": throw new SocketException((int)SocketError.WouldBlock);
                    case "TooLarge": throw new SocketException((int)SocketError.MessageSize);
                    case "PermissionDenied": throw new SocketException((int)SocketError.AccessDenied);
                    case "InvalidEndpoint": throw new SocketException((int)SocketError.InvalidArgument);
                    case "IoError": throw new SocketException((int)SocketError.SocketError);
                }
                if (outcome.StartsWith("exception:", StringComparison.Ordinal))
                    throw new InvalidOperationException(Decode(outcome.Substring("exception:".Length)));
                throw new InvalidOperationException("unknown scripted send outcome " + outcome);
            }

            public void Dispose()
            {
                script.HandleDisposals++;
                if (script.CloseFault == "IoError")
                    throw new ObjectDisposedException("owned socket");
                if (script.CloseFault.StartsWith("exception:", StringComparison.Ordinal))
                    throw new InvalidOperationException(Decode(script.CloseFault.Substring("exception:".Length)));
            }
        }

        sealed class CountingTransport : IBlazonSenderTransport
        {
            readonly IBlazonSenderTransport inner;
            readonly TransportScript script;

            public CountingTransport(IBlazonSenderTransport inner, TransportScript script)
            {
                this.inner = inner;
                this.script = script;
            }

            public SendResult Send(byte[] message)
            {
                script.Sent.Add((byte[])message.Clone());
                return inner.Send(message);
            }

            public CloseResult Close()
            {
                script.CloseCalls++;
                return inner.Close();
            }

            public void Dispose()
            {
                script.DisposeCalls++;
                inner.Dispose();
            }
        }

        sealed class CountingOpener : IBlazonSenderOpener
        {
            readonly Driver driver;

            public CountingOpener(Driver driver)
            {
                this.driver = driver;
            }

            public BlazonSenderOpening Open(string path)
            {
                driver.opens.Add(path);
                if (driver.openScript.Count == 0)
                {
                    driver.extra.Add("open");
                    throw new InvalidOperationException("unexpected-extra-open");
                }
                string[] tokens = driver.openScript.Dequeue();
                string kind = tokens[1];
                TransportScript script = null;
                Platform platform = new Platform(true, null);
                Exception createError = null;
                if (kind == "transport")
                {
                    script = driver.transports[int.Parse(tokens[2])];
                }
                else if (kind == "refusal")
                {
                    switch (tokens[2])
                    {
                        case "UnsupportedPlatform": platform = new Platform(false, null); break;
                        case "Unavailable": createError = new SocketException((int)SocketError.ConnectionRefused); break;
                        case "PermissionDenied": createError = new SocketException((int)SocketError.AccessDenied); break;
                        default: throw new InvalidOperationException("unknown scripted open refusal " + tokens[2]);
                    }
                }
                else if (kind == "exception")
                {
                    string message = Decode(tokens[2]);
                    if (message == "RuntimeInformation.TypeInitializationException")
                        platform = new Platform(true, new TypeInitializationException(
                            "System.Runtime.InteropServices.RuntimeInformation",
                            new InvalidOperationException(message)));
                    else
                        createError = new InvalidOperationException(message);
                }
                else
                {
                    throw new InvalidOperationException("unknown scripted open kind " + kind);
                }
                Factory factory = new Factory(driver, script, createError);
                // The production opener with the library's injection overload:
                // its own wrapping and the real library's Open both execute.
                LibraryOpener production = new LibraryOpener(
                    p => UnixDatagramTransport.Open(p, platform, factory));
                BlazonSenderOpening opening = production.Open(path);
                if (opening.Transport == null)
                    return opening;
                if (script == null)
                    throw new InvalidOperationException("library opened a transport for a scripted refusal");
                return new BlazonSenderOpening(new CountingTransport(opening.Transport, script), null, null);
            }
        }

        void ReadScript()
        {
            string line;
            while ((line = Console.In.ReadLine()) != null)
            {
                if (line == "BEGIN")
                    return;
                string[] tokens = line.Split(' ');
                switch (tokens[0])
                {
                    case "PATH":
                        path = tokens[1] == "-" ? null : Decode(tokens[1]);
                        break;
                    case "OPEN":
                        openScript.Enqueue(tokens);
                        if (tokens[1] == "transport")
                        {
                            int id = int.Parse(tokens[2]);
                            transports[id] = new TransportScript { Id = id };
                            order.Add(id);
                        }
                        break;
                    case "SEND":
                        transports[int.Parse(tokens[1])].Sends.Enqueue(tokens[2]);
                        break;
                    case "CLOSE":
                        transports[int.Parse(tokens[1])].CloseFault = tokens[2];
                        break;
                    default:
                        throw new InvalidOperationException("unknown script line " + line);
                }
            }
            throw new InvalidOperationException("script ended without BEGIN");
        }

        void Respond(string result, string error)
        {
            var output = Console.Out;
            if (error != null)
                output.WriteLine("ERROR " + Encode(error));
            output.WriteLine("RESULT " + result);
            output.WriteLine("COMMITTED " + sender.Committed);
            output.WriteLine("WARNED " + (sender.Warned ? "true" : "false"));
            output.WriteLine("CLOSED " + (sender.Closed ? "true" : "false"));
            foreach (string warning in warnings)
                output.WriteLine("WARNING " + Encode(warning));
            warnings.Clear();
            foreach (string opened in opens)
                output.WriteLine("OPENED " + Encode(opened));
            foreach (int id in order)
            {
                TransportScript script = transports[id];
                output.WriteLine("TRANSPORT " + id + " " + script.CloseCalls + " " + script.DisposeCalls + " " + script.HandleDisposals);
                foreach (byte[] sent in script.Sent)
                    output.WriteLine("SENT " + id + " " + Convert.ToBase64String(sent));
            }
            foreach (string kind in extra)
                output.WriteLine("EXTRA " + kind);
            extra.Clear();
            output.WriteLine("END");
            output.Flush();
        }

        int Run()
        {
            ReadScript();
            sender = new BlazonSender(path, warnings.Add, new CountingOpener(this));
            string line;
            while ((line = Console.In.ReadLine()) != null)
            {
                string[] tokens = line.Split(' ');
                string result = "none";
                string error = null;
                try
                {
                    switch (tokens[0])
                    {
                        case "PUBLISH": result = sender.Publish(Decode(tokens[1])) ? "true" : "false"; break;
                        case "PUBLISH_BYTES": result = sender.PublishBytes(DecodeBytes(tokens[1])) ? "true" : "false"; break;
                        case "REFUSE_ENCODING": result = sender.ReportEncodingRefusal(Decode(tokens[1])) ? "true" : "false"; break;
                        case "CLOSE": result = sender.Close() ? "true" : "false"; break;
                        case "DISPOSE": result = sender.Dispose() ? "true" : "false"; break;
                        case "QUIT": return 0;
                        default: throw new InvalidOperationException("unknown command " + line);
                    }
                }
                catch (Exception escaped)
                {
                    // Containment failure: the adapter let an exception out.
                    error = escaped.GetType().FullName + ": " + escaped.Message;
                }
                Respond(result, error);
            }
            return 0;
        }

        static int Main()
        {
            return new Driver().Run();
        }
    }
}
