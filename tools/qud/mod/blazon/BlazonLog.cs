using System;
using System.Collections.Generic;

namespace Blazon
{
    /// <summary>
    /// The log ring and its review mode. Every message batch the ticker
    /// flushes (BlazonMessages) is recorded here, newest last, up to
    /// Capacity. F12 (Blazon_Log) on the Stage enters review and speaks the
    /// latest batch. Up (CmdMoveN) steps one batch older, Down (CmdMoveS)
    /// one newer, Left (CmdMoveW) returns to the latest, and Right (CmdMoveE)
    /// repeats the current batch. F12 or Escape (CmdSystemMenu) exits review.
    /// Off the Stage, F12 speaks the latest batch once without entering review.
    ///
    /// The arrows are read through the game's own move commands on the
    /// Unity thread (ControlManager.isCommandDown polls, never consumes);
    /// what keeps them from moving the player is that the Keyboard
    /// prefixes in BlazonPatches.cs swallow every key event and pushed
    /// command before it reaches the game thread's queue while review is
    /// active (Keyboard.PushKey and the two-argument PushMouseEvent are
    /// the keyboard's feeders: GameManager.cs:1904 raw events, :2479-2608
    /// command-driven pushes; the four-argument PushMouseEvent is
    /// mouse-only). A rest or auto-explore in progress keeps going under
    /// review, because the keys that would interrupt it are swallowed;
    /// leave review first, then press a key.
    /// No layer is switched: the game's own command layers stay as its
    /// navigation category set them. Leaving keeps swallowing through the
    /// next frame, because GameManager.UpdateInput may run after the
    /// ticker in the frame that pressed Escape and would otherwise push the
    /// system menu command. A view change (a popup, a screen) ends review at once
    /// so the screen's keys flow again.
    /// </summary>
    public static class BlazonLog
    {
        public const int Capacity = 50;
        public const string EmptyBody = "No messages yet.";

        private static readonly object gate = new object();
        private static readonly List<string> ring = new List<string>();

        /// <summary>Review is active: keys are the log's.</summary>
        public static bool Active;
        private static int frame;
        private static int swallowThroughFrame = -1;
        private static int position = 1;
        private static object game;
        private static bool terminalFlushed;

        /// <summary>The Keyboard prefixes suppress input during review and the
        /// frame after exit. Exit stamps the frame because a countdown in Update
        /// could be consumed immediately when the command poll handles F12.</summary>
        public static bool Swallowing
        {
            get { return Active || frame <= swallowThroughFrame; }
        }

        /// <summary>A load or a new game changes The.Game and clears the ring
        /// and pending lines so F12 cannot read the previous character's turns.
        /// The.Game is null at the main menu. When the tracked game stops,
        /// complete its pending player action once before
        /// a later game change clears it. NewGame assigns the identity while
        /// it is still stopped, before Embark; observing that same game run
        /// rearms the terminal guard for its later running-to-stopped edge. A
        /// lethal final action never reaches the ordinary input-wait
        /// boundary.</summary>
        public static void WatchGame(BlazonBridge bridge)
        {
            XRL.XRLGame current = XRL.The.Game;
            if (!ReferenceEquals(current, game))
            {
                game = current;
                terminalFlushed = false;
                Clear();
                BlazonMessages.Clear();
            }
            if (current == null)
            {
                return;
            }
            if (current.Running)
            {
                terminalFlushed = false;
                return;
            }
            if (terminalFlushed)
            {
                return;
            }
            terminalFlushed = true;
            BlazonMessages.CompleteAction();
            BlazonMessages.Flush(bridge);
        }

        public static void Clear()
        {
            lock (gate)
            {
                ring.Clear();
            }
            position = 1;
        }

        /// <summary>One flushed batch (BlazonMessages.Flush, Unity thread).</summary>
        public static void Record(string body)
        {
            if (string.IsNullOrEmpty(body))
            {
                return;
            }
            lock (gate)
            {
                ring.Add(body);
                if (ring.Count > Capacity)
                {
                    ring.RemoveAt(0);
                }
            }
        }

        /// <summary>An explicit Blazon_Log press (F12).</summary>
        public static void Toggle(BlazonBridge bridge, string screen)
        {
            if (Active)
            {
                Exit(bridge);
                return;
            }
            if (screen != BlazonGameThread.StageView)
            {
                Speak(bridge, 1);
                return;
            }
            Active = true;
            Speak(bridge, 1);
        }

        /// <summary>Once per ticker frame, after the command poll.</summary>
        public static void Sweep(BlazonBridge bridge, string screen)
        {
            frame++;
            if (!Active)
            {
                return;
            }
            if (screen != BlazonGameThread.StageView)
            {
                Exit(bridge);
                return;
            }
            if (Down("CmdSystemMenu"))
            {
                Exit(bridge);
                return;
            }
            if (Down("CmdMoveN"))
            {
                Step(bridge, 1);
            }
            else if (Down("CmdMoveS"))
            {
                Step(bridge, -1);
            }
            else if (Down("CmdMoveW"))
            {
                Speak(bridge, 1);
            }
            else if (Down("CmdMoveE"))
            {
                Speak(bridge, position);
            }
        }

        private static bool Down(string command)
        {
            return ControlManager.isCommandDown(command,
                repeat: false, ignoreSkipframes: true, skipTutorialCheck: true);
        }

        private static void Step(BlazonBridge bridge, int delta)
        {
            int count;
            lock (gate)
            {
                count = ring.Count;
            }
            int next = Math.Min(Math.Max(1, position + delta), Math.Max(1, count));
            Speak(bridge, next);
        }

        /// <summary>Position 1 is the latest batch; an empty ring speaks
        /// EmptyBody with count 0.</summary>
        private static void Speak(BlazonBridge bridge, int at)
        {
            string body;
            int count;
            lock (gate)
            {
                count = ring.Count;
                body = count == 0 ? EmptyBody : ring[count - Math.Min(at, count)];
            }
            position = count == 0 ? 1 : Math.Min(at, count);
            bridge.EmitLog(position, count, body);
        }

        public static void Exit(BlazonBridge bridge)
        {
            if (!Active)
            {
                return;
            }
            Active = false;
            // Through the next frame: Sweep increments frame once per
            // Update, so this holds for the rest of this Update and all of
            // the next, from either exit path.
            swallowThroughFrame = frame + 1;
            position = 1;
            bridge.EndLog();
        }
    }
}
