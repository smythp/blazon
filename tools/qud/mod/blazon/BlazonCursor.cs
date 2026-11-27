using System;
using System.Reflection;
using ConsoleLib.Console;
using Genkit;
using HarmonyLib;
using UnityEngine;
using XRL.UI;

namespace Blazon
{
    /// <summary>
    /// The look cursor. Keyboard look mode (Look.ShowLooker pushes the
    /// "Looker" game view, Look.cs:408) writes the cursor cell into its
    /// private screen buffer's focusPosition every iteration (Look.cs:645)
    /// and generates a tooltip only for a cell that holds a visible object
    /// with a description (Look.cs:465-483, :645-665). Bare floor produces
    /// no tooltip, so the tooltip postfix alone would leave the previous
    /// cell's cursor and look active. The
    /// ticker therefore polls the buffer's focus position each frame while
    /// the view is Looker: a new cell is spoken at once as its own instance
    /// (qud.cursor.state: the highest remarkable object there by the ring
    /// scan's rule, or "clear", and the bearing from the player), and a
    /// cell with nothing to describe also ends the live look so the read
    /// key falls through to the cursor instead of a stale look. The tooltip
    /// postfix still feeds the look surface and refines the cursor's name
    /// when the looker pages through the objects of one cell. Leaving look
    /// mode ends the cursor and the look together.
    ///
    /// The target picker (PickTarget.ShowPicker, the "PickTarget" view
    /// that aims Freezing Ray, thrown weapons and CmdTarget) writes its
    /// cursor into its own public static buffer the same way (PickTarget
    /// .cs:157, :784) and generates no tooltip, so the same poll speaks
    /// each aimed cell.
    /// </summary>
    public static class BlazonCursor
    {
        public const string LookerView = "Looker";
        public const string TargetView = "PickTarget";

        private static bool inLooker;
        private static string cursorView;
        private static int lastX = int.MinValue;
        private static int lastY = int.MinValue;
        private static string lastName;

        /// <summary>The buffer's focus position on the frame the Looker view
        /// appeared, and how many frames it has stood. On the game thread,
        /// ShowLooker copies the console buffer, including the focus position,
        /// before its loop writes the real cursor (Look.cs:409, :645). The copy
        /// can hold the previous look's last cell. Wait for the entry value to
        /// survive EntryFrames ticks. A changed value comes from the loop's
        /// own write and speaks at once.</summary>
        private static int entryX = int.MinValue;
        private static int entryY = int.MinValue;
        private static int entryFrames;
        public const int EntryFrames = 10;


        private static readonly FieldInfo BufferField =
            AccessTools.Field(typeof(Look), "Buffer");

        /// <summary>Ticker sweep: track the Looker view and its cursor.</summary>
        public static void Sweep(BlazonBridge bridge, string screen)
        {
            bool looker = screen == LookerView || screen == TargetView;
            if (inLooker && (!looker || screen != cursorView))
            {
                // Left look or targeting, or stepped straight from one into
                // the other: the cursor and the look it was reading are
                // over either way.
                bridge.EndCursor();
                bridge.EndLook();
                Forget();
                inLooker = false;
            }
            bool entering = looker && !inLooker;
            inLooker = looker;
            cursorView = looker ? screen : null;
            if (!looker)
            {
                return;
            }
            ScreenBuffer buffer = CurrentBuffer(screen);
            if (buffer == null)
            {
                return;
            }
            Point2D position = buffer.focusPosition;
            if (position.x == Point2D.invalid.x && position.y == Point2D.invalid.y)
            {
                return;
            }

            if (entering)
            {
                entryX = position.x;
                entryY = position.y;
                entryFrames = 0;
            }
            if (position.x == entryX && position.y == entryY)
            {
                // Still the value the view opened with: stale until the
                // looker's loop has left it standing long enough to be its
                // own choice.
                if (++entryFrames < EntryFrames)
                {
                    return;
                }
            }
            else
            {
                entryX = int.MinValue;
                entryY = int.MinValue;
            }
            if (position.x == lastX && position.y == lastY)
            {
                return;
            }
            // The position is UI state and was read here; the cell's
            // contents are game state, read here too. The looker's and the
            // picker's loops spin on the game thread, rendering each
            // iteration, but the one display name either builds is the
            // looker's tooltip for an object with a Description part
            // (Look.cs:345, :471): that name the cursor takes from the
            // tooltip postfix rather than building its own beside it, and
            // every other object, including every cell in the picker, is
            // named here because no other thread is building those names.
            int x = position.x;
            int y = position.y;
            lastX = x;
            lastY = y;
            lastName = null;
            Describe(bridge, x, y, screen == TargetView);
        }

