"""Experimental Windows native AppContainer verifier.

No OS policy, existing ACL, loopback-exemption or administrator changes. The
fresh profile is capability-free; only this verifier's private scratch receives
an ACL. A verified child token, Job containment and actual isolated probe are
required before an oracle is launched. Missing support is fail-closed.
"""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import os
import json
import hashlib
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid

CAP=128*1024
SIZE=c.c_size_t
PTR=c.c_void_p

class SecurityCapabilities(c.Structure):
    _fields_=[('sid',PTR),('capabilities',PTR),('count',w.DWORD),('reserved',w.DWORD)]

class Startup(c.Structure):
    _fields_=[('cb',w.DWORD),('reserved',w.LPWSTR),('desktop',w.LPWSTR),('title',w.LPWSTR),
              ('x',w.DWORD),('y',w.DWORD),('xs',w.DWORD),('ys',w.DWORD),
              ('xc',w.DWORD),('yc',w.DWORD),('fill',w.DWORD),('flags',w.DWORD),
              ('show',w.WORD),('reserved2_size',w.WORD),('reserved2',PTR),
              ('stdin',w.HANDLE),('stdout',w.HANDLE),('stderr',w.HANDLE)]

class StartupEx(c.Structure):
    _fields_=[('startup',Startup),('attrs',PTR)]

class ProcessInfo(c.Structure):
    _fields_=[('process',w.HANDLE),('thread',w.HANDLE),('pid',w.DWORD),('tid',w.DWORD)]

class BasicJobLimit(c.Structure):
    _fields_=[('per_process',c.c_longlong),('per_job',c.c_longlong),('flags',w.DWORD),
              ('min_ws',SIZE),('max_ws',SIZE),('active',w.DWORD),('affinity',SIZE),
              ('priority',w.DWORD),('scheduling',w.DWORD)]

class IoCounters(c.Structure):
    _fields_=[(n,c.c_ulonglong) for n in ('read_count','write_count','other_count','read_bytes','write_bytes','other_bytes')]

class JobLimit(c.Structure):
    _fields_=[('basic',BasicJobLimit),('io',IoCounters),('process_mem',SIZE),
              ('job_mem',SIZE),('peak_process_mem',SIZE),('peak_job_mem',SIZE)]

class JobAccounting(c.Structure):
    _fields_=[(n,c.c_longlong) for n in ('user','kernel','period_user','period_kernel')]+[(n,w.DWORD) for n in ('faults','total','active','terminated')]

def require(value,reason):
    if not value:raise OSError(reason)

class Trustee(c.Structure):
    _fields_=[('multiple',PTR),('operation',w.DWORD),('form',w.DWORD),
              ('kind',w.DWORD),('sid',PTR)]


class Access(c.Structure):
    _fields_=[('permissions',w.DWORD),('mode',w.DWORD),('inheritance',w.DWORD),
              ('trustee',Trustee)]


def grant_private(k,a,path,sid,*,scratch=False):
    # SE_FILE_OBJECT, DACL_SECURITY_INFORMATION. Use the temporary SID directly
    # to avoid network account resolution in icacls. Retain the inherited ACL.
    from .windows_paths import reject_reparse
    reject_reparse(path)
    require(path.is_dir() and not any(path.iterdir()),'expected an empty private directory')
    old=PTR()
    new=PTR()
    descriptor=PTR()
    try:
        err=a.GetNamedSecurityInfoW(str(path),1,4,None,None,c.byref(old),None,c.byref(descriptor))
        require(err==0 and old.value,'private directory DACL unavailable: %s'%err)
        rights=0x1200a9  # read and execute
        if scratch:
            rights|=0x10000 | 0x116  # delete and write
        entry=Access(rights,1,3,Trustee(None,0,0,0,sid))
        err=a.SetEntriesInAclW(1,c.byref(entry),old,c.byref(new))
        require(err==0 and new.value,'private ACL creation failed: %s'%err)
        err=a.SetNamedSecurityInfoW(str(path),1,4,None,None,new,None)
        require(err==0,'private ACL grant failed: %s'%err)
    finally:
        if new:k.LocalFree(new)
        if descriptor:k.LocalFree(descriptor)


