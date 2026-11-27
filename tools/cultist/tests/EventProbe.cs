using System;
using Blazon.Cultist;
using SecretHistories.Entities;
using SecretHistories.Enums;
using SecretHistories.Logic;
using SecretHistories.Spheres;
using SecretHistories.States;
using SecretHistories.UI;

public static class EventProbe
{
    private static void Assert(bool value, string reason)
    { if (!value) throw new Exception("event probe: " + reason); }

    private static Situation CompletionHost(StateEnum state, StateEnum requested,
        out SituationState target, out EventObservation.CompletionState armed)
    {
        var recipe = new Recipe { Label = "A Contract Completed" };
        var situation = new Situation {
            StateIdentifier = state, CurrentRecipe = recipe, LastExecutedRecipe = recipe,
            Verb = new Verb { Label = "Work" }, IsOpen = false
        };
        target = new SituationState { Identifier = requested };
        EventObservation.BeginCompletion(situation, target, id => null, out armed);
        return situation;
    }

    private static ElementStack HeartbeatHost(string from, string label, string to,
        int count = 1, float remaining = 0.01f)
    {
        var sphere = new Sphere();
        var token = new Token { Sphere = sphere };
        var stack = new ElementStack {
            Quantity = count,
            Element = new Element { Id = from, Label = label, DecayTo = to, Decays = true },
            Shadow = new Timeshadow(60, remaining, false)
        };
        stack.SetToken(token);
        return stack;
    }

    private static Situation VisibleSituation(Recipe recipe, StateEnum state)
    {
        var sphere = new Sphere();
        var token = new Token { Sphere = sphere };
        return new Situation {
            StateIdentifier = state, CurrentRecipe = recipe, FallbackRecipe = recipe,
            LastExecutedRecipe = recipe, Verb = new Verb { Label = "Work" },
            Token = token, TimeRemaining = recipe.Warmup
        };
    }

