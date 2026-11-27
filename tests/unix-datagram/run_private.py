#!/usr/bin/env python3
"""Independent stdlib receiver/control and managed public-Open qualification.

Primary mode fails closed for absent behavior. Shadow mode is managed reference
qualification ONLY. No Blazon imports, production paths, game or package access.
All subprocesses and socket reads have deadlines; cleanup checks inode ownership.
"""
import argparse
import base64
from contextlib import contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import platform
import select
import socket
import stat
import subprocess
import tempfile
import time
from build import build, SetupFailure
from outcomes import host_outcome

class MissingPrimary(RuntimeError): pass
class FixtureFailure(RuntimeError): pass

def require(condition, assertion):
    if not condition: raise AssertionError(assertion)

def identity(path):
    s=os.lstat(path)
    return s.st_dev,s.st_ino

class Fixture:
    def __init__(self):
        # User explicitly authorizes private short mktemp paths for qualification.
        self.root=Path(tempfile.mkdtemp(prefix='rsp-s-'))
        os.chmod(self.root,0o700)
        self.root_id=identity(self.root)
        self.entries={}
        self.sockets=[]
        self.cleaned=False
    def path(self,name='receiver'): return str(self.root/name)
    def remember(self,path): self.entries[str(path)]=identity(path)
    def check_owner(self,path):
        if str(path) not in self.entries or identity(path)!=self.entries[str(path)]:
            raise FixtureFailure('fixture-inode-ownership-mismatch')
    def bind(self,path=None,kind=socket.SOCK_DGRAM):
        path=path or self.path()
        if len(os.fsencode(path))>107: raise FixtureFailure('fixture-path-too-long')
        s=socket.socket(socket.AF_UNIX,kind)
        try: s.bind(path.encode('utf-8','strict'))
        except BaseException:
            s.close()
            raise
        self.sockets.append(s)
        self.remember(path)
        return s
    def unlink(self,path):
        self.check_owner(path)
        os.unlink(path)
        del self.entries[str(path)]
    def directory(self,name):
        p=self.root/name
        p.mkdir(mode=0o700)
        self.remember(p)
        return str(p)
    def symlink(self,path,target):
        os.symlink(target,path)
        self.remember(path)
    def cleanup(self):
        for s in self.sockets: s.close()
        if identity(self.root)!=self.root_id: raise FixtureFailure('fixture-root-ownership-mismatch')
        errors=[]
        for path in reversed(list(self.entries)):
            try:
                self.check_owner(path)
                if stat.S_ISDIR(os.lstat(path).st_mode): os.rmdir(path)
                else: os.unlink(path)
            except (OSError,FixtureFailure) as e: errors.append(str(e))
        try:
            if identity(self.root)!=self.root_id: raise FixtureFailure('fixture-root-ownership-mismatch')
            os.rmdir(self.root)
            self.cleaned=True
            require(not self.root.exists(),'fixture-root-removed')
        except (OSError,FixtureFailure) as e: errors.append(str(e))
        if errors: raise FixtureFailure('cleanup-refused: '+'; '.join(errors))

@contextmanager
def fixture():
    f=Fixture()
    primary=None
    try: yield f
    except BaseException as error:
        primary=error
        raise
    finally:
        try: f.cleanup()
        except Exception as cleanup:
            if primary is not None: raise FixtureFailure('primary='+repr(primary)+'; cleanup='+repr(cleanup)) from primary
            raise

def receive(s, expected):
    ready,_,_=select.select([s],[],[],2)
    require(bool(ready),'receiver-delivery-deadline')
    actual=s.recv(2*1024*1024+1)
    require(actual==expected,'receiver-exact-datagram-bytes')

def empty(s, assertion='no-extra-datagram', delay=.04):
    ready,_,_=select.select([s],[],[],delay)
    require(not ready,assertion)

NATIVE_CODES={errno.ENOENT:'Unavailable',errno.ECONNREFUSED:'Unavailable',errno.EAGAIN:'WouldBlock',errno.EMSGSIZE:'TooLarge',errno.EACCES:'PermissionDenied',errno.EPROTOTYPE:'InvalidEndpoint'}

