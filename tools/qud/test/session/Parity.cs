using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Blazon;
using Blazon.UnixDatagrams;
#if PRODUCTION_SESSION
using Blazon.Source;
#endif
namespace UnityEngine { public static class Debug { public static void Log(object value) { } public static void LogWarning(object value) { } } }
static class Parity
{
    const BindingFlags Private = BindingFlags.Instance | BindingFlags.Static | BindingFlags.NonPublic;
    sealed class Host : IBlazonSenderTransport, IBlazonSenderOpener
    {
        internal bool Refuse;
        internal Queue<bool> Refusals = new Queue<bool>();
        public BlazonSenderOpening Open(string path) { return new BlazonSenderOpening(this, null, null); }
        public SendResult Send(byte[] bytes)
        {
            bool refused = Refusals.Count == 0 ? Refuse : Refusals.Dequeue();
            Console.WriteLine((refused ? "Refused" : "Accepted") + "\t" + Encoding.UTF8.GetString(bytes));
            return new SendResult(refused ? SendStatus.Refused : SendStatus.Accepted, bytes.Length, true, refused ? (int?)null : bytes.Length,
                refused ? new TransportFailure(FailureCode.WouldBlock, FailureStage.Send, null, null) : null);
        }
        public CloseResult Close() { return new CloseResult(null); }
        public void Dispose() { }
    }
    static void Set(object instance, string key, object value) { instance.GetType().GetField(key, Private).SetValue(instance, value); }
    static BlazonBridge Bridge(Host host)
    {
        Environment.SetEnvironmentVariable("BLAZON_SOCKET", "/test-only");
        Environment.SetEnvironmentVariable("BLAZON_HEARTBEAT_SECONDS", "1");
        var bridge = (BlazonBridge)Activator.CreateInstance(typeof(BlazonBridge), true);
        Set(bridge, "sourceRun", "parity:run");
        var sender = new BlazonSender("/test-only", null, host);
#if PRODUCTION_SESSION
        Set(bridge, "session", new SourceSession("parity:run", "CavesOfQud",
            (string)typeof(BlazonBridge).GetField("Build", Private).GetValue(null), sender,
            (string[])typeof(BlazonBridge).GetField("ReplayOrder", Private).GetValue(null)));
#else
        Set(bridge, "sender", sender);
#endif
        return bridge;
    }
    static List<string> Options(params string[] values) { return new List<string>(values); }
    public static void Main()
    {
        Console.WriteLine("#startup");
        var host = new Host(); var b = Bridge(host);
        var left = Options("New Game", "Continue", "Load Game", "Options", "Quit");
        var right = Options("Redeem Code", "Modding Toolkit", "Credits", "Help");
        long list = b.BeginUiList("main-menu", "Main menu", left, 0);
        b.UpdateUiFocus(list, "New Game", 0);
        list = b.BeginUiList("main-menu-extras", "Main menu extras", right, 0);
        b.UpdateUiFocus(list, "Modding Toolkit", 1);
        b.SendInput("read_collection"); b.SendInput("stop");
        b.EndUiList(list);
        list = b.BeginUiList("main-menu-extras", "Main menu extras", right, 1);
        b.SendInput("read_collection");
        host.Refuse = true; b.UpdateUiFocus(list, "Credits", 2);
        host.Refuse = false; b.SendInput("read_collection");
        host.Refuse = true; b.EndUiList(list);
        b.BeginUiList("main-menu", "Main menu", left, 0);
        host.Refuse = false; b.SendInput("stop");
        list = b.BeginUiList("main-menu", "Main menu", left, 0);
        b.SendInput("read_collection"); b.EndUiList(list);
        Console.WriteLine("#groups");
        host = new Host(); b = Bridge(host);
        b.EmitLook("snapjaw", "A creature", "fine", "hostile", "easy");
        long popup = b.BeginPopup("Body", "Title", Options("Yes", "No"), 1, null);
        b.BeginPopupInput(popup, "Name", "Ada", false, "Accept", "Enter", "Cancel", "Esc");
        b.UpdatePopupInput(popup, "Adan"); b.UpdatePopupFocus(popup, "Yes", 0);
        long cooking = b.BeginCooking();
        b.UpdateCookingState(cooking, 1, 2, "apple", Options("apple", "pear"), new[] { true, false });
        b.EmitCookingEvent(cooking, 1, 1, "apple", 1, 2);
        b.EmitCookingSelection(cooking, 1, 1, "apple", 3, 1, 3, 1, 2);
        b.EmitCookingFocus(cooking, 1, 0, "pear", 2, 2, 1, 2);
        b.EmitMessage("Message café 😀");
        long talk = b.BeginTalkPage("Elder", "Welcome", Options("Hello", "..."), false);
        b.UpdateTalkFocus(talk, "Hello", 0, "test"); b.UpdateTalkFocus(talk, "...", 1, "test");
        list = b.BeginUiList("skills", "Skills", Options("Skill"), 0); b.UpdateUiFocus(list, "Other", 1);
        b.UpdateUiDetail(list, 0, "Detail");
        b.UpdateQuest(list, 0, new QuestSummary { Title = "Quest", Giver = "Elder", GiverKnown = true,
            Location = "Village", LocationKnown = true, Expanded = true, Form = 1, Objectives = "Explore", ObjectiveCount = 1,
            Completed = " ", Failed = " " });
        b.EmitBuildSummary(1, "Nomad"); b.BeginWorldGeneration();
        b.UpdateWorldGeneration("Creating", "Hills", 1, 1, 3, 10, 100, "Quote", "test");
        long terminal = b.BeginTerminal("Terminal", "Footer", Options("Install", "Leave"), 0);
        b.UpdateTerminalFocus(terminal, "Leave", 1);
        b.EmitTutorial("Move", "control", "Up", 0);
        b.EmitOrientation(1, "North"); b.EmitHere("Chest", 1); b.EmitCursor("Chest", "North");
        b.EmitBook("Book", 1, 2, "Page"); b.EmitVitals("HP 10"); b.EmitHints("Sprint");
        b.EmitCondition("Hungry"); b.EmitCoating("Wet"); b.EmitLog(1, 2, "A message");
        b.EmitTab("Skills", 1, 3); b.EmitSheetPoints(new SheetPoints { Skills = true, SkillPoints = 3 }, false);
        b.SendInput("read_collection");
        b.EmitSheetPoints(new SheetPoints { Skills = false, AttributePoints = 2, MutationPoints = 1, MutationTerm = "Mutation", MutationPointsShown = true }, false);
        b.SendInput("stop");
        b.EndCooking(cooking); b.EndPopup(popup); b.EndTalk(); b.EndUiList(list);
        b.EndWorldGeneration(); b.EndTerminal(terminal); b.EndTutorial(); b.EndLook(); b.EndBook(); b.EndSheetPoints();
        b.RawDraw("Raw", "Menu"); b.RawDraw("Raw", "Menu"); b.SendInput("capture"); b.Shutdown();
        Console.WriteLine("#construction-refusals");
        host = new Host(); b = Bridge(host);
        popup = b.BeginPopup(new string('x', 530000), "Title", Options("Yes", "No"), 1, null);
        Console.WriteLine("#popup=" + popup); b.UpdatePopupFocus(popup, "No", 1); b.SendInput("stop");
        talk = b.BeginTalkPage("Elder", new string('x', 530000), Options("Hello"), false);
        Console.WriteLine("#talk=" + talk); b.SendInput("read_collection");
        terminal = b.BeginTerminal(new string('x', 530000), "Footer", Options("Install"), 0);
        Console.WriteLine("#terminal=" + terminal); b.SendInput("stop");
        list = b.BeginUiList("main-menu", new string('x', 530000), left, 0);
        Console.WriteLine("#list=" + list); b.UpdateUiFocus(list, "New Game", 0); b.SendInput("stop");
        Console.WriteLine("#tab=" + b.EmitTab(new string('x', 530000), 1, 2));
        Console.WriteLine("#tutorial=" + b.EmitTutorial(new string('x', 530000), "control", "Up", 0));
        Console.WriteLine("#cooking-partial");
        host = new Host(); b = Bridge(host); cooking = b.BeginCooking();
        b.UpdateCookingState(cooking, 0, 2, "", Options("apple"), new[] { false });
        host.Refuse = true; b.EmitCookingEvent(cooking, 1, 0, "Cook", 0, 2);
        host.Refuse = false; b.EmitCookingSelection(cooking, 1, 0, "apple", 3, 1, 2, 0, 2); b.SendInput("stop");
        host.Refuse = true; b.EndCooking(cooking);
        b.EmitMessage("blocked"); host.Refuse = false; b.EmitMessage(new string('x', 530000)); b.SendInput("stop");
    }
}
