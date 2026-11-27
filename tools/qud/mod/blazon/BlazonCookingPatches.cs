using System;
using System.Collections.Generic;
using System.Reflection;
using System.Reflection.Emit;
using HarmonyLib;
using XRL.UI;
using XRL.World.Parts;

namespace Blazon
{
    /// <summary>
    /// Hands Campfire.CookFromIngredients' own selection state to
    /// BlazonCooking. The selection lives only in that method's locals
    /// (Campfire.cs:898-977), so a transpiler inserts two calls around the
    /// ingredient loop's Popup.PickOption and changes nothing else:
    ///
    ///   BlazonCookingHooks.BeforePick(selected, limit, rows)   before the call
    ///   dup; BlazonCookingHooks.AfterPick(choice)              after it
    ///
    /// Both are stack-neutral; the game's arguments, result and branches are
    /// untouched. The locals are found by what the method does with them, and
    /// each is checked against its declared type: the selection is the one
    /// List&lt;bool&gt; the method creates, the limit is the int stored just
    /// before the CookingAndGathering_Spicer check, and the rows are the one
    /// List&lt;(int, GameObject, string)&gt; local. Anything unrecognized
    /// leaves the method exactly as it was and the ordinary popup surface
    /// speaks the picker. tools/qud/test/campfire runs this rewrite and the
    /// patch against the real Assembly-CSharp under Mono.
    /// </summary>
    [HarmonyPatch(typeof(Campfire), nameof(Campfire.CookFromIngredients))]
    public static class BlazonPatchCookingPicker
    {
        /// <summary>The mod is inert without BLAZON_SOCKET: leave the game's
        /// IL alone then.</summary>
        public static bool Prepare()
        {
            return BlazonBridge.Instance.Enabled;
        }

        public static IEnumerable<CodeInstruction> Transpiler(
            IEnumerable<CodeInstruction> instructions, MethodBase original)
        {
            List<CodeInstruction> code = new List<CodeInstruction>(instructions);
            try
            {
                List<CodeInstruction> observed = BlazonCookingIL.Rewrite(code,
                    BlazonCookingIL.LocalTypes(original));
                if (observed != null)
                {
                    return observed;
                }
                BlazonBridge.CountError("Campfire.CookFromIngredients transpiler",
                    new InvalidOperationException(
                        "ingredient picker loop not recognized; left unchanged"));
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("Campfire.CookFromIngredients transpiler", error);
            }
            return code;
        }

        /// <summary>Every exit, including an exception, ends the picker. A
        /// void finalizer rethrows whatever the method threw.</summary>
        public static void Finalizer()
        {
            try
            {
                BlazonCooking.Close(BlazonBridge.Instance);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("Campfire.CookFromIngredients exit", error);
            }
        }
    }

    /// <summary>Snapshot the exact title and option labels of the staged
    /// native call. Unstaged PickOption calls do not affect the observer.</summary>
    [HarmonyPatch(typeof(Popup), nameof(Popup.PickOption))]
    public static class BlazonPatchCookingPrompt
    {
        public static void Prefix(string Title, IReadOnlyList<string> Options)
        {
            try
            {
                if (BlazonBridge.Instance.Enabled)
                {
                    BlazonCooking.ExpectPopup(Title, Options);
                }
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("Popup.PickOption cooking recognition", error);
            }
        }
    }

    public static class BlazonCookingHooks
    {
        public static void BeforePick(List<bool> selected, int limit,
            List<ValueTuple<int, XRL.World.GameObject, string>> rows)
        {
            try
            {
                BlazonBridge bridge = BlazonBridge.Instance;
                if (!bridge.Enabled || selected == null || rows == null)
                {
                    return;
                }
                List<string> names = new List<string>(rows.Count);
                List<long> quantities = new List<long>(rows.Count);
                for (int i = 0; i < rows.Count; i++)
                {
                    names.Add(BlazonCooking.RowName(rows[i].Item3));
                    quantities.Add(rows[i].Item1);
                }
                BlazonCooking.Stage(bridge, selected, selected, limit, names, quantities);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("Campfire.CookFromIngredients picker", error);
            }
        }

        public static void AfterPick(int choice)
        {
            try
            {
                BlazonCooking.Picked(BlazonBridge.Instance, choice);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("Campfire.CookFromIngredients choice", error);
            }
        }
    }

    public static class BlazonCookingIL
    {
        public const string SpicerSkill = "CookingAndGathering_Spicer";