class Native:
    def __init__(self,path,mutation=None):
        self.path=path
        self.s=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
        self.s.setblocking(False)
        self.mutation=mutation
        self.connected=False
        self.closed=False
        self.evidence=[]
    def send(self,data):
        try:
            if self.mutation=='connect-once':
                if not self.connected: self.s.connect(self.path);self.connected=True
                n=self.s.send(data)
            elif self.mutation=='split' and len(data)>1:
                middle=len(data)//2
                n=self.s.sendto(data[:middle],self.path)+self.s.sendto(data[middle:],self.path)
            else: n=self.s.sendto(data,self.path)
            r={'status':'Accepted','requested':len(data),'attempted':True,'returned':n}
        except OSError as e:
            r={'status':NATIVE_CODES.get(e.errno,'IoError'),'requested':len(data),'attempted':True,'returned':None,'errno':e.errno}
        self.evidence.append(r)
        return r
    def mutate(self,data):
        buffer=bytearray(data)
        r=self.send(buffer)
        buffer[:]=bytes(len(buffer))
        return r
    def size(self,n): return self.send(bytes(n))
    def fill(self,limit=4096):
        for i in range(limit):
            r=self.send(f'queue:{i:05d}'.encode())
            if r['status']!='Accepted': return i,r
        raise FixtureFailure('pressure-not-observed-within-operation-limit')
    def parallel(self,n):
        # Native fixture establishes exact labels; managed leg creates real threads.
        for i in range(n): accepted(self.send(f'thread:{i:03d}'.encode()),10)
    def close(self):
        self.s.close();self.closed=True
        if self.mutation=='delete-path': os.unlink(self.path)
    def dispose(self): self.close()

