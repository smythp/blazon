using System;
using System.Collections.Generic;
using System.Linq;
using System.Net.Sockets;
using System.Reflection;
using System.Reflection.Emit;
using System.Runtime.InteropServices;
namespace SenderSpec
{
    static class ApiChecks
    {
        // Structural evidence complements (and never replaces) runtime conformance.
        public static void NoForbiddenCalls()
        {
            Assembly assembly=typeof(Blazon.UnixDatagrams.UnixDatagramTransport).Assembly;
            foreach(var reference in assembly.GetReferencedAssemblies())
                Check.That(reference.Name=="mscorlib" || reference.Name=="netstandard" || reference.Name.StartsWith("System"),"bcl-only-assembly-reference:"+reference.Name);
            var codes=new Dictionary<short,OpCode>();
            foreach(var field in typeof(OpCodes).GetFields(BindingFlags.Public|BindingFlags.Static))
                if(field.FieldType==typeof(OpCode)){var code=(OpCode)field.GetValue(null);codes[code.Value]=code;}
            foreach(Type type in assembly.GetTypes())
                InspectType(type,codes);
        }
        internal static void InspectControl(Type type)
        {
            var codes=new Dictionary<short,OpCode>();
            foreach(var field in typeof(OpCodes).GetFields(BindingFlags.Public|BindingFlags.Static))
                if(field.FieldType==typeof(OpCode)){var code=(OpCode)field.GetValue(null);codes[code.Value]=code;}
            InspectType(type,codes);
        }
        static void InspectType(Type type,Dictionary<short,OpCode> codes)
        {
            {
                var methods=new List<MethodBase>();
                methods.AddRange(type.GetMethods(BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Static|BindingFlags.Instance|BindingFlags.DeclaredOnly));
                methods.AddRange(type.GetConstructors(BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Static|BindingFlags.Instance));
                foreach(var method in methods)
                {
                    Check.That((method.Attributes&MethodAttributes.PinvokeImpl)==0 && !method.IsDefined(typeof(DllImportAttribute),false),"no-native-import:"+method.Name);
                    MethodBody body=method.GetMethodBody();if(body==null)continue;
                    byte[] il=body.GetILAsByteArray();int i=0;
                    while(i<il.Length)
                    {
                        short key=il[i++];if(key==0xFE)key=(short)(0xFE00|il[i++]);
                        OpCode code=codes[key];
                        if(code.OperandType==OperandType.InlineMethod)
                        {
                            MethodBase called=method.Module.ResolveMethod(BitConverter.ToInt32(il,i));
                            string owner=called.DeclaringType.FullName,name=called.Name;
                            if(owner==typeof(Socket).FullName)
                            {
                                string[] forbidden={"Connect","Bind","Shutdown","Receive","ReceiveFrom","ReceiveMessageFrom","Poll","Select","SetSocketOption","set_SendBufferSize","set_SendTimeout","set_ReceiveTimeout"};
                                Check.That(!forbidden.Contains(name) && !name.Contains("Async") && !name.StartsWith("Begin") && !name.StartsWith("End"),"no-forbidden-socket-api:"+name);
                                Check.That(!(name=="Close" && called.GetParameters().Length!=0),"no-socket-close-timeout");
                            }
                            Type declaring=called.DeclaringType;
                            Check.That(owner!="System.IO.File" && owner!="System.IO.Directory" &&
                                !typeof(System.IO.FileSystemInfo).IsAssignableFrom(declaring) &&
                                !typeof(System.IO.FileStream).IsAssignableFrom(declaring) &&
                                owner!="System.IO.StreamReader" && owner!="System.IO.StreamWriter" &&
                                owner!="System.IO.FileSystemWatcher" && !owner.StartsWith("System.IO.MemoryMappedFiles.") &&
                                owner!="Microsoft.Win32.SafeHandles.SafeFileHandle" && owner!="System.IO.RandomAccess",
                                "no-receiver-filesystem-operations:"+owner+"."+name);
                            Check.That(!(owner=="System.IO.Path" && name=="GetFullPath"),"no-path-normalization");
                            Check.That(owner!="System.Console" && owner!="System.Threading.Thread" && owner!="System.Threading.ThreadPool" && owner!="System.Threading.Tasks.Task" && owner!="System.Threading.Timer","no-logging-sleep-scheduled-work:"+owner);
                            Check.That(owner!="System.Threading.SpinWait" && owner!="System.Threading.SpinLock","no-spin-wait:"+owner);
                            Check.That(!(owner=="System.DateTime" && (name=="get_Now" || name=="get_UtcNow")) && owner!="System.Diagnostics.Stopwatch","no-clock");
                        }
                        switch(code.OperandType)
                        {
                            case OperandType.InlineNone: break;
                            case OperandType.ShortInlineBrTarget:case OperandType.ShortInlineI:case OperandType.ShortInlineVar:i++;break;
                            case OperandType.InlineVar:i+=2;break;
                            case OperandType.InlineI8:case OperandType.InlineR:i+=8;break;
                            case OperandType.InlineSwitch:int count=BitConverter.ToInt32(il,i);i+=4+4*count;break;
                            default:i+=4;break;
                        }
                        Check.That(i<=il.Length,"valid-il-instruction-width");
                    }
                }
            }
        }
    }
}