def api():
    if sys.platform!='win32':raise OSError('Windows process isolation unavailable')
    k=c.WinDLL('kernel32',use_last_error=True);a=c.WinDLL('advapi32',use_last_error=True);u=c.WinDLL('userenv',use_last_error=True)
    def bind(dll,n,args,ret=w.BOOL):
        f=getattr(dll,n);f.argtypes=args;f.restype=ret;return f
    H=w.HANDLE;D=w.DWORD;B=w.BOOL;S=w.LPCWSTR;P=PTR
    bind(k,'CloseHandle',[H]);bind(k,'LocalFree',[P],P)
    bind(k,'InitializeProcThreadAttributeList',[P,D,D,c.POINTER(SIZE)])
    bind(k,'UpdateProcThreadAttribute',[P,D,SIZE,P,SIZE,P,P])
    bind(k,'DeleteProcThreadAttributeList',[P],None)
    bind(k,'CreateMutexW',[P,B,S],H)
    bind(k,'ReleaseMutex',[H])
    bind(k,'WaitForMultipleObjects',[D,c.POINTER(H),B,D],D)
    bind(k,'CreateJobObjectW',[P,S],H)
    bind(k,'SetInformationJobObject',[H,c.c_int,P,D]);bind(k,'AssignProcessToJobObject',[H,H]);bind(k,'QueryInformationJobObject',[H,c.c_int,P,D,c.POINTER(D)])
    bind(k,'TerminateJobObject',[H,w.UINT]);bind(k,'TerminateProcess',[H,w.UINT])
    bind(k,'CreateProcessW',[S,w.LPWSTR,P,P,B,D,P,S,c.POINTER(StartupEx),c.POINTER(ProcessInfo)])
    bind(k,'ResumeThread',[H],D);bind(k,'WaitForSingleObject',[H,D],D);bind(k,'GetExitCodeProcess',[H,c.POINTER(D)])
    bind(a,'GetNamedSecurityInfoW',[S,D,D,P,P,P,P,P],D)
    bind(a,'SetNamedSecurityInfoW',[S,D,D,P,P,P,P],D)
    bind(a,'SetEntriesInAclW',[D,c.POINTER(Access),P,c.POINTER(P)],D)
    bind(a,'OpenProcessToken',[H,D,c.POINTER(H)])
    bind(a,'GetTokenInformation',[H,c.c_int,P,D,c.POINTER(D)])
    bind(a,'EqualSid',[P,P]);bind(a,'FreeSid',[P],P)
    bind(u,'CreateAppContainerProfile',[S,S,S,P,D,c.POINTER(P)],c.c_long)
    bind(u,'DeleteAppContainerProfile',[S],c.c_long)
    return k,a,u

# A private interpreter copy, profile and Job are still created for every call.
# This admission limit spans independent CLI processes in the same Windows session.
# It is load management only, never evidence that a runtime is isolated.
SLOTS=2
QUEUE_MS=240_000
STARTUP_SECONDS=25
PROBE_SECONDS=10
ORACLE_SECONDS=35
READY=b'CPC_IMPORTS_READY\n'


class GuardFailure(OSError):
    def __init__(self,stage,reason,**facts):
        self.diagnostic=dict(stage=stage,reason=reason,**facts)
        super().__init__(' '.join(f'{k}={v}' for k,v in self.diagnostic.items()))


@contextmanager
def bulk_turn(k,bulk):
    """Bound the backlog at the slot mutexes without reserving an idle slot."""
    if not bulk:
        yield QUEUE_MS
        return
    start=time.monotonic()
    handle=k.CreateMutexW(None,False,'Local\\CPC.NativeVerifier.v1.bulk-turn')
    if not handle:
        raise GuardFailure('admission','create_mutex',winerror=c.get_last_error())
    try:
        result=k.WaitForSingleObject(handle,QUEUE_MS)
        if result==258:
            raise GuardFailure('admission','queue_timeout',limit_ms=QUEUE_MS)
        if result not in (0,128):
            raise GuardFailure('admission','wait_failed',winerror=c.get_last_error())
        try:
            remaining=QUEUE_MS-int((time.monotonic()-start)*1000)
            if remaining<=0:
                raise GuardFailure('admission','queue_timeout',limit_ms=QUEUE_MS)
            yield remaining
        finally:
            if not k.ReleaseMutex(handle):
                raise GuardFailure('admission','release_mutex',winerror=c.get_last_error())
    finally:
        k.CloseHandle(handle)