class Managed:
    def __init__(self,path,command,env,mode,stop_timeout=2):
        self.p=subprocess.Popen(command+['serve',mode,path],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
        self.buffer=b''
        self.evidence=[]
        self.closed=False
        self.expected_exit=0
        self.stop_timeout=stop_timeout
        try:
            first=self.read()
            if first=='MISSING_PRIMARY\tPHASE3_PRIMARY_ABSENT: UnixDatagramTransport':
                self.expected_exit=3
                raise MissingPrimary(first)
            fields=first.split('\t')
            self.open_result=fields
            if fields[:2]!=['OPEN','OK']: self.stop()
        except BaseException as primary:
            self.finish(primary)
    def read(self,timeout=4):
        deadline=time.monotonic()+timeout
        while b'\n' not in self.buffer:
            remaining=deadline-time.monotonic()
            if remaining<=0: raise FixtureFailure('managed-external-deadline')
            ready,_,_=select.select([self.p.stdout],[],[],remaining)
            if not ready: raise FixtureFailure('managed-external-deadline')
            part=os.read(self.p.stdout.fileno(),65536)
            if not part:
                self.p.wait(timeout=2)
                raise FixtureFailure('managed-exited-without-result:'+str(self.p.returncode)+':'+self.p.stderr.read().decode(errors='replace'))
            self.buffer+=part
        line,self.buffer=self.buffer.split(b'\n',1)
        return line.decode('utf-8')
    def request(self,line):
        self.p.stdin.write((line+'\n').encode());self.p.stdin.flush()
        reply=self.read()
        self.evidence.append(reply)
        return reply
    @staticmethod
    def parse(line):
        f=line.split('\t');require(f[0]=='SEND','managed-send-record')
        return {'status':f[1],'requested':None if f[2]=='null' else int(f[2]),'attempted':f[3]=='True','returned':None if f[4]=='null' else int(f[4]),'stage':f[5],'socket_error':f[6],'reported_native':f[7]}
    def send(self,data): return self.parse(self.request('send '+base64.b64encode(data).decode()))
    def mutate(self,data): return self.parse(self.request('mutate '+base64.b64encode(data).decode()))
    def size(self,n): return self.parse(self.request('size '+str(n)))
    def fill(self,limit=4096):
        line=self.request('fill '+str(limit));f=line.split('\t',2)
        require(f[0]=='FILL','managed-fill-record')
        require(int(f[1])<limit,'pressure-not-observed-within-operation-limit')
        return int(f[1]),self.parse(f[2])
    def parallel(self,n): require(self.request('parallel '+str(n))=='PARALLEL\t'+str(n),'managed-parallel-result')
    def close(self): require(self.request('close')=='CLOSE\tOK','managed-close-result')
    def dispose(self): require(self.request('dispose')=='DISPOSE\tOK','managed-dispose-result')
    def stop(self):
        if self.closed: return
        forced=False
        try:
            if self.p.poll() is None:
                try: self.p.stdin.write(b'exit\n');self.p.stdin.flush()
                except BrokenPipeError: pass
            try: self.p.wait(timeout=self.stop_timeout)
            except subprocess.TimeoutExpired:
                # Popen owns this exact, unreaped child; no name-based kills.
                forced=True
                self.p.kill();self.p.wait(timeout=2)
            diagnostic=self.p.stderr.read().decode(errors='replace')
            if forced or self.p.returncode!=self.expected_exit:
                raise FixtureFailure('managed-completion: forced='+str(forced)+
                    ' exit='+str(self.p.returncode)+' expected='+str(self.expected_exit)+
                    ' stderr='+diagnostic)
        finally:
            for stream in (self.p.stdin,self.p.stdout,self.p.stderr): stream.close()
            self.closed=True
    def finish(self,primary=None):
        try: self.stop()
        except BaseException as cleanup:
            if primary is not None:
                raise FixtureFailure('primary='+repr(primary)+'; cleanup='+repr(cleanup)) from primary
            raise
        if primary is not None: raise primary

def accepted(r,n):
    require(r['status']=='Accepted','send-accepted:'+str(r))
    require(r['requested']==n and r['attempted'] and r['returned']==n,'accepted-complete-count-and-attempt')

def refused(r,status,native_errno,requested,managed_errors):
    require(r['status']==status,'stable-refusal:'+str(r))
    require(r['attempted'] and r['returned'] is None,'refusal-attempted-no-count')
    require(r['requested']==requested,'refusal-requested-bytes')
    if 'errno' in r and native_errno is not None: require(r['errno']==native_errno,'native-control-errno')
    if 'stage' in r:
        require(r['stage']=='Send','refusal-send-stage')
        require(r['socket_error'] in managed_errors,'refusal-managed-enum:'+str(r))

@contextmanager
def client(factory,path):
    c=factory(path)
    primary=None
    try: yield c
    except BaseException as e: primary=e
    if isinstance(c,Managed): c.finish(primary)
    else:
        try:
            if not c.closed: c.close()
        except BaseException as cleanup:
            if primary is not None: raise FixtureFailure('primary='+repr(primary)+'; cleanup='+repr(cleanup)) from primary
            raise
        if primary is not None: raise primary

def exact_path(f,byte_count,tail='x'):
    base=f.path('')+'/'
    padding=byte_count-len(base.encode())-len(tail.encode())
    require(padding>=1,'controlled-private-path-length')
    path=base+'a'*padding+tail
    require(len(path.encode())==byte_count,'fixture-exact-utf8-length')
    return path

def payload_case(factory):
    with fixture() as f:
        receiver=f.bind(); inode=identity(f.path())
        with client(factory,f.path()) as c:
            for data in [b'',b'\0\xff\x80not-json\0',b'one',bytes(range(256))]:
                accepted(c.send(data),len(data));receive(receiver,data);empty(receiver)
            original=b'caller-mutation-after-return'
            accepted(c.mutate(original),len(original));receive(receiver,original);empty(receiver)
            c.close()
            require(identity(f.path())==inode,'sender-preserves-receiver-inode')
            if isinstance(c,Managed):
                c.dispose();r=c.send(b'after');require(r['status']=='Closed' and not r['attempted'],'host-closed-no-attempt')
        return {'payloads':5,'inode_preserved':True,'caller_mutation_after_return':True}

def path_case(factory,n,tail):
    with fixture() as f:
        p=exact_path(f,n,tail)
        # CPython refuses 108 bytes before sendto; this is not kernel qualification.
        # A valid sibling proves the private receiver fixture works.
        control_path=p if n<=107 else exact_path(f,106,tail)
        receiver=f.bind(control_path)
        with client(lambda q:Native(q),control_path) as control:
            accepted(control.send(b'fixture'),7);receive(receiver,b'fixture')
        with client(factory,p) as c:
            if n>106 and isinstance(c,Managed):
                require(c.open_result==['OPEN','InvalidEndpoint','ValidatePath','PathTooLong'],'host-overlength-rejected-before-send')
                empty(receiver);return {'bytes':n,'result':'PathTooLong','native_fixture_bytes':len(control_path.encode())}
            if n==108:
                try: c.s.sendto(b'x',p)
                except OSError as error:
                    require(error.errno is None and 'too long' in str(error),'python-client-108-expected-refusal')
                    return {'bytes':n,'python_client_refuses_108':True,'errno':error.errno,'message':str(error)}
                raise AssertionError('python-client-108-unexpectedly-accepted')
            accepted(c.send(b'boundary'),8);receive(receiver,b'boundary');empty(receiver)
            return {'bytes':n,'delivered':True}

def unicode_case(factory):
    with fixture() as f:
        paths=[f.path('é'),f.path('e\u0301'),f.path('has space')]
        receivers=[f.bind(p) for p in paths]
        for i,p in enumerate(paths):
            with client(factory,p) as c: accepted(c.send(bytes([i])),1)
        for i,r in enumerate(receivers): receive(r,bytes([i]));empty(r)
        return {'distinct_paths':3}

def spelling_case(factory):
    with fixture() as f:
        f.directory('d');receiver=f.bind()
        p=str(f.root)+'//d/../receiver'
        with client(factory,p) as c: accepted(c.send(b'spelling'),8);receive(receiver,b'spelling')
        return {'alias_path_delivered':p.replace(str(f.root),'<private>'),
                'qualification':'Delivery alone does not distinguish lexical normalization; endpoint.spelling pins exact bytes.'}

def symlink_case(factory):
    with fixture() as f:
        a=f.path('a');b=f.path('b');link=f.path('link')
        ra=f.bind(a);rb=f.bind(b);f.symlink(link,a)
        with client(factory,link) as c:
            accepted(c.send(b'first'),5);receive(ra,b'first');empty(rb)
            f.unlink(link);f.symlink(link,b)
            accepted(c.send(b'second'),6);receive(rb,b'second');empty(ra)
        return {'resolved_each_attempt':True}

def refusal_case(factory,kind):
    with fixture() as f:
        p=f.path()
        if kind=='stale': f.bind().close()
        elif kind=='stream': f.bind(kind=socket.SOCK_STREAM)
        elif kind=='permission':
            if os.geteuid()==0: raise SetupFailure('permission check requires unprivileged execution')
            f.bind();os.chmod(p,0)
        elif kind=='file': Path(p).write_bytes(b'owned fixture');f.remember(p)
        expected={'missing':('Unavailable',errno.ENOENT),'stale':('Unavailable',errno.ECONNREFUSED),'stream':('InvalidEndpoint',errno.EPROTOTYPE),'permission':('PermissionDenied',errno.EACCES),'file':('Unavailable',errno.ECONNREFUSED)}[kind]
        with client(factory,p) as c:
            enums={'missing':('AddressNotAvailable','ConnectionRefused'),'stale':('ConnectionRefused',),'file':('ConnectionRefused',),'stream':('ProtocolType',),'permission':('AccessDenied',)}
            result=c.send(b'failure');refused(result,*expected,7,enums[kind])
        return result

def restart_case(factory):
    with fixture() as f:
        receiver=f.bind()
        with client(factory,f.path()) as c:
            accepted(c.send(b'first'),5);receive(receiver,b'first')
            receiver.close();refused(c.send(b'stale-refused'),'Unavailable',errno.ECONNREFUSED,13,('ConnectionRefused',))
            f.unlink(f.path());refused(c.send(b'missing-refused'),'Unavailable',errno.ENOENT,15,('AddressNotAvailable','ConnectionRefused'))
            rebound=f.bind()
            accepted(c.send(b'second'),6);receive(rebound,b'second');empty(rebound,'no-refused-replay-after-rebind')
            c.close();require(os.path.exists(f.path()),'sender-preserves-receiver-inode')
        return {'same_sender':True,'refused_replay':False}

def pressure_case(factory):
    with fixture() as f:
        receiver=f.bind()
        with client(factory,f.path()) as c:
            start=time.monotonic();count,r=c.fill();elapsed=time.monotonic()-start
            refused(r,'WouldBlock',errno.EAGAIN,11,('WouldBlock',));require(count>0,'pressure-has-accepted-prefix')
            for i in range(count): receive(receiver,f'queue:{i:05d}'.encode())
            empty(receiver,'refused-label-not-retried',.15)
            accepted(c.send(b'new-explicit'),12);receive(receiver,b'new-explicit');empty(receiver)
            return {'accepted_count':count,'first_refusal':r,'fill_seconds_observed':elapsed,'drained_exact_labels':count}

def size_case(factory,n):
    with fixture() as f:
        receiver=f.bind()
        # Independent fresh native pair classifies this exact candidate first.
        control_path=f.path('native');control_receiver=f.bind(control_path)
        with client(lambda p:Native(p),control_path) as control:
            observed=control.size(n)
            if observed['status']=='Accepted': receive(control_receiver,bytes(n))
            elif observed['status']=='TooLarge': refused(observed,'TooLarge',errno.EMSGSIZE,n,('MessageSize',));empty(control_receiver,'native-refusal-no-prefix')
            else: raise SetupFailure('native size control invalidated by resource/other refusal: '+str(observed))
        with client(factory,f.path()) as c:
            result=c.size(n)
            if result['status'] not in ('Accepted','TooLarge'): raise SetupFailure('subject size measurement invalidated by non-size refusal: '+str(result))
            if observed['status']=='Accepted': accepted(result,n);receive(receiver,bytes(n))
            else: refused(result,'TooLarge',errno.EMSGSIZE,n,('MessageSize',));empty(receiver,'oversize-no-prefix')
        return {'size':n,'native':observed,'subject':result}

def acceptance_loss_case(factory):
    with fixture() as f:
        receiver=f.bind()
        with client(factory,f.path()) as c:
            accepted(c.send(b'accepted-unread'),15)
            receiver.close();f.unlink(f.path());rebound=f.bind();empty(rebound,'acceptance-not-delivery-across-close')
            accepted(c.send(b'new'),3);receive(rebound,b'new');empty(rebound)
        return {'accepted_data_does_not_survive_receiver_close':True}

def concurrent_case(factory):
    with fixture() as f:
        receiver=f.bind()
        with client(factory,f.path()) as c:
            c.parallel(8)
            messages=[]
            for _ in range(8):
                ready,_,_=select.select([receiver],[],[],2);require(bool(ready),'parallel-receive-deadline');messages.append(receiver.recv(1024))
            require(sorted(messages)==[f'thread:{i:03d}'.encode() for i in range(8)],'parallel-complete-unique-datagrams')
            empty(receiver)
        return {'distinct_datagrams':8}

def measure_boundary(probes=None):
    with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as s: sndbuf=s.getsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF)
    if probes is None: probes=[]
    def probe(n):
        with fixture() as f:
            receiver=f.bind()
            with client(lambda p:Native(p),f.path()) as c:
                r=c.size(n)
                probes.append({'bytes':n,'result':r})
                if r['status']=='Accepted': accepted(r,n);receive(receiver,bytes(n));ok=True
                elif r['status']=='TooLarge': refused(r,'TooLarge',errno.EMSGSIZE,n,('MessageSize',));empty(receiver,'boundary-refusal-no-prefix');ok=False
                else: raise SetupFailure('size probe invalidated: bytes='+str(n)+' result='+str(r))
                return ok
    low,high=0,2*1024*1024
    require(not probe(high),'size-search-upper-bound-not-refused')
    while high-low>1:
        middle=(low+high)//2
        if probe(middle): low=middle
        else: high=middle
    require(probe(low) and not probe(high),'fresh-boundary-recheck')
    if sndbuf==212992: require((low,high)==(212960,212961),'historical-size-baseline-with-matching-settings')
    return {'sndbuf':sndbuf,'max_accepted':low,'first_too_large':high,'probes':probes}

