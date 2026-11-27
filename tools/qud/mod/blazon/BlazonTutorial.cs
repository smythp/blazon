using System;
using System.Text;
using HarmonyLib;
using UnityEngine;

namespace Blazon
{
    /// <summary>
    /// Tutorial coach-mark narration. TutorialManager's semantic highlight
    /// methods carry the instruction text - the per-frame repaint loop and
    /// the tutorial popups both funnel through HighlightCell / HighlightByCID
    /// / Highlight (TutorialManager.Update, :810-818) - so postfixes on the
    /// two leaf methods emit, and prefixes on the delegating outer methods
    /// (HighlightObject delegates to HighlightCell, HighlightByCID to
    /// Highlight) stash the richer target identity for the leaf to use:
    /// exactly one emission per outer call, no double speech through
    /// delegation. Harmony postfix arguments retain the caller's by-value
    /// text rather than each method's locally replaced copy, so the postfix
    /// explicitly calls TutorialManager.hotkeyReplace before normalization.
    /// Normalization strips markup and the &lt;noframe&gt;/&lt;no message&gt;/
    /// &lt;nohighlight&gt; frame sentinels and collapses whitespace. The bridge deduplicates by
    /// normalized instruction plus target identity, which collapses the
    /// every-frame repaint; ClearHighlight funnels through
    /// Highlight(null, null, null) and retires, as does EndTutorial.
    ///
    /// Emission is deferred by two ticker frames. A new semantic list
    /// interrupts speech and flushes queued coach marks. During Embark,
    /// a scroller can activate just as the tutorial highlights a control,
    /// so the list announcement can cut off the queued welcome. Unity's
    /// script order between the scroller's Update and the tutorial's
    /// repaint can vary, so the leaf
    /// observation stashes the instruction and the ticker emits it once the
    /// stash is two frames old - after the list's own emission, so the
    /// coach mark queues behind the list announcement instead of under it.
    /// The stash ages by instruction text alone: a highlight whose cell
    /// target moves every frame still flushes, and the bridge's own key
    /// (instruction, kind, target) still decides instance churn. A clear is
    /// deferred the same way: many steps clear and repaint every frame, so
    /// a clear counts only when a whole ticker frame passes without a
    /// highlight replacing it.
    /// </summary>
    public static class BlazonTutorial
    {
        private static string pendingKind;
        private static string pendingTarget;

        private static long frame;
        private static string stashedInstruction;
        private static string stashedKind;
        private static string stashedTarget;
        private static long stashedPointer;
        private static long stashedFrame;
        private static bool stashedEmitted;

        /// <summary>A clear was observed this frame and no highlight has
        /// followed it yet. Ten tutorial steps call ClearHighlight at the
        /// top of every LateUpdate and repaint below it (GetBooks.cs:49 and
        /// :107, FightSnapjaw, ExploreJoppa...); clearing the stash on the
        /// clear alone would reset its age every frame and those coach marks
        /// would never emit. The clear takes effect at the next ticker frame
        /// unless a highlight has replaced it by then.</summary>
        private static bool pendingClear;

        /// <summary>The control-id prefix of a modern popup's menu items
        /// (QudTextMenuItem.cs); the tutorial highlights one of them with
        /// "&lt;no message&gt;" when it wants that command and nothing else
        /// (MoveToChest.cs:149-153).</summary>
        private const string PopupItemPrefix = "QudTextMenuItem:";

        /// <summary>How many ticker frames a stashed instruction waits before
        /// it is emitted; one is enough for a same-frame list emission to
        /// precede it, two leaves room for the script order to go either
        /// way.</summary>
        public const long DeferFrames = 2;

        /// <summary>Called from the ticker each frame: a delegation record
        /// stuck by an exception escaping the original method must not
        /// silence every later highlight.</summary>
        public static void BeginFrame()
        {
            pendingKind = null;
            pendingTarget = null;
        }

        /// <summary>Called from the ticker each frame before BeginFrame:
        /// emit the stashed instruction once it has aged DeferFrames.</summary>
        public static void Flush(BlazonBridge bridge)
        {
            frame++;
            if (pendingClear)
            {
                // A whole frame passed with the clear standing: the
                // instruction is over.
                pendingClear = false;
                ClearStash();
                bridge.EndTutorial();
                return;
            }
            if (stashedInstruction == null || stashedEmitted
                || frame - stashedFrame < DeferFrames)
            {
                return;
            }
            // A send that fails (runtime down) leaves the stash unemitted so
            // the next frame retries, as the undeferred repaint used to.
            stashedEmitted = bridge.EmitTutorial(stashedInstruction, stashedKind,
                stashedTarget, stashedPointer);
        }

