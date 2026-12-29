"""Persistent local DAG scheduler for a trusted subprocess backend."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
from contextlib import closing
import sqlite3
import subprocess
import sys
import time
import tempfile
import uuid


def sha(v):
    return hashlib.sha256(json.dumps(v, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def validate(plan, source, base, backend):
    if not isinstance(plan, dict) or set(plan) != {'jobs'} or not 1 <= len(plan['jobs']) <= 64:
        raise ValueError('invalid job catalog')
    jobs = {}
    for j in plan['jobs']:
        if set(j) != {'id','deps','op','patch','paths','contract'}:
            raise ValueError('bad job fields')
        i = j['id']
        if not isinstance(i, str) or not re.fullmatch('[a-z][a-z0-9_-]{0,40}', i) or i in jobs:
            raise ValueError('invalid or duplicate job ID')
        if j['op'] not in ('patch','legacy','acceptance') or not isinstance(j['deps'],list) or len(set(j['deps']))!=len(j['deps']):
            raise ValueError('invalid op or dependencies')
        if not isinstance(j['contract'],str) or not j['contract'] or len(j['contract']) > 512:
            raise ValueError('invalid contract identifier')
        paths=j['paths']
        if not isinstance(paths,list) or len(set(paths))!=len(paths) or any(not isinstance(p,str) or not re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_./-]*\.py',p) or '..' in p.split('/') for p in paths):
            raise ValueError('invalid or duplicate path')
        if j['op']=='patch':
            if len(j['deps'])>1 or not paths or not isinstance(j['patch'], str) or not re.fullmatch('[0-9a-f]{64}',j['patch']):
                raise ValueError('patch job requires bounded scope and at most one parent')
        elif paths or j['patch'] is not None or len(j['deps'])>1:
            raise ValueError('test job is read only and uses at most one parent')
        jobs[i]=j
    ordered={}
    pending=dict(jobs)
    while pending:
        ready=[i for i in sorted(pending) if set(pending[i]['deps']) <= ordered.keys()]
        if not ready:
            raise ValueError('unknown or cyclic dependency')
        for i in ready:
            j=pending.pop(i)
            if any(jobs[d]['op']!='patch' for d in j['deps']):
                raise ValueError('dependencies must yield a Git commit')
            ordered[i]=dict(j, fingerprint=sha([source,base,backend,j,[ordered[d]['fingerprint'] for d in j['deps']]]))
    return ordered


def event(db, kind, i, ticket, **data):
    db.execute('INSERT INTO audit(kind,job,ticket,data) VALUES (?,?,?,?)', (kind,i,ticket,json.dumps(data,sort_keys=True)))


def now():
    return time.time()


def claim_released_without_receipt(directory):
    """Never steal a running claim or reset a previous worker's marker."""
    if not (directory/'started').is_file():
        return False
    try:
        with (directory/'claim.lock').open('r') as claim:
            fcntl.flock(claim,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return not (directory/'receipt.json').is_file()
    except OSError:
        return False


def publish_result(a,source,admitted,jobs,current):
    from .feature_plan import verify_stages
    from .feature_snapshot import publish
    patch_ids=[i for i,j in jobs.items() if j['op']=='patch']
    ids=[i for i,j in jobs.items() if j['deps']==patch_ids[-1:]]
    require_ops={jobs[i]['op'] for i in ids if current[i]['status']=='passed'}
    if require_ops != {'legacy','acceptance'}:
        raise ValueError('publishing requires final-commit functional and upstream regression workers')
    patch_results=[json.loads(current[i]['result']) for i in patch_ids]
    final=patch_results[-1]
    for i in ids:
        if json.loads(current[i]['result'])['commit']!=final['commit']:
            raise ValueError('a test did not run at the final implementation commit')
    with tempfile.TemporaryDirectory(prefix='.publish-',dir=a.publish.resolve().parent) as tempdir:
        t=Path(tempdir); original=t/'original'; latest=t/'latest'
        def call(argv):
            subprocess.run(argv,check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        for target,origin in ((original,source),(latest,Path(final['checkout']))):
            call(['git','clone','-q','--no-local',str(origin),str(target)])
        call(['git','-C',str(original),'fetch','-q','--no-tags',str(latest),'HEAD'])
        result=verify_stages(original,admitted,*(r['commit'] for r in patch_results))
        result.update(final_commit=final['commit'],receipt_status='both_local_workers_match',handoff=admitted['handoff'])
        receipt=t/'verified.json'; receipt.write_text(json.dumps(result))
        flags=[v for scope in a.scope for v in ('--scope',scope)]
        prefix=[sys.executable,'-B','-m','roadmap.organize']
        call(prefix+['sync',str(latest),str(t/'org.db')]+flags)
        native=t/'native'
        call(prefix+['export',str(latest),str(t/'org.db'),str(native),'--module-archives'])
        return publish(native,receipt,a.publish.resolve())


def run(a):
    root=a.state.resolve()
    root.mkdir(parents=True,exist_ok=True)
    source=a.source.resolve(strict=True)
    if any(not re.fullmatch(r'tests(?:/[A-Za-z0-9_.-]+)*',t) or '..' in t.split('/')
           for t in (getattr(a,'legacy_targets',None) or [])):
        raise ValueError('unapproved regression target')
    if root.is_relative_to(source) or source.is_relative_to(root):
        raise ValueError('state and source must be separate')
    base=subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()
    if not re.fullmatch('[0-9a-f]{40}',base):
        raise ValueError('expected full Git revision')
    backend=sha([Path(__file__).with_name('feature_worker.py').read_text(),a.acceptance.read_text(),str(a.python.absolute()),bool(a.guard_writes),getattr(a,'legacy_targets',None),
                  Path(__file__).with_name('runtime_guard.py').read_text() if a.guard_writes else None])
    jobs=validate(json.loads(a.plan.read_text()),str(source),base,backend)
    replay_safe=getattr(a,'retry_replay_safe',None) or []
    if len(set(replay_safe))!=len(replay_safe) or any(i not in jobs or jobs[i]['op'] not in ('acceptance','legacy') for i in replay_safe):
        raise ValueError('replay-safe recovery requires unique read-only test job IDs; patch retries are prohibited')
    for i in replay_safe:
        jobs[i]['fingerprint']=sha([jobs[i]['fingerprint'],'explicit-read-only-replay-v1'])
    admitted=json.loads(a.admitted.read_text())
    if admitted['source_commit']!=base or admitted.get('status')!='admitted_proposal_not_executed':
        raise ValueError('write gates must come from a current admitted plan')
    patch_jobs=[j for j in jobs.values() if j['op']=='patch']
    cards=admitted['cards']
    if len(patch_jobs)!=len(cards) or any(
            sorted(j['paths'])!=c['allow_write'] or j['deps']!=([patch_jobs[k-1]['id']] if c['depends_on'] else [])
            for k,(j,c) in enumerate(zip(patch_jobs,cards,strict=True))):
        raise ValueError('write jobs diverge from the admitted cards')
    roles={j['id']:c['role'] for j,c in zip(patch_jobs,cards,strict=True)}
    backend_env={**os.environ}
    def start(directory):
        with (directory/'worker.log').open('ab') as log:
            subprocess.Popen([sys.executable,'-B','-m','roadmap.feature_worker',str(directory)],
                             stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True,env=backend_env)
    with (root/'scheduler.lock').open('a+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if a.publish and (not a.scope or a.publish.exists() or a.publish.resolve().is_relative_to(source) or not a.publish.resolve().is_relative_to(root.parent)):
            raise ValueError('publish requires scan scopes and a fresh sibling output directory')
        with closing(sqlite3.connect(root/'scheduler.db')) as db, db:
            db.row_factory=sqlite3.Row
            db.executescript("""
            CREATE TABLE IF NOT EXISTS attempts(job TEXT, fingerprint TEXT,ticket TEXT PRIMARY KEY,
                status TEXT, started REAL, result TEXT);
            CREATE TABLE IF NOT EXISTS catalog(job TEXT PRIMARY KEY, fingerprint TEXT, generation INTEGER);
            CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY,kind TEXT,job TEXT,ticket TEXT,data TEXT);
            """)
            old_catalog={r['job']:r for r in db.execute('SELECT * FROM catalog')}
            for i,r in old_catalog.items():
                if i not in jobs or r['fingerprint']!=jobs[i]['fingerprint']:
                    old_fingerprint=sha([r['fingerprint'],r['generation']])
                    prior=db.execute('SELECT status,ticket FROM attempts WHERE job=? AND fingerprint=? ORDER BY rowid DESC LIMIT 1',(i,old_fingerprint)).fetchone()
                    event(db,'inflight_revoked' if prior and prior['status']=='running' else
                          'queued_cancelled' if not prior else 'completed_retired',i,prior['ticket'] if prior else None)
                    if i not in jobs:
                        db.execute('UPDATE catalog SET fingerprint=?,generation=generation+1 WHERE job=?',('',i))
            for i,j in jobs.items():
                old=old_catalog.get(i); f=j['fingerprint']
                generation=1 if not old else old['generation']+(old['fingerprint']!=f)
                db.execute('INSERT OR REPLACE INTO catalog VALUES (?,?,?)',(i,f,generation))
                j['fingerprint']=sha([f,generation])
            db.commit()
            launched=0
            while True:
                active={}; pending=[]; current={}
                for i,j in jobs.items():
                    last=db.execute('SELECT * FROM attempts WHERE job=? AND fingerprint=? ORDER BY rowid DESC LIMIT 1',(i,j['fingerprint'])).fetchone()
                    if last is None:
                        pending.append(i)
                        continue
                    ticket=last['ticket']
                    if last['status']=='retry_abandoned':
                        # Resumable even if the scheduler died after committing the
                        # abandoned lease but before reserving the replacement.
                        pending.append(i)
                        continue
                    if last['status']=='running':
                        result_file=root/ticket/'receipt.json'
                        if result_file.is_file():
                            try:
                                r=json.loads(result_file.read_text())
                                if r.get('fingerprint')!=j['fingerprint'] or r.get('job')!=i or r.get('ticket')!=ticket or r.get('status') not in ('passed','failed'):
                                    raise ValueError('receipt binding mismatch')
                            except (ValueError,OSError,TypeError,AttributeError):
                                r={'status':'failed','reason':'invalid_receipt_binding'}
                            db.execute('UPDATE attempts SET status=?, result=? WHERE ticket=?',(r['status'],json.dumps(r),ticket))
                            event(db,'receipt_'+r['status'],i,ticket,reason=r.get('reason'))
                        elif now()-last['started'] > a.timeout:
                            prior_count=db.execute('SELECT count(*) FROM attempts WHERE job=? AND fingerprint=?',(i,j['fingerprint'])).fetchone()[0]
                            if i in replay_safe and prior_count==1 and claim_released_without_receipt(root/ticket):
                                result={'status':'retry_abandoned','reason':'replay_safe_claim_gone'}
                                db.execute("UPDATE attempts SET status='retry_abandoned', result=? WHERE ticket=?",(json.dumps(result),ticket))
                                event(db,'expired_lease_retry_ready',i,ticket)
                                pending.append(i)
                                continue
                            # A receipt may have atomically appeared after the first
                            # check; repeat the read path rather than timing it out.
                            if result_file.is_file():
                                active[i]=last
                                continue
                            reason='worker_timeout'
                            if i in replay_safe:
                                reason='retry_budget_exhausted' if prior_count>1 else 'worker_loss_unconfirmed'
                            db.execute("UPDATE attempts SET status='failed', result=? WHERE ticket=?",(json.dumps({'status':'failed','reason':reason}),ticket))
                            event(db,'worker_timeout',i,ticket,reason=reason)
                        else:
                            active[i]=last
                            # The worker owns a per-ticket exclusive claim. A restart before
                            # spawn, or before the worker claim, safely re-offers the same ticket.
                            directory=root/ticket
                            if not (directory/'started').exists():
                                retry=directory/'last-offer'
                                prior=retry.stat().st_mtime if retry.exists() else 0
                                if now()-prior > 0.35:
                                    retry.touch()
                                    start(directory)
                                    event(db,'reoffer_unclaimed',i,ticket)

                    current[i]=db.execute('SELECT * FROM attempts WHERE ticket=?',(ticket,)).fetchone()
                db.commit()
                active_tickets={r['ticket'] for r in active.values()}
                # Retired attempts never satisfy current jobs; wait for an old worker only
                # for its bounded lease window so concurrency isn't silently exceeded.
                expired_orphan=0; stale_active=0
                for old in db.execute("SELECT * FROM attempts WHERE status='running'").fetchall():
                    if old['ticket'] in active_tickets:
                        continue
                    if (root/old['ticket']/'receipt.json').is_file() or now()-old['started'] > a.timeout:
                        db.execute("UPDATE attempts SET status='stale' WHERE ticket=?",(old['ticket'],))
                        event(db,'ignored_stale_ticket',old['job'],old['ticket'])
                    else:
                        stale_active+=1
                for old in db.execute("SELECT * FROM attempts WHERE status IN ('retry_abandoned','failed')").fetchall():
                    kind='ignored_stale_retry_ticket'
                    if old['status']=='failed':
                        reason=json.loads(old['result']).get('reason')
                        if reason not in ('worker_timeout','worker_loss_unconfirmed','retry_budget_exhausted'):
                            continue
                        kind='ignored_late_timeout_ticket'
                    if (root/old['ticket']/'receipt.json').is_file() and not db.execute(
                            "SELECT 1 FROM audit WHERE kind=? AND ticket=?",(kind,old['ticket'])).fetchone():
                        event(db,kind,old['job'],old['ticket'])
                db.commit()
                capacity=max(0,a.parallel-len(active)-stale_active)
                ready=[i for i in pending if all(d in current and current[d]['status']=='passed' for d in jobs[i]['deps'])]
                for i in ready[:capacity]:
                    j=jobs[i]; ticket=uuid.uuid4().hex
                    directory=root/ticket
                    directory.mkdir()
                    parent=jobs[i]['deps']
                    dep={'commit':base,'checkout':str(source)} if not parent else json.loads(current[parent[0]]['result'])
                    request=dict(j,job=i,ticket=ticket,base=base,role=roles.get(i),guard_writes=bool(a.guard_writes),dependency_commit=dep['commit'],
                                 dependency_checkout=dep['checkout'],patch_dir=str(a.patches.resolve()),
                                 python=str(a.python.absolute()),acceptance=str(a.acceptance.resolve()),legacy_targets=getattr(a,'legacy_targets',None),
                                 barrier=str(a.barriers.resolve()/i) if a.barriers else None)
                    (directory/'request.json').write_text(json.dumps(request))
                    db.execute("INSERT INTO attempts VALUES (?,?,?,'running',?,NULL)",(i,j['fingerprint'],ticket,now()))
                    event(db,'launch',i,ticket,fingerprint=j['fingerprint'],deps=parent)
                    db.commit()
                    if a.stop_after_reserve:
                        print(json.dumps({'status':'paused_before_spawn','ticket':ticket}))
                        return 75
                    (directory/'last-offer').touch()
                    start(directory)
                    launched+=1
                if ready[:capacity]:
                    if a.stop_after_launch:
                        print(json.dumps({'status':'paused','launched':launched}))
                        return 75
                    continue
                if active or stale_active:
                    time.sleep(0.06)
                    continue
                result={i:dict(current[i]) if i in current else {'status':'blocked_by_dependencies'} for i in jobs}
                status='passed' if all(r['status']=='passed' for r in result.values()) else 'failed_or_blocked'
                export=publish_result(a,source,admitted,jobs,current) if a.publish and status=='passed' else None
                print(json.dumps({'status':status,'launched_this_run':launched,'jobs':result,'export':export},sort_keys=True,indent=2))
                return 0 if status=='passed' else 2


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('plan',type=Path);p.add_argument('state',type=Path)
    p.add_argument('--patches',type=Path,required=True);p.add_argument('--python',type=Path,required=True)
    p.add_argument('--acceptance',type=Path,required=True);p.add_argument('--parallel',type=int,choices=range(1,9),default=2)
    p.add_argument('--timeout',type=int,choices=range(2,601),default=30)
    p.add_argument('--guard-writes',action='store_true');p.add_argument('--legacy-target',dest='legacy_targets',action='append')
    p.add_argument('--publish',type=Path);p.add_argument('--scope',action='append')
    p.add_argument('--admitted',type=Path,required=True);p.add_argument('--barriers',type=Path)
    p.add_argument('--retry-replay-safe',action='append',metavar='JOB',
                   help='one fresh ticket for an explicitly replay-safe test job after the claim has gone; no patch retries')
    p.add_argument('--stop-after-reserve',action='store_true')
    p.add_argument('--stop-after-launch',action='store_true')
    a=p.parse_args()
    try:
        return run(a)
    except (ValueError,TypeError,KeyError,OSError,sqlite3.Error,subprocess.SubprocessError) as e:
        p.exit(2,'scheduler: '+str(e)+'\n')


if __name__=='__main__':
    raise SystemExit(main())