def boundary_case(factory,boundary,key):
    if 'setup_failure' in boundary: raise SetupFailure('size boundary unqualified: '+boundary['setup_failure'])
    return size_case(factory,boundary[key])

def cases(boundary):
    return [
        ('bytes-zero-close',payload_case),
        *[(f'path-{n}-{tail.encode().hex()}',lambda factory,n=n,tail=tail:path_case(factory,n,tail)) for n,tail in [(105,'x'),(106,'x'),(106,'é'),(106,'😀'),(107,'x'),(108,'x')]],
        ('unicode-distinct',unicode_case),('path-spelling',spelling_case),('symlink-retarget',symlink_case),
        *[(kind,lambda factory,kind=kind:refusal_case(factory,kind)) for kind in ['missing','stale','stream','permission','file']],
        ('restart',restart_case),
        ('size-boundary-accepted',lambda factory:boundary_case(factory,boundary,'max_accepted')),
        ('size-boundary-refused',lambda factory:boundary_case(factory,boundary,'first_too_large')),
        ('size-one-mib',lambda factory:size_case(factory,1048576)),
        # Ordering precaution only: ENOBUFS has also occurred before pressure.
        # No causal trace exists. Resource refusals remain visible setup failures.
        ('pressure',pressure_case),
        ('acceptance-loss',acceptance_loss_case),('concurrent',concurrent_case),
    ]