    public static void Run()
    {
        SituationState target;
        EventObservation.CompletionState completion;
        var situation = CompletionHost(StateEnum.RequiringExecution, StateEnum.Complete, out target, out completion);
        Assert(completion.Armed, "real final invocation arms with closed window");
        situation.StateIdentifier = StateEnum.Complete;
        var notice = EventObservation.EndCompletion(situation, completion);
        Assert(notice != null && notice.Kind == EventNoticeKind.Completion &&
            notice.ActionLabel == "Work" && notice.ResultLabel == "A Contract Completed", "completion fact");
        Assert(EventObservation.EndCompletion(situation, new EventObservation.CompletionState()) == null,
            "outer nested postfix cannot repeat");

        foreach (var pair in new[] {
            new[] { StateEnum.Complete, StateEnum.Complete },
            new[] { StateEnum.Halting, StateEnum.Complete },
            new[] { StateEnum.RequiringExecution, StateEnum.RequiringExecution }
        })
        {
            CompletionHost(pair[0], pair[1], out target, out completion);
            Assert(!completion.Armed, "load halt and nonfinal transitions excluded " + pair[0]);
        }
        situation = CompletionHost(StateEnum.RequiringExecution, StateEnum.Complete, out target, out completion);
        situation.CurrentRecipe = new Recipe(); situation.StateIdentifier = StateEnum.Complete;
        Assert(EventObservation.EndCompletion(situation, completion) == null, "nested recipe replacement excluded");
        situation = CompletionHost(StateEnum.RequiringExecution, StateEnum.Complete, out target, out completion);
        situation.Defunct = true; situation.StateIdentifier = StateEnum.Complete;
        Assert(EventObservation.EndCompletion(situation, completion) != null,
            "exact final transition survives synchronous retirement");

        // The two captured shapes both execute one recipe and commit a
        // different, positive-duration visible phase on the same situation.
        foreach (var labels in new[] {
            new[] { "The Price of Joy", "Sickness" },
            new[] { "A Trembling in the Air", "I Am Seeing Things" }
        })
        {
            var previous = new Recipe { Label = labels[0], Warmup = 15 };
            var next = new Recipe { Label = labels[1], Warmup = 60 };
            situation = VisibleSituation(previous, StateEnum.RequiringExecution);
            EventObservation.StageState stage;
            Assert(EventObservation.BeginStage(situation, next, out stage),
                "captured linked stage arms " + labels[1]);
            situation.FallbackRecipe = situation.CurrentRecipe = next;
            situation.StateIdentifier = StateEnum.Ongoing; situation.TimeRemaining = 60;
            notice = EventObservation.EndStage(situation, next, stage, id => null);
            Assert(notice != null && notice.Kind == EventNoticeKind.Stage &&
                notice.StageLabel == labels[1], "localized committed stage " + labels[1]);
        }

        // A synchronous zero-time link may nest StartRecipe calls. Only the
        // innermost call that owns the stable timed fallback may announce.
        var first = new Recipe { Label = "First", Warmup = 10 };
        var zero = new Recipe { Label = ".", Warmup = 0 };
        var timed = new Recipe { Label = "Sickness", Warmup = 60 };
        situation = VisibleSituation(first, StateEnum.RequiringExecution);
        EventObservation.StageState outer, inner;
        Assert(EventObservation.BeginStage(situation, zero, out outer), "outer zero link arms");
        situation.CurrentRecipe = situation.LastExecutedRecipe = zero;
        Assert(EventObservation.BeginStage(situation, timed, out inner), "nested timed link arms");
        situation.FallbackRecipe = situation.CurrentRecipe = timed;
        situation.StateIdentifier = StateEnum.Ongoing; situation.TimeRemaining = 60;
        Assert(EventObservation.EndStage(situation, timed, inner, id => null) != null,
            "nested stable timed link announces once");
        Assert(EventObservation.EndStage(situation, zero, outer, id => null) == null,
            "outer zero link cannot duplicate nested stage");

        situation = VisibleSituation(timed, StateEnum.RequiringExecution);
        Assert(EventObservation.BeginStage(situation, timed, out outer), "self-loop can arm before commit");
        situation.StateIdentifier = StateEnum.Ongoing; situation.TimeRemaining = 60;
        Assert(EventObservation.EndStage(situation, timed, outer, id => null) == null,
            "same-recipe loop is not a new stage");
        situation = VisibleSituation(first, StateEnum.Ongoing);
        Assert(!EventObservation.BeginStage(situation, timed, out outer), "loaded ongoing state is silent");
        situation = VisibleSituation(first, StateEnum.RequiringExecution);
        situation.Token.Sphere.Shrouded = true;
        Assert(!EventObservation.BeginStage(situation, timed, out outer), "hidden stage is silent");

        var removable = new Recipe { Label = "The Last Result", Warmup = 30 };
        situation = VisibleSituation(removable, StateEnum.RequiringExecution);
        EventObservation.ExecutionState execution;
        Assert(EventObservation.BeginExecution(situation, id => null, out execution),
            "visible non-ending execution arms");
        Assert(EventObservation.EndExecution(situation, execution) == null,
            "ordinary execution does not preempt final or linked hooks");
        situation.LastExecutedRecipe = removable; situation.Defunct = true;
        notice = EventObservation.EndExecution(situation, execution);
        Assert(notice != null && notice.Kind == EventNoticeKind.Completion &&
            notice.ActionLabel == "Work" && notice.ResultLabel == "The Last Result",
            "self-removing successful execution is a completion");
        situation = VisibleSituation(removable, StateEnum.RequiringExecution);
        Assert(EventObservation.BeginExecution(situation, id => null, out execution),
            "identity mismatch case arms");
        situation.LastExecutedRecipe = removable; situation.Defunct = true;
        situation.Token = new Token { Sphere = new Sphere() };
        Assert(EventObservation.EndExecution(situation, execution) == null,
            "replacement token cannot claim self-removal");
        var endingRecipe = new Recipe { Label = "Victory", Warmup = 30, Ending = "victory" };
        situation = VisibleSituation(endingRecipe, StateEnum.RequiringExecution);
        Assert(!EventObservation.BeginExecution(situation, id => null, out execution),
            "ending recipe owns its ending screen");
        situation = VisibleSituation(removable, StateEnum.RequiringExecution);
        situation.Defunct = true;
        Assert(!EventObservation.BeginExecution(situation, id => null, out execution),
            "pre-defunct execution is silent");
        situation = VisibleSituation(removable, StateEnum.RequiringExecution);
        situation.Token.Sphere.Shrouded = true;
        Assert(!EventObservation.BeginExecution(situation, id => null, out execution),
            "hidden execution is silent");

        // A missing token must stay missing. The game's Token property can
        // create a NullToken with a default sphere; only GetToken is a read.
        situation = VisibleSituation(first, StateEnum.RequiringExecution);
        situation.Token = null; situation.RejectTokenPropertyRead = true;
        Assert(!EventObservation.BeginStage(situation, timed, out outer) &&
            !EventObservation.BeginExecution(situation, id => null, out execution) &&
            situation.GetToken() == null, "observation does not create absent token state");
        situation = VisibleSituation(removable, StateEnum.RequiringExecution);
        Assert(EventObservation.BeginExecution(situation, id => null, out execution), "removal arms before token is lost");
        situation.Defunct = true; situation.Token = null; situation.RejectTokenPropertyRead = true;
        Assert(EventObservation.EndExecution(situation, execution) == null && situation.GetToken() == null,
            "post-removal identity check does not create a replacement token");

        var titled = new Recipe { Label = "Illness resolved", StartLabel = "Illness begins", Warmup = 60 };
        situation = VisibleSituation(first, StateEnum.RequiringExecution);
        EventObservation.BeginStage(situation, titled, out outer);
        situation.FallbackRecipe = situation.CurrentRecipe = titled;
        situation.StateIdentifier = StateEnum.Ongoing; situation.TimeRemaining = 60;
        notice = EventObservation.EndStage(situation, titled, outer, id => null);
        Assert(notice != null && notice.StageLabel == "Illness begins",
            "starting phase title does not announce its future result title");

        foreach (var pair in new[] {
            new[] { "concentration", "reason" },
            new[] { "passionexhausted", "passion" },
            new[] { "disillusionment", "passion" },
            new[] { "fatigue", "health" }
        })
        {
            var stack = HeartbeatHost(pair[0], pair[0], pair[1], 2);
            EventObservation.HeartbeatState heartbeat;
            Assert(EventObservation.BeginHeartbeat(stack, 0.01f, id => null, out heartbeat),
                "eligible recovery arms " + pair[0]);
            heartbeat.Shadow.SpendTime(0.01f);
            stack.Shadow = new Timeshadow(0, 0, false);
            stack.Element = new Element { Id = pair[1], Label = pair[1] == "reason" ? "Reason" :
                pair[1] == "passion" ? "Passion" : "Health" };
            notice = EventObservation.EndHeartbeat(stack, heartbeat, id => null);
            Assert(notice != null && notice.Kind == EventNoticeKind.Recovery &&
                notice.ResourceId == pair[1] && notice.FromId == pair[0] && notice.Count == 2,
                "exact recovery fact without duplicate expiry " + pair[0]);
        }

        EventObservation.HeartbeatState state;
        var guarded = HeartbeatHost("contentment", "Contentment", null);
        Assert(!EventObservation.BeginHeartbeat(guarded, 0, id => null, out state) &&
            !EventObservation.BeginHeartbeat(guarded, -1, id => null, out state) &&
            !EventObservation.BeginHeartbeat(guarded, Single.NaN, id => null, out state) &&
            !EventObservation.BeginHeartbeat(guarded, Single.PositiveInfinity, id => null, out state),
            "nonpositive and nonfinite seconds excluded");
        guarded = HeartbeatHost("contentment", "Contentment", null, remaining: 0);
        Assert(!EventObservation.BeginHeartbeat(guarded, 1, id => null, out state),
            "loaded already-expired state excluded");
        guarded = HeartbeatHost("restlessness", "Restlessness", "restlessness");
        Assert(!EventObservation.BeginHeartbeat(guarded, 1, id => null, out state),
            "self-target refresh excluded");
        foreach (int hidden in new[] { 1, 2, 3, 4 })
        {
            guarded = HeartbeatHost("contentment", "Contentment", null);
            if (hidden == 1) guarded.IsShrouded = true;
            if (hidden == 2) guarded.GetToken().Sphere.Shrouded = true;
            if (hidden == 3)
            {
                // The base stub has visible contents; use the threshold subtype
                // to exercise ContentsHidden without reading a label.
                guarded.GetToken().Sphere = new ThresholdSphere { Hidden = true };
            }
            if (hidden == 4)
            { guarded.Element.IsHidden = true; guarded.Element.ThrowOnLabelRead = true; }
            Assert(!EventObservation.BeginHeartbeat(guarded, 1, id => null, out state),
                "hidden input boundary " + hidden);
        }

        // Timeshadow spends integer centiseconds. A 0.009 second heartbeat
        // spends no tick and must not be guessed to cross a 0.01 boundary.
        guarded = HeartbeatHost("contentment", "Contentment", null);
        Assert(EventObservation.BeginHeartbeat(guarded, 0.009f, id => null, out state),
            "sub-centisecond heartbeat can arm");
        state.Shadow.SpendTime(0.009f);
        Assert(EventObservation.EndHeartbeat(guarded, state, id => null) == null,
            "ordinary rounded heartbeat is not expiry");

        guarded = HeartbeatHost("contentment", "Contentment", null, 2);
        Assert(EventObservation.BeginHeartbeat(guarded, 0.01f, id => null, out state),
            "visible disappearance arms");
        state.Shadow.SpendTime(0.01f);
        guarded.Defunct = true;
        guarded.GetToken().Defunct = true;
        guarded.GetToken().Sphere.Shrouded = true;
        notice = EventObservation.EndHeartbeat(guarded, state, id => null);
        Assert(notice != null && notice.Kind == EventNoticeKind.Expiry && notice.ResultId == null &&
            notice.PreviousLabel == "Contentment" && notice.Count == 2,
            "destruction uses pre-retirement visible facts without dead-token visibility");

        guarded = HeartbeatHost("restlessness", "Restlessness", "dread", 3);
        Assert(EventObservation.BeginHeartbeat(guarded, 0.01f, id => null, out state),
            "visible transformation arms");
        state.Shadow.SpendTime(0.01f);
        guarded.Shadow = new Timeshadow(180, 180, false);
        guarded.Element = new Element { Id = "dread", Label = "Dread" };
        notice = EventObservation.EndHeartbeat(guarded, state, id => null);
        Assert(notice != null && notice.Kind == EventNoticeKind.Expiry &&
            notice.PreviousLabel == "Restlessness" && notice.ResultLabel == "Dread" && notice.Count == 3,
            "exact timer transformation and count");

        foreach (int hidden in new[] { 1, 2, 3 })
        {
            guarded = HeartbeatHost("restlessness", "Restlessness", "dread");
            EventObservation.BeginHeartbeat(guarded, 0.01f, id => null, out state);
            state.Shadow.SpendTime(0.01f);
            guarded.Shadow = new Timeshadow(180, 180, false);
            guarded.Element = new Element { Id = "dread", Label = "Secret" };
            if (hidden == 1)
            { guarded.Element.IsHidden = true; guarded.Element.ThrowOnLabelRead = true; }
            if (hidden == 2) guarded.IsShrouded = true;
            if (hidden == 3) guarded.GetToken().Sphere = new ThresholdSphere { Hidden = true };
            Assert(EventObservation.EndHeartbeat(guarded, state, id => null) == null,
                "hidden result is silent " + hidden);
        }

        // Consumption, unrelated retirement, ordinary ChangeTo and a wrong
        // purge/burn outcome do not spend the captured Timeshadow and cannot
        // masquerade as this heartbeat's natural transition.
        foreach (int unrelated in new[] { 1, 2, 3 })
        {
            guarded = HeartbeatHost("restlessness", "Restlessness", "dread");
            EventObservation.BeginHeartbeat(guarded, 0.01f, id => null, out state);
            if (unrelated == 1) { guarded.Quantity = 0; guarded.Defunct = true; }
            else
            {
                guarded.Shadow = new Timeshadow(180, 180, false);
                guarded.Element = new Element { Id = unrelated == 2 ? "dread" : "ashes", Label = "Other" };
            }
            Assert(EventObservation.EndHeartbeat(guarded, state, id => null) == null,
                "unrelated consumed/change/purge case " + unrelated);
        }

        guarded = HeartbeatHost("restlessness", "Restlessness", "dread", 2);
        EventObservation.BeginHeartbeat(guarded, 0.01f, id => null, out state);
        state.Shadow.SpendTime(0.01f);
        guarded.Shadow = new Timeshadow(180, 180, false);
        guarded.Quantity = 1;
        guarded.Element = new Element { Id = "dread", Label = "Dread" };
        Assert(EventObservation.EndHeartbeat(guarded, state, id => null) == null,
            "merge or quantity change excluded");

        var history = new EventHistory(50);
        Assert(history.Latest() == null && history.Older() == null, "empty history");
        for (int i = 0; i < 55; ++i) history.Add(EventNotice.Completion("Work " + i, null));
        Assert(history.Count == 50 && history.Latest().ActionLabel == "Work 54", "bounded latest");
        for (int i = 0; i < 60; ++i) notice = history.Older();
        Assert(notice.ActionLabel == "Work 5" && history.Position == 49, "older clamps at oldest");
        history.Clear();
        history.Add(EventNotice.Completion("First", null));
        history.Add(EventNotice.Completion("Fresh", null));
        Assert(history.Position == 0 && history.Older().ActionLabel == "First", "live notice resets cursor to latest");
        history.Clear();
        Assert(history.Older() == null && history.Position == -1, "clear removes prior run");

        var passion = EventNotice.Recovery("passion", "Passion", "passionexhausted", 1)
            .AddRecovery(EventNotice.Recovery("passion", "Passion", "disillusionment", 2));
        Assert(passion.Count == 3 && passion.FromId == "multiple", "same-resource frame aggregation");
        var ending = EventNotice.Ending("NO MORE", "Despair devours thought.");
        Assert(ending.Kind == EventNoticeKind.Ending && ending.Title == "NO MORE" &&
            ending.Body == "Despair devours thought.", "immutable cleaned ending fact");
        Console.WriteLine("PASS: completion, exact Timeshadow expiry/recovery causality, secrecy, counts, batching and bounded history");
    }
}
