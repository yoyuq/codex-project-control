"""Trusted built-in capability directory; selected adapters are loaded on demand."""
import ast
import base64
import difflib
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile

from .semantic_plan import need, strict_pairs
from .requirement_intake import local_git, local_git_env, HEX, sha
from .organize import safe
from .implementation_handoff import DENIED_TEXT, MAX_FILE

CATALOG={
    'candidate.python.ast':dict(version=1,kind='candidate_validation',suffixes=['.py'],runtime='python',outputs='syntax+scope evidence'),
    'candidate.javascript.syntax':dict(version=1,kind='candidate_validation',suffixes=['.js','.mjs','.cjs'],runtime='node',outputs='syntax+scope evidence'),
    'candidate.json.parse':dict(version=1,kind='candidate_validation',suffixes=['.json'],runtime='python',outputs='syntax+scope evidence'),
    'candidate.text.utf8':dict(version=1,kind='candidate_validation',suffixes=['.md','.txt'],runtime='python',outputs='encoding+scope evidence'),
    'oracle.python':dict(version=1,kind='business_verification',runtime='python-sandbox',outputs='exact named business checks'),
    'oracle.javascript':dict(version=1,kind='business_verification',runtime='node-sandbox',outputs='exact named business checks'),
    'project.python':dict(version=1,kind='complex_workflow',runtime='existing-cpc',outputs='reviewed graph, scoped candidates, independent examination'),
}
SUFFIX={suffix:key for key,v in CATALOG.items() for suffix in v.get('suffixes',[])}
RISK=re.compile(r'\b(?:auth(?:entication|orization)?|security|login|identity|session|privilege|access\s+control|credentials?|secrets?|tokens?|passwords?|payments?|wallets?|encrypt(?:ion)?|permission(?:s)?|migration|database|production|deploy(?:ment)?|network|destructive|delete|public\s+api|interface\s+contract)\b|权限|认证|登录|身份|会话|密码|密钥|支付|生产环境|数据库|迁移|删除|网络|安全|接口契约',re.I)
EFFECT=re.compile(r'\b(?:eval|exec|subprocess|socket|requests|urllib|open|unlink|remove|rmdir|chmod|chown|fetch|spawn|execSync|child_process|fs\.|process\.env|os\.)\b')
JS_BOUNDARY=re.compile(r'\b(?:import|export|require)\b|module\.exports|\b(?:class|function)\s+[A-Za-z_$]|^(?:const|let|var)\s')


def exe(name, repo=None, state=None):
    found=shutil.which(name,path=local_git_env()['PATH'])
    need(found,'missing trusted local runtime: '+name)
    p=Path(found).resolve(strict=True)
    need(p.is_file() and all(not p.is_relative_to(Path(x).resolve()) for x in (repo,state) if x),
         'runtime may not come from project or task directory')
    return str(p)


def capability_check(key,repo=None,state=None):
    need(key in CATALOG,'unknown capability: '+str(key))
    runtime=CATALOG[key]['runtime']
    if runtime in ('node','node-sandbox'):exe('node',repo,state)
    if runtime.endswith('-sandbox'):
        if sys.platform=='win32':
            if key in ('oracle.python','oracle.javascript'):
                from .windows_guard import api
                try:api()
                except (OSError,AttributeError):pass
                else:return dict(id=key,version=CATALOG[key]['version'],availability='prerequisites_present',runtime_probe_not_yet_execution=True)
            return dict(id=key,version=CATALOG[key]['version'],availability='verification_guard_unavailable',runtime_probe_not_yet_execution=True,preparation_only=True)
        need(sys.platform=='linux' and Path('/usr/bin/bwrap').is_file(),'verified isolated local oracle requires Linux Bubblewrap; no unguarded fallback')
        if runtime=='python-sandbox':need(Path('/usr/bin/python3').is_file(),'sandbox Python runtime missing')
    return dict(id=key,version=CATALOG[key]['version'],availability='prerequisites_present',
                runtime_probe_not_yet_execution=runtime.endswith('-sandbox'))


