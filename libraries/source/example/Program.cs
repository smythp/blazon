using System;
using Blazon;
using Blazon.Source;

// A tiny game-free observation adapter. The runner supplies a private socket
// and drives events over stdin; only SourceSession owns wire/session policy.
internal static class Program
{
    private static int Main(string[] args)
    {
        if (args.Length != 1) { Console.Error.WriteLine("Usage: SourceExample PRIVATE_SOCKET"); return 2; }
        var session = new SourceSession("example:run", "Example", "1",
            new BlazonSender(args[0], null), new[] { "body", "focus" });
        var subject = new Subject("example/game", "game", session.RunLifetime,
            Value.Text("Example"), "game identity", new Provenance("Start"));
        Lifetime popup = null;
        Console.WriteLine("ready");
        string command;
        while ((command = Console.ReadLine()) != null)
        {
            PublicationResult result;
            switch (command)
            {
                case "open":
                    var allocation = session.BeginLifetime("popup_instance", "example/popup");
                    if (allocation.Status == AllocationStatus.Refused) { Console.WriteLine(allocation.Reason); continue; }
                    popup = allocation.Lifetime;
                    result = popup.Replace(popup.Snapshot("body", "example.body", subject, new Provenance("Popup.Open"), f =>
                    {
                        f.Text("title", "Routes", "Popup.Title");
                        f.Text("body", "The northern road is open.", "Popup.Body");
                    }), "body");
                    break;
                case "replace":
                case "kind":
                    // Same collection identity; omission of title is complete and explicit.
                    result = popup.Replace(popup.Snapshot("body", command == "kind" ? "example.alternate" : "example.body",
                        subject, new Provenance("Popup.Refresh"), f =>
                        f.Text("body", command == "kind" ? "The southern road is open." : "The northern road is closed.", "Popup.Body")), "body");
                    break;
                case "focus":
                    result = popup.Replace(popup.Snapshot("focus", "example.focus", subject, new Provenance("Popup.Focus"), f =>
                    {
                        f.Text("label", "South", "Popup.SelectedLabel");
                        f.Integer("index", 1, "1", "Popup.SelectedIndex");
                    }), "focus");
                    break;
                case "end": result = popup.End(); break;
                case "read":
                case "stop":
                    var input = session.SendInput(command == "read" ? "read_collection" : "stop");
                    input.Recovery.Notify(Console.Error.WriteLine); input.Input.Notify(Console.Error.WriteLine);
                    Console.WriteLine(input.Recovery.Status + "/" + input.Input.Status); continue;
                case "close":
                    var closed = session.Close(); closed.Sender.Notify(Console.Error.WriteLine);
                    Console.WriteLine("closed:" + closed.UnsentEnds.Count); return 0;
                default: Console.WriteLine("unknown command"); continue;
            }
            result.Notify(Console.Error.WriteLine);
            Console.WriteLine(result.Status);
        }
        session.Close();
        return 0;
    }
}
