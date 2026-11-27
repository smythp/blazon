using System;
using System.Collections.Generic;
using HarmonyLib;
using XRL.Core;

namespace Blazon
{
    /// <summary>
    /// The message stream, one instance per player action. MessageQueue.Add's postfix
    /// (BlazonPatches.cs) hands each stripped line here on the game thread;
    /// the action manager marks a completed batch when it returns control to
    /// the player, and the Unity ticker emits completed batches. Several
    /// ticker frames can therefore contribute the player's attack, effects,
    /// and the monsters' replies to one utterance. The
    /// map uses supplant (blazon/maps/qud/message.json). Each turn's batch
    /// replaces the previous turn's queued or speaking batch. Repeated
    /// turns can report the same obstacle several times in quick succession,
    /// so keeping only the latest batch prevents a backlog while preserving
    /// the messages within a turn.
    ///
    /// Popup.ShowBlock logs the popup's text before it shows (Popup.cs:1134-1138).
    /// The postfix drops any pending line equal to the popup body to keep the
    /// sentence from speaking twice. The drop covers the
    /// line while it is pending; a line flushed in the frame before the
    /// popup's postfix runs is cancelled by the popup's interrupt instead,
    /// which can be audible for a syllable (pre-existing).
    /// </summary>
    public static class BlazonMessages
    {
        private static readonly object gate = new object();
        private static readonly List<string> pending = new List<string>();
        private static readonly Queue<List<string>> completed =
            new Queue<List<string>>();

        /// <summary>One stripped log line, from the MessageQueue.Add
        /// postfix (game thread).</summary>
        public static void Add(string body)
        {
            if (string.IsNullOrEmpty(body))
            {
                return;
            }
            lock (gate)
            {
                pending.Add(body);
            }
        }

        /// <summary>A popup opened with this stripped body: the line the
        /// game logged for it is not a message of its own.</summary>
        public static void DropPending(string popupBody)
        {
            if (string.IsNullOrEmpty(popupBody))
            {
                return;
            }
            lock (gate)
            {
                pending.RemoveAll(line => line == popupBody);
            }
        }

        /// <summary>A load or a new game (BlazonLog.WatchGame): lines the
        /// previous game logged on its way out are not the next game's
        /// first turn.</summary>
        public static void Clear()
        {
            lock (gate)
            {
                pending.Clear();
                completed.Clear();
            }
        }

        /// <summary>The action manager has returned control to the player.
        /// Detach the action's lines so a queued next input cannot merge its
        /// output into the completed batch before the Unity ticker runs.</summary>
        public static void CompleteAction()
        {
            lock (gate)
            {
                if (pending.Count == 0)
                {
                    return;
                }
                completed.Enqueue(new List<string>(pending));
                pending.Clear();
            }
        }

        /// <summary>Once per ticker frame: emit every player action that
        /// reached an input boundary since the last frame.</summary>
        public static void Flush(BlazonBridge bridge)
        {
            while (true)
            {
                List<string> lines;
                lock (gate)
                {
                    if (completed.Count == 0)
                    {
                        return;
                    }
                    lines = completed.Dequeue();
                }
                string body = JoinBatch(lines);
                BlazonLog.Record(body);
                bridge.EmitMessage(body);
            }
        }

        /// <summary>The turn's lines in log order, joined with a space
        /// (mirrored as join_message_batch).</summary>
        public static string JoinBatch(List<string> lines)
        {
            List<string> kept = new List<string>();
            foreach (string line in lines)
            {
                if (!string.IsNullOrEmpty(line))
                {
                    kept.Add(line);
                }
            }
            return string.Join(" ", kept.ToArray());
        }
    }

    /// <summary>
    /// Both direct and automatic player turns call this callback entry before
    /// the next action begins (XRLCore.cs:693; ActionManager.cs:808). Completing
    /// after the callbacks keeps their end-of-turn effects with the action that
    /// produced them.
    /// </summary>
    [HarmonyPatch(typeof(XRLCore), nameof(XRLCore.CallBeginPlayerTurnCallbacks))]
    public static class BlazonPatchMessagePlayerTurn
    {
        public static void Postfix()
        {
            try
            {
                if (BlazonBridge.Instance.Enabled)
                {
                    BlazonMessages.CompleteAction();
                }
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("XRLCore.CallBeginPlayerTurnCallbacks", error);
            }
        }
    }

    /// <summary>
    /// A zero-energy command can return to the Stage's input wait without
    /// starting another PlayerTurn. XRLCore.cs:2392 is the Stage call; the
    /// only other IdleWait caller is the Looker, excluded by the view guard.
    /// </summary>
    [HarmonyPatch(typeof(ConsoleLib.Console.Keyboard),
        nameof(ConsoleLib.Console.Keyboard.IdleWait))]
    public static class BlazonPatchMessageInputWait
    {
        public static void Prefix()
        {
            try
            {
                GameManager manager = GameManager.Instance;
                if (BlazonBridge.Instance.Enabled && manager != null &&
                    manager.CurrentGameView == BlazonGameThread.StageView)
                {
                    BlazonMessages.CompleteAction();
                }
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("Keyboard.IdleWait", error);
            }
        }
    }
}
