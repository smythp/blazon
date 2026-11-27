using System;
using System.IO;
using System.Reflection;
class RegistryProbe
{
    static string managed, core;
    static Assembly Resolve(object sender, ResolveEventArgs e)
    {
        string name = new AssemblyName(e.Name).Name + ".dll";
        foreach (string root in new[] { managed, core })
        {
            string path = Path.Combine(root, name);
            if (File.Exists(path)) return Assembly.LoadFrom(path);
        }
        return null;
    }
    static void Require(bool value, string message) { if (!value) throw new Exception(message); }
    static int Main(string[] args)
    {
        managed = args[0]; core = args[1];
        AppDomain.CurrentDomain.AssemblyResolve += Resolve;
        var plugin = Assembly.LoadFrom(args[2]);
        var registry = plugin.GetType("Blazon.Cultist.PatchRegistry", true);
        var setter = (MethodInfo)registry.GetMethod("ResolveRaw").Invoke(null, null);
        Require(setter.DeclaringType.FullName == "TMPro.TMP_Text" && setter.Name == "set_text", "production registry target");
        Console.WriteLine("FOUND production registry: " + setter.DeclaringType.FullName + "." + setter.Name + "(System.String)");
        foreach (string name in new[] { "TMPro.TextMeshProUGUI", "TMPro.TextMeshPro" })
        {
            var type = setter.DeclaringType.Assembly.GetType(name, true);
            var inherited = type.GetProperty("text").GetSetMethod();
            Require(inherited.DeclaringType == setter.DeclaringType && inherited.Module == setter.Module &&
                inherited.MetadataToken == setter.MetadataToken, "derived setter changed: " + name);
            Console.WriteLine("INHERITS " + name);
        }
        var main = Assembly.LoadFrom(Path.Combine(managed, "SecretHistories.Main.dll"));
        var token = main.GetType("SecretHistories.UI.Token", true);
        foreach (string name in new[] { "OnPointerEnter", "OnPointerExit" })
        {
            var method = (MethodInfo)registry.GetMethod("ResolvePointer").Invoke(null, new object[] { name });
            Require(method.DeclaringType == token, "production pointer registry target");
            Require(method != null && method.GetParameters().Length == 1 &&
                method.GetParameters()[0].ParameterType.FullName == "UnityEngine.EventSystems.PointerEventData", name);
            Console.WriteLine("FOUND production registry: " + token.FullName + "." + name + "(PointerEventData)");
        }
        foreach (string name in new[] { "UpdateAndShowMenu", "OnDestroy" })
        {
            var method = (MethodInfo)registry.GetMethod("ResolveMenu").Invoke(null, new object[] { name });
            Require(method.DeclaringType.FullName == "SecretHistories.Infrastructure.MenuScreenController", "menu controller target");
            Console.WriteLine("FOUND production registry: " + method.DeclaringType.FullName + "." + name);
        }
        var legacyStart = (MethodInfo)registry.GetMethod("ResolveLegacyStart").Invoke(null, null);
        Require(legacyStart.DeclaringType.FullName == "SecretHistories.UI.NewGameScreenController" &&
            legacyStart.Name == "Start" && legacyStart.IsPrivate && !legacyStart.IsStatic &&
            legacyStart.ReturnType == typeof(void) && legacyStart.GetParameters().Length == 0,
            "exact post-ending legacy controller hook");
        Console.WriteLine("FOUND production registry: SecretHistories.UI.NewGameScreenController.Start");
        foreach (string name in new[] { "PayloadRequestsShow", "Retire" })
        {
            var method = (MethodInfo)registry.GetMethod("ResolveSituation").Invoke(null, new object[] { name });
            Require(method.DeclaringType.FullName == "SecretHistories.UI.SituationWindow", "Situation hook owner");
            if (name == "PayloadRequestsShow") Require(method.GetParameters()[0].ParameterType.FullName == "UnityEngine.Vector3", "exact shown-window hook");
        }
        var statusCount = (MethodInfo)registry.GetMethod("ResolveStatusCount").Invoke(null, null);
        Require(statusCount.DeclaringType.FullName == "StatusBarElementCount" && statusCount.Name == "SetCount" &&
            !statusCount.IsStatic && statusCount.ReturnType == typeof(void) && statusCount.GetParameters().Length == 1 &&
            statusCount.GetParameters()[0].ParameterType.FullName == "SecretHistories.Entities.AspectsInContext",
            "exact status count producer hook");
        var statusSpec = main.GetType("SecretHistories.Entities.StatusBarElementSpec", true);
        Require(statusSpec.GetProperty("Ids").PropertyType == typeof(System.Collections.Generic.List<string>) &&
            statusSpec.GetProperty("Format").PropertyType == typeof(System.Collections.Generic.List<string>) &&
            statusSpec.GetProperty("Styles").PropertyType == typeof(System.Collections.Generic.List<string>),
            "exact typed status specification fields");
        var contextType = main.GetType("SecretHistories.Entities.AspectsInContext", true);
        Require(contextType.GetProperty("AspectsExtant").PropertyType.FullName == "SecretHistories.Core.AspectsDictionary" &&
            contextType.GetProperty("AspectsExtant").GetMethod != null,
            "exact typed status count argument");
        Console.WriteLine("FOUND production registry: StatusBarElementCount.SetCount(AspectsInContext)");
        var stackType = main.GetType("SecretHistories.UI.ElementStack", true);
        var aspectsType = main.GetType("SecretHistories.Core.AspectsDictionary", true);
        var elementType = main.GetType("SecretHistories.Entities.Element", true);
        var getAspects = stackType.GetMethod("GetAspects", new[] { typeof(bool) });
        Require(getAspects != null && getAspects.ReturnType == aspectsType &&
            stackType.GetProperty("Quantity").PropertyType == typeof(int),
            "exact card aspect source");
        Require(aspectsType.GetConstructor(new[] { typeof(System.Collections.Generic.Dictionary<string, int>) }) != null &&
            aspectsType.GetMethod("DivideByQuantity", new[] { typeof(int) }) != null,
            "copyable per-card aspect levels");
        Require(elementType.GetProperty("Label").PropertyType == typeof(string) &&
            elementType.GetProperty("IsHidden").PropertyType == typeof(bool) &&
            elementType.GetMethod("IsValid", Type.EmptyTypes) != null &&
            elementType.GetMethod("GetSortGroup", Type.EmptyTypes).ReturnType == typeof(string) &&
            elementType.GetMethod("GetSortOrder", Type.EmptyTypes).ReturnType == typeof(string),
            "player-visible aspect labels, filtering and ordering");
        Console.WriteLine("FOUND card aspects: ElementStack.GetAspects(false), copied levels, Element visibility and sort keys");
        var reset = (MethodInfo)registry.GetMethod("ResolveGameReset").Invoke(null, null);
        Require(reset.DeclaringType.FullName == "SecretHistories.Services.StageHand" && reset.IsPrivate &&
            reset.Name == "CleanUpSceneContents" && reset.GetParameters().Length == 0 &&
            reset.ReturnType == typeof(void), "exact additive playfield reset hook");
        var ending = (MethodInfo)registry.GetMethod("ResolveEnding").Invoke(null, null);
        Require(ending.DeclaringType.FullName == "SecretHistories.UI.GameOverScreenController" &&
            ending.Name == "InitEnding" && ending.IsPrivate && !ending.IsStatic && ending.ReturnType == typeof(void) &&
            ending.GetParameters().Length == 1 &&
            ending.GetParameters()[0].ParameterType.FullName == "SecretHistories.Entities.Ending",
            "exact ending initialization hook");
        var endingController = ending.DeclaringType;
        Require(endingController.GetField("header").FieldType.FullName == "TMPro.TextMeshProUGUI" &&
            endingController.GetField("flavor").FieldType.FullName == "TMPro.TextMeshProUGUI" &&
            endingController.GetField("blackOverlay").FieldType.FullName == "UnityEngine.UI.Image",
            "exact displayed ending field bindings");
        Console.WriteLine("FOUND production registry: GameOverScreenController.InitEnding(Ending) and displayed TMP/fade fields");
        var completion = (MethodInfo)registry.GetMethod("ResolveCompletion").Invoke(null, null);
        Require(completion.DeclaringType.FullName == "SecretHistories.Entities.Situation" &&
            completion.Name == "TransitionToState" && !completion.IsStatic && completion.ReturnType == typeof(void) &&
            completion.GetParameters().Length == 1 &&
            completion.GetParameters()[0].ParameterType.FullName == "SecretHistories.States.SituationState",
            "exact completion transition hook");
        var stage = (MethodInfo)registry.GetMethod("ResolveStage").Invoke(null, null);
        Require(stage.DeclaringType.FullName == "SecretHistories.Entities.Situation" &&
            stage.Name == "StartRecipe" && !stage.IsStatic && stage.ReturnType == typeof(void) &&
            stage.GetParameters().Length == 1 &&
            stage.GetParameters()[0].ParameterType.FullName == "SecretHistories.Entities.Recipe",
            "exact linked stage hook");
        var execution = (MethodInfo)registry.GetMethod("ResolveExecution").Invoke(null, null);
        Require(execution.DeclaringType.FullName == "SecretHistories.Entities.Situation" &&
            execution.Name == "ExecuteCurrentRecipe" && !execution.IsStatic &&
            execution.ReturnType == typeof(void) && execution.GetParameters().Length == 0,
            "exact self-removing execution hook");
        var heartbeat = (MethodInfo)registry.GetMethod("ResolveHeartbeat").Invoke(null, null);
        Require(heartbeat.DeclaringType.FullName == "SecretHistories.UI.ElementStack" &&
            heartbeat.Name == "ExecuteHeartbeat" && !heartbeat.IsStatic && heartbeat.ReturnType == typeof(void) &&
            heartbeat.GetParameters().Length == 2 &&
            heartbeat.GetParameters()[0].ParameterType == typeof(float) &&
            heartbeat.GetParameters()[1].ParameterType == typeof(float), "exact heartbeat transition hook");
        var stack = main.GetType("SecretHistories.UI.ElementStack", true);
        Require(stack.GetMethod("GetToken", Type.EmptyTypes).ReturnType == token &&
            stack.GetProperty("Token").PropertyType == token,
            "direct existing-token API and allocating Token property both present");
        var shadow = stack.GetMethod("GetTimeshadow", Type.EmptyTypes).ReturnType;
        Require(shadow.FullName == "SecretHistories.Logic.Timeshadow" &&
            shadow.GetProperty("LifetimeRemaining").PropertyType == typeof(float),
            "exact Timeshadow boundary source");
        Console.WriteLine("FOUND production completion, linked-stage, self-removal and heartbeat hooks, Timeshadow boundary and ElementStack.GetToken direct read");
        System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(plugin.GetType("Blazon.Cultist.SituationObservation", true).TypeHandle);
        System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(plugin.GetType("Blazon.Cultist.TabletopObservation", true).TypeHandle);
        var observer = plugin.GetType("Blazon.Cultist.MenuObservation", true);
        foreach (var entry in new[] { new[] { "canTakeInput", "System.Boolean" }, new[] { "currentOverlay", "SecretHistories.UI.CanvasGroupFader" }, new[] { "menuNotifier", "SecretHistories.UI.NotificationWindow" } })
        {
            var type = entry[1] == "System.Boolean" ? typeof(bool) : main.GetType(entry[1], true);
            Require(observer.GetMethod("PrivateField").Invoke(null, new object[] { entry[0], type }) != null, "menu private field");
        }
        System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(plugin.GetType("Blazon.Cultist.TextWindowObservation", true).TypeHandle);
        var legacyObserver = plugin.GetType("Blazon.Cultist.LegacyObservation", true);
        System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(legacyObserver.TypeHandle);
        var legacyController = main.GetType("SecretHistories.UI.NewGameScreenController", true);
        foreach (var entry in new[] {
            new object[] { "selectedLegacy", typeof(int) },
            new object[] { "canInteract", typeof(bool) },
            new object[] { "AvailableLegaciesForEnding", typeof(System.Collections.Generic.List<>).MakeGenericType(main.GetType("SecretHistories.Entities.Legacy", true)) }
        })
            Require(legacyObserver.GetMethod("RequiredControllerField").Invoke(null,
                new object[] { entry[0], entry[1] }) != null, "legacy controller field " + entry[0]);
        var simple = main.GetType("SecretHistories.UI.ElementStackSimple", true);
        Require(simple.GetField("_element", BindingFlags.Instance | BindingFlags.NonPublic).FieldType.FullName == "SecretHistories.Entities.Element" &&
            simple.GetField("_quantity", BindingFlags.Instance | BindingFlags.NonPublic).FieldType == typeof(int) &&
            simple.GetField("text", BindingFlags.Instance | BindingFlags.NonPublic).FieldType.FullName == "TMPro.TextMeshProUGUI" &&
            simple.GetField("stackBadge", BindingFlags.Instance | BindingFlags.NonPublic).FieldType.FullName == "UnityEngine.GameObject" &&
            simple.GetField("stackCountText", BindingFlags.Instance | BindingFlags.NonPublic).FieldType.FullName == "TMPro.TextMeshProUGUI",
            "exact ElementStackSimple producer bindings");
        Require(legacyController.GetField("legacyButtons").FieldType.FullName == "UnityEngine.UI.Toggle[]" &&
            legacyController.GetField("legacyArtwork").FieldType.FullName == "UnityEngine.UI.Image[]" &&
            legacyController.GetField("elementsHolder").FieldType.FullName == "UnityEngine.RectTransform",
            "exact legacy choice and preview bindings");
        Console.WriteLine("FOUND bounded legacy controller list/index, Toggle arrays and ElementStackSimple producer fields");
        var settings = plugin.GetType("Blazon.Cultist.SettingObservation", true);
        var sliderType = main.GetType("SecretHistories.UI.SliderSettingControl", true);
        var tmp = Assembly.LoadFrom(Path.Combine(managed, "Unity.TextMeshPro.dll"));
        var unityUi = Assembly.LoadFrom(Path.Combine(managed, "UnityEngine.UI.dll"));
        foreach (var entry in new[] {
            new object[] { "SliderHint", tmp.GetType("TMPro.TextMeshProUGUI", true) },
            new object[] { "Slider", unityUi.GetType("UnityEngine.UI.Slider", true) },
            new object[] { "SliderValueLabel", tmp.GetType("TMPro.TextMeshProUGUI", true) }
        })
            Require(settings.GetMethod("RequiredField").Invoke(null,
                new object[] { sliderType, entry[0], entry[1] }) != null, "setting bound field " + entry[0]);
        var keybindType = main.GetType("KeybindSettingControl", true);
        Require(keybindType.GetField("ActionLabel").FieldType.FullName == "TMPro.TextMeshProUGUI", "keybind action label");
        Require(keybindType.GetField("keybindingInputField").FieldType.FullName == "TMPro.TMP_InputField", "keybind input field");
        Require(keybindType.GetField("keybindingInputField").FieldType.GetProperty("textComponent").PropertyType.FullName ==
            "TMPro.TMP_Text", "keybind rendered value field");
        var tabType = main.GetType("OptionsPanelTab", true);
        foreach (var entry in new[] {
            new object[] { "TabText", tmp.GetType("TMPro.TMP_Text", true) },
            new object[] { "TabImage", unityUi.GetType("UnityEngine.UI.Image", true) }
        })
            Require(settings.GetMethod("RequiredField").Invoke(null,
                new object[] { tabType, entry[0], entry[1] }) != null, "setting tab field " + entry[0]);
        var fromHit = settings.GetMethod("FromHit");
        Require(fromHit != null && fromHit.GetParameters().Length == 1 &&
            fromHit.GetParameters()[0].ParameterType.FullName == "UnityEngine.GameObject", "setting top-hit entry");
        Console.WriteLine("PASS: actual production registry resolution; no Unity objects instantiated and no patch installed");
        return 0;
    }
}