        public static readonly MethodInfo BeforePick =
            typeof(BlazonCookingHooks).GetMethod(nameof(BlazonCookingHooks.BeforePick));
        public static readonly MethodInfo AfterPick =
            typeof(BlazonCookingHooks).GetMethod(nameof(BlazonCookingHooks.AfterPick));

        private static readonly Type RowsType =
            typeof(List<ValueTuple<int, XRL.World.GameObject, string>>);

        /// <summary>The original method's local types by index, or null.</summary>
        public static Type[] LocalTypes(MethodBase original)
        {
            MethodBody body = original == null ? null : original.GetMethodBody();
            if (body == null)
            {
                return null;
            }
            IList<LocalVariableInfo> locals = body.LocalVariables;
            Type[] types = new Type[locals.Count];
            foreach (LocalVariableInfo local in locals)
            {
                if (local.LocalIndex >= 0 && local.LocalIndex < types.Length)
                {
                    types[local.LocalIndex] = local.LocalType;
                }
            }
            return types;
        }

        /// <summary>
        /// The instructions with the two hooks inserted around the ingredient
        /// loop's PickOption, or null when the method is not the shape this
        /// was written against. Never modifies the given instructions.
        /// </summary>
        public static List<CodeInstruction> Rewrite(List<CodeInstruction> code, IList<Type> localTypes)
        {
            if (code == null || localTypes == null || BeforePick == null || AfterPick == null)
            {
                return null;
            }
            ConstructorInfo newSelection = typeof(List<bool>).GetConstructor(Type.EmptyTypes);
            int selectionAt = -1;
            int spicerAt = -1;
            for (int i = 0; i < code.Count; i++)
            {
                if (code[i].opcode == OpCodes.Newobj && Equals(code[i].operand, newSelection))
                {
                    if (selectionAt >= 0)
                    {
                        return null;
                    }
                    selectionAt = i;
                }
                if (code[i].opcode == OpCodes.Ldstr && (code[i].operand as string) == SpicerSkill)
                {
                    if (spicerAt >= 0)
                    {
                        return null;
                    }
                    spicerAt = i;
                }
            }
            if (selectionAt < 0 || selectionAt + 1 >= code.Count || spicerAt < 3
                || spicerAt > selectionAt)
            {
                return null;
            }
            int selection = StoredLocal(code[selectionAt + 1], localTypes, typeof(List<bool>));
            // int limit = 2; if (The.Player.HasSkill(Spicer)) limit++;
            int limit = -1;
            for (int j = spicerAt - 1; j >= 1 && j >= spicerAt - 3; j--)
            {
                limit = StoredLocal(code[j], localTypes, typeof(int));
                if (limit >= 0)
                {
                    if (!LoadsIntConstant(code[j - 1]))
                    {
                        return null;
                    }
                    break;
                }
            }
            int rows = -1;
            for (int k = 0; k < localTypes.Count; k++)
            {
                if (localTypes[k] == RowsType)
                {
                    if (rows >= 0)
                    {
                        return null;
                    }
                    rows = k;
                }
            }
            if (selection < 0 || limit < 0 || rows < 0)
            {
                return null;
            }
            int pickAt = -1;
            bool readsSelection = false;
            bool readsRows = false;
            for (int i = selectionAt + 2; i < code.Count; i++)
            {
                if (IsPickOption(code[i]))
                {
                    pickAt = i;
                    break;
                }
                readsSelection |= LoadsLocal(code[i], selection);
                readsRows |= LoadsLocal(code[i], rows);
            }
            if (pickAt < 0 || pickAt + 1 >= code.Count || !readsSelection || !readsRows
                || HasTargets(code[pickAt]) || HasTargets(code[pickAt + 1]))
            {
                return null;
            }
            CodeInstruction loadSelection = LoadLocal(code, localTypes, selection);
            CodeInstruction loadLimit = LoadLocal(code, localTypes, limit);
            CodeInstruction loadRows = LoadLocal(code, localTypes, rows);
            if (loadSelection == null || loadLimit == null || loadRows == null)
            {
                return null;
            }
            List<CodeInstruction> result = new List<CodeInstruction>(code.Count + 6);
            for (int i = 0; i < code.Count; i++)
            {
                if (i != pickAt)
                {
                    result.Add(code[i]);
                    continue;
                }
                result.Add(loadSelection);
                result.Add(loadLimit);
                result.Add(loadRows);
                result.Add(new CodeInstruction(OpCodes.Call, BeforePick));
                result.Add(code[i]);
                result.Add(new CodeInstruction(OpCodes.Dup));
                result.Add(new CodeInstruction(OpCodes.Call, AfterPick));
            }
            return result;
        }