        private static void Stash(string instruction, string kind, string target,
            long pointer)
        {
            pendingClear = false;
            if (instruction != stashedInstruction || pointer != stashedPointer)
            {
                stashedInstruction = instruction;
                stashedPointer = pointer;
                stashedFrame = frame;
                stashedEmitted = false;
            }
            else if (kind != stashedKind || target != stashedTarget)
            {
                // The same words on a new target are a new instance (the
                // bridge keys on target identity too): emit again once the
                // stash has aged, without restarting the age.
                stashedEmitted = false;
            }
            stashedKind = kind;
            stashedTarget = target;
        }

        private static void ClearStash()
        {
            stashedInstruction = null;
            stashedKind = null;
            stashedTarget = null;
            stashedPointer = 0;
            stashedEmitted = false;
        }

        /// <summary>A clear or a sentinel-only highlight: takes effect at
        /// the next ticker frame unless a highlight replaces it first.</summary>
        private static void DeferClear()
        {
            pendingClear = true;
        }

        /// <summary>
        /// The tutorial refused a selection (TutorialManager
        /// .AllowSelectedPopupCommand or .AllowOnSelected returned false)
        /// while a coach mark is live: repeat the coach mark. On the chest
        /// popup the tutorial can highlight "equip (auto)" and silently refuse
        /// Space when Qud's focus is on "get". On the name screen the intro
        /// step allows only Name, Back and Next, so Space on Pet is refused.
        /// </summary>
        public static void CommandRefused()
        {
            BlazonBridge bridge = BlazonBridge.Instance;
            if (!bridge.Enabled || stashedInstruction == null || !stashedEmitted)
            {
                return;
            }
            bridge.ReassertTutorial();
        }

        public static void PushTarget(string kind, string target)
        {
            pendingKind = kind;
            pendingTarget = target ?? "";
        }

        public static void PopTarget()
        {
            pendingKind = null;
            pendingTarget = null;
        }

        /// <summary>One leaf highlight call settled; speak it or retire.</summary>
        public static void ObserveLeaf(TutorialManager manager,
            string leafKind, string leafTarget, string text)
        {
            BlazonBridge bridge = BlazonBridge.Instance;
            if (!bridge.Enabled)
            {
                return;
            }
            string instruction = Normalize(manager.hotkeyReplace(text));
            string kind = pendingKind ?? leafKind;
            string target = pendingKind != null ? pendingTarget : (leafTarget ?? "");
            if (instruction.Length == 0)
            {
                // A sentinel-only highlight on a popup menu item is the
                // tutorial pointing at the command it wants, with no words:
                // the item's own label is the instruction, flagged so the
                // map says "the tutorial points at" it.
                if (kind == "control" && target.StartsWith(PopupItemPrefix)
                    && target.Length > PopupItemPrefix.Length)
                {
                    string label = BlazonMarkup.StripLabel(
                        target.Substring(PopupItemPrefix.Length));
                    if (label.Length > 0)
                    {
                        Stash(label, kind, target, 1);
                        return;
                    }
                }
                // A cleared or sentinel-only highlight with no pointable
                // target carries no instruction; whatever was live is over
                // unless a highlight follows within the frame.
                DeferClear();
                return;
            }
            Stash(instruction, kind, target, 0);
        }

        public static void Retire()
        {
            DeferClear();
        }