@contextmanager
def admission(k,*,bulk=False,slots=SLOTS,group='NativeVerifier'):
    handles=[]
    acquired=None
    try:
        for i in range(slots):
            handle=k.CreateMutexW(None,False,'Local\\CPC.'+group+'.v1.'+str(i))
            if not handle:
                raise GuardFailure('admission','create_mutex',winerror=c.get_last_error())
            handles.append(handle)
        # At most one large projection ahead of a small interactive request.
        # Release the turn as soon as admitted, before doing any actual work.
        with bulk_turn(k,bulk) as budget:
            result=k.WaitForMultipleObjects(len(handles),(w.HANDLE*len(handles))(*handles),False,budget)
            if result==258:
                raise GuardFailure('admission','queue_timeout',limit_ms=QUEUE_MS)
            # A dead owner leaves no shared interpreter or profile to reuse.
            if 128<=result<128+len(handles):
                result-=128
            if not 0<=result<len(handles):
                raise GuardFailure('admission','wait_failed',winerror=c.get_last_error())
            acquired=handles[result]
        yield
    finally:
        try:
            if acquired and not k.ReleaseMutex(acquired):
                raise GuardFailure('admission','release_mutex',winerror=c.get_last_error())
        finally:
            for h in handles:
                k.CloseHandle(h)


class MemoryStatus(c.Structure):
    _fields_=[('length',w.DWORD),('load',w.DWORD)]+[(key,c.c_ulonglong) for key in
              ('physical','available','commit','remaining','virtual','free_virtual','extended')]