def scope_blob(repo,pin,path,cache):
    need(type(path) is str and len(path)<=220 and safe(path),'unsafe or protected task path')
    raw=local_git(repo,'ls-tree','-lz','--full-tree',pin,'--',':(literal)'+path)
    need(raw.endswith(b'\0') and raw.count(b'\0')==1,'scoped path is not one exact committed file')
    fields,name=raw[:-1].split(b'\t',1);mode,kind,oid,size=fields.decode('ascii').split();size=int(size)
    need(name.decode('ascii')==path and mode in ('100644','100755') and kind=='blob' and HEX.fullmatch(oid)
         and 0<=size<=MAX_FILE,'scoped file is not a bounded ordinary tracked blob')
    new=oid not in cache
    if new:
        data=local_git(repo,'cat-file','blob',oid);need(len(data)==size,'scoped blob size drifted')
        text=data.decode('utf-8');need('\0' not in text and not DENIED_TEXT.search(text),'possible protected material in scoped file')
        cache[oid]=base64.b64encode(data).decode('ascii')
    else:
        data=base64.b64decode(cache[oid],validate=True);need(len(data)==size,'cached blob size drifted')
        # Cache is a trusted ledger, but independently bind bytes to Git object format.
        algo='sha1' if len(oid)==40 else 'sha256'
        need(hashlib.new(algo,f'blob {size}\0'.encode()+data).hexdigest()==oid,'cached blob identity drifted')
    return dict(path=path,blob=oid,mode=mode,size=size),int(new)


def decode_blob(cache,meta):
    raw=base64.b64decode(cache[meta['blob']],validate=True)
    algo='sha1' if len(meta['blob'])==40 else 'sha256'
    need(len(raw)==meta['size'] and hashlib.new(algo,f'blob {len(raw)}\0'.encode()+raw).hexdigest()==meta['blob'],
         'scoped evidence changed')
    return raw


def scoped_analysis(metadata,cache):
    """Conservative facts from declared source, not a whole-project dependency proof."""
    paths=set(metadata);signals=[]
    def known(module):
        if not module:return True
        target=module.replace('.','/')
        return any(p==target+'.py' or p.endswith('/'+target+'.py') or
                   p==target+'/__init__.py' or p.endswith('/'+target+'/__init__.py') for p in paths)
    for path,meta in metadata.items():
        text=decode_blob(cache,meta).decode('utf8');suffix=PurePosixPath(path).suffix.lower()
        if suffix=='.py':
            try:tree=ast.parse(text)
            except SyntaxError:
                signals.append('python_source_requires_deeper_analysis');continue
            from .organization_dynamic import scoped_loaders
            for target in scoped_loaders(tree,path).values():
                base=target.replace('.','/') if target else ''
                if not target or len({base+'.py',base+'/__init__.py'} & paths)!=1:
                    signals.append('dynamic_import_requires_deeper_analysis')
            for node in ast.walk(tree):
                if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and RISK.search(node.name.replace('_',' ')):
                    signals.append('sensitive_source_declaration')
                if isinstance(node,ast.Import):
                    for alias in node.names:
                        if alias.name.split('.')[0] not in sys.stdlib_module_names and not known(alias.name):signals.append('unresolved_scoped_import')
                elif isinstance(node,ast.ImportFrom):
                    if node.level:
                        base=PurePosixPath(path).parent
                        for _ in range(node.level-1):base=base.parent
                        target=base.joinpath(*(node.module or '').split('.'))
                        if node.module:
                            options={str(target)+'.py',str(target/'__init__.py')}
                            if not paths&options:signals.append('unresolved_scoped_relative_import')
                        else:
                            if str(base/'__init__.py') not in paths and any(str(base/(alias.name+'.py')) not in paths for alias in node.names):
                                signals.append('unresolved_scoped_relative_import')
                    elif node.module and node.module.split('.')[0] not in sys.stdlib_module_names and not known(node.module):
                        signals.append('unresolved_scoped_import')
        elif suffix in ('.js','.mjs','.cjs'):
            imports=re.findall(r"(?:require\s*\(\s*|from\s+|import\s*)['\"]([^'\"]+)['\"]",text)
            from posixpath import normpath
            for name in imports:
                if name.startswith('.'):
                    rel=normpath(str(PurePosixPath(path).parent/name))
                    options={rel,rel+'.js',rel+'.mjs',rel+'.cjs',rel+'/index.js'}
                    if not paths&options:signals.append('unresolved_scoped_relative_import')
                elif name not in {'assert','node:assert','path','node:path','util','node:util','buffer','node:buffer','string_decoder','node:string_decoder'}:
                    signals.append('unresolved_scoped_import')
    return sorted(set(signals))