        /// <summary>Markup and frame sentinels out, whitespace collapsed.</summary>
        public static string Normalize(string text)
        {
            if (string.IsNullOrEmpty(text))
            {
                return "";
            }
            string plain = text
                .Replace("<noframe>", " ")
                .Replace("<no message>", " ")
                .Replace("<nohighlight>", " ");
            plain = BlazonMarkup.Strip(NameKeys(plain));
            StringBuilder collapsed = new StringBuilder(plain.Length);
            bool pendingSpace = false;
            foreach (char c in plain)
            {
                if (c >= '\ue000' && c <= '\uf8ff')
                {
                    // Private-use glyphs from the UI font. The ones the
                    // manager's hotkeyReplace writes for keyboard and mouse
                    // bindings (ControlManager.ConvertModifierGlyphs and
                    // the NavigationXYAxis glyph) need spoken names. Dropping
                    // them omits parts of commands such as right-click or
                    // Ctrl+Space. Skip other icons.
                    string word = GlyphWord(c);
                    if (word == null)
                    {
                        pendingSpace = collapsed.Length > 0;
                        continue;
                    }
                    if (pendingSpace)
                    {
                        collapsed.Append(' ');
                        pendingSpace = false;
                    }
                    collapsed.Append(word);
                    continue;
                }
                if (char.IsWhiteSpace(c))
                {
                    pendingSpace = collapsed.Length > 0;
                    continue;
                }
                if (pendingSpace)
                {
                    collapsed.Append(' ');
                    pendingSpace = false;
                }
                collapsed.Append(c);
            }
            return collapsed.ToString();
        }

        /// <summary>hotkeyReplace wraps each resolved binding as
        /// "{{hotkey|...}}" (ControlManager.getCommandInputFormatted). A
        /// binding made of a single punctuation character can be silent or
        /// misread in speech. Speak its key name, such as "backquote" for
        /// Rest until healed or "period" for the period key.</summary>
        public static string NameKeys(string text)
        {
            const string open = "{{hotkey|";
            int at = text.IndexOf(open, StringComparison.Ordinal);
            if (at < 0)
            {
                return text;
            }
            StringBuilder named = new StringBuilder(text.Length + 16);
            int pos = 0;
            while (at >= 0)
            {
                int start = at + open.Length;
                int close = text.IndexOf("}}", start, StringComparison.Ordinal);
                if (close < 0)
                {
                    break;
                }
                named.Append(text, pos, at - pos);
                string payload = text.Substring(start, close - start);
                named.Append(open).Append(NameKeyTokens(payload)).Append("}}");
                pos = close + 2;
                at = text.IndexOf(open, pos, StringComparison.Ordinal);
            }
            named.Append(text, pos, text.Length - pos);
            return named.ToString();
        }

        /// <summary>Split bindings at spaces and at the "+" between chord keys.
        /// Speak the name of each single punctuation token. For example, "`"
        /// is "backquote", "Keypad -" is "Keypad minus", and "Ctrl+`" is
        /// "Ctrl+backquote".</summary>
        public static string NameKeyTokens(string payload)
        {
            if (string.IsNullOrEmpty(payload))
            {
                return payload ?? "";
            }
            // A "+" is the chord separator only between two key tokens
            // ("Ctrl+Space"); at the start or end of a word, or beside a
            // space, it is the plus key itself ("Keypad +", numpad plus).
            StringBuilder named = new StringBuilder(payload.Length + 16);
            StringBuilder token = new StringBuilder();
            for (int i = 0; i < payload.Length; i++)
            {
                char c = payload[i];
                bool separator = c == '+' && i > 0 && i + 1 < payload.Length
                    && payload[i - 1] != ' ' && payload[i - 1] != '+'
                    && payload[i + 1] != ' ' && payload[i + 1] != '+';
                if (c == ' ' || separator)
                {
                    FlushKeyToken(named, token);
                    named.Append(c);
                    continue;
                }
                token.Append(c);
            }
            FlushKeyToken(named, token);
            return named.ToString();
        }

        private static void FlushKeyToken(StringBuilder named, StringBuilder token)
        {
            if (token.Length == 0)
            {
                return;
            }
            string word = token.Length == 1 ? KeyWord(token[0]) : null;
            named.Append(word ?? token.ToString());
            token.Length = 0;
        }

        /// <summary>The spoken name of a one-character punctuation key, or
        /// null for a letter, digit or anything a speech engine reads.</summary>
        public static string KeyWord(char c)
        {
            switch (c)
            {
                case '`': return "backquote";
                case '~': return "tilde";
                case '.': return "period";
                case ',': return "comma";
                case ';': return "semicolon";
                case '\'': return "apostrophe";
                case '-': return "minus";
                case '=': return "equals";
                case '[': return "left bracket";
                case ']': return "right bracket";
                case '\\': return "backslash";
                case '/': return "slash";
                case '*': return "asterisk";
                case '+': return "plus";
                default: return null;
            }
        }

