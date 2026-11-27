using System;
using System.Collections.Generic;
using System.Text;

namespace Blazon
{
    /// <summary>
    /// The F7 orientation scan: explicit, deterministic Chebyshev rings
    /// around the player, precomposed into one spoken body. Ring 1 is
    /// exactly NW, N, NE, E, SE, S, SW, W; every larger ring walks the same
    /// clockwise perimeter (top edge eastward, right edge southward, bottom
    /// edge westward, left edge northward). Repeated presses expand by one
    /// ring, Shift+F7 steps one ring inward; successful movement retires
    /// the live scan silently and resets to ring 1; the bound stops
    /// expansion with a fixed message. Clear positions are skipped and
    /// runs of one description collapse (JoinRingBody). The
    /// composition (order, labels, joining, bound) is mirrored
    /// string-for-string by the pure helpers in tools/qud/listen.py, which
    /// the map tests pin.
    /// </summary>
    public static class BlazonOrientation
    {
        public const int MaxRing = 6;

        private static int lastRing;
        private static bool positionKnown;
        private static XRL.World.GameObject positionPlayer;
        private static string positionZone;
        private static int positionX;
        private static int positionY;

        /// <summary>An explicit Blazon_Orient press.</summary>
        public static void Scan(BlazonBridge bridge)
        {
            // Compose the ring on the game thread on the Stage so the visibility
            // pass cannot leave a whole ring reading "not visible" mid-update.
            // In Look mode, the looker's thread is building the cursor cell's
            // name with the pooled builder. Use the cursor there and decline the
            // scan to avoid a race. The target picker builds no names, so the
            // scan can run inline there.
            GameManager manager = GameManager.Instance;
            if (manager != null && manager.CurrentGameView == BlazonCursor.LookerView)
            {
                return;
            }
            BlazonGameThread.Run("BlazonOrientation.Scan", delegate { ScanNow(bridge, 1); });
        }

        /// <summary>Blazon_OrientIn (Shift+F7) scans one ring inward. With no
        /// active scan or at the innermost ring, scan ring 1.</summary>
        public static void ScanInward(BlazonBridge bridge)
        {
            GameManager manager = GameManager.Instance;
            if (manager != null && manager.CurrentGameView == BlazonCursor.LookerView)
            {
                return;
            }
            BlazonGameThread.Run("BlazonOrientation.ScanInward", delegate { ScanNow(bridge, -1); });
        }

        private static void ScanNow(BlazonBridge bridge, int step)
        {
            XRL.World.GameObject player = XRL.The.Player;
            XRL.World.Cell cell = player == null ? null : player.CurrentCell;
            XRL.World.Zone zone = cell == null ? null : cell.ParentZone;
            if (player == null || cell == null || zone == null)
            {
                return;
            }
            if (step > 0 && lastRing >= MaxRing)
            {
                bridge.EmitOrientation(MaxRing, BoundBody());
                return;
            }
            int ring = Math.Max(1, lastRing + step);
            bridge.EmitOrientation(ring, ComposeRingBody(ring, player, zone, cell.X, cell.Y));
            lastRing = ring;
        }