def connected_rebind_control(factory):
    with fixture() as f:
        receiver=f.bind()
        with client(factory,f.path()) as c:
            accepted(c.send(b'first'),5);receive(receiver,b'first')
            receiver.close();f.unlink(f.path());rebound=f.bind()
            accepted(c.send(b'second'),6);receive(rebound,b'second')

def negative_controls():
    results=[]
    for name,scenario,mutation,assertion in [
        ('split-datagram',payload_case,'split','receiver-exact-datagram-bytes'),
        ('connect-once',connected_rebind_control,'connect-once','send-accepted'),
    ]:
        try: scenario(lambda p:Native(p,mutation))
        except AssertionError as e:
            require(assertion in str(e),'negative-wrong-assertion:'+str(e));results.append({'control':name,'killed_by':str(e)})
        else: raise AssertionError('negative-survived:'+name)
    # Wrong bytes, extra datagram, missing expected delivery are real socket controls.
    for name in ['wrong-bytes','extra-datagram','missing-delivery']:
        with fixture() as f:
            receiver=f.bind()
            with client(lambda p:Native(p),f.path()) as c:
                if name!='missing-delivery': c.send(b'wrong')
                try:
                    if name=='extra-datagram': empty(receiver)
                    else: receive(receiver,b'expected')
                except AssertionError as e: results.append({'control':name,'killed_by':str(e)})
                else: raise AssertionError('negative-survived:'+name)
    # Ownership refusal fires on an actual replacement; replacement is also ours,
    # registered explicitly only AFTER proving that the old ownership cannot delete it.
    with fixture() as f:
        p=f.path();r=f.bind();r.close()
        backup=f.path('original-inode')
        os.rename(p,backup);f.remember(backup)
        Path(p).write_bytes(b'test-owned replacement')
        try: f.check_owner(p)
        except FixtureFailure as e: results.append({'control':'ownership-mismatch','killed_by':str(e)})
        else: raise AssertionError('negative-survived:ownership')
        f.remember(p)
    # Controlled blocking regression child: terminate it from outside; no game paths.
    with fixture() as f:
        receiver=f.bind()
        senders=[]
        try:
            for _ in range(8):
                c=Native(f.path());senders.append(c)
                count,r=c.fill()
                if count==0: break
            else: raise FixtureFailure('cannot-establish-full-receiver-for-blocking-control')
            code='import socket,sys;s=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM);s.sendto(b"blocked",sys.argv[1])'
            try: subprocess.run(['python3','-B','-c',code,f.path()],capture_output=True,timeout=.3,check=True)
            except subprocess.TimeoutExpired: results.append({'control':'blocking-regression','killed_by':'subprocess-external-deadline'})
            else: raise AssertionError('negative-survived:blocking')
        finally:
            for c in senders: c.close()
    with fixture() as f:
        p=f.path();f.bind()
        c=Native(p,'delete-path');c.close()
        try: require(os.path.exists(p),'sender-preserves-receiver-inode')
        except AssertionError as e: results.append({'control':'delete-receiver-path','killed_by':str(e)})
        else: raise AssertionError('negative-survived:delete-path')
        # Only this deliberately deleting negative control releases its registry
        # entry. Ordinary cleanup rejects a missing registered entry.
        del f.entries[p]
    return results

