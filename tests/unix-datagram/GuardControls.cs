// These forbidden calls are compiled for IL inspection only, never invoked.
using System;
using System.IO;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Threading;
namespace SenderSpec
{
    static class GuardControls
    {
        sealed class FileInfoControl { public void Bad(string p){new FileInfo(p).Delete();} }
        sealed class DirectoryInfoControl { public void Bad(string p){new DirectoryInfo(p).Delete();} }
        sealed class FileStreamControl { public void Bad(string p){new FileStream(p,FileMode.Open).Dispose();} }
        sealed class StreamReaderControl { public void Bad(string p){new StreamReader(p).Dispose();} }
        sealed class NativeControl { [DllImport("never-load-sender-control")] public static extern int Bad(); }
        sealed class CloseControl { public void Bad(Socket s){s.Close(1);} }
        sealed class SpinWaitControl { public void Bad(){new SpinWait().SpinOnce();} }
        sealed class SpinLockControl { public void Bad(){bool taken=false;new SpinLock().Enter(ref taken);} }
        internal static int Run()
        {
            Type[] types={typeof(FileInfoControl),typeof(DirectoryInfoControl),typeof(FileStreamControl),typeof(StreamReaderControl),typeof(NativeControl),typeof(CloseControl),typeof(SpinWaitControl),typeof(SpinLockControl)};
            string[] names={"fileinfo","directoryinfo","filestream","streamreader","native","close-timeout","spinwait","spinlock"};
            string[] assertions={"no-receiver-filesystem-operations","no-receiver-filesystem-operations","no-receiver-filesystem-operations","no-receiver-filesystem-operations","no-native-import","no-socket-close-timeout","no-spin-wait","no-spin-wait"};
            for(int i=0;i<types.Length;i++)
            {
                bool fired=false;
                try{ApiChecks.InspectControl(types[i]);}
                catch(AssertFailure e){Check.That(e.Message.Contains(assertions[i]),"guard-wrong-assertion:"+e.Message);fired=true;Console.WriteLine("KILLED\tguard-"+names[i]+"\tcompiled-il\t"+e.Message);}
                Check.That(fired,"guard-control-survived:"+names[i]);
            }
            return types.Length;
        }
    }
}
