// Compiled ONLY into disposable negative-control library copies by build.py.
using System;
using System.Runtime.CompilerServices;
namespace Blazon.UnixDatagrams
{
    internal static class OriginControl
    {
        [MethodImpl(MethodImplOptions.NoInlining)]
        public static void Bounce(Action callback){callback();}
        [MethodImpl(MethodImplOptions.NoInlining)]
        public static void ThrowAbsent(){throw new NotImplementedException("PHASE3_PRIMARY_ABSENT: origin control");}
    }
}
