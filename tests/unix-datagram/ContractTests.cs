using System;
using System.Collections.Generic;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
namespace SenderSpec
{
    sealed class Case { public string Name; public Action Body; }
    static class ContractTests
    {
        static readonly byte[] Payload = { 0, 255, 128, 65, 0 };
        static void Add(List<Case> tests, string name, Action body) { tests.Add(new Case { Name=name, Body=body }); }
        static ITransport Open(ISubject s, Rig r, string path="/private/not-preflighted")
        {
            Opened o=s.Open(path,r);
            Check.That(o.Succeeded && o.Transport!=null && o.Failure==null && o.Cleanup==null,"open-exactly-transport");
            Check.Equal(r.Creates,1,"one-create"); Check.Equal(r.Sets,1,"one-set"); Check.Equal(r.Gets,1,"verify-nonblocking");
            CheckOpenOrder(r.Log);
            return o.Transport;
        }
        internal static void CheckOpenOrder(List<string> log)
        {
            int create=log.IndexOf("create"),set=log.IndexOf("set-blocking:False"),get=log.IndexOf("get-blocking");
            Check.That(create>=2 && set==create+1 && get==set+1 && get==log.Count-1,"open-resource-order");
            Check.That(log.Take(create).All(x=>x=="platform-linux" || x=="platform-arch") &&
                log.Take(create).Contains("platform-linux") && log.Take(create).Contains("platform-arch"),"platform-before-resource");
        }
        static void Refused(Opened o, Rig r, string code, string stage, string reason=null, int creates=0, int disposes=0)
        {
            Check.That(!o.Succeeded && o.Transport==null,"failed-open-no-transport"); Check.Failure(o.Failure,code,stage,reason);
            Check.Equal(r.Creates,creates,"failed-open-create-count"); Check.Equal(r.Disposals,disposes,"failed-open-dispose-count");
        }
        static void Evidence(Failure f, Exception e)
        {
            Check.Equal(f.Type,e.GetType().FullName,"evidence-type"); Check.Equal(f.Message,e.Message,"evidence-message-verbatim");
            var se=e as SocketException;
            Check.Equal(f.Error,se==null ? (SocketError?)null : se.SocketErrorCode,"evidence-managed-enum");
            Check.Equal(f.Native,se==null ? (int?)null : se.NativeErrorCode,"evidence-reported-not-invented-errno");
            Check.That(f.Reason==null,"host-error-not-validation-reason");
        }
        static void Result(Sent r,int? requested,bool attempted,int? returned,string code=null,string stage="Send",string reason=null)
        {
            Check.Equal(r.Requested,requested,"requested-bytes"); Check.Equal(r.Attempted,attempted,"host-attempted"); Check.Equal(r.Returned,returned,"returned-bytes");
            Check.Equal(r.Accepted,code==null,"accepted-iff-full-count");
            if(code==null) Check.That(r.Failure==null,"accepted-no-failure"); else Check.Failure(r.Failure,code,stage,reason);
            if(reason=="NullMessage") NoEvidence(r.Failure,"null-message-no-evidence");
        }
        static void NoEvidence(Failure f,string assertion)
        {
            Check.That(f.Type==null && f.Message==null && f.Error==null && f.Native==null,assertion);
        }
        // Literal expectations for socket-error classification.
        static readonly string[,] Mappings = {
            {"ConnectionRefused","Unavailable"},{"AddressNotAvailable","Unavailable"},{"WouldBlock","WouldBlock"},
            {"MessageSize","TooLarge"},{"AccessDenied","PermissionDenied"},{"ProtocolType","InvalidEndpoint"},{"InvalidArgument","InvalidEndpoint"},
            {"AddressFamilyNotSupported","UnsupportedPlatform"},{"ProtocolFamilyNotSupported","UnsupportedPlatform"},
            {"ProtocolNotSupported","UnsupportedPlatform"},{"SocketNotSupported","UnsupportedPlatform"},{"OperationNotSupported","UnsupportedPlatform"},
            {"Shutdown","IoError"},{"Disconnecting","IoError"},{"Interrupted","IoError"},{"TimedOut","IoError"},{"NotConnected","IoError"},
            {"NoBufferSpaceAvailable","IoError"},{"TooManyOpenSockets","IoError"},{"SocketError","IoError"},{"123456","IoError"},{"Success","IoError"}
        };
        public static List<Case> Build(ISubject subject)
        {
            var tests=new List<Case>();
            Action<string,string,string> badPath=(name,path,reason)=>Add(tests,"path."+name,()=>{
                var rig=new Rig();
                var o=subject.Open(path,rig);
                Refused(o,rig,reason=="NullPath"?"InvalidArgument":"InvalidEndpoint","ValidatePath",reason);
                Check.Equal(rig.Queries,0,"path-before-platform"); Check.That(o.Cleanup==null && o.Failure.Type==null && o.Failure.Native==null,"validation-no-evidence");
            });
            badPath("null",null,"NullPath"); badPath("empty","","EmptyPath"); badPath("relative","abc","RelativePath");
            badPath("abstract","\0name","RelativePath"); badPath("relative-before-nul-unicode","x\0\uD800","RelativePath");
            badPath("nul","/x\0tail","EmbeddedNul"); badPath("nul-before-unicode","/\uD800\0","EmbeddedNul");
            badPath("high-surrogate","/\uD800","InvalidUnicode"); badPath("low-surrogate","/\uDC00","InvalidUnicode");
            badPath("reversed-pair","/\uDC00\uD800","InvalidUnicode"); badPath("high-before-letter","/\uD800x","InvalidUnicode");
            badPath("high-high","/\uD800\uDBFF","InvalidUnicode"); badPath("long-before-late-invalid","/"+new string('a',100000)+"\uD800","InvalidUnicode");
            badPath("long-before-late-nul","/"+new string('a',100000)+"\0\uDC00","EmbeddedNul");
            badPath("three-byte-count-under-106-but-bytes-over","/"+new string('\u20AC',36),"PathTooLong");
            for(int n=105;n<=108;n++)
            {
                int size=n;
                foreach(string suffix in new[]{"a","\u00E9","\u20AC","\uD83D\uDE00"})
                {
                    string tail=suffix; int width=tail=="a"?1:tail=="\u00E9"?2:tail=="\u20AC"?3:4;
                    string path="/"+new string('a',size-1-width)+tail;
                    if(size>106) badPath("bytes-"+size+"-width-"+width,path,"PathTooLong");
                    else Add(tests,"path.bytes-"+size+"-width-"+width,()=>{
                        var rig=new Rig(); var t=Open(subject,rig,path); t.Send(Payload);
                        Check.Equal(rig.Endpoint.Serialize().Size,size+3,"sockaddr-boundary-size"); t.Close();
                        byte[] expected=width==1?new byte[]{97}:width==2?new byte[]{195,169}:width==3?new byte[]{226,130,172}:new byte[]{240,159,152,128};
                        var serialized=rig.Endpoint.Serialize();
                        for(int i=0;i<width;i++)Check.Equal(serialized[2+size-width+i],expected[i],"boundary-tail-byte");
                        Check.Equal(serialized[serialized.Size-1],(byte)0,"boundary-terminal-nul");
                    });
                }
            }
            // Expected UTF-8 bytes are literal, including no normalization/collapse.
            var literals=new[]{
                Tuple.Create("slash","/",new byte[]{47}),
                Tuple.Create("space","/a b",new byte[]{47,97,32,98}),
                Tuple.Create("composed","/\u00E9",new byte[]{47,195,169}),
                Tuple.Create("decomposed","/e\u0301",new byte[]{47,101,204,129}),
                Tuple.Create("pair","/\uD83D\uDE00",new byte[]{47,240,159,152,128}),
                Tuple.Create("spelling","//a/../b",new byte[]{47,47,97,47,46,46,47,98}),
                Tuple.Create("trailing-slash","/tmp/",new byte[]{47,116,109,112,47}),
                Tuple.Create("bom","/\uFEFF",new byte[]{47,239,187,191})
            };
            foreach(var literal in literals)
            {
                var v=literal;
                Add(tests,"endpoint."+v.Item1,()=>{
                    var rig=new Rig(); var t=Open(subject,rig,v.Item2); t.Send(Payload);
                    EndPoint ep=rig.Endpoint; var a=ep.Serialize();
                    Check.Equal(ep.AddressFamily,AddressFamily.Unix,"endpoint-family"); Check.Equal(a.Family,AddressFamily.Unix,"serialized-family");
                    Check.Equal(a.Size,v.Item3.Length+3,"serialized-size");
                    for(int i=0;i<v.Item3.Length;i++) Check.Equal(a[i+2],v.Item3[i],"literal-path-byte");
                    Check.Equal(a[a.Size-1],(byte)0,"terminal-nul"); a[2]=33;
                    var b=ep.Serialize(); Check.That(!Object.ReferenceEquals(a,b),"fresh-socketaddress"); Check.Equal(b[2],(byte)47,"host-mutation-isolation");
                    t.Send(Payload); Check.That(Object.ReferenceEquals(ep,rig.Endpoint),"cached-endpoint-identity"); t.Close();
                });
            }
            Add(tests,"path.scalar-property",()=>{
                int[] scalars={1,127,128,2047,2048,0xD7FF,0xE000,0xFFFF,0x10000,0x10FFFF};
                foreach(int scalar in scalars)
                {
                    string unit=Char.ConvertFromUtf32(scalar); int width=scalar<128?1:scalar<2048?2:scalar<65536?3:4;
                    for(int repeats=1;repeats<=110/width;repeats++)
                    {
                        string p="/"+String.Concat(Enumerable.Repeat(unit,repeats)); var rig=new Rig(); var o=subject.Open(p,rig);
                        Check.Equal(o.Succeeded,1+repeats*width<=106,"scalar-byte-property");
                        if(o.Succeeded) o.Transport.Close(); else Refused(o,rig,"InvalidEndpoint","ValidatePath","PathTooLong");
                    }
                }
            });
            Add(tests,"path.constant-auxiliary-allocation",()=>{
                MethodInfo method=typeof(GC).GetMethod("GetAllocatedBytesForCurrentThread",Type.EmptyTypes);
                Check.That(method!=null,"SETUP_REQUIRED:allocation-counter");
                var allocated=(Func<long>)Delegate.CreateDelegate(typeof(Func<long>),method);
                string path="/"+new string('a',2000000);
                subject.Open("/"+new string('a',200),new Rig());
                long before=allocated(); var o=subject.Open(path,new Rig()); long used=allocated()-before;
                Check.Failure(o.Failure,"InvalidEndpoint","ValidatePath","PathTooLong"); Check.That(used<65536,"constant-auxiliary-space:allocated="+used);
            });
            foreach(bool linux in new[]{false,true}) foreach(Architecture arch in new[]{Architecture.X64,Architecture.X86,Architecture.Arm,Architecture.Arm64,(Architecture)999})
            {
                bool os=linux; Architecture a=arch;
                Add(tests,"platform."+os+"."+a,()=>{ var rig=new Rig{Linux=os,Arch=a}; var o=subject.Open("/absent",rig); if(os && a==Architecture.X64){Check.That(o.Succeeded,"supported-platform");o.Transport.Close();}else Refused(o,rig,"UnsupportedPlatform","CheckPlatform"); });
            }
            Add(tests,"platform.initializer",()=>{var ex=new TypeInitializationException("RuntimeInformation",new MarkerException("native-load"));var rig=new Rig{PlatformError=ex};Check.Throws(()=>subject.Open("/x",rig),ex,"platform-primary-propagation");Check.Equal(rig.Creates,0,"initializer-no-acquisition");});
            Add(tests,"platform.recognized",()=>{var ex=new PlatformNotSupportedException("injected");var rig=new Rig{PlatformError=ex};var o=subject.Open("/x",rig);Refused(o,rig,"UnsupportedPlatform","CheckPlatform");Evidence(o.Failure,ex);});
            Add(tests,"open.sticky-blocking",()=>{var r=new Rig{StickyBlocking=true};var o=subject.Open("/x",r);Refused(o,r,"IoError","SetNonblocking",null,1,1);Check.That(o.Failure.Type==null && o.Failure.Native==null,"verification-no-invented-evidence");});
            // Complete SocketError mapping at all four exception stages.
            var map=new Dictionary<SocketError,string>();
            for(int i=0;i<Mappings.GetLength(0);i++) map[(SocketError)Enum.Parse(typeof(SocketError),Mappings[i,0])]=Mappings[i,1];
            foreach(SocketError error in Enum.GetValues(typeof(SocketError))) if(!map.ContainsKey(error)) map[error]="IoError";
            foreach(var pair in map) foreach(string stage in new[]{"CreateSocket","SetNonblocking","Send","Close"})
            {
                SocketError error=pair.Key; string expected=pair.Value, at=stage;
                Add(tests,"mapping."+at+"."+error,()=>{
                    var ex=new SocketException((int)error); var r=new Rig(); Failure f;
                    if(at=="CreateSocket"){r.CreateError=ex;var o=subject.Open("/x",r);Refused(o,r,expected,at,null,1,0);f=o.Failure;}
                    else if(at=="SetNonblocking"){r.SetError=ex;var o=subject.Open("/x",r);Refused(o,r,expected,at,null,1,1);f=o.Failure;}
                    else {var t=Open(subject,r);if(at=="Send"){r.SendError=ex;var s=t.Send(Payload);Result(s,5,true,null,expected);f=s.Failure;Check.Equal(r.Sends,1,"one-send-no-retry");r.SendError=null;Result(t.Send(Payload),5,true,5);Check.Equal(r.Creates,1,"refusal-no-replacement");t.Close();}else{r.DisposeError=ex;var c=t.Close();Check.Failure(c.Failure,expected,at);f=c.Failure;Check.That(Object.ReferenceEquals(c.Identity,t.Close().Identity),"cached-close-identity");t.Dispose();Check.Equal(r.Disposals,1,"one-disposal");}}
                    Evidence(f,ex);
                });
            }
            foreach(string stage in new[]{"CreateSocket","SetNonblocking","Send","Close"}) foreach(int kind in new[]{0,1})
            {
                string at=stage;int k=kind;
                Add(tests,"recognized."+at+"."+k,()=>{
                    Exception ex=k==0?(Exception)new PlatformNotSupportedException("specific"):new ObjectDisposedException("owned");
                    string expected=k==0?"UnsupportedPlatform":at=="Send"?"Closed":"IoError";var r=new Rig();Failure f;
                    if(at=="CreateSocket"){r.CreateError=ex;var o=subject.Open("/x",r);Refused(o,r,expected,at,null,1,0);f=o.Failure;}
                    else if(at=="SetNonblocking"){r.SetError=ex;var o=subject.Open("/x",r);Refused(o,r,expected,at,null,1,1);f=o.Failure;}
                    else{var t=Open(subject,r);if(at=="Send"){r.SendError=ex;var s=t.Send(Payload);Result(s,5,true,null,expected);f=s.Failure;if(k==0){Check.Equal(r.Disposals,0,"recognized-refusal-remains-open");r.SendError=null;Result(t.Send(Payload),5,true,5);Check.Equal(r.Sends,2,"recognized-explicit-followup-send");Check.Equal(r.Creates,1,"recognized-no-replacement");Check.Equal(r.Disposals,0,"recognized-refusal-remains-open");}}else{r.DisposeError=ex;f=t.Close().Failure;}t.Dispose();Check.Equal(r.Disposals,1,"recognized-one-disposal");} Check.Failure(f,expected,at); Evidence(f,ex);
                });
            }
            foreach(Exception ex0 in new Exception[]{new ArgumentException("endpoint"),new ArgumentOutOfRangeException("endpoint")})
            { Exception ex=ex0; Add(tests,"send.argument."+ex.GetType().Name,()=>{var r=new Rig();var t=Open(subject,r);r.SendError=ex;var s=t.Send(Payload);Result(s,5,true,null,"InvalidEndpoint");Evidence(s.Failure,ex);r.SendError=null;Result(t.Send(Payload),5,true,5);t.Close();}); }
            foreach(bool getter in new[]{false,true}) foreach(int primary in new[]{0,1,2}) foreach(int cleanup in new[]{0,1,2})
            {
                bool get=getter;int p=primary,c=cleanup;
                Add(tests,"open.cleanup."+(get?"getter":"setter")+".p"+p+".c"+c,()=>{
                    Exception pe=p==0?null:p==1?(Exception)new SocketException((int)SocketError.AccessDenied):new MarkerException("setup-primary");
                    Exception ce=c==0?null:c==1?(Exception)new SocketException((int)SocketError.NoBufferSpaceAvailable):new MarkerException("cleanup-secondary");
                    var r=new Rig{DisposeError=ce,StickyBlocking=p==0}; if(get)r.GetError=pe;else r.SetError=pe;
                    if(p==2)Check.Throws(()=>subject.Open("/x",r),pe,"unexpected-open-primary-wins");
                    else if(c==2)Check.Throws(()=>subject.Open("/x",r),ce,"handled-open-unexpected-cleanup-wins");
                    else {var o=subject.Open("/x",r);Refused(o,r,p==0?"IoError":"PermissionDenied","SetNonblocking",null,1,1);if(c==0)Check.That(o.Cleanup==null,"no-cleanup-failure");else{Check.Failure(o.Cleanup,"IoError","Close");Evidence(o.Cleanup,ce);}}
                    Check.Equal(r.Disposals,1,"open-cleanup-once");
                });
            }
            Add(tests,"create.unexpected-no-cleanup",()=>{var e=new MarkerException("create");var r=new Rig{CreateError=e};Check.Throws(()=>subject.Open("/x",r),e,"create-primary");Check.Equal(r.Disposals,0,"no-owned-socket");});
            foreach(int n in new[]{-1,0,4,5,6}){int count=n;Add(tests,"send.count."+n,()=>{var r=new Rig{Return=count};var t=Open(subject,r);var s=t.Send(Payload);Result(s,5,true,count,count==5?null:count>=0&&count<5?"ShortSend":"IoError");Check.Equal(r.Sends,1,"one-send-no-completion");Check.Equal(r.Disposals,0,"ordinary-refusal-remains-open");Check.Equal(r.Flags,SocketFlags.None,"send-flags-none");Check.That(Object.ReferenceEquals(r.Borrowed.Target,Payload),"borrow-without-copy");Check.Bytes(Payload,new byte[]{0,255,128,65,0},"input-not-mutated");t.Close();});}
            foreach(int n in new[]{-1,0,1}) {int count=n;Add(tests,"send.empty."+n,()=>{var r=new Rig{Return=count};var t=Open(subject,r);Result(t.Send(new byte[0]),0,true,count,count==0?null:"IoError");Check.Equal(r.Sends,1,"empty-is-one-datagram");t.Close();});}
            Add(tests,"send.null-before-closed",()=>{var r=new Rig();var t=Open(subject,r);Result(t.Send(null),null,false,null,"InvalidArgument","ValidateMessage","NullMessage");t.Close();Result(t.Send(null),null,false,null,"InvalidArgument","ValidateMessage","NullMessage");var closed=t.Send(Payload);Result(closed,5,false,null,"Closed");NoEvidence(closed.Failure,"clean-local-closed-no-evidence");Check.Equal(r.Sends,0,"invalid-or-closed-no-send");});
            Add(tests,"send.large-not-protocol-capped",()=>{var r=new Rig();var t=Open(subject,r);var bytes=new byte[1048577];Result(t.Send(bytes),1048577,true,1048577);Check.Equal(r.Sends,1,"large-one-call");t.Close();});
            Add(tests,"send.no-retained-payload",()=>{var r=new Rig();var t=Open(subject,r);var held=SubmitDetached(t);r.Borrowed=null;r.SeenCopy=null;for(int i=0;i<3;i++){GC.Collect();GC.WaitForPendingFinalizers();}Check.That(!held.Item1.IsAlive,"payload-not-retained-by-transport-or-result");RetentionCheck.AssertAbsent(t,held.Item2,r);GC.KeepAlive(held.Item2);GC.KeepAlive(t);t.Close();});
            // Both terminal Send branches crossed with every cleanup outcome.
            foreach(int primary in new[]{0,1}) foreach(int cleanup in new[]{0,1,2})
            {int p=primary,c=cleanup;Add(tests,"send.terminal.p"+p+".c"+c,()=>{
                var r=new Rig();var t=Open(subject,r);Exception pe=p==0?(Exception)new ObjectDisposedException("send"):new MarkerException("send-primary");Exception ce=Cleanup(c);r.SendError=pe;r.DisposeError=ce;
                if(p==0){var s=t.Send(Payload);Result(s,5,true,null,"Closed");Evidence(s.Failure,pe);}else Check.Throws(()=>t.Send(Payload),pe,"unexpected-send-primary-wins");
                Check.Equal(r.Disposals,1,"terminal-send-dispose-once");CheckClose(t,r,c,ce);Result(t.Send(Payload),5,false,null,"Closed");Result(t.Send(null),null,false,null,"InvalidArgument","ValidateMessage","NullMessage");Check.Equal(r.Sends,1,"terminal-no-retry-or-future-send");
            });}
            foreach(int cleanup in new[]{0,1,2}) foreach(string order in new[]{"CCDD","DDCC","CDCD"})
            {int c=cleanup;string sequence=order;Add(tests,"close.sequence."+c+"."+order,()=>{var r=new Rig();var t=Open(subject,r);Exception ce=Cleanup(c);r.DisposeError=ce;object identity=null;foreach(char op in sequence){if(c==2)Check.Throws(()=>{if(op=='C')t.Close();else t.Dispose();},ce,"cached-exception-every-call");else if(op=='C'){var closed=t.Close();if(identity!=null)Check.That(Object.ReferenceEquals(identity,closed.Identity),"cached-close-identity");identity=closed.Identity;if(c==1)Check.Failure(closed.Failure,"IoError","Close");else Check.That(closed.Failure==null,"normal-close");}else t.Dispose();}Check.Equal(r.Disposals,1,"one-disposal");Result(t.Send(Payload),5,false,null,"Closed");});}
            foreach(int cleanup in new[]{0,1,2}) foreach(bool bodyThrows in new[]{false,true})
            {int c=cleanup;bool throws=bodyThrows;Add(tests,"using."+c+".body"+throws,()=>{var r=new Rig();var t=Open(subject,r);var body=new MarkerException("body");var ce=Cleanup(c);r.DisposeError=ce;Exception caught=null;try{using(t){if(throws)throw body;}}catch(Exception e){caught=e;}Check.That(Object.ReferenceEquals(caught,c==2?ce:throws?body:null),"using-exception-precedence");Check.Equal(r.Disposals,1,"using-one-disposal");});}
            Add(tests,"using.send-primary-then-cached-cleanup",()=>{var r=new Rig();var t=Open(subject,r);var pe=new MarkerException("send");var ce=new MarkerException("cleanup");r.SendError=pe;r.DisposeError=ce;Check.Throws(()=>{using(t){Check.Throws(()=>t.Send(Payload),pe,"inner-primary-preserved");throw pe;}},ce,"implicit-dispose-replaces-primary");Check.Equal(r.Disposals,1,"using-cached-no-reclose");});
            foreach(bool closeFirst in new[]{false,true}) foreach(int cleanup in new[]{0,1,2})
            {bool first=closeFirst;int c=cleanup;Add(tests,"race."+(first?"close-first":"send-first")+".c"+c,()=>Race(subject,first,c));}
            foreach(int cleanup in new[]{0,1,2}){int c=cleanup;Add(tests,"close.parallel."+c,()=>{
                var r=new Rig();var t=Open(subject,r);Exception ce=Cleanup(c);r.DisposeError=ce;var start=new ManualResetEvent(false);var errors=new Exception[12];var identities=new object[12];var threads=new Thread[12];
                for(int i=0;i<12;i++){int k=i;threads[i]=new Thread(()=>{start.WaitOne();try{if(k%2==0)identities[k]=t.Close().Identity;else t.Dispose();}catch(Exception e){errors[k]=e;}}){IsBackground=true};threads[i].Start();}
                start.Set();foreach(var th in threads)Check.That(th.Join(3000),"parallel-close-deadline");for(int i=0;i<12;i++)Check.That(Object.ReferenceEquals(errors[i],c==2?ce:null),"parallel-close-outcome");Check.Equal(r.Disposals,1,"parallel-one-disposal");Check.Equal(r.MaxActive,1,"parallel-exclusive-owner");
                if(c!=2)for(int i=2;i<12;i+=2)Check.That(Object.ReferenceEquals(identities[0],identities[i]),"parallel-cached-result");
            });}
            Add(tests,"property.counts-and-explicit-reuse",()=>{var random=new Random(1103);var r=new Rig();var t=Open(subject,r);for(int i=0;i<250;i++){int n=random.Next(0,513),returned=random.Next(-1,n+2);r.Return=returned;var data=new byte[n];random.NextBytes(data);var original=(byte[])data.Clone();Result(t.Send(data),n,true,returned,returned==n?null:returned>=0&&returned<n?"ShortSend":"IoError");Check.Bytes(data,original,"property-borrow-readonly");}Check.Equal(r.Sends,250,"one-call-per-explicit-send");Check.Equal(r.Creates,1,"no-hidden-reopen");t.Close();});
            Add(tests,"api.immutable-private-surface",()=>{
                PublicApiChecks.ExactSurface();
                Type transport=typeof(Blazon.UnixDatagrams.UnixDatagramTransport);
                Check.That(transport.IsSealed,"sealed-transport");
                Check.Equal(transport.GetConstructors().Length,0,"no-public-transport-constructor");
                Check.That(transport.GetMethod("Finalize",BindingFlags.Instance|BindingFlags.NonPublic|BindingFlags.DeclaredOnly)==null,"no-custom-finalizer");
                string[] methods=transport.GetMethods(BindingFlags.Public|BindingFlags.Instance|BindingFlags.Static|BindingFlags.DeclaredOnly).Select(m=>m.Name).OrderBy(n=>n).ToArray();
                Check.Equal(String.Join(",",methods),"Close,Dispose,Open,Send","public-operations-only");
                foreach(Type type in new[]{typeof(Blazon.UnixDatagrams.TransportOpenResult),typeof(Blazon.UnixDatagrams.SendResult),typeof(Blazon.UnixDatagrams.CloseResult),typeof(Blazon.UnixDatagrams.TransportFailure),typeof(Blazon.UnixDatagrams.PlatformEvidence)})
                {
                    Check.That(type.IsSealed && !type.IsValueType,"sealed-reference-result");Check.Equal(type.GetConstructors().Length,0,"no-public-result-constructor");
                    Check.Equal(type.GetFields(BindingFlags.Public|BindingFlags.Instance).Length,0,"no-public-mutable-fields");
                    foreach(var field in type.GetFields(BindingFlags.Instance|BindingFlags.NonPublic|BindingFlags.Public))Check.That(field.FieldType!=typeof(byte[]),"no-result-byte-array-storage");
                    foreach(var property in type.GetProperties())Check.That(property.GetSetMethod()==null,"no-public-result-setter");
                }
            });
            Add(tests,"close.cached-exception-original-stack",()=>{
                var r=new Rig();var t=Open(subject,r);var ce=new MarkerException("original-dispose-stack");r.DisposeError=ce;
                Check.Throws(()=>t.Close(),ce,"first-dispose-fault");
                for(int i=0;i<3;i++){var e=Check.Throws(()=>t.Dispose(),ce,"cached-dispose-fault");Check.That(e.StackTrace.Contains("Rig.Dispose"),"cached-original-dispose-stack");}
                Check.Equal(r.Disposals,1,"stack-cache-no-reclose");
            });
            foreach(string operation in new[]{"open","send"})
            {string op=operation;Add(tests,"unexpected.synthetic-oom."+op,()=>{
                var e=new OutOfMemoryException("synthetic; no exhaustion induced");var r=new Rig{DisposeError=new MarkerException("secondary")};
                if(op=="open"){r.SetError=e;Check.Throws(()=>subject.Open("/x",r),e,"oom-primary-not-flattened");}
                else{var t=Open(subject,r);r.SendError=e;Check.Throws(()=>t.Send(Payload),e,"oom-primary-not-flattened");Check.Throws(()=>t.Close(),r.DisposeError,"oom-cleanup-retained");}
                Check.Equal(r.Disposals,1,"oom-one-cleanup");
            });}
            Add(tests,"api.no-forbidden-host-operations",ApiChecks.NoForbiddenCalls);
            return tests;
        }
        static Exception Cleanup(int c) { return c==0?null:c==1?(Exception)new SocketException((int)SocketError.Interrupted):new MarkerException("dispose-unexpected"); }
        static void CheckClose(ITransport t,Rig r,int c,Exception ce)
        {
            if(c==2){Check.Throws(()=>t.Close(),ce,"cached-close-exception");Check.Throws(()=>t.Dispose(),ce,"cached-dispose-exception");}
            else{var first=t.Close();Check.That(Object.ReferenceEquals(first.Identity,t.Close().Identity),"cached-terminal-result");if(c==0)Check.That(first.Failure==null,"terminal-cleanup-success");else{Check.Failure(first.Failure,"IoError","Close");Evidence(first.Failure,ce);}t.Dispose();}
            Check.Equal(r.Disposals,1,"cached-one-disposal");
        }
        [MethodImpl(MethodImplOptions.NoInlining)] static Tuple<WeakReference,Sent> SubmitDetached(ITransport t) { var data=RetentionCheck.Payload();var result=t.Send(data);return Tuple.Create(new WeakReference(data),result); }
        static void Race(ISubject subject,bool closeFirst,int cleanup)
        {
            var r=new Rig();var t=Open(subject,r);Exception ce=Cleanup(cleanup);r.DisposeError=ce;
            using(var entered=new ManualResetEvent(false))using(var release=new ManualResetEvent(false))using(var competing=new ManualResetEvent(false))using(var done=new ManualResetEvent(false))
            {
                if(closeFirst){r.CloseEntered=entered;r.CloseRelease=release;}else{r.SendEntered=entered;r.SendRelease=release;}
                Sent sent=null;Exception sendError=null,closeError=null;
                var sender=new Thread(()=>{try{if(closeFirst)competing.Set();sent=t.Send(Payload);}catch(Exception e){sendError=e;}finally{if(closeFirst)done.Set();}}){IsBackground=true};
                var closer=new Thread(()=>{try{if(!closeFirst)competing.Set();t.Close();}catch(Exception e){closeError=e;}finally{if(!closeFirst)done.Set();}}){IsBackground=true};
                var first=closeFirst?closer:sender;var second=closeFirst?sender:closer;
                first.Start();Check.That(entered.WaitOne(3000),"first-operation-entered");second.Start();Check.That(competing.WaitOne(3000),"second-operation-started");
                bool premature=done.WaitOne(50);release.Set();Check.That(first.Join(3000)&&second.Join(3000),"race-deadline");
                Check.That(!premature,"competing-operation-waits-for-owner");Check.That(sendError==null,"race-send-exception");Check.That(Object.ReferenceEquals(closeError,cleanup==2?ce:null),"race-close-outcome");
                if(closeFirst)Result(sent,5,false,null,"Closed");else Result(sent,5,true,5);
                Check.Equal(r.Sends,closeFirst?0:1,"race-host-send-count");Check.Equal(r.Disposals,1,"race-dispose-count");Check.Equal(r.MaxActive,1,"race-exclusive-ownership");Result(t.Send(Payload),5,false,null,"Closed");
            }
        }
    }
}
