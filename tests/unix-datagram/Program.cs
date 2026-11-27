using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Diagnostics;
using System.Runtime.CompilerServices;
namespace SenderSpec
{
    static class Program
    {
        static int Main(string[] args)
        {
            try
            {
                if(args.Length<1)throw new ArgumentException("mode required: primary, shadow, negative, serve");
                if(args[0]=="serve")return Serve(args[1],args[2]);
                if(args[0]=="negative")return Negative();
                if(args[0]=="list"){foreach(var c in ContractTests.Build(new Shadow()))Console.WriteLine("CASE\t"+c.Name);return 0;}
                ISubject subject=args[0]=="primary"?(ISubject)new Primary():args[0]=="shadow"?new Shadow():null;
                if(subject==null)throw new ArgumentException("unknown mode");
                int pass=0,fail=0,missing=0;
                foreach(var test in ContractTests.Build(subject))
                {
                    try{test.Body();pass++;Console.WriteLine("PASS\t"+test.Name);}
                    catch(Exception e)
                    {
                        if(IsPrimaryAbsent(e)){missing++;Console.WriteLine("MISSING_PRIMARY\t"+test.Name);}
                        else{fail++;Console.WriteLine("FAIL\t"+test.Name+"\t"+e.GetType().Name+":"+e.Message.Replace('\n',' '));}
                    }
                }
                Console.WriteLine("SUMMARY\tpass="+pass+"\tfail="+fail+"\tmissing="+missing);
                return fail>0?1:missing>0?3:0;
            }
            catch(AssertFailure e){Console.Error.WriteLine("ASSERTION_FAILURE: "+e);return 1;}
            catch(Exception e){Console.Error.WriteLine("HARNESS_ERROR: "+e);return 1;}
        }
        static int Negative()
        {
            string[,] controls={
                {"accept-short","send.count.4","accepted-iff-full-count"},
                {"empty-noop","send.empty.0","host-attempted"},
                {"allow-nul","path.nul","failed-open-no-transport"},
                {"allow-long","path.bytes-107-width-1","failed-open-no-transport"},
                {"leave-blocking","path.bytes-105-width-1","one-set"},
                {"retry-wouldblock","mapping.Send.WouldBlock","one-send-no-retry"},
                {"close-twice","close.sequence.0.CCDD","cached-close-identity"},
                {"retain-copy","send.no-retained-payload","payload-copy-not-retained"},
                {"retain-wrapped-copy","send.no-retained-payload","payload-copy-not-retained"},
                {"recognized-close-code","recognized.Close.0","failure-code"},
                {"recognized-close-code","recognized.Close.1","failure-code"},
                {"recognized-close-stage","recognized.Close.0","failure-stage"},
                {"recognized-close-stage","recognized.Close.1","failure-stage"},
                {"terminal-on-pnse","recognized.Send.0","recognized-refusal-remains-open"},
                {"null-message-evidence","send.null-before-closed","null-message-no-evidence"},
                {"clean-closed-evidence","send.null-before-closed","clean-local-closed-no-evidence"}
            };
            for(int i=0;i<controls.GetLength(0);i++)
            {
                string mutation=controls[i,0],name=controls[i,1],assertion=controls[i,2];
                var test=ContractTests.Build(new Shadow{Mutation=mutation}).Single(x=>x.Name==name);
                bool killed=false;
                try{test.Body();}catch(AssertFailure e){Check.That(e.Message.Contains(assertion),"wrong-negative-assertion:"+e.Message);killed=true;Console.WriteLine("KILLED\t"+mutation+(mutation.StartsWith("recognized-close-")?"-"+name.Substring(name.Length-1):"")+"\t"+name+"\t"+e.Message);}
                Check.That(killed,"negative-control-survived:"+mutation);
            }
            Exception fakeAbsent=null;
            try{ThrowTestOwnedAbsent();}catch(Exception e){fakeAbsent=e;}
            Check.That(fakeAbsent!=null && !IsPrimaryAbsent(fakeAbsent),"test-owned-notimplemented-must-not-be-primary-absent");
            Console.WriteLine("KILLED\tfalse-missing-origin\tharness.classification\ttest-owned NotImplementedException retained as a failure");
            Type origin=typeof(Blazon.UnixDatagrams.UnixDatagramTransport).Assembly.GetType("Blazon.UnixDatagrams.OriginControl");
            Check.That(origin!=null,"origin-control-assembly-required");
            Exception routed=null,genuine=null;
            try{origin.GetMethod("Bounce").Invoke(null,new object[]{(Action)ThrowTestOwnedAbsent});}catch(TargetInvocationException e){routed=e.InnerException;}
            Check.That(routed!=null && !IsPrimaryAbsent(routed),"routed-test-owned-origin");
            try{origin.GetMethod("ThrowAbsent").Invoke(null,null);}catch(TargetInvocationException e){genuine=e.InnerException;}
            Check.That(IsPrimaryAbsent(genuine),"genuine-primary-throwing-origin");
            Console.WriteLine("KILLED\trouted-false-missing-origin\tharness.classification\tcallback origin rejected; genuine primary origin accepted");
            Action genuineAction=(Action)Delegate.CreateDelegate(typeof(Action),origin.GetMethod("ThrowAbsent"));
            Exception rethrown=null;
            try{Check.Throws(genuineAction,new Exception("not-the-primary"),"origin-rethrow-control");}catch(Exception e){rethrown=e;}
            Check.That(IsPrimaryAbsent(rethrown),"first-observed-origin-survives-edi-rethrow");
            Console.WriteLine("KILLED\trethrow-origin-preserved\tharness.classification\tgenuine origin retained across assertion-helper EDI rethrow");
            int guards=GuardControls.Run();
            ContractTests.CheckOpenOrder(new List<string>{"platform-arch","platform-linux","create","set-blocking:False","get-blocking"});
            bool badOrder=false;
            try{ContractTests.CheckOpenOrder(new List<string>{"platform-arch","create","platform-linux","set-blocking:False","get-blocking"});}catch(AssertFailure){badOrder=true;}
            Check.That(badOrder,"platform-after-create-rejected");
            Console.WriteLine("KILLED\tplatform-query-order\topen-order\tlate platform check rejected; reversed pre-resource order accepted");
            int total=controls.GetLength(0)+4+guards;
            Console.WriteLine("SUMMARY\tnegative="+total+"\tkilled="+total);return 0;
        }
        [MethodImpl(MethodImplOptions.NoInlining)]
        static void ThrowTestOwnedAbsent(){throw new NotImplementedException("PHASE3_PRIMARY_ABSENT: UnixDatagramTransport");}
        sealed class ThrowingOrigin
        {
            internal readonly MethodBase Site;
            internal ThrowingOrigin(Exception error)
            {
                var frame=new StackTrace(error,false).GetFrame(0);
                Site=frame==null?error.TargetSite:frame.GetMethod();
            }
        }
        static readonly ConditionalWeakTable<Exception,ThrowingOrigin> Origins=new ConditionalWeakTable<Exception,ThrowingOrigin>();
        internal static bool IsPrimaryAbsent(Exception error)
        {
            var missing=error as NotImplementedException;
            if(missing==null || missing.Message==null || !missing.Message.StartsWith("PHASE3_PRIMARY_ABSENT:",StringComparison.Ordinal))return false;
            // Check.Throws first classifies before its EDI rethrow. Mono's frame
            // API then exposes the rethrow helper, although the formatted stack
            // retains the original trace. Remember only that first observed
            // throwing frame, weakly and without mutating the exception. Never
            // search later frames or a namespace string for primary ownership.
            var site=Origins.GetValue(missing,e=>new ThrowingOrigin(e)).Site;
            return site!=null && site.DeclaringType!=null && site.DeclaringType.Assembly==typeof(Blazon.UnixDatagrams.UnixDatagramTransport).Assembly;
        }
        static string S(Sent r){return "SEND\t"+(r.Accepted?"Accepted":r.Failure.Code)+"\t"+(r.Requested.HasValue?r.Requested.ToString():"null")+"\t"+r.Attempted+"\t"+(r.Returned.HasValue?r.Returned.ToString():"null")+"\t"+(r.Failure==null?"-":r.Failure.Stage)+"\t"+(r.Failure==null||!r.Failure.Error.HasValue?"-":r.Failure.Error.ToString())+"\t"+(r.Failure==null||!r.Failure.Native.HasValue?"-":r.Failure.Native.ToString());}
        static int Serve(string mode,string path)
        {
            ISubject subject=mode=="primary"?(ISubject)new Primary():new Shadow();
            ITransport transport=null;
            try
            {
                Opened o=subject.Open(path,null);
                if(!o.Succeeded){Console.WriteLine("OPEN\t"+o.Failure.Code+"\t"+o.Failure.Stage+"\t"+o.Failure.Reason);return 0;}
                transport=o.Transport;Console.WriteLine("OPEN\tOK");
                string line;
                while((line=Console.ReadLine())!=null)
                {
                    string[] bits=line.Split(new[]{' '},2);string command=bits[0];
                    if(command=="send")Console.WriteLine(S(transport.Send(Convert.FromBase64String(bits.Length>1?bits[1]:""))));
                    else if(command=="mutate"){var bytes=Convert.FromBase64String(bits[1]);var result=transport.Send(bytes);Array.Clear(bytes,0,bytes.Length);Console.WriteLine(S(result));}
                    else if(command=="null")Console.WriteLine(S(transport.Send(null)));
                    else if(command=="size")Console.WriteLine(S(transport.Send(new byte[Int32.Parse(bits[1])])));
                    else if(command=="fill")
                    {
                        int limit=Int32.Parse(bits[1]),accepted=0;Sent result=null;
                        for(int i=0;i<limit;i++){result=transport.Send(Encoding.ASCII.GetBytes("queue:"+i.ToString("D5")));if(!result.Accepted)break;accepted++;}
                        Console.WriteLine("FILL\t"+accepted+"\t"+(result==null?"NONE":S(result)));
                    }
                    else if(command=="parallel")
                    {
                        int n=Int32.Parse(bits[1]);var threads=new Thread[n];var results=new Sent[n];var errors=new Exception[n];var start=new ManualResetEvent(false);
                        for(int i=0;i<n;i++){int k=i;threads[i]=new Thread(()=>{start.WaitOne();try{results[k]=transport.Send(Encoding.ASCII.GetBytes("thread:"+k.ToString("D3")));}catch(Exception e){errors[k]=e;}}){IsBackground=true};threads[i].Start();}
                        start.Set();foreach(var thread in threads)Check.That(thread.Join(3000),"host-thread-timeout");
                        for(int i=0;i<n;i++){Check.That(errors[i]==null,"host-thread-exception");Check.That(results[i].Accepted,"host-thread-refusal");}Console.WriteLine("PARALLEL\t"+n);
                    }
                    else if(command=="close"){var c=transport.Close();Console.WriteLine("CLOSE\t"+(c.Failure==null?"OK":c.Failure.Code));}
                    else if(command=="dispose"){transport.Dispose();Console.WriteLine("DISPOSE\tOK");}
                    else if(command=="exit")break;
                    else throw new ArgumentException("unknown command");
                }
                return 0;
            }
            catch(NotImplementedException e){if(!IsPrimaryAbsent(e))throw;Console.WriteLine("MISSING_PRIMARY\t"+e.Message);return 3;}
            finally{if(transport!=null)transport.Dispose();}
        }
    }
}
