using System;
using SecretHistories.Entities;
using SecretHistories.Enums;
using SecretHistories.Logic;
using SecretHistories.Spheres;
using SecretHistories.States;
using SecretHistories.UI;

namespace Blazon.Cultist
{
    // Synchronous classifiers around the game's own calls. Harmony state may
    // retain identity only until the matching postfix; emitted facts do not.
    public static class EventObservation
    {
        public sealed class CompletionState
        {
            internal Situation Situation;
            internal Recipe Recipe;
            internal string ActionLabel, ResultLabel;
            public bool Armed { get { return Situation != null && Recipe != null; } }
        }

        public sealed class StageState
        {
            internal Situation Situation;
            internal Recipe PreviousRecipe, StartedRecipe;
            internal Token Token;
            internal Sphere Sphere;
            public bool Armed { get { return Situation != null && PreviousRecipe != null && StartedRecipe != null; } }
        }

        public sealed class ExecutionState
        {
            internal Situation Situation;
            internal Recipe Recipe;
            internal Token Token;
            internal string ActionLabel, ResultLabel;
            public bool Armed { get { return Situation != null && Recipe != null; } }
        }

        public sealed class HeartbeatState
        {
            internal ElementStack Stack;
            internal Timeshadow Shadow;
            internal Token Token;
            internal Sphere Sphere;
            internal Element PreviousElement;
            internal string PreviousId, PreviousLabel, ResultId;
            internal int Count;
            public bool Armed { get { return Stack != null && Shadow != null; } }
        }

        public static bool BeginCompletion(Situation situation, SituationState requested,
            Func<string, string> spriteLabel, out CompletionState state)
        {
            state = new CompletionState();
            if (situation == null || requested == null || situation.Defunct ||
                situation.StateIdentifier != StateEnum.RequiringExecution ||
                requested.Identifier != StateEnum.Complete) return false;
            var recipe = situation.LastExecutedRecipe;
            if (recipe == null || !recipe.IsValid() ||
                !ReferenceEquals(recipe, situation.CurrentRecipe)) return false;
            var verb = situation.Verb;
            string action, result;
            if (verb == null || !CardText.TryClean(verb.Label, out action, spriteLabel) ||
                String.IsNullOrWhiteSpace(action) || action == ".") return false;
            result = null;
            string candidate;
            if (CardText.TryClean(recipe.Label, out candidate, spriteLabel) &&
                !String.IsNullOrWhiteSpace(candidate) && candidate != "." &&
                !String.Equals(candidate, action, StringComparison.Ordinal)) result = candidate;
            state.Situation = situation; state.Recipe = recipe;
            state.ActionLabel = action; state.ResultLabel = result;
            return true;
        }

        public static EventNotice EndCompletion(Situation situation, CompletionState state)
        {
            if (state == null || !state.Armed || !ReferenceEquals(situation, state.Situation) ||
                !ReferenceEquals(situation.LastExecutedRecipe, state.Recipe) ||
                !ReferenceEquals(situation.CurrentRecipe, state.Recipe)) return null;
            // The exact requested Complete transition may synchronously
            // conclude a spontaneous situation. Prefix proved it live; a
            // returned call with the same executed recipe is still final.
            if (!situation.Defunct && situation.StateIdentifier != StateEnum.Complete) return null;
            return EventNotice.Completion(state.ActionLabel, state.ResultLabel);
        }

        public static bool BeginStage(Situation situation, Recipe started,
            out StageState state)
        {
            state = new StageState();
            if (situation == null || started == null || situation.Defunct ||
                situation.StateIdentifier != StateEnum.RequiringExecution) return false;
            var previous = situation.CurrentRecipe;
            if (previous == null || !previous.IsValid() || !started.IsValid() ||
                !ReferenceEquals(situation.LastExecutedRecipe, previous)) return false;
            Token token; Sphere sphere;
            if (!Visible(situation, out token, out sphere)) return false;
            state.Situation = situation; state.PreviousRecipe = previous;
            state.StartedRecipe = started; state.Token = token; state.Sphere = sphere;
            return true;
        }

