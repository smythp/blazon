using System.Collections.Generic;

// The smallest stand-ins for what BlazonPopupInput.cs and BlazonBridge.cs
// name, with the shapes the decompile shows (repos/qud/decomp):
//
//   Qud.UI/QudMenuItem.cs    struct: text, command, hotkey
//   ControlManager.cs        global namespace;
//                            getCommandInputDescription(string id,
//                            bool mapGlyphs = true, ...) at :1315
//   XRL.UI/Options.cs        static bool ModernUI at :34
//
// ControlManager answers from a table the test sets, standing in for the
// player's current bindings, and records what it was asked.

namespace UnityEngine
{
    public static class Debug
    {
        public static void Log(object message) { }
        public static void LogWarning(object message) { System.Console.Error.WriteLine(message); }
    }
}

namespace Qud.UI
{
    public struct QudMenuItem
    {
        public string text;
        public string command;
        public string hotkey;
    }
}

namespace XRL.UI
{
    public class Options
    {
        public static bool ModernUI;
    }
}

public class ControlManager
{
    public static Dictionary<string, string> Descriptions = new Dictionary<string, string>();
    public static List<string> Asked = new List<string>();

    public static string getCommandInputDescription(string id, bool mapGlyphs = true,
        bool allowAlt = false)
    {
        Asked.Add(id + ":" + mapGlyphs);
        string description;
        return Descriptions.TryGetValue(id, out description) ? description : "";
    }
}