def py_boundary(text):
    def scope(nodes,prefix=''):
        rows=[]
        for node in nodes:
            if isinstance(node,(ast.Import,ast.ImportFrom)):
                rows.append((prefix,ast.dump(node,include_attributes=False)))
            elif isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):
                rows.append((prefix+node.name,type(node).__name__,ast.dump(node.args,include_attributes=False),
                             ast.dump(node.returns,include_attributes=False) if node.returns else None,
                             tuple(ast.dump(d,include_attributes=False) for d in node.decorator_list)))
            elif isinstance(node,ast.ClassDef):
                rows.append((prefix+node.name,'class',tuple(ast.dump(b,include_attributes=False) for b in node.bases),
                             tuple(ast.dump(k,include_attributes=False) for k in node.keywords),
                             tuple(ast.dump(d,include_attributes=False) for d in node.decorator_list)))
                rows.extend(scope(node.body,prefix+node.name+'.'))
            elif not (isinstance(node,ast.Expr) and isinstance(node.value,ast.Constant) and type(node.value.value) is str):
                # Exports, globals, class attributes and top-level executable
                # structure are not a confidently local body edit.
                rows.append((prefix,'declaration_or_effect',ast.dump(node,include_attributes=False)))
        return rows
    return scope(ast.parse(text).body)


def strict_json(text):
    def constant(_):raise ValueError('nonfinite JSON constant')
    def number(s):
        v=float(s);need(math.isfinite(v),'nonfinite JSON number');return v
    return json.loads(text,object_pairs_hook=strict_pairs,parse_constant=constant,parse_float=number)


def json_boundary(v):
    if isinstance(v,dict):return ('object',tuple((k,json_boundary(x)) for k,x in sorted(v.items())))
    if isinstance(v,list):return ('array',tuple(json_boundary(x) for x in v))
    return type(v).__name__


def validate_change(key,path,before,after,repo,state):
    capability_check(key,repo,state)
    need(before!=after and len(after)<=MAX_FILE,'empty or oversized candidate change')
    old=before.decode('utf-8');new=after.decode('utf-8')
    need('\0' not in new and not DENIED_TEXT.search(new),'possible protected content in candidate')
    signals=[]
    if key=='candidate.python.ast':
        if py_boundary(old)!=py_boundary(new):signals.append('python_interface_or_import_boundary_changed')
    elif key=='candidate.javascript.syntax':
        node=exe('node',repo,state);mode='module' if path.endswith('.mjs') else 'commonjs'
        proc=subprocess.run([node,'--check','--input-type='+mode],input=after,capture_output=True,
                            env={k:v for k,v in local_git_env().items() if k in ('PATH','SYSTEMROOT')},timeout=10)
        need(proc.returncode==0,'JavaScript syntax/profile check failed; .js uses CommonJS, .mjs uses module')
        if [ln.strip() for ln in old.splitlines() if JS_BOUNDARY.search(ln)] != [ln.strip() for ln in new.splitlines() if JS_BOUNDARY.search(ln)]:
            signals.append('javascript_interface_or_import_boundary_changed')
    elif key=='candidate.json.parse':
        a=strict_json(old);b=strict_json(new)
        if json_boundary(a)!=json_boundary(b):signals.append('json_structure_or_type_changed')
    elif key!='candidate.text.utf8':raise ValueError('adapter cannot validate candidate')
    changed='\n'.join(x[2:] for x in difflib.ndiff(old.splitlines(),new.splitlines()) if x.startswith(('+ ','- ')))
    if EFFECT.search(changed) or RISK.search(changed):signals.append('sensitive_effect_or_contract_signal')
    return dict(capability=key,version=1,path=path,sha256=hashlib.sha256(after).hexdigest(),signals=signals)