        /// <summary>
        /// Polled every frame from the ticker. A changed player position -
        /// any movement, forced included, and zone transitions - retires the
        /// live scan silently and resets the next scan to ring 1. Nothing is
        /// emitted and nothing speaks; the message stream keeps carrying
        /// failed-move feedback.
        /// </summary>
        public static void CheckMovement(BlazonBridge bridge)
        {
            XRL.World.GameObject player = XRL.The.Player;
            XRL.World.Cell cell = player == null ? null : player.CurrentCell;
            XRL.World.Zone zone = cell == null ? null : cell.ParentZone;
            if (cell == null || zone == null)
            {
                if (positionKnown || lastRing != 0)
                {
                    lastRing = 0;
                    bridge.ResetOrientation();
                    // End the underfoot readout so a body swap cannot leave the
                    // previous body's square answering the read key.
                    bridge.EndHere();
                }
                positionKnown = false;
                positionPlayer = null;
                return;
            }
            string zoneId = zone.ZoneID ?? "";
            if (!positionKnown || player != positionPlayer)
            {
                if (positionKnown || lastRing != 0)
                {
                    lastRing = 0;
                    bridge.ResetOrientation();
                    bridge.EndHere();
                }
                positionKnown = true;
                positionPlayer = player;
                positionZone = zoneId;
                positionX = cell.X;
                positionY = cell.Y;
                return;
            }
            if (zoneId == positionZone && cell.X == positionX && cell.Y == positionY)
            {
                return;
            }
            positionZone = zoneId;
            positionX = cell.X;
            positionY = cell.Y;
            lastRing = 0;
            bridge.ResetOrientation();
            // GetDisplayNameEvent uses a pooled DescriptionBuilder. Read on the
            // game thread so this call cannot mutate the builder's dictionary
            // while a game message or trade is using it.
            BlazonGameThread.Run("BlazonOrientation.AnnounceHere",
                delegate { AnnounceHere(bridge, player, cell); });
        }

        /// <summary>
        /// What is on the square just stepped onto, by the game's own
        /// pass-by rule (Physics.cs:2150-2168 names every object on the
        /// cell that SkipInPassingBy admits, and logs "You pass by a chest.").
        /// Speak the object's name. An empty result means nothing notable is
        /// underfoot and ends the live instance.
        /// </summary>
        private static void AnnounceHere(BlazonBridge bridge,
            XRL.World.GameObject player, XRL.World.Cell cell)
        {
            List<string> names = new List<string>();
            XRL.World.Cell.ObjectRack objects = cell.Objects;
            if (objects != null)
            {
                for (int i = 0; i < objects.Count; i++)
                {
                    XRL.World.GameObject candidate = objects[i];
                    if (candidate == null || candidate == player || !Remarkable(candidate))
                    {
                        continue;
                    }
                    string name = BlazonMarkup.StripLabel(candidate.DisplayName);
                    if (name.Length > 0)
                    {
                        names.Add(name);
                    }
                }
            }
            bridge.EmitHere(ComposeHereBody(names), names.Count);
        }

        // -- composition, mirrored in tools/qud/listen.py -------------------

        /// <summary>The names on a square, comma-separated in cell order;
        /// empty for none (mirrored as compose_here_body).</summary>
        public static string ComposeHereBody(List<string> names)
        {
            return names == null ? "" : string.Join(", ", names.ToArray());
        }

        /// <summary>A cell's offset from the player as counts and
        /// directions: "here", "2 north", "2 north, 3 east" (mirrored as
        /// compose_bearing; the same north/south/east/west vocabulary as
        /// DirectionLabel).</summary>
        public static string ComposeBearing(int dx, int dy)
        {
            if (dx == 0 && dy == 0)
            {
                return "here";
            }
            string ns = dy < 0 ? "north" : "south";
            string ew = dx > 0 ? "east" : "west";
            List<string> parts = new List<string>();
            if (dy != 0)
            {
                parts.Add(Math.Abs(dy) + " " + ns);
            }
            if (dx != 0)
            {
                parts.Add(Math.Abs(dx) + " " + ew);
            }
            return string.Join(", ", parts.ToArray());
        }

        /// <summary>Clockwise perimeter offsets at Chebyshev radius ring.</summary>
        public static List<int[]> RingPerimeter(int ring)
        {
            List<int[]> cells = new List<int[]>(8 * ring);
            for (int dx = -ring; dx <= ring; dx++)
            {
                cells.Add(new int[] { dx, -ring });
            }
            for (int dy = -ring + 1; dy <= ring; dy++)
            {
                cells.Add(new int[] { ring, dy });
            }
            for (int dx = ring - 1; dx >= -ring; dx--)
            {
                cells.Add(new int[] { dx, ring });
            }
            for (int dy = ring - 1; dy >= -ring + 1; dy--)
            {
                cells.Add(new int[] { -ring, dy });
            }
            return cells;
        }

