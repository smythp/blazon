using System;
using System.Reflection;
using HarmonyLib;
using TMPro;
using SecretHistories.UI;
using SecretHistories.Entities;
using SecretHistories.States;
using SecretHistories.Infrastructure;
using UnityEngine.EventSystems;

namespace Blazon.Cultist
{
    public static class PatchRegistry
    {
        public const string RawTarget = "TMPro.TMP_Text.set_text(System.String)";
        public static MethodInfo ResolveRaw()
        {
            var method = AccessTools.PropertySetter(typeof(TMP_Text), "text");
            if (method == null || method.DeclaringType != typeof(TMP_Text) || method.IsStatic ||
                method.ReturnType != typeof(void) || method.GetParameters().Length != 1 ||
                method.GetParameters()[0].ParameterType != typeof(string))
                throw new MissingMethodException(RawTarget);
            return method;
        }
        public static MethodInfo ResolvePointer(string name)
        {
            if (name != "OnPointerEnter" && name != "OnPointerExit") throw new ArgumentException("Unknown pointer hook");
            var method = typeof(Token).GetMethod(name, new[] { typeof(PointerEventData) });
            if (method == null || method.DeclaringType != typeof(Token) || method.IsStatic || method.ReturnType != typeof(void))
                throw new MissingMethodException("SecretHistories.UI.Token." + name);
            return method;
        }
        public static MethodInfo ResolveMenu(string name)
        {
            if (name != "UpdateAndShowMenu" && name != "OnDestroy") throw new ArgumentException("Unknown menu hook");
            var method = typeof(MenuScreenController).GetMethod(name, BindingFlags.Instance | BindingFlags.NonPublic,
                null, Type.EmptyTypes, null);
            if (method == null || method.DeclaringType != typeof(MenuScreenController) || method.ReturnType != typeof(void))
                throw new MissingMethodException("MenuScreenController." + name);
            return method;
        }
        public static MethodInfo ResolveLegacyStart()
        {
            var method = typeof(NewGameScreenController).GetMethod("Start", BindingFlags.Instance | BindingFlags.NonPublic,
                null, Type.EmptyTypes, null);
            if (method == null || method.DeclaringType != typeof(NewGameScreenController) || method.IsStatic ||
                method.ReturnType != typeof(void))
                throw new MissingMethodException("NewGameScreenController.Start");
            return method;
        }
        public static MethodInfo ResolveSituation(string name)
        {
            if (name != "PayloadRequestsShow" && name != "Retire") throw new ArgumentException("Unknown Situation hook");
            var method = typeof(SituationWindow).GetMethod(name, BindingFlags.Instance | BindingFlags.Public,
                null, name == "PayloadRequestsShow" ? new[] { typeof(UnityEngine.Vector3) } : Type.EmptyTypes, null);
            if (method == null || method.DeclaringType != typeof(SituationWindow) || method.ReturnType != typeof(void))
                throw new MissingMethodException("SituationWindow." + name);
            return method;
        }
        public static MethodInfo ResolveStatusCount()
        {
            var method = typeof(StatusBarElementCount).GetMethod("SetCount", BindingFlags.Instance | BindingFlags.Public,
                null, new[] { typeof(AspectsInContext) }, null);
            if (method == null || method.DeclaringType != typeof(StatusBarElementCount) || method.IsStatic ||
                method.ReturnType != typeof(void) || method.GetParameters().Length != 1)
                throw new MissingMethodException("StatusBarElementCount.SetCount(AspectsInContext)");
            return method;
        }
        public static MethodInfo ResolveCompletion()
        {
            var method = typeof(Situation).GetMethod("TransitionToState",
                BindingFlags.Instance | BindingFlags.Public, null,
                new[] { typeof(SituationState) }, null);
            if (method == null || method.DeclaringType != typeof(Situation) || method.IsStatic ||
                method.ReturnType != typeof(void) || method.GetParameters().Length != 1 ||
                method.GetParameters()[0].ParameterType != typeof(SituationState))
                throw new MissingMethodException("Situation.TransitionToState(SituationState)");
            return method;
        }
        public static MethodInfo ResolveStage()
        {
            var method = typeof(Situation).GetMethod("StartRecipe",
                BindingFlags.Instance | BindingFlags.Public, null,
                new[] { typeof(Recipe) }, null);
            if (method == null || method.DeclaringType != typeof(Situation) || method.IsStatic ||
                method.ReturnType != typeof(void) || method.GetParameters().Length != 1 ||
                method.GetParameters()[0].ParameterType != typeof(Recipe))
                throw new MissingMethodException("Situation.StartRecipe(Recipe)");
            return method;
        }
        public static MethodInfo ResolveExecution()
        {
            var method = typeof(Situation).GetMethod("ExecuteCurrentRecipe",
                BindingFlags.Instance | BindingFlags.Public, null, Type.EmptyTypes, null);
            if (method == null || method.DeclaringType != typeof(Situation) || method.IsStatic ||
                method.ReturnType != typeof(void))
                throw new MissingMethodException("Situation.ExecuteCurrentRecipe()");
            return method;
        }
        public static MethodInfo ResolveHeartbeat()
        {
            var method = typeof(ElementStack).GetMethod("ExecuteHeartbeat",
                BindingFlags.Instance | BindingFlags.Public, null,
                new[] { typeof(float), typeof(float) }, null);
            if (method == null || method.DeclaringType != typeof(ElementStack) || method.IsStatic ||
                method.ReturnType != typeof(void) || method.GetParameters().Length != 2 ||
                method.GetParameters()[0].ParameterType != typeof(float) ||
                method.GetParameters()[1].ParameterType != typeof(float))
                throw new MissingMethodException("ElementStack.ExecuteHeartbeat(float,float)");
            return method;
        }
        public static MethodInfo ResolveGameReset()
        {
            var method = typeof(SecretHistories.Services.StageHand).GetMethod("CleanUpSceneContents",
                BindingFlags.Instance | BindingFlags.NonPublic, null, Type.EmptyTypes, null);
            if (method == null || method.DeclaringType != typeof(SecretHistories.Services.StageHand) ||
                method.IsStatic || method.ReturnType != typeof(void))
                throw new MissingMethodException("StageHand.CleanUpSceneContents");
            return method;
        }
        public static MethodInfo ResolveEnding()
        {
            var method = typeof(GameOverScreenController).GetMethod("InitEnding",
                BindingFlags.Instance | BindingFlags.NonPublic, null,
                new[] { typeof(Ending) }, null);
            if (method == null || method.DeclaringType != typeof(GameOverScreenController) ||
                method.IsStatic || method.ReturnType != typeof(void) || method.GetParameters().Length != 1 ||
                method.GetParameters()[0].ParameterType != typeof(Ending))
                throw new MissingMethodException("GameOverScreenController.InitEnding(Ending)");
            return method;
        }
        public static void Install(Harmony harmony, Action<string> log)
        {
            InstallOne(harmony, log, "StageHand.CleanUpSceneContents", ResolveGameReset, "GameResetPostfix");
            InstallOne(harmony, log, "GameOverScreenController.InitEnding(Ending)", ResolveEnding, "EndingPostfix");
            InstallOne(harmony, log, "SituationWindow.PayloadRequestsShow(Vector3)", () => ResolveSituation("PayloadRequestsShow"), "SituationPostfix");
            InstallOne(harmony, log, "SituationWindow.Retire", () => ResolveSituation("Retire"), "SituationRetiredPostfix");
            InstallOne(harmony, log, "MenuScreenController.UpdateAndShowMenu", () => ResolveMenu("UpdateAndShowMenu"), "MenuPostfix");
            InstallOne(harmony, log, "MenuScreenController.OnDestroy", () => ResolveMenu("OnDestroy"), "MenuDestroyedPostfix");
            InstallOne(harmony, log, "NewGameScreenController.Start", ResolveLegacyStart, "LegacyStartedPostfix");
            InstallOne(harmony, log, RawTarget, ResolveRaw, "RawPostfix");
            InstallOne(harmony, log, "SecretHistories.UI.Token.OnPointerEnter(PointerEventData)",
                () => ResolvePointer("OnPointerEnter"), "EnterPostfix");
            InstallOne(harmony, log, "SecretHistories.UI.Token.OnPointerExit(PointerEventData)",
                () => ResolvePointer("OnPointerExit"), "ExitPostfix");
            InstallOne(harmony, log, "StatusBarElementCount.SetCount(AspectsInContext)",
                ResolveStatusCount, "CounterPostfix");
            InstallPair(harmony, log, "Situation.TransitionToState(SituationState)",
                ResolveCompletion, "CompletionPrefix", "CompletionPostfix");
            InstallPair(harmony, log, "Situation.StartRecipe(Recipe)",
                ResolveStage, "StagePrefix", "StagePostfix");
            InstallPair(harmony, log, "Situation.ExecuteCurrentRecipe()",
                ResolveExecution, "ExecutionPrefix", "ExecutionPostfix");
            InstallPair(harmony, log, "ElementStack.ExecuteHeartbeat(float,float)",
                ResolveHeartbeat, "HeartbeatPrefix", "HeartbeatPostfix");
        }
        private static void InstallPair(Harmony harmony, Action<string> log, string label,
            Func<MethodInfo> resolve, string prefixName, string postfixName)
        {
            try
            {
                var target = resolve();
                var prefix = typeof(CultistPlugin).GetMethod(prefixName, BindingFlags.Static | BindingFlags.Public);
                var postfix = typeof(CultistPlugin).GetMethod(postfixName, BindingFlags.Static | BindingFlags.Public);
                if (prefix == null || postfix == null) throw new MissingMethodException("event callback");
                harmony.Patch(target, prefix: new HarmonyMethod(prefix), postfix: new HarmonyMethod(postfix));
                var patches = Harmony.GetPatchInfo(target);
                int prefixes = 0, postfixes = 0;
                if (patches != null)
                {
                    foreach (var patch in patches.Prefixes)
                        if (patch.owner == harmony.Id && patch.PatchMethod == prefix) prefixes++;
                    foreach (var patch in patches.Postfixes)
                        if (patch.owner == harmony.Id && patch.PatchMethod == postfix) postfixes++;
                }
                if (prefixes != 1 || postfixes != 1)
                    throw new InvalidOperationException("prefix/postfix not registered exactly once");
                log(label + ": installed prefix+postfix");
            }
            catch (Exception error)
            {
                log(label + ": failed: " + error.GetType().Name + ": " + error.Message);
                throw;
            }
        }
        private static void InstallOne(Harmony harmony, Action<string> log, string label, Func<MethodInfo> resolve, string callback)
        {
            try
            {
                var target = resolve();
                var postfix = typeof(CultistPlugin).GetMethod(callback, BindingFlags.Static | BindingFlags.Public);
                harmony.Patch(target, postfix: new HarmonyMethod(postfix));
                var patches = Harmony.GetPatchInfo(target);
                bool installed = false;
                if (patches != null)
                    foreach (var patch in patches.Postfixes)
                        if (patch.owner == harmony.Id && patch.PatchMethod == postfix) installed = true;
                if (!installed) throw new InvalidOperationException("postfix not registered");
                log(label + ": installed postfix");
            }
            catch (Exception error)
            {
                log(label + ": failed: " + error.GetType().Name + ": " + error.Message);
                throw;
            }
        }
    }
}
