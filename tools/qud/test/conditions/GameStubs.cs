using System;
using System.Collections.Generic;

// The smallest stand-ins for what BlazonConditions.cs names, so that file can
// run outside the game. Only members BlazonConditions actually touches are
// here, with the shapes the decompile shows (repos/qud/decomp):
//
//   XRL.World/Effect.cs            Duration, SuppressInStageDisplay, GetDescription
//   XRL.World/GameObject.cs        Effects (an XRL.Collections.Rack, enumerated),
//                                  GetPart<T>()
//   XRL.World.Parts/Stomach.cs     FoodStatus(), WaterStatus()
//   XRL.World.Effects/             LiquidCovered, LiquidStained, Wading, all
//                                  Effect subclasses; their descriptions are
//                                  the liquid's own names
//
// These stubs prove nothing about the real API. That is the net48 compile
// check, which builds the same BlazonConditions.cs against the collected game
// assemblies; if the real Effect loses SuppressInStageDisplay, or
// XRL.World.Effects loses Wading, that build fails while this one would not.

namespace XRL
{
    public static class The
    {
        public static XRL.World.GameObject Player;
    }
}

namespace XRL.World
{
    public class Effect
    {
        public int Duration = 1;
        public bool Suppressed;
        public string Description;

        public virtual bool SuppressInStageDisplay()
        {
            return Suppressed;
        }

        public virtual string GetDescription()
        {
            return Description;
        }
    }

    public class GameObject
    {
        public List<Effect> Effects = new List<Effect>();

        private readonly Dictionary<Type, object> parts = new Dictionary<Type, object>();

        public void AddPart(object part)
        {
            parts[part.GetType()] = part;
        }

        public T GetPart<T>() where T : class
        {
            object part;
            if (parts.TryGetValue(typeof(T), out part))
            {
                return (T)part;
            }
            return null;
        }
    }
}

namespace XRL.World.Effects
{
    public class LiquidCovered : Effect
    {
    }

    public class LiquidStained : Effect
    {
    }

    public class Wading : Effect
    {
    }
}

namespace XRL.World.Parts
{
    public class Stomach
    {
        public string Food = "";
        public string Water = "";

        public string FoodStatus()
        {
            return Food;
        }

        public string WaterStatus()
        {
            return Water;
        }
    }
}

namespace Blazon
{
    /// <summary>Records what BlazonConditions sent, and to which of the two
    /// collections: the whole point of the test is that a coating never
    /// arrives as a condition.</summary>
    public class BlazonBridge
    {
        public bool Enabled = true;
        public List<string> Conditions = new List<string>();
        public List<string> Coatings = new List<string>();
        public List<string> Calls = new List<string>();

        public void EmitCondition(string body)
        {
            Conditions.Add(body);
            Calls.Add("condition:" + body);
        }

        public void EmitCoating(string body)
        {
            Coatings.Add(body);
            Calls.Add("coating:" + body);
        }
    }

    /// <summary>The game's singleton task queue, run inline. The real one
    /// queues onto the game thread; either way the action runs exactly
    /// once per accepted poll.</summary>
    public static class BlazonGameThread
    {
        public const string StageView = "Stage";

        public static void RunSingleton(string site, string taskId, Action action)
        {
            action();
        }
    }
}