        /// <summary>Spoken label for one perimeter offset: the eight compass
        /// names on cardinals and exact diagonals, "north, 2 east"-style
        /// labels for the off-diagonal outer cells.</summary>
        public static string DirectionLabel(int dx, int dy)
        {
            string ns = dy < 0 ? "north" : "south";
            string ew = dx > 0 ? "east" : "west";
            if (dx == 0)
            {
                return ns;
            }
            if (dy == 0)
            {
                return ew;
            }
            int adx = Math.Abs(dx);
            int ady = Math.Abs(dy);
            if (adx == ady)
            {
                return ns + ew;
            }
            if (ady > adx)
            {
                return ns + ", " + adx + " " + ew;
            }
            return ew + ", " + ady + " " + ns;
        }

        public static string BoundBody()
        {
            return "Scan bound at ring " + MaxRing + ".";
        }

        private static string ComposeRingBody(
            int ring, XRL.World.GameObject player, XRL.World.Zone zone, int px, int py)
        {
            List<string> labels = new List<string>();
            List<string> descriptions = new List<string>();
            List<bool> collapsible = new List<bool>();
            foreach (int[] offset in RingPerimeter(ring))
            {
                bool canCollapse;
                labels.Add(DirectionLabel(offset[0], offset[1]));
                descriptions.Add(DescribeCell(player, zone, px + offset[0], py + offset[1],
                    out canCollapse));
                collapsible.Add(canCollapse);
            }
            return JoinRingBody(ring, labels, descriptions, collapsible);
        }

        /// <summary>
        /// The spoken body from the perimeter's labels and descriptions
        /// (mirrored as join_ring_body). Skip clear positions. Consecutive
        /// positions with the same fixed-vocabulary description (Collapsible)
        /// become one entry, such as "zone edge from northwest to northeast".
        /// A single position, and every object or creature, keeps "label
        /// description". The perimeter is a loop, so a run at its
        /// end continues into the run at its start and the joined run
        /// speaks first. One description everywhere is "all clear", "all
        /// not visible". Runs are found over every position before clears
        /// are dropped, so two "not visible" cells with a clear between
        /// never merge into a claim about the cell between them.
        /// </summary>
        public static string JoinRingBody(int ring, List<string> labels, List<string> descriptions,
            List<bool> collapsible)
        {
            // A run starts with the collapsibility of its first position
            // and can extend only over collapsible positions. Both sides
            // must allow extension or merging across the wrap. An item named
            // "clear" beside bare floor must keep its own position.
            List<int[]> runs = new List<int[]>();
            List<string> runDescriptions = new List<string>();
            List<bool> runCollapsible = new List<bool>();
            for (int i = 0; i < descriptions.Count; i++)
            {
                string description = descriptions[i];
                int last = runs.Count - 1;
                if (last >= 0 && runDescriptions[last] == description
                    && runCollapsible[last] && collapsible[i])
                {
                    runs[last][1] = i;
                }
                else
                {
                    runs.Add(new int[] { i, i });
                    runDescriptions.Add(description);
                    runCollapsible.Add(collapsible[i]);
                }
            }
            if (runs.Count == 1 && runCollapsible[0])
            {
                return "Ring " + ring + ": all " + runDescriptions[0] + ".";
            }
            int tail = runs.Count - 1;
            if (tail > 0 && runDescriptions[0] == runDescriptions[tail]
                && runCollapsible[0] && runCollapsible[tail])
            {
                runs[0][0] = runs[tail][0];
                runs.RemoveAt(tail);
                runDescriptions.RemoveAt(tail);
                runCollapsible.RemoveAt(tail);
            }
            StringBuilder body = new StringBuilder();
            body.Append("Ring ").Append(ring).Append(": ");
            bool first = true;
            for (int r = 0; r < runs.Count; r++)
            {
                string description = runDescriptions[r];
                if (description == "clear" && runCollapsible[r])
                {
                    continue;
                }
                if (!first)
                {
                    body.Append("; ");
                }
                first = false;
                int start = runs[r][0];
                int end = runs[r][1];
                if (start == end)
                {
                    body.Append(labels[start]).Append(' ').Append(description);
                }
                else
                {
                    body.Append(description).Append(" from ").Append(labels[start])
                        .Append(" to ").Append(labels[end]);
                }
            }
            if (first)
            {
                return "Ring " + ring + ": all clear.";
            }
            body.Append('.');
            return body.ToString();
        }

