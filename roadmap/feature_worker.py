"""Trusted local worker; never interprets a shell command from a task."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def worker(folder,q):
    checkout=folder/'checkout'
    env={**os.environ,'GIT_TERMINAL_PROMPT':'0','GIT_CONFIG_GLOBAL':'/dev/null','GIT_CONFIG_NOSYSTEM':'1','GIT_ALLOW_PROTOCOL':'file'}
    def call(argv,cwd=None,expect_zero=True):
        r=subprocess.run(argv,cwd=cwd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=22)
        print(r.stdout.decode('utf-8','replace'),end='',flush=True)
        if expect_zero and r.returncode:
            raise ValueError('failed command exit '+str(r.returncode))
        return r
    call(['git','-c','core.hooksPath=/dev/null','clone','-q','--no-local','--no-checkout',q['dependency_checkout'],str(checkout)])
    def git(*args):
        return call(['git','-c','core.hooksPath=/dev/null',*args],checkout).stdout
    git('checkout','--detach',q['dependency_commit'])
    op=q['op']
    if op=='patch':
        original=Path(q['patch_dir'])/(q['patch']+'.patch')
        b=original.read_bytes()
        if hashlib.sha256(b).hexdigest()!=q['patch']:
            raise ValueError('patch digest mismatch')
        local=folder/'input.patch';local.write_bytes(b)
        apply_mode='--cached' if q.get('guard_writes') else '--index'
        git('apply','--check',apply_mode,str(local))
        git('apply',apply_mode,str(local))
        paths=git('diff','--cached','--name-only','-z','--no-renames').decode().strip('\x00').split('\x00')
        if not paths or '' in paths or not set(paths)<=set(q['paths']):
            raise ValueError('staged patch exceeded admitted paths')
        for name in paths:
            before=git('ls-tree','HEAD','--',name).split(b' ',1)[0]
            current=git('ls-files','-s','--',name).split(b' ',1)[0]
            if before not in (b'100644',b'100755') or before!=current:
                raise ValueError('staged mode must preserve pre-existing regular file')
        if q.get('guard_writes'):
            from .runtime_guard import Ledger, execute_lease
            payload={name:base64.b64encode(git('show',':'+name)).decode('ascii') for name in paths}
            wire=json.dumps(payload,sort_keys=True)
            if len(wire)>48000:
                raise ValueError('guarded worker payload exceeds limit')
            intent=Ledger(folder/'guard.db')
            try:
                slot=q['job']; role=q['role']; revision=q['dependency_commit']; attempt=q['ticket']
                binding=Ledger.binding(role,attempt,revision)
                if not intent.reserve(slot,role,attempt,revision):
                    raise ValueError('guard lease already reserved')
                # Index bytes were computed above by the trusted supervisor; only the
                # leased per-file bind mounts permit in-place checkout writes.
                script=("import base64,json,pathlib,sys; "
                        "[(pathlib.Path(k).write_bytes(base64.b64decode(v))) "
                        "for k,v in json.loads(sys.argv[1]).items()]")
                argv=['/usr/bin/python3','-I','-c',script,wire]
                def validate(result):
                    check=subprocess.run(['git','diff','--quiet','--'],cwd=checkout,env=env,check=False)
                    return hashlib.sha256(wire.encode()).hexdigest() if check.returncode==0 else None
                if not execute_lease(intent,slot=slot,role=role,attempt=attempt,revision=revision,
                                     checkout=checkout,allowed=q['paths'],argv=argv,validate=validate,
                                     timeout=18) or not intent.accepted(slot,binding):
                    raise ValueError('write guard failed closed')
            finally:
                intent.db.close()
        git('-c','user.name=CPC Local Worker','-c','user.email=worker@example.invalid',
            'commit','-qm','CPC worker '+q['job'])
    elif op=='legacy':
        call([q['python'],'-B','-m','pytest','-q',*(q.get('legacy_targets') or ['tests/test_api','tests/test_cmark_spec','tests/test_cli.py'])],checkout)
    elif op=='acceptance':
        env['PYTHONPATH']=str(checkout)
        call([q['python'],'-B',q['acceptance'],'-v'],checkout)
    commit=git('rev-parse','HEAD').decode().strip()
    return dict(commit=commit,checkout=str(checkout),operation=op)


def main():
    folder=Path(sys.argv[1]).resolve()
    claim=(folder/'claim.lock').open('a+')
    try:
        fcntl.flock(claim,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        return 0
    if (folder/'receipt.json').exists() or (folder/'started').exists():
        return 0
    (folder/'started').write_text(str(os.getpid()))
    req=json.loads((folder/'request.json').read_text())
    response={k:req[k] for k in ('job','ticket','fingerprint')}
    response['started_at']=time.time()
    try:
        if req['barrier']:
            release=Path(req['barrier'])
            deadline=time.monotonic()+20
            while not release.exists():
                if time.monotonic()>deadline:
                    raise ValueError('barrier timeout')
                time.sleep(0.025)
        response.update(worker(folder,req), status='passed')
    except (ValueError,OSError,subprocess.SubprocessError) as e:
        response.update(status='failed', reason=str(e))
    response['finished_at']=time.time()
    tmp=folder/'receipt.tmp'
    with tmp.open('w') as f:
        json.dump(response,f,sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(folder/'receipt.json')
    return 0 if response['status']=='passed' else 2


if __name__=='__main__':
    raise SystemExit(main())