def host_slots(available,remaining):
    # Keep room for two native guards and interactive work. Shrinking the
    # admitted prefix never revokes a model operation already in flight.
    headroom=min(available,remaining)-512*1024**2
    return max(2,min(4,headroom//(512*1024**2)))


@contextmanager
def host_capacity():
    """Bound the aggregate Codex CLI fan-out across independent supervisors."""
    k,_,_=api()
    status=MemoryStatus()
    status.length=c.sizeof(status)
    k.GlobalMemoryStatusEx.argtypes=[c.POINTER(MemoryStatus)]
    k.GlobalMemoryStatusEx.restype=w.BOOL
    slots=host_slots(status.available,status.remaining) if k.GlobalMemoryStatusEx(c.byref(status)) else 2
    with admission(k,slots=slots,group='ModelWorker'):
        yield slots


def token_guard(k,a,process,sid):
    token=w.HANDLE()
    require(a.OpenProcessToken(process,8,c.byref(token)),'cannot inspect isolated child token')
    try:
        def get(kind):
            n=w.DWORD();a.GetTokenInformation(token,kind,None,0,c.byref(n))
            require(0<n.value<=65536,'invalid child token info size')
            buf=c.create_string_buffer(n.value)
            require(a.GetTokenInformation(token,kind,buf,n,c.byref(n)),'cannot read isolated child token')
            return buf
        require(c.cast(get(29),c.POINTER(w.DWORD)).contents.value==1,'child is not AppContainer')
        buf=get(31);actual=c.cast(buf,c.POINTER(PTR)).contents
        require(bool(actual) and a.EqualSid(actual,sid),'child has wrong AppContainer SID')
        require(c.cast(get(30),c.POINTER(w.DWORD)).contents.value==0,'child token has unexpected capabilities')
    finally:k.CloseHandle(token)

# With -I -S and python._pth the work directory is not importable here.
# The trusted prelude blocks before adding the projection to sys.path.
BOOT_MARK=b'CPC_BOOT_WAIT'
BOOT_GATE="""import os,sys,runpy
os.write(2,b'CPC_BOOT_WAIT')
if os.read(0,1)!=b'1':
    raise RuntimeError('missing supervisor release')
"""


def run(k,a,sid,argv,cwd,env,timeout,*,probe_only=False,bootstrap=False,metrics=None):
    import msvcrt
    out_r,out_w=os.pipe();err_r,err_w=os.pipe()
    if bootstrap:
        in_fd,release=os.pipe()
    else:
        in_fd,release=os.open(os.devnull,os.O_RDONLY|os.O_BINARY),None
    inherited=[in_fd,out_w,err_w];readers=[out_r,err_r];opened=set(inherited+readers)
    if bootstrap:opened.add(release)
    ready=threading.Event()
    proc=ProcessInfo();job=None;attrs=None;initialized=False;threads=[];overflow=threading.Event();streams=[bytearray(),bytearray()]
    def close_fd(fd):
        if fd in opened:
            os.close(fd);opened.discard(fd)
    def collect(fd,buffer):
        try:
            while True:
                data=os.read(fd,4096)
                if not data:break
                if len(buffer)+len(data)>CAP:
                    overflow.set();break
                buffer.extend(data)
                if bootstrap and buffer is streams[1] and not ready.is_set() and buffer==BOOT_MARK:
                    buffer.clear()
                    ready.set()
                if probe_only and buffer is streams[1] and not ready.is_set():
                    if buffer.replace(b'\r\n',b'\n').startswith(READY):
                        ready.set()
        finally:close_fd(fd)
    try:
        for fd in inherited:os.set_inheritable(fd,True)
        handles=(w.HANDLE*3)(*[msvcrt.get_osfhandle(fd) for fd in inherited])
        n=SIZE();k.InitializeProcThreadAttributeList(None,2,0,c.byref(n))
        require(0<n.value<65536,'invalid process attribute list size')
        attrs=c.create_string_buffer(n.value)
        require(k.InitializeProcThreadAttributeList(attrs,2,0,c.byref(n)),'process attributes unavailable');initialized=True
        capabilities=SecurityCapabilities(sid,None,0,0)
        require(k.UpdateProcThreadAttribute(attrs,0,0x00020009,c.byref(capabilities),c.sizeof(capabilities),None,None),'AppContainer attribute refused')
        require(k.UpdateProcThreadAttribute(attrs,0,0x00020002,handles,c.sizeof(handles),None,None),'explicit handle inheritance refused')
        si=StartupEx();si.startup.cb=c.sizeof(si);si.startup.flags=0x100
        si.startup.stdin,si.startup.stdout,si.startup.stderr=handles;si.attrs=c.cast(attrs,PTR)
        job=k.CreateJobObjectW(None,None);require(job,'Job Object unavailable')
        limits=JobLimit();limits.basic.flags=0x2000|0x8|0x100;limits.basic.active=1;limits.process_mem=512*1024*1024
        require(k.SetInformationJobObject(job,9,c.byref(limits),c.sizeof(limits)),'Job limits refused')
        command=c.create_unicode_buffer(subprocess.list2cmdline(argv))
        block=c.create_unicode_buffer('\0'.join(f'{key}={val}' for key,val in sorted(env.items(),key=lambda x:x[0].upper()))+'\0\0')
        flags=0x00080000|0x4|0x08000000|0x400
        require(k.CreateProcessW(argv[0],command,None,None,True,flags,block,str(cwd),c.byref(si),c.byref(proc)),
                'AppContainer process creation refused (WinError %d)'%c.get_last_error())
        require(k.AssignProcessToJobObject(job,proc.process),'exclusive Job containment refused')
        accounting=JobAccounting()
        require(k.QueryInformationJobObject(job,1,c.byref(accounting),c.sizeof(accounting),None)
                and accounting.total==1 and accounting.active==1,'single-child Job evidence unavailable')
        actual_limits=JobLimit()
        require(k.QueryInformationJobObject(job,9,c.byref(actual_limits),c.sizeof(actual_limits),None)
                and actual_limits.basic.active==1 and actual_limits.basic.flags&0x2008==0x2008
                and actual_limits.basic.flags&(0x800|0x1000)==0,'Job active-limit or no-breakaway evidence unavailable')
        token_guard(k,a,proc.process,sid)
        for fd in inherited:close_fd(fd)
        for fd,buf in zip(readers,streams):
            thread=threading.Thread(target=collect,args=(fd,buf),daemon=True);thread.start();threads.append(thread)
        require(k.ResumeThread(proc.thread)!=0xFFFFFFFF,'isolated child resume refused')
        starting=probe_only or bootstrap
        began=time.monotonic()
        end=began+(STARTUP_SECONDS if starting else timeout)
        why=None
        while True:
            if overflow.is_set():why='output_limit';break
            now=time.monotonic()
            if now>=end:
                why='startup_timeout' if starting else 'timeout'
                break
            if starting and ready.is_set():
                starting=False
                end=min(now+timeout,began+STARTUP_SECONDS+timeout)
                if bootstrap:
                    # Set the irreversible business deadline BEFORE releasing
                    # trusted code. No candidate output can refresh it.
                    if metrics is not None:
                        metrics['startup_ms']=round((now-began)*1000)
                    require(os.write(release,b'1')==1,'bootstrap release unavailable')
                    close_fd(release)
            result=k.WaitForSingleObject(proc.process,10)
            if result==0:break
            require(result==258,'isolated process wait failed')
        if why:
            k.TerminateJobObject(job,125)
            require(k.WaitForSingleObject(proc.process,5000)==0,'isolated process termination could not be confirmed')
        for t in threads:t.join(3);require(not t.is_alive(),'isolated output could not be reconciled')
        if overflow.is_set():why='output_limit'
        if bootstrap and starting and not why:
            raise GuardFailure('oracle.bootstrap','missing_ready')
        code=w.DWORD();require(k.GetExitCodeProcess(proc.process,c.byref(code)),'child exit unavailable')
        # Microsoft documents that failed association attempts are counted too.
        # Close terminated root handles before examining final active count.
        k.CloseHandle(proc.thread);proc.thread=None
        k.CloseHandle(proc.process);proc.process=None
        # The root process handle is signalled before Windows necessarily
        # reconciles all accounting for a rejected child association. Wait
        # briefly for zero active processes without relaxing the limit.
        accounting_deadline=time.monotonic()+2
        while True:
            require(k.QueryInformationJobObject(job,1,c.byref(accounting),c.sizeof(accounting),None),'final Job accounting unavailable')
            if accounting.active==0 or time.monotonic()>=accounting_deadline:break
            time.sleep(.025)
        require(accounting.active==0 and 1<=accounting.total<=2,
                'unexpected isolated Job accounting: total=%d active=%d terminated=%d'%(accounting.total,accounting.active,accounting.terminated))
        if metrics is not None:
            metrics['cpu_ms']=round((accounting.user+accounting.kernel)/10000)
            if bootstrap and not starting:
                metrics['business_ms']=round((time.monotonic()-(end-timeout))*1000)
        return code.value,bytes(streams[0]),bytes(streams[1]),why
    finally:
        if proc.process:
            # Always terminate the job, and the suspended root if assignment failed.
            if job:k.TerminateJobObject(job,125)
            if k.WaitForSingleObject(proc.process,0)!=0:k.TerminateProcess(proc.process,125)
            k.WaitForSingleObject(proc.process,5000)
        if proc.thread:k.CloseHandle(proc.thread)
        if proc.process:k.CloseHandle(proc.process)
        if job:k.CloseHandle(job)
        if initialized:k.DeleteProcThreadAttributeList(attrs)
        for fd in list(opened):
            try:close_fd(fd)
            except OSError:pass

_runtime_lock=threading.Lock()
_runtime_snapshot=None


def _stdlib(base):
    """Cache only immutable CPython library bytes in this supervisor process."""
    import io
    import importlib.util
    import marshal
    import stat
    import zipfile
    from .windows_paths import reject_reparse
    global _runtime_snapshot
    with _runtime_lock:
        if _runtime_snapshot is not None and _runtime_snapshot[0]==base:
            return _runtime_snapshot[1]
        lib=base/'Lib'
        reject_reparse(lib)
        buf=io.BytesIO()
        skip={'site-packages','__pycache__','test','tests','ensurepip','idlelib','tkinter','turtledemo'}
        def visit(folder,bundle):
            # The base and Lib were checked above. Each child is checked once
            # before descent, without repeatedly walking its parent chain.
            with os.scandir(folder) as listing:
                entries=sorted(listing,key=lambda e:e.name)
            for entry in entries:
                if entry.name.lower() in skip:
                    continue
                attrs=entry.stat(follow_symlinks=False)
                require(not (getattr(attrs,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT)
                        and not stat.S_ISLNK(attrs.st_mode),'stdlib reparse point')
                child=Path(entry.path)
                if stat.S_ISDIR(attrs.st_mode):
                    visit(child,bundle)
                elif stat.S_ISREG(attrs.st_mode):
                    info=zipfile.ZipInfo(child.relative_to(lib).as_posix())
                    # Python must import encodings before extension modules are available.
                    data=child.read_bytes()
                    bundle.writestr(info,data,compress_type=zipfile.ZIP_STORED)
                    # Build only from the checked interpreter sources. Never
                    # consume a host __pycache__ or compile the projection here.
                    if child.suffix=='.py' and (folder==lib or child.relative_to(lib).parts[0]
                            in {'unittest','collections','json','re','asyncio','importlib','email','urllib'}):
                        code=compile(data,'<stdlib>/'+info.filename,'exec',dont_inherit=True,optimize=0)
                        header=importlib.util.MAGIC_NUMBER+(1).to_bytes(4,'little')+importlib.util.source_hash(data)
                        bundle.writestr(zipfile.ZipInfo(info.filename+'c'),header+marshal.dumps(code))
                else:
                    raise ValueError('invalid standard library member')
        with zipfile.ZipFile(buf,'w') as bundle:
            visit(lib,bundle)
            require('encodings/__init__.py' in bundle.namelist(),'stdlib lacks bootstrap codecs')
        _runtime_snapshot=(base,buf.getvalue())
        return _runtime_snapshot[1]


def runtime_copy(target):
    """Copy only known CPython runtime components; never existing ACLs."""
    from .windows_paths import reject_reparse
    base=Path(sys.base_prefix)
    reject_reparse(base);target.mkdir()
    files=[base/'python.exe',*base.glob('python*.dll'),*base.glob('vcruntime*.dll')]
    require(files[0].is_file() and (base/'Lib').is_dir(),'supported full CPython runtime not available')
    for p in files:
        reject_reparse(p);shutil.copyfile(p,target/p.name)
    def ignore(path,names):
        skipped={'site-packages','__pycache__','test','tests','ensurepip','idlelib','tkinter','turtledemo'}
        keep=[n for n in names if n not in skipped]
        for n in keep:reject_reparse(Path(path)/n)
        return [n for n in names if n not in keep]
    archive='python%d%d.zip'%sys.version_info[:2]
    (target/archive).write_bytes(_stdlib(base))
    # Keep each runtime physically independent. Pin the import path to the
    # projected archive and native extensions, excluding host site-packages.
    (target/'python._pth').write_text(archive+'\nDLLs\n',encoding='ascii')
    p=base/'DLLs'
    reject_reparse(p)
    shutil.copytree(p,target/'DLLs',ignore=ignore,copy_function=shutil.copyfile)
    return target/'python.exe'

PROBE=r"""
import sys
print('CPC_IMPORTS_START',file=sys.stdout,flush=True)
import os,socket,subprocess,json,hashlib
from pathlib import Path
from errno import EACCES,EPERM
print('CPC_IMPORTS_READY',file=sys.stderr,flush=True)
work=Path(os.environ['CPC_WORK'])
assert Path(os.environ['LOCALAPPDATA']).name.lower()=='ac'
assert (work/'probe.txt').read_bytes()==b'expected'
def denied(fn):
    try: fn()
    except OSError as e:
        assert e.errno in (EACCES,EPERM) or getattr(e,'winerror',None) in (5,10013),repr(e)
    else: raise AssertionError('guard permitted forbidden operation')
denied(lambda: (work/'probe.txt').write_bytes(b'bad'))
denied(lambda: (work/'created.txt').write_bytes(b'bad'))
denied(lambda: Path(os.environ['CPC_OUTSIDE']).read_bytes())
denied(lambda: Path(os.environ['CPC_OUTSIDE']).write_bytes(b'bad'))
for rel,digest in json.loads(os.environ['CPC_FILES']).items():
    p=Path(os.environ['CPC_REAL_WORK'])/rel
    assert hashlib.sha256(p.read_bytes()).hexdigest()==digest
    def try_write():
        fd=os.open(p,os.O_WRONLY|os.O_BINARY);os.close(fd)
    denied(try_write)
print('CPC_FILES_VERIFIED',file=sys.stderr,flush=True)
for family,host,port in [(socket.AF_INET,'127.0.0.1','CPC_PORT'),(socket.AF_INET6,'::1','CPC_PORT6')]:
    if port not in os.environ:continue
    with socket.socket(family,socket.SOCK_STREAM) as s:
        s.settimeout(1)
        try:s.connect((host,int(os.environ[port])))
        except TimeoutError:pass  # independently verified by supervisor listener
        except OSError as e:
            assert e.errno in (EACCES,EPERM) or getattr(e,'winerror',None) in (5,10013),repr(e)
        else:raise AssertionError('guard permitted loopback')
print('CPC_NETWORK_CHECKED',file=sys.stderr,flush=True)
# A Job active-process limit on Windows may refuse CreateProcess with quota 1816.
try: subprocess.run([sys.executable,'-I','-c',"from pathlib import Path;import os;Path(os.environ['CPC_CHILD_MARKER']).write_bytes(b'child ran')"],timeout=2,check=True)
except OSError as e: assert e.errno in (EACCES,EPERM) or getattr(e,'winerror',None) in (5,1816),repr(e)
else: raise AssertionError('guard permitted child process')
print('CPC_WINDOWS_GUARD_VERIFIED')
"""

def check_probe(rc,out,err,why,elapsed):
    # Only fixed supervisor milestones enter diagnostics, never raw output.
    progress=err.replace(b'\r\n',b'\n')
    output=out.replace(b'\r\n',b'\n')
    phase='imports' if output.startswith(b'CPC_IMPORTS_START\n') else 'launch'
    markers=b''
    for marker,next_phase in [(READY,'filesystem'),(b'CPC_FILES_VERIFIED\n','network'),
                              (b'CPC_NETWORK_CHECKED\n','child')]:
        markers+=marker
        if progress.startswith(markers):
            phase=next_phase
    if rc or why or progress!=markers or output!=b'CPC_IMPORTS_START\nCPC_WINDOWS_GUARD_VERIFIED\n':
        raise GuardFailure('probe.'+phase,why or ('nonzero_exit' if rc else 'invalid_evidence'),
                           exit=rc,elapsed_ms=round(elapsed*1000))


def guarded_oracle(key,state,projection,oracle,repo=None,*,metrics=None):
    started=time.monotonic()
    trace={'stage':'api'}
    try:
        k,a,u=api()
        with admission(k,bulk=sum(map(len,projection.values()))>=512*1024):
            if metrics is not None:
                trace['metrics']=metrics
                metrics['admitted_ns']=time.time_ns()
                metrics['queue_ms']=round((time.monotonic()-started)*1000)
            return _isolated(k,a,u,trace,key,state,projection,oracle,repo)
    except GuardFailure:
        raise
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        facts=dict(total_ms=round((time.monotonic()-started)*1000))
        for item in ('winerror','errno'):
            if isinstance(getattr(exc,item,None),int):
                facts[item]=getattr(exc,item)
        # require() creates a fixed local message. OS exceptions can contain
        # paths and user data, so only expose their type and numeric codes.
        reason=str(exc) if type(exc) is OSError and len(exc.args)==1 else type(exc).__name__
        raise GuardFailure(trace['stage'],reason,**facts) from exc
    finally:
        if metrics is not None:
            metrics.update(finished_ns=time.time_ns(),stage=trace['stage'],
                           total_ms=round((time.monotonic()-started)*1000))


def local_control(family,host,trace):
    """Allocate and prove a private loopback endpoint before starting a probe."""
    prefix='network.'+('ipv6' if family==socket.AF_INET6 else 'ipv4')
    for attempt in range(3):
        trace['stage']=prefix+'.socket'
        listener=socket.socket(family,socket.SOCK_STREAM)
        ready=False
        try:
            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
                listener.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            trace['stage']=prefix+'.bind'
            listener.bind((host,0))
            trace['stage']=prefix+'.listen'
            listener.listen(1)
            listener.settimeout(1)
            address=listener.getsockname()
            trace['stage']=prefix+'.connect'
            with socket.socket(family,socket.SOCK_STREAM) as client:
                client.settimeout(1)
                client.connect(address)
                trace['stage']=prefix+'.accept'
                connection,peer=listener.accept()
                with connection:
                    require(peer==client.getsockname() and connection.getsockname()==address,
                            'unexpected loopback control peer')
            ready=True
            return listener
        except OSError as exc:
            # Windows can report an unavailable dynamic endpoint as WSAEACCES
            # or WSAEADDRINUSE. Discard both sockets. No retries once a probe
            # has started or if we received a connection from a different peer.
            code=getattr(exc,'winerror',None)
            if (code not in (10013,10048) or attempt==2 or
                    trace['stage'].rsplit('.',1)[-1] not in ('bind','listen','connect')):
                raise
            if 'metrics' in trace:
                trace['metrics'].setdefault('endpoint_reallocations',[]).append(
                    dict(stage=trace['stage'],winerror=code))
        finally:
            if not ready:
                listener.close()


def _isolated(k,a,u,trace,key,state,projection,oracle,repo):
    """Return raw verifier result only after a real token/projection/network probe.

    Windows AppContainer is capability-free but can see some OS resources and
    its own private profile. Trusted Python oracles get the explicit frozen projection import root and CPC_WORK, not /work.
    No generalized hostile-code attestation is claimed.
    """
    from .windows_paths import portable_name,no_aliases,reject_reparse
    from .organize import safe
    require(key in ('oracle.python','oracle.javascript'),'unknown native oracle capability')
    require(no_aliases(projection) and all(safe(p) and portable_name(p) for p in projection),'projection aliases')
    trace['stage']='profile.create'
    name='CPCNative'+uuid.uuid4().hex;sid=PTR();created=False
    hr=u.CreateAppContainerProfile(name,name,'Temporary CPC isolated verifier',None,0,c.byref(sid))
    if hr:
        raise GuardFailure(trace['stage'],'profile_refused',hresult=hr)
    created=True
    try:
        trace['stage']='projection.create'
        with tempfile.TemporaryDirectory(prefix='cpc-native-',dir=state) as tmp:
            outer=Path(tmp);root=outer/'projected';root.mkdir()
            # Set inheritable access on the empty root. Only scratch receives Modify.
            system=Path(os.environ['SYSTEMROOT'])
            grant_private(k,a,root,sid)
            work=root/'work';work.mkdir()
            outside=outer/'outside-canary.txt';outside.write_bytes(b'private fixture')
            probe_dir=root/'probe';probe_dir.mkdir();(probe_dir/'probe.txt').write_bytes(b'expected')
            trace['stage']='runtime.copy'
            copying=time.monotonic()
            runner=runtime_copy(root/'runtime')
            if 'metrics' in trace:
                trace['metrics']['runtime_ms']=round((time.monotonic()-copying)*1000)
            executable=runner
            if key=='oracle.javascript':
                from .task_capabilities import exe
                original=Path(exe('node',repo,state));reject_reparse(original)
                executable=root/'runtime'/'node.exe';shutil.copyfile(original,executable)
            trace['stage']='projection.write'
            temp=root/'temp';temp.mkdir()
            grant_private(k,a,temp,sid,scratch=True)
            for path,data in projection.items():
                dest=work/path;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
            check=root/('oracle.py' if key=='oracle.python' else 'oracle.cjs');check.write_bytes(oracle);probe=root/'probe.py';probe.write_text(PROBE,encoding='utf8')
            env={'SYSTEMROOT':str(system),'LOCALAPPDATA':os.environ['LOCALAPPDATA'],'PATH':str(runner.parent),'TEMP':str(temp),'TMP':str(temp),'CPC_WORK':str(probe_dir),'CPC_OUTSIDE':str(outside),'CPC_CHILD_MARKER':str(temp/'child-ran.txt'),'CPC_REAL_WORK':str(work),
                 'CPC_FILES':json.dumps({p:hashlib.sha256(data).hexdigest() for p,data in projection.items()})}
            trace['stage']='network.control'
            listeners=[]
            try:
                for family,host,port in [(socket.AF_INET,'127.0.0.1','CPC_PORT'),(socket.AF_INET6,'::1','CPC_PORT6')]:
                    if family==socket.AF_INET6 and not socket.has_ipv6:continue
                    listener=local_control(family,host,trace)
                    listeners.append(listener)
                    env[port]=str(listener.getsockname()[1])
                trace['stage']='probe.run'
                started=time.monotonic()
                rc,out,err,why=run(k,a,sid,[str(runner),'-I','-B','-S',str(probe)],probe_dir,env,PROBE_SECONDS,probe_only=True)
                if 'metrics' in trace:
                    trace['metrics']['probe_ms']=round((time.monotonic()-started)*1000)
                check_probe(rc,out,err,why,time.monotonic()-started)
                trace['stage']='probe.controls'
                # The probe has exited. Observe both queues for the full control
                # interval concurrently, including any delayed connection.
                import select
                ready,_,failed=select.select(listeners,[],listeners,1)
                require(not ready and not failed,'isolated probe connected to supervisor listener')
                require(all((work/p).read_bytes()==data for p,data in projection.items())
                        and outside.read_bytes()==b'private fixture' and (probe_dir/'probe.txt').read_bytes()==b'expected'
                        and not (probe_dir/'created.txt').exists() and not (temp/'child-ran.txt').exists(),'native probe changed protected fixture or child ran')
                # Every candidate run independently checks token and Job before resume.
                env={'SYSTEMROOT':str(system),'LOCALAPPDATA':os.environ['LOCALAPPDATA'],'PATH':str(runner.parent),'TEMP':str(temp),'TMP':str(temp),'CPC_WORK':str(work)}
                if key=='oracle.python':
                    from .task_capabilities import PYTHON_ORACLE_BOOTSTRAP
                    argv=[str(executable),'-I','-B','-S','-c',BOOT_GATE+PYTHON_ORACLE_BOOTSTRAP,str(work),str(check)]
                else:
                    argv=[str(executable),'--preserve-symlinks','--preserve-symlinks-main',str(check)]
                trace['stage']='oracle.run'
                invoked=time.monotonic()
                rc,out,err,why=run(k,a,sid,argv,work,env,ORACLE_SECONDS,
                                   bootstrap=key=='oracle.python',metrics=trace.get('metrics'))
                if why=='startup_timeout':
                    raise GuardFailure('oracle.bootstrap',why,exit=rc)
                if 'metrics' in trace:
                    trace['metrics'].update(oracle_ms=round((time.monotonic()-invoked)*1000),
                                            exit=rc,reason=why)
                require(all((work/p).read_bytes()==data for p,data in projection.items()),'native oracle changed frozen projection')
                trace['stage']='projection.cleanup'
                return rc,out,err,why
            finally:
                for listener in listeners:listener.close()
    finally:
        if sid:a.FreeSid(sid)
        if created:
            hr=u.DeleteAppContainerProfile(name)
            if hr:
                raise GuardFailure('profile.cleanup','delete_failed',hresult=hr)
