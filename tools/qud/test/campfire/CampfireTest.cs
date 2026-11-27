using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Sockets;
using System.Reflection;
using System.Reflection.Emit;
using System.Runtime.CompilerServices;
using System.Text;
using Blazon;
using HarmonyLib;
using Newtonsoft.Json.Linq;
using XRL;
using XRL.UI;
using XRL.World;
using XRL.World.Parts;

/// <summary>
/// Loads the game's assemblies from repos/qud/managed on demand. Framework
/// assemblies always come from mono itself: the game's copies of mscorlib and
/// System belong to Unity's runtime.
/// </summary>
static class Entry
{
    static string managed;

    static int Main(string[] args)
    {
        managed = args.Length > 0 ? args[0] : "../../repos/qud/managed";
        AppDomain.CurrentDomain.AssemblyResolve += Resolve;
        return Start();
    }

    /// <summary>Compiled only when first called, after the resolver is in
    /// place: loading CampfireTest loads the game types of its fields.</summary>
    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Start()
    {
        return CampfireTest.Run();
    }

    static Assembly Resolve(object sender, ResolveEventArgs e)
    {
        string name = new AssemblyName(e.Name).Name;
        if (name == "mscorlib" || name == "netstandard" || name.StartsWith("System")
            || name.StartsWith("Mono."))
        {
            return null;
        }
        string path = Path.Combine(managed, name + ".dll");
        return File.Exists(path) ? Assembly.LoadFrom(path) : null;
    }
}

sealed class HarnessStop : Exception
{
    public HarnessStop(string where) : base(where) { }
}

sealed class ByReference : IEqualityComparer<object>
{
    public static readonly ByReference Instance = new ByReference();
    public new bool Equals(object a, object b) { return ReferenceEquals(a, b); }
    public int GetHashCode(object o) { return RuntimeHelpers.GetHashCode(o); }
}

sealed class ReceiverEndPoint : System.Net.EndPoint
{
    private readonly string path;

    public ReceiverEndPoint(string path) { this.path = path; }

    public override AddressFamily AddressFamily { get { return AddressFamily.Unix; } }

    public override System.Net.SocketAddress Serialize()
    {
        byte[] bytes = Encoding.UTF8.GetBytes(path);
        System.Net.SocketAddress address =
            new System.Net.SocketAddress(AddressFamily.Unix, 2 + bytes.Length + 1);
        for (int i = 0; i < bytes.Length; i++)
        {
            address[2 + i] = bytes[i];
        }
        address[2 + bytes.Length] = 0;
        return address;
    }

    public override System.Net.EndPoint Create(System.Net.SocketAddress socketAddress) { return this; }
}

sealed class Sent
{
    public bool Resync;
    public List<string> Ended = new List<string>();
    public List<KeyValuePair<string, Dictionary<string, JToken>>> Replaced =
        new List<KeyValuePair<string, Dictionary<string, JToken>>>();

    public string Kinds
    {
        get { return string.Join(",", Replaced.Select(r => r.Key)); }
    }
}

/// <summary>
/// Drains the socket on its own thread while the game method runs: the
/// bridge sends without blocking, and unread datagrams would fill the
/// receive buffer and be dropped (the live runtime reads continuously).
/// </summary>
sealed class Wire : IDisposable
{
    private readonly Socket socket;
    private readonly System.Collections.Concurrent.BlockingCollection<string> received =
        new System.Collections.Concurrent.BlockingCollection<string>();
    private readonly System.Threading.Thread reader;
    private volatile bool closing;

    public Wire(Socket socket)
    {
        this.socket = socket;
        reader = new System.Threading.Thread(Drain) { IsBackground = true };
        reader.Start();
    }

    private void Drain()
    {
        byte[] buffer = new byte[1 << 20];
        while (!closing)
        {
            if (!socket.Poll(50000, SelectMode.SelectRead))
            {
                continue;
            }
            int length = socket.Receive(buffer);
            received.Add(Encoding.UTF8.GetString(buffer, 0, length));
        }
    }

    public void Dispose()
    {
        closing = true;
        reader.Join();
    }

    public Sent Next(string context)
    {
        string payload;
        if (!received.TryTake(out payload, 2000))
        {
            throw new Exception(context + ": nothing was sent");
        }
        JObject root = JObject.Parse(payload);
        Sent sent = new Sent { Resync = root.Value<bool?>("resync") == true };
        JArray operations = root["operations"] as JArray;
        foreach (JToken operation in operations ?? new JArray())
        {
            string op = (string)operation["op"];
            if (op == "end_lifetime")
            {
                sent.Ended.Add((string)operation["lifetime"]["id"]);
            }
            else if (op == "replace")
            {
                Dictionary<string, JToken> fields = new Dictionary<string, JToken>();
                foreach (JToken piece in operation["pieces"])
                {
                    fields[(string)piece["key"]] = piece["value"];
                }
                sent.Replaced.Add(new KeyValuePair<string, Dictionary<string, JToken>>(
                    (string)operation["collection"]["kind"], fields));
            }
        }
        return sent;
    }

