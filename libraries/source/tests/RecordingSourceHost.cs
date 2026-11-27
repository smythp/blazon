using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using Blazon.Source.Codec;
using Blazon.UnixDatagrams;

namespace Blazon.Source.Tests
{
    public sealed class RecordedCall
    {
        public EncodedJson Message { get; private set; }
        public SendResult SimulatedTransport { get; private set; }
        internal RecordedCall(byte[] bytes, SendResult result)
        { Message = EncodedJson.Create((byte[])bytes.Clone()); SimulatedTransport = result; }
    }

    // Test host with a scripted recording transport. All session policy belongs
    // to the production Session; this host only records attempts and injects refusal.
    public sealed class RecordingSourceHost : IBlazonSenderOpener, IBlazonSenderTransport
    {
        public SourceSession Session { get; private set; }
        private readonly List<RecordedCall> calls = new List<RecordedCall>();
        public ReadOnlyCollection<RecordedCall> Calls { get { return calls.AsReadOnly(); } }
        private FailureCode? refusal;
        public RecordingSourceHost(string runId, string source, string build, string[] replayOrder)
        {
            Session = new SourceSession(runId, source, build, new BlazonSender("/test-only", null, this), replayOrder);
        }
        public void RefuseNextRecording(FailureCode code) { refusal = code; }
        BlazonSenderOpening IBlazonSenderOpener.Open(string path) { return new BlazonSenderOpening(this, null, null); }
        SendResult IBlazonSenderTransport.Send(byte[] bytes)
        {
            var result = new SendResult(refusal.HasValue ? SendStatus.Refused : SendStatus.Accepted,
                bytes.Length, false, null, refusal.HasValue ? new TransportFailure(refusal.Value, FailureStage.Send, null, null) : null);
            refusal = null;
            calls.Add(new RecordedCall(bytes, result));
            return result;
        }
        CloseResult IBlazonSenderTransport.Close() { return new CloseResult(null); }
        void IBlazonSenderTransport.Dispose() { }
    }
}