        private static bool IsPickOption(CodeInstruction instruction)
        {
            MethodInfo method = instruction.operand as MethodInfo;
            return instruction.opcode == OpCodes.Call && method != null
                && method.DeclaringType == typeof(Popup)
                && method.Name == nameof(Popup.PickOption)
                && method.ReturnType == typeof(int);
        }

        private static bool HasTargets(CodeInstruction instruction)
        {
            return (instruction.labels != null && instruction.labels.Count > 0)
                || (instruction.blocks != null && instruction.blocks.Count > 0);
        }

        private static bool LoadsIntConstant(CodeInstruction instruction)
        {
            OpCode op = instruction.opcode;
            return op == OpCodes.Ldc_I4 || op == OpCodes.Ldc_I4_S || op == OpCodes.Ldc_I4_M1
                || op == OpCodes.Ldc_I4_0 || op == OpCodes.Ldc_I4_1 || op == OpCodes.Ldc_I4_2
                || op == OpCodes.Ldc_I4_3 || op == OpCodes.Ldc_I4_4 || op == OpCodes.Ldc_I4_5
                || op == OpCodes.Ldc_I4_6 || op == OpCodes.Ldc_I4_7 || op == OpCodes.Ldc_I4_8;
        }

        /// <summary>The local index an instruction stores to when that local
        /// has exactly the given type, else -1.</summary>
        private static int StoredLocal(CodeInstruction instruction, IList<Type> localTypes, Type type)
        {
            int index = LocalIndex(instruction, OpCodes.Stloc_0, OpCodes.Stloc_1,
                OpCodes.Stloc_2, OpCodes.Stloc_3, OpCodes.Stloc_S, OpCodes.Stloc);
            return index >= 0 && TypeOf(instruction, localTypes, index) == type ? index : -1;
        }

        private static bool LoadsLocal(CodeInstruction instruction, int index)
        {
            return index >= 0 && LocalIndex(instruction, OpCodes.Ldloc_0, OpCodes.Ldloc_1,
                OpCodes.Ldloc_2, OpCodes.Ldloc_3, OpCodes.Ldloc_S, OpCodes.Ldloc) == index;
        }

        private static int LocalIndex(CodeInstruction instruction, OpCode zero, OpCode one,
            OpCode two, OpCode three, OpCode shortForm, OpCode longForm)
        {
            OpCode op = instruction.opcode;
            if (op == zero)
            {
                return 0;
            }
            if (op == one)
            {
                return 1;
            }
            if (op == two)
            {
                return 2;
            }
            if (op == three)
            {
                return 3;
            }
            if (op != shortForm && op != longForm)
            {
                return -1;
            }
            LocalBuilder builder = instruction.operand as LocalBuilder;
            if (builder != null)
            {
                return builder.LocalIndex;
            }
            if (instruction.operand is int || instruction.operand is short
                || instruction.operand is byte || instruction.operand is ushort
                || instruction.operand is sbyte)
            {
                return Convert.ToInt32(instruction.operand);
            }
            return -1;
        }

        private static Type TypeOf(CodeInstruction instruction, IList<Type> localTypes, int index)
        {
            LocalBuilder builder = instruction.operand as LocalBuilder;
            if (builder != null)
            {
                return builder.LocalType;
            }
            return index < localTypes.Count ? localTypes[index] : null;
        }

        /// <summary>A load of the local: the method's own LocalBuilder when
        /// one of its instructions carries it, the short form for 0-3.</summary>
        private static CodeInstruction LoadLocal(List<CodeInstruction> code,
            IList<Type> localTypes, int index)
        {
            foreach (CodeInstruction instruction in code)
            {
                LocalBuilder builder = instruction.operand as LocalBuilder;
                if (builder != null && builder.LocalIndex == index)
                {
                    if (index >= localTypes.Count || builder.LocalType != localTypes[index])
                    {
                        return null;
                    }
                    return new CodeInstruction(index < 256 ? OpCodes.Ldloc_S : OpCodes.Ldloc,
                        builder);
                }
            }
            switch (index)
            {
                case 0: return new CodeInstruction(OpCodes.Ldloc_0);
                case 1: return new CodeInstruction(OpCodes.Ldloc_1);
                case 2: return new CodeInstruction(OpCodes.Ldloc_2);
                case 3: return new CodeInstruction(OpCodes.Ldloc_3);
                default: return null;
            }
        }
    }
}
