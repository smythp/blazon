using System;
using System.Text;
using Blazon.UnixDatagrams;

namespace Blazon.Source.Tests
{
    // Scripted test trace. The runnable production example is ../example/Program.cs.
    public static class RecordingScenario
    {
        public static int Main(string[] args)
        {
            Console.WriteLine("TEST-ONLY TRANSPORT: production SourceSession, simulated transport outcomes. No socket, game, Reader or speech.");
            if (args.Length == 1 && args[0] == "--test") { int result = AuthoringTests.Run(); SessionTests.Run(); return result; }
            bool showMessages = args.Length == 1 && args[0] == "--messages";
            if (args.Length != 0 && !showMessages)
            {
                Console.Error.WriteLine("Usage: Blazon.Source.Tests [--test | --messages]");
                return 2;
            }
            try
            {
                var recording = new RecordingSourceHost(
                    runId: "demo/run-1", source: "DemoGame", build: "prototype-1",
                    replayOrder: new[] { "popup.body", "popup.focus", "generation" });
                SourceSession session = recording.Session;
                var game = new Subject(id: "demo/game", kind: "game", lifetime: session.RunLifetime,
                    value: Value.Text("DemoGame"), origin: "game identity",
                    provenance: new Provenance(hook: "Mod.Start"));

                // Existing allocation point: bind the supplied ID, consume no number, send nothing.
                var supplied = session.BindLifetime(kind: "popup_instance", id: "demo/existing-popup/41");
                Console.WriteLine("Bound supplied lifetime: " + supplied.Id);
                // New-game convenience: consumes one local number, independently of publication.
                var allocation = session.BeginLifetime(kind: "popup_instance", prefix: "demo/popup");
                if (allocation.Status == AllocationStatus.Refused)
                {
                    Console.WriteLine("Allocation refused: " + allocation.Reason);
                    return 1;
                }
                var popup = allocation.Lifetime;
                Console.WriteLine("Allocated lifetime: " + popup.Id);

                var body = popup.Snapshot(key: "body", kind: "demo.popup.body", subject: game,
                    provenance: new Provenance(hook: "Popup.Show"),
                    fields: f =>
                    {
                        f.Text("title", "Choose a route", origin: "Popup.Title");
                        f.Text("body", "The northern road is open.", origin: "Popup.Message");
                        f.Integer("routes", 2, display: "2", origin: "Popup.RouteCount");
                        f.Enum("mode", code: "travel", display: "Travel", origin: "Popup.Mode");
                    });
                if (!Recorded("open body", popup.Replace(body, replay: "popup.body"))) return 1;

                // Same lifetime and collection ID. This complete version omits routes and mode.
                body = popup.Snapshot(key: "body", kind: "demo.popup.body", subject: game,
                    provenance: new Provenance(hook: "Popup.Refresh"),
                    fields: f =>
                    {
                        f.Text("title", "Choose a route", origin: "Popup.Title");
                        f.Text("body", "The northern road is now closed.", origin: "Popup.Message");
                    });
                if (!Recorded("replace body", popup.Replace(body, replay: "popup.body"))) return 1;

                var focus = popup.Snapshot(key: "focus", kind: "demo.popup.focus", subject: game,
                    provenance: new Provenance(hook: "Popup.SelectionChanged"),
                    fields: f =>
                    {
                        f.Integer("index", 1, display: "1", origin: "Popup.SelectedIndex");
                    });
                if (!Recorded("independent focus", popup.Replace(focus, replay: "popup.focus"))) return 1;
                // A separate lifetime owns two collections published together in one replay group.
                var generation = session.BindLifetime(kind: "generation", id: "demo/generation/1");
                var progress = generation.Snapshot(key: "progress", kind: "demo.generation.progress", subject: game,
                    provenance: new Provenance(hook: "Generation.ProgressChanged"),
                    fields: f =>
                    {
                        f.Integer("percent", 50, display: "50%", origin: "Generation.Percent");
                    });
                var description = generation.Snapshot(key: "description", kind: "demo.generation.description", subject: game,
                    provenance: new Provenance(hook: "Generation.ProgressChanged"),
                    fields: f =>
                    {
                        f.Text("stage", "Building roads", origin: "Generation.Stage");
                    });
                if (!Recorded("generation batch", generation.Replace(new[] { progress, description }, replay: "generation"))) return 1;

                recording.RefuseNextRecording(FailureCode.WouldBlock);
                var refused = popup.Replace(body, replay: "popup.body");
                if (refused.Status != PublicationStatus.Refused) return 1;
                Console.WriteLine("Handled refusal: " + refused.Reason + " / " + refused.Attempts[refused.Attempts.Count - 1].Transport.Failure.Code);

                if (!Recorded("end popup", popup.End())) return 1;
                var late = popup.Replace(focus, replay: "popup.focus");
                if (late.Status != PublicationStatus.Refused) return 1;
                Console.WriteLine("Handled late callback: " + late.Reason);
                if (!Recorded("end generation", generation.End())) return 1;
                Console.WriteLine("Encoded attempts: " + recording.Calls.Count + ". Production replay/recovery is exercised by the session tests.");
                if (showMessages)
                    foreach (var call in recording.Calls)
                        Console.WriteLine(call.SimulatedTransport.Status + "\t" + Encoding.UTF8.GetString(call.Message.ToArray()));
                return 0;
            }
            catch (ArgumentException error)
            {
                Console.Error.WriteLine("Authoring construction rejected: " + error.Message);
                return 1;
            }
        }

        private static bool Recorded(string action, PublicationResult result)
        {
            Console.WriteLine(action + ": " + result.Status + " (" + result.Reason + ")");
            return result.Status == PublicationStatus.Accepted;
        }
    }
}