def network_filter(fd):
    """Export a native-architecture deny-socket filter for the isolated child.

    A private network namespace may be unavailable under a managed host. The
    actual security requirement is no socket-capable syscall from the verifier,
    with no inherited descriptors. Verify it inside the same bwrap profile.
    """
    import ctypes
    import errno
    import platform
    need(platform.machine() in ('x86_64','aarch64'),'unsupported network filter architecture')
    lib=ctypes.CDLL('libseccomp.so.2')
    lib.seccomp_init.argtypes=[ctypes.c_uint32];lib.seccomp_init.restype=ctypes.c_void_p
    lib.seccomp_release.argtypes=[ctypes.c_void_p]
    lib.seccomp_syscall_resolve_name.argtypes=[ctypes.c_char_p];lib.seccomp_syscall_resolve_name.restype=ctypes.c_int
    lib.seccomp_rule_add.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,ctypes.c_uint]
    lib.seccomp_rule_add.restype=ctypes.c_int
    lib.seccomp_export_bpf.argtypes=[ctypes.c_void_p,ctypes.c_int];lib.seccomp_export_bpf.restype=ctypes.c_int
    ctx=lib.seccomp_init(0x7fff0000) # SCMP_ACT_ALLOW
    need(ctx,'could not create verified network filter')
    mandatory={'socket','socketpair','connect','bind','listen','accept','accept4','sendto','recvfrom','sendmsg','recvmsg',
               'getsockopt','setsockopt','getsockname','getpeername','shutdown','io_uring_setup','pidfd_getfd'}
    try:
        for name in sorted(mandatory|{'socketcall','sendmmsg','recvmmsg'}):
            number=lib.seccomp_syscall_resolve_name(name.encode('ascii'))
            if number<0 and name not in mandatory:continue
            need(number>=0 and lib.seccomp_rule_add(ctx,0x00050000|errno.EPERM,number,0)==0,
                 'cannot enforce socket denial for '+name)
        need(lib.seccomp_export_bpf(ctx,fd)==0,'failed to export verified network filter')
        os.lseek(fd,0,os.SEEK_SET)
    finally:lib.seccomp_release(ctx)


GUARD_PROBE="""import socket, errno, os
for family in (socket.AF_INET,socket.AF_INET6,socket.AF_UNIX):
    try: sock=socket.socket(family,socket.SOCK_STREAM)
    except OSError as exc: assert exc.errno in (errno.EPERM,errno.EACCES),exc
    else: sock.close(); raise AssertionError('socket unexpectedly available')
try: socket.socketpair()
except OSError as exc: assert exc.errno in (errno.EPERM,errno.EACCES),exc
else: raise AssertionError('socketpair unexpectedly available')
try:
    with open('/work/.cpc_guard_probe','wb') as f: f.write(b'bad')
except OSError: pass
else: raise AssertionError('projection unexpectedly writable')
assert not os.path.exists('/home/agent')
print('CPC_GUARD_VERIFIED')
"""


# The supervisor supplies both paths, never values inherited from the caller.
# Isolated interpreter keeps standard library precedence; no site/.pth processing.
PYTHON_ORACLE_BOOTSTRAP = """import os,runpy,sys
work,check=sys.argv[1:]
if os.path.abspath(os.getcwd()) != os.path.abspath(work):
    raise RuntimeError('oracle working directory is not the frozen projection')
sys.path.append(work)
sys.argv=[check]
runpy.run_path(check,run_name='__main__')
"""