        /// <summary>The word a UI-font glyph stands for in a coach mark, or
        /// null for a picture with no word. The codepoints are the ones
        /// ControlManager.ConvertModifierGlyphs substitutes for Ctrl, Alt,
        /// Shift, LMB and RMB in keyboard binding text, plus the
        /// NavigationXYAxis glyph (ControlManager.cs:1333, :2317-2320).</summary>
        public static string GlyphWord(char c)
        {
            switch (c)
            {
                case '\ue816': return "Ctrl";
                case '\ue818': return "Alt";
                case '\ue802': return "Shift";
                case '\ue809': return "left-click";
                case '\ue814': return "right-click";
                case '\ue80a': return "arrow keys";
                default: return null;
            }
        }
    }

    [HarmonyPatch(typeof(TutorialManager), nameof(TutorialManager.HighlightObject))]
    public static class BlazonPatchTutorialHighlightObject
    {
        public static void Prefix(XRL.World.GameObject go)
        {
            try
            {
                string name = go == null ? "" : BlazonMarkup.StripLabel(go.DisplayName);
                BlazonTutorial.PushTarget("object", name);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("TutorialManager.HighlightObject", error);
            }
        }

        public static void Postfix()
        {
            BlazonTutorial.PopTarget();
        }
    }

    [HarmonyPatch(typeof(TutorialManager), nameof(TutorialManager.HighlightByCID))]
    public static class BlazonPatchTutorialHighlightByCID
    {
        public static void Prefix(string CID)
        {
            try
            {
                BlazonTutorial.PushTarget("control", CID ?? "");
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("TutorialManager.HighlightByCID", error);
            }
        }

        public static void Postfix()
        {
            BlazonTutorial.PopTarget();
        }
    }

    [HarmonyPatch(typeof(TutorialManager), nameof(TutorialManager.HighlightCell))]
    public static class BlazonPatchTutorialHighlightCell
    {
        public static void Postfix(TutorialManager __instance, int x, int y, string text)
        {
            try
            {
                BlazonTutorial.ObserveLeaf(__instance, "cell", x + "," + y, text);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("TutorialManager.HighlightCell", error);
            }
        }
    }

    [HarmonyPatch(typeof(TutorialManager), nameof(TutorialManager.Highlight))]
    public static class BlazonPatchTutorialHighlight
    {
        public static void Postfix(TutorialManager __instance,
            RectTransform target, string text)
        {
            try
            {
                if (target == null && text == null)
                {
                    // ClearHighlight funnels through Highlight(null, null,
                    // null): the live instruction is over.
                    BlazonTutorial.Retire();
                    return;
                }
                if (target == null && text != null)
                {
                    // A HighlightByCID whose control did not resolve: the
                    // manager treats it as failed and immediately repaints
                    // through HighlightCell(0, 0, ...) (TutorialManager.cs
                    // :815-818). Emitting here too would alternate two
                    // identities every frame and defeat the dedupe.
                    return;
                }
                BlazonTutorial.ObserveLeaf(
                    __instance, "ui", target == null ? "" : target.name, text);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("TutorialManager.Highlight", error);
            }
        }
    }

    [HarmonyPatch(typeof(TutorialManager), nameof(TutorialManager.AllowSelectedPopupCommand))]
    public static class BlazonPatchTutorialPopupCommandGate
    {
        public static void Postfix(bool __result)
        {
            try
            {
                if (!__result)
                {
                    BlazonTutorial.CommandRefused();
                }
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("TutorialManager.AllowSelectedPopupCommand", error);
            }
        }
    }

    [HarmonyPatch(typeof(TutorialManager), nameof(TutorialManager.AllowOnSelected))]
    public static class BlazonPatchTutorialSelectionGate
    {
        public static void Postfix(bool __result)
        {
            try
            {
                if (!__result)
                {
                    BlazonTutorial.CommandRefused();
                }
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("TutorialManager.AllowOnSelected", error);
            }
        }
    }

    [HarmonyPatch(typeof(TutorialManager), nameof(TutorialManager.EndTutorial))]
    public static class BlazonPatchTutorialEnd
    {
        public static void Postfix()
        {
            try
            {
                BlazonTutorial.Retire();
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("TutorialManager.EndTutorial", error);
            }
        }
    }
}