def validate_host_inventory(names,required):
    if len(names)!=len(set(names)) or set(names)!=set(required):
        raise AssertionError('permanent-host-inventory-mismatch')

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--runtime',choices=['all','mono','net8'],default='all')
    ap.add_argument('--mode',choices=['primary','shadow','native','negative'],default='primary')
    ap.add_argument('--evidence',type=Path)
    args=ap.parse_args()
    report={'invocation':__import__('sys').argv,'mode':args.mode,'host':platform.uname()._asdict(),'uid':os.geteuid(),'results':[],'setup_failures':[]}
    try:
        if args.mode=='negative':
            report['negative_controls']=negative_controls()
            require(len(report['negative_controls'])==8,'all-eight-host-negative-controls-required')
            for item in report['negative_controls']: print('KILLED',item)
        else:
            report['max_dgram_qlen']=Path('/proc/sys/net/unix/max_dgram_qlen').read_text().strip()
            probes=[]
            try: report['size_boundary']=measure_boundary(probes)
            except Exception as e:
                report['size_boundary']={'setup_failure':repr(e),'probes':probes}
                report['setup_failures'].append({'check':'size-boundary','error':repr(e)})
            suite=cases(report['size_boundary'])
            required=json.loads((Path(__file__).resolve().parent/'required-host-checks.json').read_text())
            validate_host_inventory([name for name,_ in suite],required)
            report['required_host_checks_per_runtime']=len(required)
            before_pressure=[case for case in suite if case[0]!='pressure']
            pressure=[case for case in suite if case[0]=='pressure']
            require(len(pressure)==1,'exactly-one-pressure-family')
            def run_native(selected):
                # Each required fixture gets an independent native leg.
                for name,body in selected:
                    try: detail=body(lambda p:Native(p));row={'runtime':'native','name':name,'status':'PASS','detail':detail}
                    except SetupFailure as e: row={'runtime':'native','name':name,'status':'SETUP_FAILURE','error':str(e)}
                    except Exception as e: row={'runtime':'native','name':name,'status':'FIXTURE_FAILURE','error':repr(e)}
                    report['results'].append(row);print(row['runtime'],name,row['status'])
            def run_managed(selected,built):
                for runtime,command,env in built:
                    for name,body in selected:
                        try:
                            control=next(r for r in report['results'] if r['runtime']=='native' and r['name']==name)
                            if control['status']!='PASS':
                                row={'runtime':runtime,'name':name,'status':control['status'],
                                     'error':'dependent-native-control-failed: '+control.get('error','')}
                                report['results'].append(row);print(runtime,name,row['status'],row['error'])
                                continue
                            detail=body(lambda p:Managed(p,command,env,args.mode))
                            row={'runtime':runtime,'name':name,'status':'PASS','detail':detail}
                        except SetupFailure as e: row={'runtime':runtime,'name':name,'status':'SETUP_FAILURE','error':str(e)}
                        except MissingPrimary as e: row={'runtime':runtime,'name':name,'status':'MISSING_PRIMARY','reason':str(e)}
                        except Exception as e: row={'runtime':runtime,'name':name,'status':'FAIL','error':repr(e)}
                        report['results'].append(row);print(runtime,name,row['status'],row.get('error',''))
            # Ordering reduces test interaction; it cannot ensure qualification.
            run_native(before_pressure)
            if args.mode!='native':
                with tempfile.TemporaryDirectory(prefix='rsp-sender-host-build-') as tmp:
                    built=[]
                    for runtime in ['mono','net8'] if args.runtime=='all' else [args.runtime]:
                        try: command,env,metadata=build(runtime,tmp)
                        except (SetupFailure,subprocess.TimeoutExpired) as e:
                            report['setup_failures'].append({'runtime':runtime,'error':str(e)})
                            for name,_ in suite: report['results'].append({'runtime':runtime,'name':name,'status':'SETUP_FAILURE'})
                            continue
                        report.setdefault('builds',[]).append(metadata)
                        built.append((runtime,command,env))
                    run_managed(before_pressure,built)
                    run_native(pressure)
                    run_managed(pressure,built)
            else: run_native(pressure)
    except (SetupFailure,OSError) as e:
        report['setup_failures'].append({'error':repr(e)});print('SETUP_FAILURE',repr(e))
    except Exception as e:
        report['results'].append({'runtime':'harness','name':'negative-controls' if args.mode=='negative' else 'runner','status':'FAIL','error':repr(e),'traceback':__import__('traceback').format_exc()})
        print('FAIL',repr(e))
    statuses=[r['status'] for r in report['results']]
    report['counts']={s:statuses.count(s) for s in sorted(set(statuses))}
    report['optional_drop_filter']='not run; optional fixture, source-backed acceptance limitation retained'
    report['cleanup']='Each fixture closes sockets and validates owned inode before unlink; any cleanup exception is a failed case.'
    code=host_outcome(statuses or (['PASS'] if args.mode=='negative' and not report['setup_failures'] else []),report['setup_failures'])
    report['exit_code']=code
    print('SUMMARY',report['counts'],'exit',code)
    if args.evidence:
        args.evidence.parent.mkdir(parents=True,exist_ok=True)
        args.evidence.write_text(json.dumps(report,indent=2)+'\n')
    return code
if __name__=='__main__': raise SystemExit(main())