        /// <summary>Name what the cursor cell holds and emit it with its
        /// bearing. In the Looker, a cell the looker will tooltip - one
        /// holding a visible object with a Description part, the looker's
        /// own condition (Look.cs:465-483) - is left to the tooltip postfix
        /// (Observe), which reports the object the looker actually picks.
        /// Any other cell is named here, where no
        /// second name build runs: the highest remarkable visible object,
        /// else "clear" or "not visible", which also ends the live look.
        /// The picker (nameHere) tooltips nothing, so every cell is named
        /// here. (Classic UI generates no tooltips and is out of scope.)</summary>
        private static void Describe(BlazonBridge bridge, int x, int y, bool nameHere)
        {
            if (x != lastX || y != lastY)
            {
                // The cursor moved on.
                return;
            }
            XRL.World.GameObject player = XRL.The.Player;
            XRL.World.Cell origin = player == null ? null : player.CurrentCell;
            XRL.World.Zone zone = origin == null ? null : origin.ParentZone;
            if (zone == null || x < 0 || y < 0 || x >= zone.Width || y >= zone.Height)
            {
                return;
            }
            XRL.World.Cell cell = zone.GetCell(x, y);
            if (cell == null)
            {
                return;
            }
            if (!nameHere && LookerWillTooltip(cell))
            {
                // The looker generates a tooltip for this cell on the game
                // thread; Observe names the cursor from it.
                return;
            }
            XRL.World.GameObject subject = cell.IsVisible()
                ? cell.GetHighestRenderLayerInteractableObjectFor(player, RemarkableAndVisible)
                : null;
            string name = subject == null
                ? (cell.IsVisible() ? "clear" : "not visible")
                : BlazonMarkup.StripLabel(subject.DisplayName);
            if (name.Length == 0)
            {
                name = "clear";
            }
            if (lastName != null && name == lastName)
            {
                // The tooltip postfix already named this cell.
                return;
            }
            lastName = name;
            bridge.EmitCursor(name, BlazonOrientation.ComposeBearing(
                x - origin.X, y - origin.Y));
            if (subject == null)
            {
                // No tooltip will follow for this cell; the look the cursor
                // was reading is over, so the read key answers with the
                // cursor rather than the previous cell.
                bridge.EndLook();
            }
        }

        /// <summary>The looker's own condition for generating a tooltip,
        /// exactly as its loop tests it (Look.cs:465-483, :475). At least one
        /// object in the cell must have a Description part and be visible.
        /// The solid-cell picker rule (:345) also admits a remembered wall
        /// that is out of sight. The game gives that cell no tooltip, so
        /// the ticker must name it.</summary>
        private static bool LookerWillTooltip(XRL.World.Cell cell)
        {
            XRL.World.Cell.ObjectRack objects = cell.Objects;
            if (objects == null)
            {
                return false;
            }
            for (int i = 0; i < objects.Count; i++)
            {
                XRL.World.GameObject item = objects[i];
                if (item != null && item.HasPart<XRL.World.Parts.Description>()
                    && item.IsVisible())
                {
                    return true;
                }
            }
            return false;
        }

        private static bool RemarkableAndVisible(XRL.World.GameObject candidate)
        {
            return BlazonOrientation.Remarkable(candidate) && candidate.IsVisible();
        }

        /// <summary>The look postfix generated a tooltip for go while the
        /// view is Looker: the looker's own choice of object for the cursor
        /// cell. The first name for a cell speaks the object if the ring
        /// scan would name it. Otherwise it speaks "clear", as for a
        /// tooltip on a brick walkway. Paging through the cell's objects
        /// then speaks each selected object as it is.</summary>
        public static void Observe(BlazonBridge bridge, XRL.World.GameObject go,
            string name)
        {
            if (!bridge.Enabled || go == null || string.IsNullOrEmpty(name))
            {
                return;
            }
            GameManager manager = GameManager.Instance;
            if (manager == null || manager.CurrentGameView != LookerView)
            {
                return;
            }
            XRL.World.Cell cell = go.CurrentCell;
            XRL.World.GameObject player = XRL.The.Player;
            XRL.World.Cell origin = player == null ? null : player.CurrentCell;
            if (cell == null || origin == null)
            {
                return;
            }
            // Drop a tooltip for a cell the cursor has already left. A held
            // arrow key can reach a bare cell before the previous tooltip
            // arrives. Read the looker's buffer because the ticker updates
            // lastX/lastY a frame after this thread writes the position.
            try
            {
                ScreenBuffer buffer = CurrentBuffer(LookerView);
                if (buffer != null && (buffer.focusPosition.x != cell.X
                    || buffer.focusPosition.y != cell.Y))
                {
                    return;
                }
            }
            catch (Exception)
            {
            }
            bool paging = cell.X == lastX && cell.Y == lastY && lastName != null;
            if (!paging && !BlazonOrientation.Remarkable(go))
            {
                name = "clear";
            }
            if (paging && name == lastName)
            {
                return;
            }
            lastX = cell.X;
            lastY = cell.Y;
            lastName = name;
            bridge.EmitCursor(name, BlazonOrientation.ComposeBearing(
                cell.X - origin.X, cell.Y - origin.Y));
        }

        private static ScreenBuffer CurrentBuffer(string screen)
        {
            try
            {
                if (screen == TargetView)
                {
                    return PickTarget.Buffer ?? TextConsole.CurrentBuffer;
                }
                ScreenBuffer buffer = BufferField == null
                    ? null
                    : BufferField.GetValue(null) as ScreenBuffer;
                return buffer ?? TextConsole.CurrentBuffer;
            }
            catch (Exception)
            {
                return null;
            }
        }

        private static void Forget()
        {
            lastX = int.MinValue;
            lastY = int.MinValue;
            lastName = null;
            entryX = int.MinValue;
            entryY = int.MinValue;
            entryFrames = 0;
        }
    }
}