        public static EventNotice EndStage(Situation situation, Recipe started,
            StageState state, Func<string, string> spriteLabel)
        {
            if (state == null || !state.Armed ||
                !ReferenceEquals(situation, state.Situation) ||
                !ReferenceEquals(started, state.StartedRecipe) || situation.Defunct ||
                situation.StateIdentifier != StateEnum.Ongoing) return null;
            Token token; Sphere sphere;
            if (!Visible(situation, out token, out sphere) ||
                !ReferenceEquals(token, state.Token) || !ReferenceEquals(sphere, state.Sphere)) return null;
            var fallback = situation.FallbackRecipe;
            var selected = situation.CurrentRecipe;
            if (fallback == null || selected == null || !fallback.IsValid() || !selected.IsValid() ||
                !ReferenceEquals(fallback, state.StartedRecipe) ||
                ReferenceEquals(selected, state.PreviousRecipe) ||
                fallback.Warmup <= 0 || situation.TimeRemaining <= 0) return null;
            string label;
            // Match RecipeNote.StartDescription: the start title can differ
            // from the result title. Do not manufacture a note to obtain it.
            var title = selected.StartLabel == "." ? selected.Label : selected.StartLabel;
            if (!CardText.TryClean(title, out label, spriteLabel) ||
                String.IsNullOrWhiteSpace(label) || label == ".") return null;
            return EventNotice.Stage(label);
        }

        public static bool BeginExecution(Situation situation,
            Func<string, string> spriteLabel, out ExecutionState state)
        {
            state = new ExecutionState();
            if (situation == null || situation.Defunct ||
                situation.StateIdentifier != StateEnum.RequiringExecution) return false;
            var recipe = situation.CurrentRecipe;
            if (recipe == null || !recipe.IsValid() || !String.IsNullOrEmpty(recipe.Ending)) return false;
            Token token; Sphere sphere;
            if (!Visible(situation, out token, out sphere)) return false;
            var verb = situation.Verb;
            string action;
            if (verb == null || !CardText.TryClean(verb.Label, out action, spriteLabel) ||
                String.IsNullOrWhiteSpace(action) || action == ".") return false;
            string result = null, candidate;
            if (CardText.TryClean(recipe.Label, out candidate, spriteLabel) &&
                !String.IsNullOrWhiteSpace(candidate) && candidate != "." &&
                !String.Equals(candidate, action, StringComparison.Ordinal)) result = candidate;
            state.Situation = situation; state.Recipe = recipe;
            state.Token = token;
            state.ActionLabel = action; state.ResultLabel = result;
            return true;
        }

        public static EventNotice EndExecution(Situation situation, ExecutionState state)
        {
            if (state == null || !state.Armed || !ReferenceEquals(situation, state.Situation) ||
                !situation.Defunct || !ReferenceEquals(situation.CurrentRecipe, state.Recipe) ||
                !ReferenceEquals(situation.LastExecutedRecipe, state.Recipe) ||
                !ReferenceEquals(situation.GetToken(), state.Token)) return null;
            return EventNotice.Completion(state.ActionLabel, state.ResultLabel);
        }