        /// <summary>Whether a run of one description may collapse is
        /// decided in DescribeCell. Walls, edges, darkness and clear floor
        /// can merge across cells. Objects and creatures keep their own
        /// positions, even when two adjacent creatures have the same name or
        /// are both described as "blocked by ...". The mirror carries the
        /// flag on CellDescription.</summary>

        /// <summary>
        /// One position's description from authoritative world state: zone
        /// bounds, Cell.IsVisible, Cell.IsPassable(player), the visible
        /// blocking object, and the highest-render-layer interactable the
        /// game's own cell selection logic would pick. The vocabulary
        /// ("zone edge", "not visible", "blocked by X", "blocked", the
        /// object's stripped name, "clear") matches listen.py describe_cell.
        /// </summary>
        private static string DescribeCell(
            XRL.World.GameObject player, XRL.World.Zone zone, int x, int y,
            out bool collapsible)
        {
            collapsible = true;
            if (x < 0 || x >= zone.Width || y < 0 || y >= zone.Height)
            {
                return "zone edge";
            }
            XRL.World.Cell cell = zone.GetCell(x, y);
            if (cell == null)
            {
                return "zone edge";
            }
            if (!cell.IsVisible())
            {
                return "not visible";
            }
            if (!cell.IsPassable(player))
            {
                bool creature;
                string blocker = VisibleBlockerName(player, cell, out creature);
                // A wall runs; a creature in the way is one creature.
                collapsible = !creature;
                return blocker.Length > 0 ? "blocked by " + blocker : "blocked";
            }
            XRL.World.GameObject interactable =
                cell.GetHighestRenderLayerInteractableObjectFor(player, Remarkable);
            if (interactable != null && interactable != player && interactable.IsVisible())
            {
                string name = BlazonMarkup.StripLabel(interactable.DisplayName);
                if (name.Length > 0)
                {
                    collapsible = false;
                    return name;
                }
            }
            return "clear";
        }

        /// <summary>
        /// The game's own rule for what is not worth mentioning when walked
        /// over (Physics.SkipInPassingBy, Physics.cs:2174): no render, not
        /// visible, or tagged NoPassByMessage - floors, walkways, the
        /// Chavvah's floor and branches, and random flowers. A cell with
        /// only a brick walkway reads as "clear".
        /// </summary>
        public static bool Remarkable(XRL.World.GameObject candidate)
        {
            return candidate != null && candidate.Render != null
                && candidate.Render.Visible
                && !candidate.HasTagOrProperty("NoPassByMessage");
        }

        private static string VisibleBlockerName(XRL.World.GameObject player, XRL.World.Cell cell,
            out bool creature)
        {
            creature = false;
            XRL.World.GameObject combat = cell.GetCombatObject();
            if (combat != null && combat != player && combat.IsVisible())
            {
                creature = true;
                return BlazonMarkup.StripLabel(combat.DisplayName);
            }
            foreach (XRL.World.GameObject solid in cell.GetSolidObjectsFor(player))
            {
                if (solid != null && solid.IsVisible())
                {
                    string name = BlazonMarkup.StripLabel(solid.DisplayName);
                    if (name.Length > 0)
                    {
                        return name;
                    }
                }
            }
            return "";
        }
    }
}
