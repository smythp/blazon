using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
namespace SenderSpec
{
    // Bounded instance-state inspection, not a heap or arbitrary covert-storage proof.
    static class RetentionCheck
    {
        internal static byte[] Payload()
        {
            var bytes=new byte[16384];
            for(int i=0;i<bytes.Length;i++)bytes[i]=(byte)((i*31+i/251+17)%256);
            return bytes;
        }
        sealed class Identity : IEqualityComparer<object>
        {
            public new bool Equals(object a,object b){return Object.ReferenceEquals(a,b);}
            public int GetHashCode(object value){return RuntimeHelpers.GetHashCode(value);}
        }
        internal static void AssertAbsent(object transport,object result,Rig externalRig)
        {
            var pending=new Queue<Tuple<object,int>>();
            var seen=new HashSet<object>(new Identity());
            pending.Enqueue(Tuple.Create(transport,0));pending.Enqueue(Tuple.Create(result,0));
            byte[] needle=Payload();
            while(pending.Count>0)
            {
                var item=pending.Dequeue();object value=item.Item1;
                if(value==null || Object.ReferenceEquals(value,externalRig) || !seen.Add(value))continue;
                Check.That(seen.Count<=4096 && item.Item2<=32,"retention-state-traversal-bound");
                var bytes=value as byte[];
                if(bytes!=null){Check.That(!bytes.SequenceEqual(needle),"payload-copy-not-retained");continue;}
                Type type=value.GetType();
                if(type.IsPrimitive || type.IsEnum || value is string || value is Type || value is MemberInfo)continue;
                var callback=value as Delegate;
                if(callback!=null)
                {
                    foreach(var entry in callback.GetInvocationList())pending.Enqueue(Tuple.Create(entry.Target,item.Item2+1));
                    continue;
                }
                var array=value as Array;
                if(array!=null)
                {
                    Check.That(array.Length<=4096,"retention-array-traversal-bound");
                    foreach(object child in array)pending.Enqueue(Tuple.Create(child,item.Item2+1));
                    continue;
                }
                for(Type owner=type;owner!=null;owner=owner.BaseType)
                    foreach(var field in owner.GetFields(BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly))
                        pending.Enqueue(Tuple.Create(field.GetValue(value),item.Item2+1));
            }
        }
    }
}