def oracle_runner(key,repo,state,projection,oracle,expected):
    """Run an explicitly pre-sealed local oracle against only declared candidate files.

    No project/home credentials, project checkout, network, external model or
    arbitrary command string is made available. This is an engineering isolation
    boundary, not attestation against hostile same-account supervisors.
    """
    availability=capability_check(key,repo,state)
    if availability['availability']=='verification_guard_unavailable':
        return dict(capability=key,version=1,passed=False,reason='guard_unavailable',detail='Windows native protected verifier unavailable; no unguarded execution',checks=[])
    if sys.platform=='win32':
        from .windows_guard import GuardFailure, guarded_oracle
        try:rc,out,err,why=guarded_oracle(key,state,projection,oracle,repo)
        except GuardFailure as exc:
            return dict(capability=key,version=1,passed=False,reason='guard_unavailable',
                        diagnostic=exc.diagnostic,detail=str(exc)[:300],checks=[])
        except (OSError,ValueError,subprocess.SubprocessError) as exc:
            return dict(capability=key,version=1,passed=False,reason='guard_unavailable',detail=str(exc)[:300],checks=[])
        if why:
            return dict(capability=key,version=1,passed=False,reason='oracle_timeout' if why=='timeout' else 'oracle_output_limit',exit=rc,checks=[])
        return oracle_verdict(key,rc,out,err,expected,'windows_appcontainer_job_readonly_probe')
    with tempfile.TemporaryDirectory(prefix='task-oracle-',dir=state) as tmp:
        root=Path(tmp);work=root/'work';work.mkdir()
        for path,data in projection.items():
            dest=work/path;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
        probe=root/('check.py' if key=='oracle.python' else 'check.cjs');probe.write_bytes(oracle)
        cmd=['/usr/bin/bwrap','--unshare-user','--unshare-pid','--unshare-ipc','--disable-userns',
             '--die-with-parent','--cap-drop','ALL','--clearenv','--setenv','PATH','/usr/bin','--setenv','LC_ALL','C.UTF-8','--setenv','CPC_WORK','/work',
             '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
             '--proc','/proc','--tmpfs','/tmp','--dir','/oracle','--ro-bind',str(work),'/work',
             '--ro-bind',str(probe),'/oracle/'+probe.name,'--chdir','/work']
        if key=='oracle.python':
            cmd+=['--','/usr/bin/python3','-B','-I','-S','-c',PYTHON_ORACLE_BOOTSTRAP,'/work','/oracle/check.py']
        elif key=='oracle.javascript':
            cmd+=['--dir','/runner','--ro-bind',exe('node',repo,state),'/runner/node','--','/runner/node','/oracle/check.cjs']
        else:raise ValueError('adapter cannot run business oracle')
        try:
            with tempfile.TemporaryFile(dir=root) as filter_file:
                network_filter(filter_file.fileno());fd=filter_file.fileno();split=cmd.index('--')
                guarded=cmd[:split]+['--seccomp',str(fd)]
                probe_cmd=guarded+['--','/usr/bin/python3','-I','-B','-c',GUARD_PROBE]
                try:pre=subprocess.run(probe_cmd,stdin=subprocess.DEVNULL,capture_output=True,env={},timeout=6,pass_fds=(fd,))
                except subprocess.TimeoutExpired:
                    return dict(capability=key,version=1,passed=False,reason='guard_unavailable',detail='trusted guard probe timed out',checks=[])
                if pre.returncode!=0 or pre.stdout!=b'CPC_GUARD_VERIFIED\n':
                    return dict(capability=key,version=1,passed=False,reason='guard_unavailable',exit=pre.returncode,checks=[],
                                stderr_sha256=hashlib.sha256(pre.stderr).hexdigest(),stderr_tail=pre.stderr[-1024:].decode('utf8','replace'))
                os.lseek(fd,0,os.SEEK_SET)
                # Bounded output files; no inherited socket descriptor. Child
                # can see only read-only scoped projection and ephemeral /tmp.
                import resource
                def limits():resource.setrlimit(resource.RLIMIT_FSIZE,(128*1024,128*1024))
                with (root/'stdout').open('wb') as stdout,(root/'stderr').open('wb') as stderr:
                    proc=subprocess.run(guarded+cmd[split:],stdout=stdout,stderr=stderr,stdin=subprocess.DEVNULL,
                                        env={},timeout=35,preexec_fn=limits,pass_fds=(fd,))
                out=(root/'stdout').read_bytes();err=(root/'stderr').read_bytes();rc=proc.returncode
        except subprocess.TimeoutExpired:
            return dict(capability=key,version=1,passed=False,reason='oracle_timeout',exit=None,checks=[])
        return oracle_verdict(key,rc,out,err,expected,'bwrap_readonly_probe_and_seccomp_no_socket')


def oracle_verdict(key,rc,out,err,expected,guard):
    try:
        record=strict_json(out.decode('utf8'))
        checks=record['checks'];valid=(type(record) is dict and set(record)=={'checks'} and type(checks) is list
                and all(type(x) is dict and set(x)=={'id','passed'} and type(x['passed']) is bool for x in checks)
                and [x['id'] for x in checks]==expected)
    except (ValueError,TypeError,KeyError,UnicodeError):checks=[];valid=False
    # A test verdict is accepted only when the independently supplied oracle
    # really executed and emits the exact predeclared checks plus exit zero.
    passed=rc==0 and valid and all(x['passed'] for x in checks)
    return dict(capability=key,version=1,passed=passed,exit=rc,checks=checks if valid else [],guard=guard,
                stdout_sha256=hashlib.sha256(out).hexdigest(),stderr_sha256=hashlib.sha256(err).hexdigest(),
                reason='passed' if passed else ('guard_unavailable' if err.startswith(b'bwrap:') and not valid else 'oracle_failed'),
                stderr_tail=err[-1024:].decode('utf8','replace'))