        public static bool BeginHeartbeat(ElementStack stack, float seconds,
            Func<string, string> spriteLabel, out HeartbeatState state)
        {
            state = new HeartbeatState();
            if (stack == null || Single.IsNaN(seconds) || Single.IsInfinity(seconds) || seconds <= 0 ||
                stack.Defunct || stack.Quantity <= 0) return false;
            var element = stack.Element;
            if (element == null || element.IsHidden || !element.Decays) return false;
            string previousId = stack.EntityId;
            if (String.IsNullOrEmpty(previousId) || element.Id != previousId) return false;
            string resultId = String.IsNullOrWhiteSpace(element.DecayTo) ? null : element.DecayTo;
            // A self-target refresh is not a card becoming something else or
            // disappearing. The shipped core definitions currently contain no
            // such target, but refusing it keeps the event semantics exact.
            if (resultId == previousId) return false;
            var shadow = stack.GetTimeshadow();
            if (shadow == null || shadow.LifetimeRemaining <= 0) return false;
            Token token; Sphere sphere;
            if (!Visible(stack, out token, out sphere)) return false;
            string previousLabel;
            if (!CardText.TryClean(element.Label, out previousLabel, spriteLabel) ||
                String.IsNullOrWhiteSpace(previousLabel) || previousLabel == ".") return false;
            state.Stack = stack; state.Shadow = shadow; state.Token = token; state.Sphere = sphere;
            state.PreviousElement = element;
            state.PreviousId = previousId; state.PreviousLabel = previousLabel;
            state.ResultId = resultId; state.Count = stack.Quantity;
            return true;
        }

        public static EventNotice EndHeartbeat(ElementStack stack, HeartbeatState state,
            Func<string, string> spriteLabel)
        {
            if (state == null || !state.Armed || !ReferenceEquals(stack, state.Stack) ||
                state.Shadow.LifetimeRemaining > 0) return null;
            if (state.ResultId == null)
            {
                // Retire makes Quantity read as zero and may retire the Token.
                // All player-visible facts were therefore captured in prefix.
                if (!stack.Defunct || !ReferenceEquals(stack.Element, state.PreviousElement) ||
                    stack.EntityId != state.PreviousId) return null;
                return EventNotice.Expiry(state.PreviousId, state.PreviousLabel, null, null, state.Count);
            }
            if (stack.Defunct || stack.Quantity != state.Count || stack.Quantity <= 0 ||
                ReferenceEquals(stack.GetTimeshadow(), state.Shadow)) return null;
            Token token; Sphere sphere;
            if (!Visible(stack, out token, out sphere) || !ReferenceEquals(token, state.Token) ||
                !ReferenceEquals(sphere, state.Sphere)) return null;
            var element = stack.Element;
            if (element == null || element.IsHidden || element.Id != state.ResultId ||
                stack.EntityId != state.ResultId) return null;
            string label;
            if (!CardText.TryClean(element.Label, out label, spriteLabel) ||
                String.IsNullOrWhiteSpace(label) || label == ".") return null;
            string resource = ExpectedRecovery(state.PreviousId);
            if (resource == state.ResultId)
                return EventNotice.Recovery(resource, label, state.PreviousId, state.Count);
            return EventNotice.Expiry(state.PreviousId, state.PreviousLabel,
                state.ResultId, label, state.Count);
        }

        private static string ExpectedRecovery(string from)
        {
            switch (from)
            {
                case "concentration": return "reason";
                case "passionexhausted": return "passion";
                case "disillusionment": return "passion";
                case "fatigue": return "health";
                default: return null;
            }
        }

        private static bool Visible(ElementStack stack, out Token token, out Sphere sphere)
        {
            token = null; sphere = null;
            if (stack.IsShrouded) return false;
            // GetToken is the direct existing-token read. The Token property
            // allocates a NullToken when the backing token is absent.
            token = stack.GetToken();
            if (ReferenceEquals(token, null) || token.Defunct) return false;
            sphere = token.Sphere;
            return !ReferenceEquals(sphere, null) && !sphere.Defunct &&
                !sphere.Shrouded && !sphere.ContentsHidden;
        }

        private static bool Visible(Situation situation, out Token token, out Sphere sphere)
        {
            token = null; sphere = null;
            if (situation.IsShrouded) return false;
            // Situation.Token creates a NullToken when no token exists.
            token = situation.GetToken();
            if (ReferenceEquals(token, null) || token.Defunct) return false;
            sphere = token.Sphere;
            return !ReferenceEquals(sphere, null) && !sphere.Defunct &&
                !sphere.Shrouded && !sphere.ContentsHidden;
        }
    }
}
