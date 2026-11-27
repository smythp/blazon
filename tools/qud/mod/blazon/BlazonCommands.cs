using System;

namespace XRL.World.Parts
{
    /// <summary>
    /// Retired player part, kept only so saves that serialized it still load.
    /// Adventure-layer commands dispatched as player events through this
    /// part (Commands.xml Auto="Down"), so F3 could not stop speech in a
    /// menu. The keys are now UI-layer commands polled once per frame from
    /// the persistent ticker (BlazonTicker.PollCommands), so
    /// this part registers nothing and forwards nothing: a save that still
    /// carries it must not produce a second input per key press.
    /// </summary>
    [Serializable]
    public class BlazonCommandListener : IPart
    {
        public override bool AllowStaticRegistration()
        {
            return true;
        }
    }
}