    public void Quiet(string context)
    {
        string payload;
        if (received.TryTake(out payload, 200))
        {
            throw new Exception(context + ": unexpected " + payload.Substring(0,
                Math.Min(400, payload.Length)));
        }
    }
}

sealed class Step
{
    public int[] Polls = new int[0];
    public int Answer;
    public bool Fail;
}

sealed class Presented
{
    public string Title;
    public List<string> Options;
    public int DefaultSelected;
}

static class CampfireTest
{
    const string Spicer = "CookingAndGathering_Spicer";
    const string Checked = "{{y|[{{G|X}}]}}   ";
    const string Unchecked = "[ ]   ";

    static int checks;

    static void Check(bool condition, string context)
    {
        checks++;
        if (!condition)
        {
            throw new Exception("FAIL " + context);
        }
    }

    static void Equal<T>(T expected, T actual, string context)
    {
        checks++;
        if (!EqualityComparer<T>.Default.Equals(expected, actual))
        {
            throw new Exception("FAIL " + context + ": expected " + expected + ", got " + actual);
        }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    public static int Run()
    {
        MethodInfo cook = AccessTools.Method(typeof(Campfire), nameof(Campfire.CookFromIngredients));
        CheckRewrite(cook);
        CheckRefusals(cook);
        string directory = Path.Combine(Path.GetTempPath(),
            "blazon-campfire-" + Guid.NewGuid().ToString("N").Substring(0, 8));
        Directory.CreateDirectory(directory);
        try
        {
            string path = Path.Combine(directory, "bridge.sock");
            using (Socket receiver = new Socket(AddressFamily.Unix, SocketType.Dgram,
                ProtocolType.Unspecified))
            {
                receiver.Bind(new ReceiverEndPoint(path));
                Environment.SetEnvironmentVariable("BLAZON_SOCKET", path);
                using (Wire wire = new Wire(receiver))
                {
                    Execute(cook, wire);
                }
            }
        }
        finally
        {
            Directory.Delete(directory, true);
        }
        Console.WriteLine("campfire picker: all " + checks + " checks pass");
        return 0;
    }

    // ------------------------------------------------------------------
    // The rewrite against the real method's IL
    // ------------------------------------------------------------------

    static int LoadedLocal(CodeInstruction c)
    {
        if (c.opcode == OpCodes.Ldloc_0) return 0;
        if (c.opcode == OpCodes.Ldloc_1) return 1;
        if (c.opcode == OpCodes.Ldloc_2) return 2;
        if (c.opcode == OpCodes.Ldloc_3) return 3;
        LocalBuilder builder = c.operand as LocalBuilder;
        return (c.opcode == OpCodes.Ldloc_S || c.opcode == OpCodes.Ldloc) && builder != null
            ? builder.LocalIndex : -1;
    }

    static int StoredLocal(CodeInstruction c)
    {
        if (c.opcode == OpCodes.Stloc_0) return 0;
        if (c.opcode == OpCodes.Stloc_1) return 1;
        if (c.opcode == OpCodes.Stloc_2) return 2;
        if (c.opcode == OpCodes.Stloc_3) return 3;
        LocalBuilder builder = c.operand as LocalBuilder;
        return (c.opcode == OpCodes.Stloc_S || c.opcode == OpCodes.Stloc) && builder != null
            ? builder.LocalIndex : -1;
    }

    static bool Calls(CodeInstruction c, MethodInfo method)
    {
        return (c.opcode == OpCodes.Call || c.opcode == OpCodes.Callvirt)
            && Equals(c.operand, method);
    }

    static bool IsPick(CodeInstruction c)
    {
        MethodInfo method = c.operand as MethodInfo;
        return method != null && method.DeclaringType == typeof(Popup)
            && method.Name == nameof(Popup.PickOption);
    }

    static string Describe(CodeInstruction c)
    {
        return c.opcode + " " + c.operand;
    }

    static void CheckRewrite(MethodInfo cook)
    {
        List<CodeInstruction> code = PatchProcessor.GetOriginalInstructions(cook);
        List<string> before = code.Select(Describe).ToList();
        List<CodeInstruction> references = new List<CodeInstruction>(code);
        Type[] locals = BlazonCookingIL.LocalTypes(cook);
        List<CodeInstruction> rewritten = BlazonCookingIL.Rewrite(code, locals);
        Check(rewritten != null, "the real CookFromIngredients is recognized");
        Check(before.SequenceEqual(code.Select(Describe)), "the given instructions are unchanged");
        Check(references.SequenceEqual(code, ByReference.Instance), "and unreplaced");
        Equal(code.Count + 6, rewritten.Count, "six instructions are inserted");
        HashSet<object> original = new HashSet<object>(code, ByReference.Instance);
        Check(rewritten.Where(c => original.Contains(c)).SequenceEqual(code, ByReference.Instance),
            "every game instruction keeps its place and order");

        List<int> picks = Enumerable.Range(0, code.Count).Where(i => IsPick(code[i])).ToList();
        Equal(2, picks.Count, "the picker and the inspiration choice call PickOption");
        int pick = rewritten.FindIndex(c => ReferenceEquals(c, code[picks[0]]));
        Check(Calls(rewritten[pick - 1], BlazonCookingIL.BeforePick), "BeforePick precedes the picker");
        Equal(OpCodes.Dup, rewritten[pick + 1].opcode, "the answer is duplicated");
        Check(Calls(rewritten[pick + 2], BlazonCookingIL.AfterPick), "AfterPick receives it");
        Check(ReferenceEquals(rewritten[pick + 3], code[picks[0] + 1]),
            "the game stores its own answer next");
        int inspiration = rewritten.FindIndex(c => ReferenceEquals(c, code[picks[1]]));
        Check(!Calls(rewritten[inspiration - 1], BlazonCookingIL.BeforePick)
            && rewritten[inspiration + 1].opcode != OpCodes.Dup,
            "the inspiration choice is left alone");
        Equal(1, rewritten.Count(c => Calls(c, BlazonCookingIL.BeforePick)), "one BeforePick");
        Equal(1, rewritten.Count(c => Calls(c, BlazonCookingIL.AfterPick)), "one AfterPick");

        int selection = LoadedLocal(rewritten[pick - 4]);
        int limit = LoadedLocal(rewritten[pick - 3]);
        int rows = LoadedLocal(rewritten[pick - 2]);
        Equal(typeof(List<bool>), locals[selection], "selection local type");
        Equal(typeof(int), locals[limit], "limit local type");
        Equal(typeof(List<ValueTuple<int, GameObject, string>>), locals[rows], "rows local type");

        // Cross-checks from the game's own use of each local, independent of
        // how the rewrite found them (Campfire.cs:955-975, IL_0562-IL_05b8).
        int after = picks[0];
        int answer = StoredLocal(code[after + 1]);
        Check(answer >= 0, "the game stores the answer in a local");
        int toggled = Enumerable.Range(after + 1, code.Count - after - 1)
            .Select(i => LoadedLocal(code[i]))
            .First(local => local >= 0 && locals[local] == typeof(List<bool>));
        Equal(selection, toggled, "the list the answer toggles is the one handed to BeforePick");
        int exit = Enumerable.Range(after + 1, code.Count - after - 1)
            .First(i => code[i].opcode == OpCodes.Bgt || code[i].opcode == OpCodes.Bgt_S);
        Equal(limit, LoadedLocal(code[exit - 1]),
            "the limit handed to BeforePick is the one the loop's Cook test compares");
        Equal(typeof(int), locals[LoadedLocal(code[exit - 2])], "against the selected count");
        int enumerate = Enumerable.Range(0, after).Last(i =>
        {
            MethodInfo method = code[i].operand as MethodInfo;
            return method != null && method.Name == "GetEnumerator"
                && method.DeclaringType == locals[rows];
        });
        Equal(rows, LoadedLocal(code[enumerate - 1]),
            "the rows handed to BeforePick are the ones the loop renders");
        int spicer = code.FindIndex(c => c.opcode == OpCodes.Ldstr
            && (string)c.operand == BlazonCookingIL.SpicerSkill);
        Check(Enumerable.Range(spicer, 8).Any(i => LoadedLocal(code[i]) == limit
                && code[i + 1].opcode == OpCodes.Ldc_I4_1 && code[i + 2].opcode == OpCodes.Add
                && StoredLocal(code[i + 3]) == limit),
            "the limit is the local the Spicer skill raises");
    }

    static void CheckRefusals(MethodInfo cook)
    {
        List<CodeInstruction> code = PatchProcessor.GetOriginalInstructions(cook);
        Type[] locals = BlazonCookingIL.LocalTypes(cook);
        MethodInfo recipe = AccessTools.Method(typeof(Campfire), nameof(Campfire.CookFromRecipe));
        Check(BlazonCookingIL.Rewrite(PatchProcessor.GetOriginalInstructions(recipe),
            BlazonCookingIL.LocalTypes(recipe)) == null, "another method is not rewritten");
        Check(BlazonCookingIL.Rewrite(code, null) == null, "no local types, no rewrite");

        List<CodeInstruction> renamed = new List<CodeInstruction>(code);
        int spicer = renamed.FindIndex(c => c.opcode == OpCodes.Ldstr
            && (string)c.operand == BlazonCookingIL.SpicerSkill);
        renamed[spicer] = new CodeInstruction(OpCodes.Ldstr, "CookingAndGathering_Other");
        Check(BlazonCookingIL.Rewrite(renamed, locals) == null, "no Spicer check, no limit");

        List<CodeInstruction> labelled = new List<CodeInstruction>(code);
        int pick = labelled.FindIndex(IsPick);
        CodeInstruction target = labelled[pick].Clone();
        target.labels.Add(default(Label));
        labelled[pick] = target;
        Check(BlazonCookingIL.Rewrite(labelled, locals) == null, "a branch target is not split");

        List<CodeInstruction> twice = new List<CodeInstruction>(code);
        int created = twice.FindIndex(c => c.opcode == OpCodes.Newobj
            && Equals(c.operand, typeof(List<bool>).GetConstructor(Type.EmptyTypes)));
        twice.Insert(0, new CodeInstruction(OpCodes.Pop));
        twice.Insert(0, twice[created + 1].Clone());
        Check(BlazonCookingIL.Rewrite(twice, locals) == null, "two selection lists are ambiguous");

        Type[] retyped = (Type[])locals.Clone();
        int rowsLocal = Array.IndexOf(retyped, typeof(List<ValueTuple<int, GameObject, string>>));
        retyped[rowsLocal] = typeof(List<string>);
        Check(BlazonCookingIL.Rewrite(code, retyped) == null, "no rows local, no rewrite");
    }

    // ------------------------------------------------------------------
    // The patched method, executed
    // ------------------------------------------------------------------

    static readonly GameObject player = new GameObject();
    static readonly Stomach stomach = new Stomach();
    static readonly object window = new object();
    static readonly List<GameObject> ingredients = new List<GameObject>();
    static readonly List<string> names = new List<string>();
    static readonly HashSet<string> skills = new HashSet<string>();
    static readonly Queue<Step> script = new Queue<Step>();
    static readonly List<Presented> presented = new List<Presented>();

    static HarmonyMethod Stub(string name)
    {
        return new HarmonyMethod(typeof(CampfireTest).GetMethod(name,
            BindingFlags.Public | BindingFlags.Static));
    }

    public static bool SkipLog() { return false; }
    public static bool ThePlayer(ref GameObject __result) { __result = player; return false; }
    public static bool Hungry(ref bool __result) { __result = true; return false; }
    public static bool TheStomach(ref Stomach __result) { __result = stomach; return false; }

    public static bool Ingredients(ref List<GameObject> __result)
    {
        __result = new List<GameObject>(ingredients);
        return false;
    }

    static int IndexOf(GameObject go)
    {
        return ingredients.FindIndex(candidate => ReferenceEquals(candidate, go));
    }

    public static bool Sort(GameObject a, GameObject b, ref int __result)
    {
        __result = IndexOf(a).CompareTo(IndexOf(b));
        return false;
    }

    public static bool DisplayName(GameObject __instance, ref string __result)
    {
        __result = names[IndexOf(__instance)];
        return false;
    }

    public static bool Skill(string Name, ref bool __result)
    {
        __result = skills.Contains(Name);
        return false;
    }

    public static bool Render(ref RenderEvent __result) { __result = null; return false; }

    public static bool MealStop() { throw new HarnessStop("the meal"); }

    /// <summary>
    /// Popup's static initializer needs the Unity engine, so Popup can be
    /// neither patched nor run here. Applied after the production
    /// transpiler, this points the picker's PickOption call (the first one,
    /// now between BeforePick and AfterPick) at Pick, which has its exact
    /// signature, and drops the Popup calls this harness never reaches (the
    /// meal and inspiration popups) while keeping the stack shape.
    /// </summary>
    public static IEnumerable<CodeInstruction> DetachPopups(IEnumerable<CodeInstruction> instructions)
    {
        MethodInfo stand = typeof(CampfireTest).GetMethod(nameof(Pick));
        bool picker = true;
        foreach (CodeInstruction instruction in instructions)
        {
            MethodInfo method = instruction.operand as MethodInfo;
            if (method == null || method.DeclaringType != typeof(Popup))
            {
                yield return instruction;
                continue;
            }
            Check(instruction.opcode == OpCodes.Call, "Popup calls are static");
            if (picker && method.Name == nameof(Popup.PickOption))
            {
                picker = false;
                Check(method.GetParameters().Select(p => p.ParameterType)
                        .SequenceEqual(stand.GetParameters().Select(p => p.ParameterType)),
                    "the stand-in has PickOption's signature");
                CodeInstruction call = new CodeInstruction(OpCodes.Call, stand);
                call.labels.AddRange(instruction.labels);
                call.blocks.AddRange(instruction.blocks);
                yield return call;
                continue;
            }
            CodeInstruction first = null;
            foreach (ParameterInfo parameter in method.GetParameters())
            {
                CodeInstruction pop = new CodeInstruction(OpCodes.Pop);
                if (first == null)
                {
                    first = pop;
                    pop.labels.AddRange(instruction.labels);
                    pop.blocks.AddRange(instruction.blocks);
                }
                yield return pop;
            }
            Check(first != null, "every dropped Popup call takes arguments");
            if (method.ReturnType == typeof(int))
            {
                yield return new CodeInstruction(OpCodes.Ldc_I4_0);
            }
            else
            {
                Check(method.ReturnType == typeof(void), "dropped Popup calls return int or nothing");
            }
        }
    }

    /// <summary>PickOption, standing in for the UI thread: the settled
    /// window is observed, polled and hidden, then the scripted answer
    /// returns.</summary>
    public static int Pick(string Title, string Intro, string SpacingText, string Sound,
        IReadOnlyList<string> Options, IReadOnlyList<char> Hotkeys,
        IReadOnlyList<ConsoleLib.Console.IRenderable> Icons,
        IReadOnlyList<Qud.UI.QudMenuItem> Buttons, GameObject Context,
        ConsoleLib.Console.IRenderable IntroIcon, Action<int> OnResult, int Spacing,
        int MaxWidth, int DefaultSelected, int IconPosition, bool AllowEscape,
        bool RespectOptionNewlines, bool CenterIntro, bool CenterIntroIcon,
        bool ForceNewPopup, Genkit.Location2D PopupLocation, string PopupID)
    {
        Check(AllowEscape, "the picker offers Cancel");
        BlazonBridge bridge = BlazonBridge.Instance;
        presented.Add(new Presented
        {
            Title = Title, Options = Options.ToList(), DefaultSelected = DefaultSelected,
        });
        Step step = script.Dequeue();
        List<string> labels = Options.Select(BlazonMarkup.StripLabel).ToList();
        labels.Add("Cancel");
        Check(BlazonCooking.Claim(bridge, window, BlazonMarkup.Strip(Title), Options.Count,
            labels, DefaultSelected), "the picker's window is claimed");
        foreach (int index in step.Polls)
        {
            BlazonCooking.Poll(bridge, window, index);
        }
        if (step.Fail)
        {
            throw new HarnessStop("the window");
        }
        BlazonCooking.Hidden(window);
        return step.Answer;
    }

    static MethodInfo CalledBy(List<CodeInstruction> code, Type type, string name)
    {
        return code.Select(c => c.operand as MethodInfo)
            .First(m => m != null && m.DeclaringType == type && m.Name == name);
    }

    static void Execute(MethodInfo cook, Wire wire)
    {
        Harmony harmony = new Harmony("blazon.test.campfire");
        // Unity's logger needs the engine; it is the bridge's only Unity use.
        harmony.Patch(AccessTools.Method(typeof(UnityEngine.Debug), "Log",
            new[] { typeof(object) }), prefix: Stub(nameof(SkipLog)));
        harmony.Patch(AccessTools.Method(typeof(UnityEngine.Debug), "LogWarning",
            new[] { typeof(object) }), prefix: Stub(nameof(SkipLog)));
        BlazonBridge bridge = BlazonBridge.Instance;
        Check(bridge.Enabled, "the bridge is live on the private socket");
        Check(BlazonPatchCookingPicker.Prepare(), "the patch applies when the bridge is live");

        // The world around the picker, each stub on the exact method its IL calls.
        List<CodeInstruction> code = PatchProcessor.GetOriginalInstructions(cook);
        harmony.Patch(AccessTools.PropertyGetter(typeof(The), nameof(The.Player)),
            prefix: Stub(nameof(ThePlayer)));
        harmony.Patch(CalledBy(code, typeof(Campfire), nameof(Campfire.IsHungry)),
            prefix: Stub(nameof(Hungry)));
        harmony.Patch(AccessTools.PropertyGetter(typeof(Campfire), nameof(Campfire.pStomach)),
            prefix: Stub(nameof(TheStomach)));
        harmony.Patch(CalledBy(code, typeof(Campfire), nameof(Campfire.GetValidCookingIngredients)),
            prefix: Stub(nameof(Ingredients)));
        harmony.Patch(AccessTools.Method(typeof(Campfire), nameof(Campfire.IngredientSort)),
            prefix: Stub(nameof(Sort)));
        harmony.Patch(CalledBy(code, typeof(GameObject), nameof(GameObject.GetDisplayName)),
            prefix: Stub(nameof(DisplayName)));
        harmony.Patch(CalledBy(code, typeof(GameObject), nameof(GameObject.HasSkill)),
            prefix: Stub(nameof(Skill)));
        harmony.Patch(CalledBy(code, typeof(GameObject), nameof(GameObject.RenderForUI)),
            prefix: Stub(nameof(Render)));
        harmony.Patch(CalledBy(code, typeof(Campfire), nameof(Campfire.ClearHunger)),
            prefix: Stub(nameof(MealStop)));

        // The production patch class, as the mod loader's PatchAll applies it,
        // then the harness's own transpiler after it.
        harmony.CreateClassProcessor(typeof(BlazonPatchCookingPicker)).Patch();
        // Popup's static initializer requires Unity's native animation engine.
        // Apply the production prefix to our exact-signature UI stand-in;
        // DetachPopups verifies that signature against the installed method.
        MethodInfo pickStandIn = AccessTools.Method(typeof(CampfireTest), nameof(Pick));
        MethodInfo snapshotPrefix = AccessTools.Method(typeof(BlazonPatchCookingPrompt),
            nameof(BlazonPatchCookingPrompt.Prefix));
        harmony.Patch(pickStandIn, prefix: new HarmonyMethod(snapshotPrefix));
        Check(Harmony.GetPatchInfo(pickStandIn).Prefixes.Any(p => p.PatchMethod == snapshotPrefix),
            "the production snapshot prefix binds to the native-shaped picker");
        HarmonyMethod detach = Stub(nameof(DetachPopups));
        detach.priority = Priority.Last;
        harmony.Patch(cook, transpiler: detach);
        Patches info = Harmony.GetPatchInfo(cook);
        Equal(2, info.Transpilers.Count, "the transpiler is applied, then the harness's");
        Equal(1, info.Finalizers.Count, "the finalizer is applied");
        List<CodeInstruction> current = PatchProcessor.GetCurrentInstructions(cook);
        Equal(1, current.Count(c => Calls(c, BlazonCookingIL.BeforePick)), "patched BeforePick");
        Equal(1, current.Count(c => Calls(c, BlazonCookingIL.AfterPick)), "patched AfterPick");

        // Five rows, some from several objects the game sums by name.
        string[][] objects =
        {
            new[] { "bear jerky", "bear jerky", "bear jerky" },
            new[] { "{{w|beetle jerky}}", "{{w|beetle jerky}}" },
            new[] { "boar jerky" },
            new[] { "eyeless crab's head" },
            new[] { "worm jerky", "worm jerky" },
        };
        // Handed to the game out of order; IngredientSort and the name sort decide.
        foreach (int row in new[] { 4, 0, 2, 1, 3 })
        {
            foreach (string name in objects[row])
            {
                ingredients.Add(new GameObject());
                names.Add(name);
            }
        }
        skills.Add("CookingAndGathering");

        CaptureSession(cook, wire);
        SpicerSession(cook, wire);
        FailingSession(cook, wire);
    }

    static void Answer(int answer, params int[] polls)
    {
        script.Enqueue(new Step { Answer = answer, Polls = polls });
    }

    static object Cook(MethodInfo cook)
    {
        presented.Clear();
        return cook.Invoke(new Campfire(), new object[] { false });
    }

    static Dictionary<string, JToken> Only(Wire wire, string kind, string context)
    {
        Sent sent = wire.Next(context);
        Equal(false, sent.Resync, context + " resync");
        Equal(kind, sent.Kinds, context);
        return sent.Replaced[0].Value;
    }

    static long Int(Dictionary<string, JToken> fields, string key)
    {
        return (long)fields[key]["integer"];
    }

    static string Text(Dictionary<string, JToken> fields, string key)
    {
        return (string)fields[key]["text"];
    }

    /// <summary>What the game rendered at one presentation agrees with the
    /// typed state staged for it.</summary>
    static void Agrees(Presented window, Dictionary<string, JToken> state, string context)
    {
        Equal("Choose ingredients to cook with.", window.Title, context + " title");
        Equal(Int(state, "count") + 1, (long)window.Options.Count, context + " rows");
        for (int row = 0; row < Int(state, "count"); row++)
        {
            string option = window.Options[row + 1];
            bool rendered = option.StartsWith(Checked);
            Check(rendered || option.StartsWith(Unchecked), context + " checkbox " + option);
            Equal(rendered ? 1L : 0L, Int(state, "checked_" + row), context + " checked " + row);
            Check(option.Contains(Text(state, "option_" + row)), context + " name " + row);
        }
        Check(window.Options[0].Contains("{{" + (Int(state, "over_limit") == 1 ? "R" : "C")
            + "|" + Int(state, "selected_count") + "}}"), context + " cook label");
    }

    static void Stage(Wire wire, List<Dictionary<string, JToken>> states, string context)
    {
        states.Add(Only(wire, "qud.cooking.state", context + " state"));
    }

    static Dictionary<string, JToken> Event(Wire wire, long code, string name, long count,
        string context)
    {
        Dictionary<string, JToken> change = Only(wire, "qud.cooking.event.state", context);
        Equal(code, Int(change, "event"), context + " event");
        Equal(name, Text(change, "name"), context + " subject");
        Equal(count, Int(change, "selected_count"), context + " count");
        return change;
    }

    static void Focus(Wire wire, long role, string label, long presentation, string context)
    {
        Dictionary<string, JToken> focus = Only(wire, "qud.cooking.focus.state", context);
        Equal(role, Int(focus, "role"), context + " role");
        Equal(label, Text(focus, "label"), context + " label");
        Equal(presentation, Int(focus, "presentation"), context + " presentation");
    }

    /// <summary>Select three ingredients against a limit of two, try Cook
    /// twice, deselect one ingredient, then cancel.</summary>
    static void CaptureSession(MethodInfo cook, Wire wire)
    {
        const string title = "Choose ingredients to cook with.";
        Answer(1, 0, 1);
        Answer(2, 1, 2);
        Answer(4, 4);
        Answer(0, 0);
        Answer(0, 0);
        Answer(4);
        Answer(-1, 6);
        Equal(false, (bool)Cook(cook), "cancel returns false");
        Equal(0, script.Count, "every scripted window was shown");
        Equal("0,1,2,4,4,4,4", string.Join(",", presented.Select(p => p.DefaultSelected)),
            "the game reopens on the toggled row, and after a refusal on the last one");

        List<Dictionary<string, JToken>> states = new List<Dictionary<string, JToken>>();
        Stage(wire, states, "open");
        Equal(2L, Int(states[0], "limit"), "limit without Spicer");
        Equal(5L, Int(states[0], "count"), "five rows");
        Equal("bear jerky,beetle jerky,boar jerky,eyeless crab's head,worm jerky",
            string.Join(",", Enumerable.Range(0, 5).Select(i => Text(states[0], "option_" + i))),
            "rows in the game's order, markup stripped");
        Dictionary<string, JToken> opened = Event(wire, BlazonCooking.EventOpened, title, 0, "opened");
        Equal(2L, Int(opened, "limit"), "opened limit");
        Dictionary<string, JToken> selection = Only(wire, "qud.cooking.selection.state", "opening");
        Equal(BlazonCooking.RoleCook, Int(selection, "role"), "opens on Cook");
        Equal(7L, Int(selection, "count"), "Cook, five rows, Cancel");
        Focus(wire, BlazonCooking.RoleIngredient, "bear jerky", 1, "bear");
        Dictionary<string, JToken> focus = null;

        Stage(wire, states, "bear");
        Event(wire, BlazonCooking.EventSelected, "bear jerky", 1, "bear selected");
        Focus(wire, BlazonCooking.RoleIngredient, "beetle jerky", 2, "beetle");
        Stage(wire, states, "beetle");
        Event(wire, BlazonCooking.EventSelected, "beetle jerky", 2, "beetle selected");
        focus = Only(wire, "qud.cooking.focus.state", "crab");
        Equal(1L, Int(focus, "quantity"), "crab quantity");
        Stage(wire, states, "crab");
        Dictionary<string, JToken> over = Event(wire, BlazonCooking.EventSelectedOverLimit,
            "eyeless crab's head", 3, "crab over the limit");
        Equal(1L, Int(over, "excess"), "one too many");
        Focus(wire, BlazonCooking.RoleCookOverLimit, BlazonMarkup.StripLabel(presented[3].Options[0]),
            4, "cook over");
        for (int round = 0; round < 2; round++)
        {
            Stage(wire, states, "refused " + round);
            Event(wire, BlazonCooking.EventCookRefused, title, 3, "refused " + round);
            selection = Only(wire, "qud.cooking.selection.state", "jumped " + round);
            Equal(BlazonCooking.RoleSelectedIngredient, Int(selection, "role"), "jumped role");
            Equal("eyeless crab's head", Text(selection, "label"), "jumped row");
            Equal(5L + round, Int(selection, "presentation"), "jumped presentation");
            if (round == 0)
            {
                Focus(wire, BlazonCooking.RoleCookOverLimit,
                    BlazonMarkup.StripLabel(presented[4].Options[0]), 5, "cook again");
            }
        }
        Stage(wire, states, "deselect");
        Event(wire, BlazonCooking.EventDeselected, "eyeless crab's head", 2, "crab deselected");
        Focus(wire, BlazonCooking.RoleButton, "Cancel", 7, "cancel");
        Sent ended = wire.Next("cancel");
        Equal(1, ended.Ended.Count, "cancel ends the picker");
        wire.Quiet("nothing after the picker");

        Equal(presented.Count, states.Count, "one staged state per window");
        for (int i = 0; i < states.Count; i++)
        {
            Agrees(presented[i], states[i], "window " + (i + 1));
        }
        Dictionary<string, JToken> heaviest = states[3];
        Equal(1L, Int(heaviest, "over_limit"), "over the limit");
        Equal("bear jerky, beetle jerky, eyeless crab's head", Text(heaviest, "selected_names"),
            "selected names");
    }

    /// <summary>With Spicer the limit is three; Cook within it leaves the
    /// loop, which ends the picker before the meal begins.</summary>
    static void SpicerSession(MethodInfo cook, Wire wire)
    {
        skills.Add(Spicer);
        foreach (int row in new[] { 1, 2, 3, 3, 2, 1 })
        {
            Answer(row);
        }
        Answer(0);
        try
        {
            Cook(cook);
            Check(false, "the meal stand-in stops the method");
        }
        catch (TargetInvocationException error)
        {
            Check(error.InnerException is HarnessStop, "stopped at the meal: " + error.InnerException);
        }
        finally
        {
            skills.Remove(Spicer);
        }
        Equal("0,1,2,3,3,2,1", string.Join(",", presented.Select(p => p.DefaultSelected)),
            "spicer windows");
        List<Dictionary<string, JToken>> states = new List<Dictionary<string, JToken>>();
        Stage(wire, states, "spicer open");
        Equal(3L, Int(states[0], "limit"), "Spicer raises the game's limit");
        Equal(3L, Int(Event(wire, BlazonCooking.EventOpened, "Choose ingredients to cook with.", 0,
            "spicer opened"), "limit"), "opened with three");
        Only(wire, "qud.cooking.selection.state", "spicer opening");
        string[] rows = { "bear jerky", "beetle jerky", "boar jerky" };
        for (int i = 0; i < 3; i++)
        {
            Stage(wire, states, "spicer select " + i);
            Event(wire, BlazonCooking.EventSelected, rows[i], i + 1, "within three " + i);
        }
        Equal(0L, Int(states[3], "over_limit"), "three is not over three");
        for (int i = 2; i >= 0; i--)
        {
            Stage(wire, states, "spicer deselect " + i);
            Event(wire, BlazonCooking.EventDeselected, rows[i], i, "deselected " + i);
        }
        Sent ended = wire.Next("cook within the limit");
        Equal(1, ended.Ended.Count, "Cook within the limit ends the picker before the meal");
        wire.Quiet("the finalizer finds nothing left");
        for (int i = 0; i < states.Count; i++)
        {
            Agrees(presented[i], states[i], "spicer window " + (i + 1));
        }
    }

    /// <summary>A window that throws: the exception leaves the method and
    /// the finalizer still ends the picker.</summary>
    static void FailingSession(MethodInfo cook, Wire wire)
    {
        Answer(1);
        script.Enqueue(new Step { Fail = true });
        try
        {
            Cook(cook);
            Check(false, "the failing window stops the method");
        }
        catch (TargetInvocationException error)
        {
            Check(error.InnerException is HarnessStop, "the window's exception is rethrown");
        }
        Only(wire, "qud.cooking.state", "failing open");
        Only(wire, "qud.cooking.event.state", "failing opened");
        Only(wire, "qud.cooking.selection.state", "failing opening");
        Only(wire, "qud.cooking.state", "failing toggle");
        Only(wire, "qud.cooking.event.state", "failing selected");
        Sent ended = wire.Next("exception exit");
        Equal(1, ended.Ended.Count, "the finalizer ends the picker on an exception");
        Equal(null, BlazonCooking.Window, "no window survives the exit");
        wire.Quiet("nothing after the exit");
    }
}
