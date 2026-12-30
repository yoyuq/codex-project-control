"""Adaptive CPC task entry: one brief, scoped candidate or existing full actor pipeline."""
import argparse
import base64
from contextlib import contextmanager,redirect_stdout
import hashlib
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import tempfile

SCHEMA='cpc.task-envelope.v1'
CARD='cpc.task-card.v1'
RESULT='cpc.task-result.v1'
LEVELS={'small':0,'standard':1,'complex':2}
LABEL=re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z')
MAX_RECORD=4_000_000


def need(ok,msg):
    if not ok:raise ValueError(msg)


def wire(val):return json.dumps(val,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def sha(val):return hashlib.sha256(wire(val)).hexdigest()
def rawsha(val):return hashlib.sha256(val).hexdigest()
def plain(s,n=8000):return type(s) is str and bool(s.strip()) and len(s.encode('utf8'))<=n and all(c.isprintable() or c in '\n\r\t' for c in s)


def strict_pairs(pairs):
    val=dict(pairs);need(len(val)==len(pairs),'duplicate JSON key');return val


def read_json(p):
    from .windows_paths import regular_fd
    need(not Path(p).is_symlink(),'task record cannot be a symlink')
    fd=regular_fd(p)
    with os.fdopen(fd,'rb') as f:
        obj=os.fstat(f.fileno());need(stat.S_ISREG(obj.st_mode) and obj.st_nlink==1 and obj.st_size<=MAX_RECORD,
                                    'expected a single bounded regular task record')
        raw=f.read(MAX_RECORD+1)
    need(len(raw)<=MAX_RECORD,'task record exceeds limit')
    def constant(_):raise ValueError('nonfinite JSON constant')
    def numeric(x):
        v=float(x);need(math.isfinite(v),'nonfinite JSON number');return v
    v=json.loads(raw.decode('utf8'),object_pairs_hook=strict_pairs,parse_constant=constant,parse_float=numeric)
    need(type(v) is dict,'task record must be an object');return v


def atomic(p,v):
    data=wire(v)+b'\n';need(len(data)<=MAX_RECORD,'task state exceeds limit')
    fd,name=tempfile.mkstemp(prefix='.task-',dir=p.parent)
    try:
        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(name,p)
    finally:Path(name).unlink(missing_ok=True)


@contextmanager
def locked(root):
    from .windows_paths import reject_reparse
    lock=root/'.task.lock';reject_reparse(lock);need(not lock.is_symlink(),'unsafe task lock')
    with lock.open('a+b') as f:
        if os.name=='nt':
            import msvcrt
            if f.tell()==0:f.write(b'0');f.flush()
            f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            try:yield
            finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            try:yield
            finally:fcntl.flock(f,fcntl.LOCK_UN)


def save(root,s):atomic(root/'task.json',s)
def load(root):
    need(not (root/'task.json').is_symlink(),'unsafe task state')
    s=read_json(root/'task.json');need(s.get('schema')==SCHEMA,'not an adaptive task state');return s


def exact_checkout(repo,pin=None,tree=None):
    from .requirement_intake import local_git,HEX
    raw=local_git(repo,'rev-parse','--show-toplevel','HEAD^{commit}','HEAD^{tree}').rstrip(b'\n')
    root,head,t=raw.rsplit(b'\n',2);real=Path(root.decode('utf8').rstrip('\r'))
    head,t=head.decode('ascii').strip(),t.decode('ascii').strip()
    need(real.samefile(repo) and HEX.fullmatch(head) and HEX.fullmatch(t),'exact Git root and object identities required')
    need(pin is None or (head,t)==(pin,tree),'original frozen checkout drifted')
    need(not local_git(repo,'status','--porcelain','--untracked-files=all'),'adaptive task requires clean disposable Git checkout; do not modify original')
    return head,t


def checked_scope(write,read):
    from .organize import safe
    from .windows_paths import no_aliases
    need(no_aliases(write+read) and len(write)+len(read)<=64 and len(write)==len(set(write)) and len(read)==len(set(read))
         and not set(write)&set(read) and all(type(x) is str and len(x)<=220 and safe(x) for x in write+read),
         'unsafe, protected, duplicate or oversized literal scope')
    return sorted(write),sorted(read)


def oracle_read(a):
    if a.oracle is None:
        need(not a.oracle_kind and not a.check,'oracle requires a file, runtime and check IDs together');return None
    need(a.oracle_kind in ('python','javascript') and 0<len(a.check)<=80 and len(a.check)==len(set(a.check))
         and all(LABEL.fullmatch(x) for x in a.check),'explicit runtime and unique expected oracle check IDs required')
    from .windows_paths import regular_fd, reject_reparse
    reject_reparse(a.oracle)
    path=Path(a.oracle).resolve(strict=True);need(path.is_file(),'expected independent local oracle file')
    with os.fdopen(regular_fd(path),'rb') as f:
        info=os.fstat(f.fileno());need(stat.S_ISREG(info.st_mode) and info.st_nlink==1,'expected ordinary single-link oracle file')
        data=f.read(32769)
    need(0<len(data)<=32768,'oracle size exceeds cap')
    from .implementation_handoff import DENIED_TEXT
    text=data.decode('utf8');need('\0' not in text and not DENIED_TEXT.search(text),'possible protected material in oracle')
    return dict(capability='oracle.'+a.oracle_kind,sha256=rawsha(data),checks=a.check,value_b64=base64.b64encode(data).decode())


def route(s,root,floor=0,*,diagnostics=None):
    def check(ok, code, message):
        if diagnostics is None:
            need(ok, message)
        elif not ok:
            diagnostics.append(dict(code=code, detail=message))
    from .change_set import check_pair, test_metadata
    from .task_capabilities import CATALOG,SUFFIX,RISK,scope_blob,capability_check,scoped_analysis
    write=s['write'];read=s['read'];req=s['request'];repo=Path(req['repo']);reasons=[];level=floor
    test=req.get('regression_test')
    policy=req.get('scope')
    if policy:
        need(sorted(write)==policy['paths'] and bool(test)==policy['write_test'],'request scope drift')
        need(all(p in write and p.endswith(('.md','.txt')) for p in policy['documents']),'invalid document scope')
        level=max(level,1)
    if test:
        check_pair([p for p in write if not policy or p not in policy['documents']],test)
    if req['force_complex']:level=2;reasons.append('explicit_complex')
    if RISK.search(req['brief']) or any(RISK.search(PurePosixPath(x).stem.replace('_',' ').replace('-',' ')) for x in write):
        level=2;reasons.append('sensitive_risk_floor')
    if not write:level=2;reasons.append('unknown_write_scope')
    if not req['oracle']:level=2;reasons.append('no_presealed_business_oracle')
    if len(write)>4 or len(write)+len(read)>8 or (not test and not policy and len({str(PurePosixPath(x).parent) for x in write})>1):
        level=2;reasons.append('cross_module_or_wide_scope')
    elif len(write)>1:level=max(level,1);reasons.append('multiple_local_write_paths')
    if len(read)>3:level=max(level,1);reasons.append('larger_local_context')
    selected=[]
    if level<2:
        for x in write:
            cap=SUFFIX.get(PurePosixPath(x).suffix.lower());need(cap,'missing candidate capability for scoped write format')
            if cap not in selected:selected.append(cap)
        selected.append(req['oracle']['capability'])
        # Only exact scoped files; no whole-tree intake or project state DB.
        metadata={};count=0
        for path in write+read:
            reader=test_metadata if path==test else scope_blob
            row,n=reader(repo,req['commit'],path,s['cache']);metadata[path]=row;count+=n
        s['metrics']['source_blob_reads']+=count
        s['metadata']=metadata
        signals=scoped_analysis({p:m for p,m in metadata.items() if m['blob'] is not None},s['cache'])
        if signals:level=2;reasons.extend(signals)
        if sum(row['size'] for row in metadata.values())>200_000:
            level=2;reasons.append('scoped_context_budget_exceeded')
    if level==2:
        need(not test,'paired tests require local scope; full production-only plans cannot cover the test')
        # Existing full workflow has production Python-only admission. Do not
        # claim unsupported non-Python complex execution or silently bypass it.
        check(all(PurePosixPath(x).suffix=='.py' for x in write), 'unsupported_complex_language',
             'complex workflow for this write language is unavailable; no weaker fallback')
        selected=['project.python','candidate.python.ast']
        if req['oracle']:selected.append(req['oracle']['capability'])
    check(all(key in CATALOG for key in req['required']), 'unsupported_capability', 'requested capability not installed in the trusted catalog')
    check((set(req['required']) & CATALOG.keys())<=set(selected),'unsupported_capability','required capability not supported by selected execution route; no fallback')
    availability=[]
    for key in selected:
        try:
            info=capability_check(key,repo,root)
        except (ValueError,OSError) as exc:
            if diagnostics is None:raise
            diagnostics.append(dict(code='capability_unavailable',capability=key,detail=str(exc)))
        else:
            availability.append(info)
            if diagnostics is not None and info.get('preparation_only'):
                diagnostics.append(dict(code='verification_guard_unavailable',capability=key))
    mode=next(k for k,v in LEVELS.items() if v==level)
    return dict(mode=mode,reasons=reasons or ['bounded_exact_local_scope'],capabilities=selected,
                scope_confidence='operator_declared_and_git_bound_not_whole_repo_proof',
                grants_platform_approval=False,native_dispatch=False,
                **({'verification_guard_unavailable':True} if any(x.get('preparation_only') for x in availability) else {}))


def issue(s):
    req=s['request'];mode=s['route']['mode']
    if mode=='complex':s['phase']='full_pending';s['card']=None;return
    context=[]
    for path in s['write']+s['read']:
        row=s['metadata'][path]
        content=None if row['blob'] is None else s['cache'][row['blob']]
        context.append(row | dict(content_b64=content))
    body=dict(schema=CARD,task_id=req['task_id'],epoch=s['epoch'],mode=mode,worker=req['worker'],
              brief=req['brief'],commit=req['commit'],tree=req['tree'],write_paths=s['write'],read_paths=s['read'],
              capabilities=s['route']['capabilities'],oracle=dict(sha256=req['oracle']['sha256'],checks=req['oracle']['checks']),
              context=context,
              previous=[{k:v for k,v in entry.items() if k!='card'} for entry in s['history']],
              candidate_only=True,approval_authorized=False)
    if 'spec' in req:body['request_spec']=req['spec']
    s['card']=body|dict(card_id=sha(body));s['phase']='awaiting_implementation';s['host_seq']=0
    s['metrics']['cards_issued']+=1;s['metrics']['context_wire_bytes']+=len(wire(body))


def full_begin(root,s):
    from . import autonomy_start
    req=s['request'];inner=root/'full'
    exact_checkout(Path(req['repo']),req['commit'],req['tree'])
    need(not inner.exists(),'full lane already exists; inspect its exact persisted task before resuming')
    ctx=dict(task_id=req['task_id'],epoch=s['epoch'],approved_paths=s['write'] or None,
             prior_evidence=[{k:v for k,v in h.items() if k!='card'} for h in s['history']])
    if 'spec' in req:ctx['request_spec']=req['spec']
    if req['oracle']:ctx['oracle']={k:v for k,v in req['oracle'].items() if k!='value_b64'}
    # The ledger is persisted before creating the full lane; failed partial
    # startup is explicit and never silently restarts a new epoch.
    with redirect_stdout(io.StringIO()):rc=autonomy_start.main(['--repo',req['repo'],'--state',str(inner),'--brief',req['brief']],task_context=ctx)
    need(rc==0,'full lane creation failed');s['phase']='full_workflow';save(root,s)


def full_view(root,s,*,with_host=False):
    from contextlib import closing
    db=root/'full/autonomy.sqlite';need(db.is_file() and not db.is_symlink(),'full lane not established; inspect incomplete startup')
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as conn:
        conn.execute('BEGIN')
        raw=conn.execute('SELECT body FROM pipeline WHERE id=1').fetchone();need(raw,'incomplete full lane')
        p=json.loads(raw[0]);r=s['request'];ctx=p['base'].get('adaptive_task',{})
        meta=conn.execute('SELECT revision FROM meta WHERE id=1').fetchone()
        need((ctx.get('task_id'),ctx.get('epoch'),p['base']['source_tree'],p['base']['repo'])==(r['task_id'],s['epoch'],r['tree'],r['repo'])
             and meta==(r['commit'],),'foreign full lane')
        current=conn.execute('SELECT record,status FROM jobs WHERE job=?',(p.get('job'),)).fetchone()
        card=json.loads(current[0]) if current and current[1]=='pending' else None
        count=conn.execute('SELECT count(*) FROM jobs').fetchone()[0]
        if with_host:
            from .autonomy_host import card_view, decisions, checkout_matches
            host = card_view(conn,root/'full','',0)
            if not checkout_matches(r['repo'],r['commit'],r['tree']):
                host['checkout_drift']=True
            return p,card,count,decisions(conn,[host])[0]
    return p,card,count


def view(root,s):
    req=s['request'];v=dict(schema=SCHEMA,task_id=req['task_id'],epoch=s['epoch'],mode=s['route']['mode'],phase=s['phase'],
        route=s['route'],commit=req['commit'],tree=req['tree'],approved_write_paths=s['write'],approved_read_paths=s['read'],
        metrics=s['metrics'],candidate=s.get('candidate'),verification=s.get('verification'),review=s.get('review'),
        upgrade=s.get('upgrade'),native_dispatch=False,automatic_apply=False,approval_authorized=False)
    if 'spec' in req:
        from .acceptance import summary
        v.update(request_spec=req['spec'],evidence=summary(s))
    if s['card']:v.update(card_id=s['card']['card_id'],host_seq=s['host_seq'])
    if s.get('verification_attempt'):v['verification_attempt']=s['verification_attempt']
    if s.get('snapshot'):v['snapshot']=s['snapshot']
    if s.get('patch'):v['patch']=s['patch']
    from .coordinator import describe
    host=None
    if s['route']['mode']=='complex' and (root/'full/autonomy.sqlite').is_file():
        p,card,n,host=full_view(root,s,with_host=True)
        v.update({k:p[k] for k in ('reason','planner_block','planner_rejections') if k in p})
        v.update(phase=p['phase'],full_state=str(root/'full'),full_jobs=n,
             current_job=card['job_id'] if card else None,candidate_commit=p.get('candidate_commit'),candidate_tree=p.get('candidate_tree'),acceptance=p.get('acceptance'))
    v.update(describe(v,host,oracle_required=bool(req.get('oracle'))))
    return v


def start(a, *, spec=None, preview=None):
    need(plain(a.brief),'invalid task brief')
    if a.kind=='read':
        need(not any((a.repo,a.state,a.write,a.read,a.oracle,a.oracle_kind,a.check,a.require,a.force_complex,getattr(a,'regression_test',None))),
             'pure read routing does not open Git, create state or admit writes; scoped engineering changes use kind change')
        return dict(schema=SCHEMA,mode='direct_read',phase='host_read_only',brief=a.brief,required_capabilities=[],
                    native_dispatch=False,project_state_created=False,approval_authorized=False,automatic_apply=False)
    need(a.repo and a.state and a.accept_local_supervisor and LABEL.fullmatch(a.worker),
         'change task needs disposable repo, separate state, named worker and explicit trusted local supervisor')
    from .windows_paths import reject_reparse
    reject_reparse(a.repo);reject_reparse(a.state)
    repo=Path(a.repo).resolve(strict=True);root=Path(a.state).resolve()
    need(not repo.is_relative_to(root) and not root.is_relative_to(repo),'task state overlaps source')
    pin,tree=exact_checkout(repo)
    test=getattr(a,'regression_test',None)
    write,read=checked_scope(a.write+([test] if test else []),a.read)
    oracle=oracle_read(a)
    req=dict(repo=str(repo),commit=pin,tree=tree,brief=a.brief,initial_write=write,initial_read=read,worker=a.worker,
             oracle=oracle,required=sorted(set(a.require)),force_complex=a.force_complex)
    if test:req['regression_test']=test
    if getattr(a,'scope',None):req['scope']=a.scope
    if spec is not None:
        need((pin,tree)==(preview['commit'],preview['tree']), 'checkout changed after preflight')
        req['spec']=spec
    root.mkdir(mode=0o700,exist_ok=True)
    with locked(root):
        if (root/'task.json').exists():
            s=load(root);old={k:v for k,v in s['request'].items() if k!='task_id'}
            need(old==req,'task state belongs to another immutable request; do not reuse it')
            return view(root,s)|dict(duplicate=True)
        need({p.name for p in root.iterdir()}=={'.task.lock'},'task state is not a fresh directory')
        req['task_id']=sha([req,secrets.token_hex(16)])
        s=dict(schema=SCHEMA,request=req,epoch=1,write=write,read=read,cache={},metadata={},history=[],card=None,
               metrics=dict(source_blob_reads=0,cards_issued=0,context_wire_bytes=0))
        s['route']=route(s,root);issue(s);save(root,s)
        if s['route']['mode']=='complex':full_begin(root,s)
        return view(root,s)|dict(duplicate=False)


def current_card(root,s):
    if s['route']['mode']=='complex':
        _,card,_=full_view(root,s);need(card,'no current full actor card');return card
    need(s['card'] and s['phase'] in ('awaiting_implementation','approval_wait'),'no current scoped implementation card')
    return s['card']


def mark_upgrade(s,reason,floor):
    s['phase']='needs_upgrade';s['upgrade']=dict(reason=reason,minimum_level=floor)


def submit(root,s,a):
    need(a.accept_local_supervisor,'trusted local supervisor must observe the worker result')
    r=read_json(a.receipt);card=current_card(root,s);req=s['request'];repo=Path(req['repo'])
    if s['route']['mode']=='complex':
        from .autonomy_outbox import RESULT as ACTOR_RESULT,Outbox
        need(r.get('schema')==ACTOR_RESULT and set(r)=={'schema','job_id','role','revision','epoch','result'} and type(r['epoch']) is int and
             all(r[k]==card[k] for k in ('job_id','role','revision','epoch')),'result does not bind current full actor')
        need(LABEL.fullmatch(a.observed_worker or ''),'actual observed full actor label required')
        out=Outbox(root/'full')
        try:
            with out.transaction():
                active=out.conn.execute('SELECT status FROM jobs WHERE job=?',(card['job_id'],)).fetchone()
                need(active==('pending',),'full actor moved or completed')
                dest=out.path(card['role'],'out',card['job_id']);data=wire(r)+b'\n'
                if dest.exists():need(out.bytes_at(dest)==data,'different result already present')
                else:
                    fd,name=tempfile.mkstemp(prefix='.receipt-',dir=dest.parent)
                    try:
                        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
                        os.link(name,dest)
                    finally:Path(name).unlink(missing_ok=True)
        finally:out.conn.close()
        return view(root,s)|dict(receipt_staged=True)
    exact_checkout(repo,req['commit'],req['tree'])
    need(s['phase']=='awaiting_implementation','approval wait or inactive implementation cannot consume a receipt')
    base={'schema','task_id','epoch','card_id','worker','decision'}
    need(type(r.get('epoch')) is int and all(r.get(k)==card[k] for k in ('task_id','epoch','card_id','worker')) and r.get('schema')==RESULT
         and a.observed_worker==req['worker'],'worker result not bound to current scoped card or actual observed worker')
    if r.get('decision')=='needs_scope':
        need(set(r)==base|{'paths','reason'} and plain(r['reason'],500) and isinstance(r['paths'],list),'invalid scope escalation')
        checked_scope(r['paths'],[])
        mark_upgrade(s,'worker requested new scope; explicit supervisor review required',min(2,LEVELS[s['route']['mode']]+1))
        s['upgrade']['requested_paths']=r['paths'];s['upgrade']['receipt_sha256']=sha(r);save(root,s);return view(root,s)
    if r.get('decision')=='approval_wait':
        need(set(r)==base|{'reason'} and plain(r['reason'],500),'invalid observed approval wait')
        s['phase']='approval_wait';s['host_seq']+=1;s['wait_receipt']=sha(r)
        s.setdefault('host_observations',[]).append(dict(epoch=s['epoch'],seq=s['host_seq'],state='approval_wait',card_id=card['card_id'],receipt_sha256=sha(r)))
        save(root,s);return view(root,s)
    need(r.get('decision')=='candidate' and set(r)==base|{'files'} and type(r['files']) is list and 0<len(r['files'])<=len(s['write']),
         'invalid scoped candidate result shape')
    from .task_capabilities import SUFFIX,decode_blob,validate_change
    from .portable_exchange import write_candidate_objects
    test=req.get('regression_test')
    if test:
        from .change_set import check_pair, test_metadata, validate_test
        source=check_pair([p for p in s['write'] if p not in req.get('scope',{}).get('documents',{})],test)
        current,_=test_metadata(repo,req['commit'],test,s['cache'])
        need(current==s['metadata'][test],'test path drifted')
        need(len(r['files'])==len(s['write']),'both source and regression test changes are required')
    if req.get('scope'):
        need(sorted(s['write'])==req['scope']['paths'] and len(r['files'])==len(s['write']),
             'all required artifacts must be present')
    files=[];proofs=[];seen=set();total=0
    for item in r['files']:
        need(type(item) is dict and set(item)=={'path','content_b64'} and type(item['path']) is str and item['path'] in s['write']
             and item['path'] not in seen and type(item['content_b64']) is str,'candidate outside exact approved scope')
        p=item['path'];seen.add(p);data=base64.b64decode(item['content_b64'],validate=True);total+=len(data)
        need(total<=200_000 and base64.b64encode(data).decode()==item['content_b64'],'candidate exceeds cap or noncanonical encoding')
        old=s['metadata'][p]
        before=b'' if p==test and old['blob'] is None else decode_blob(s['cache'],old)
        proof=validate_change(SUFFIX[PurePosixPath(p).suffix.lower()],p,before,data,repo,root)
        if p in req.get('scope',{}).get('documents',{}):
            from .obligations import document
            need(data==document(req['scope']['intent'],p,before),'unexpected documentation edit')
        if p==test:validate_test(source,before,data,proof,s['metadata'],s['cache'])
        files.append((old,data));proofs.append(proof)
    signals=[v for p in proofs for v in p['signals']]
    if signals:
        mark_upgrade(s,'candidate changed interface/import/effect boundary',2);s['upgrade']['signals']=sorted(set(signals));s['upgrade']['receipt_sha256']=sha(r);save(root,s);return view(root,s)
    c=write_candidate_objects(repo,root,req['commit'],req['tree'],files)
    s['candidate']=c|dict(receipt_sha256=sha(r),capability_evidence=proofs,card_id=card['card_id'])
    s['candidate_contents']={p['path']:base64.b64encode(data).decode() for p,data in files}
    s['phase']='awaiting_review' if s['route']['mode']=='standard' else 'awaiting_verification';save(root,s);return view(root,s)


def review(root,s,a):
    need(a.accept_local_supervisor and s['phase']=='awaiting_review' and LABEL.fullmatch(a.reviewer or '') and
         a.reviewer!=s['request']['worker'] and plain(a.reason,1000),'distinct supervisor-observed reviewer required')
    c=s['candidate'];need((a.commit,a.tree)==(c['commit'],c['tree']),'review not bound to candidate')
    s['review']=dict(reviewer=a.reviewer,commit=a.commit,tree=a.tree,decision=a.decision,reason=a.reason)
    if a.decision=='accept':s['phase']='awaiting_verification'
    else:mark_upgrade(s,'independent local review blocked candidate',2)
    save(root,s);return view(root,s)


def verify_full(root,s,a):
    need(a.accept_local_supervisor and s['request']['oracle'],'full oracle requires presealed local oracle and trusted supervisor')
    req=s['request'];repo=Path(req['repo']);exact_checkout(repo,req['commit'],req['tree'])
    p,card,_=full_view(root,s);need(card and p['phase']=='examiner','only exact current full examiner candidate can run its presealed oracle')
    from .autonomy_outbox import Outbox
    from .task_capabilities import oracle_runner,scope_blob,decode_blob
    from .implementation_handoff import gitstr
    out=Outbox(root/'full');oracle=req['oracle'];odata=base64.b64decode(oracle['value_b64'],validate=True)
    need(rawsha(odata)==oracle['sha256'],'oracle evidence drifted')
    commit,tree=p['candidate_commit'],p['candidate_tree'];need(gitstr(repo,'rev-parse',commit+'^{tree}')==tree,'full candidate tree drifted')
    try:
        # The inner lock spans the actual verifier to prevent interruption or
        # direct legacy tick consuming a stale examiner result during execution.
        with out.transaction():
            from .autonomy_host import awaiting_approval
            need(not awaiting_approval(out.conn,card['job_id']),'original platform approval wait must be resolved first')
            current=json.loads(out.conn.execute('SELECT body FROM pipeline WHERE id=1').fetchone()[0])
            need(current['phase']=='examiner' and current['job']==card['job_id'] and current['candidate_commit']==commit,
                 'full examiner changed before verification')
            out.conn.execute('CREATE TABLE IF NOT EXISTS adaptive_oracle(job TEXT PRIMARY KEY, body BLOB NOT NULL)')
            prior=out.conn.execute('SELECT body FROM adaptive_oracle WHERE job=?',(card['job_id'],)).fetchone()
            if prior:
                s['verification']=json.loads(prior[0])
                if s.get('verification_attempt'):s['verification_attempt']['status']='sealed_reconciled'
                save(root,s);return view(root,s)
            paths=sorted(set(card['payload']['scoped_paths'])|set(s['read'])|set(s['write']))
            need(paths and len(paths)<=64,'full oracle projection needs exact bounded paths')
            projection={};cache=s['cache']
            for path in paths:
                meta,n=scope_blob(repo,commit,path,cache);s['metrics']['source_blob_reads']+=n;projection[path]=decode_blob(cache,meta)
            need(sum(map(len,projection.values()))<=1_000_000,'full oracle projection exceeds cap; use independently reviewed external examiner')
            need(not s.get('verification_attempt') or s['verification_attempt']['status']!='running',
                 'previous verifier has uncertain termination; reconcile observed attempt before retry')
            s['verification_attempt']=dict(id=sha([card['job_id'],tree,secrets.token_hex(16)]),job=card['job_id'],commit=commit,tree=tree,status='running');save(root,s)
            try:result=oracle_runner(oracle['capability'],repo,root,projection,odata,oracle['checks'])
            except (OSError,ValueError,subprocess.SubprocessError) as exc:result=dict(capability=oracle['capability'],passed=False,reason='guard_unavailable',detail=str(exc)[:300],checks=[])
            result|=dict(job_id=card['job_id'],commit=commit,tree=tree,oracle_sha256=oracle['sha256'])
            s['verification']=result;s['verification_attempt']['status']='finished'
            if result['reason']!='guard_unavailable':out.conn.execute('INSERT INTO adaptive_oracle VALUES(?,?)',(card['job_id'],wire(result)))
        save(root,s);return view(root,s)
    finally:out.conn.close()


def verify(root,s,a):
    if s['route']['mode']=='complex':return verify_full(root,s,a)
    retry_guard=(s['phase']=='blocked_capability' and s.get('verification',{}).get('reason')=='guard_unavailable')
    need(a.accept_local_supervisor and (s['phase']=='awaiting_verification' or retry_guard),
         'only current scoped candidate may be verified; guard recheck must be explicit')
    req=s['request'];repo=Path(req['repo']);c=s['candidate'];exact_checkout(repo,req['commit'],req['tree'])
    from .implementation_handoff import gitstr
    from .requirement_intake import local_git
    from .task_capabilities import decode_blob,oracle_runner
    need(gitstr(repo,'rev-parse',c['commit']+'^{tree}')==c['tree'] and
         gitstr(repo,'rev-parse',c['commit']+'^')==req['commit'],'candidate lineage/tree drifted')
    changed=local_git(repo,'diff-tree','-r','--no-commit-id','--no-renames','--name-only','-z',req['commit'],c['commit'])
    need(sorted(v.decode('ascii') for v in changed.split(b'\0') if v)==c['changed_paths'],'candidate diff drifted')
    projection={}
    for p,meta in s['metadata'].items():
        if p in s['candidate_contents']:
            raw=base64.b64decode(s['candidate_contents'][p],validate=True)
            need(local_git(repo,'show',c['commit']+':'+p)==raw,'candidate projected bytes differ from Git')
        else:raw=decode_blob(s['cache'],meta)
        projection[p]=raw
    oracle=req['oracle'];odata=base64.b64decode(oracle['value_b64'],validate=True);need(rawsha(odata)==oracle['sha256'],'oracle evidence drifted')
    s['verification_attempt']=dict(id=sha([c['card_id'],c['tree'],secrets.token_hex(16)]),commit=c['commit'],tree=c['tree'],status='running')
    s['phase']='verifying';save(root,s)
    try:result=oracle_runner(oracle['capability'],repo,root,projection,odata,oracle['checks'])
    except (OSError,ValueError,subprocess.SubprocessError) as exc:result=dict(capability=oracle['capability'],passed=False,reason='guard_unavailable',detail=str(exc)[:300],checks=[])
    s['verification']=result|dict(commit=c['commit'],tree=c['tree'],oracle_sha256=oracle['sha256'])
    s['verification_attempt']['status']='finished'
    if result['passed']:s['phase']='verified_candidate'
    elif result['reason']=='guard_unavailable':s['phase']='blocked_capability'
    else:mark_upgrade(s,'real business oracle or projection did not pass',min(2, LEVELS[s['route']['mode']]+1))
    save(root,s);return view(root,s)


def upgrade(root,s,a):
    need(a.accept_local_supervisor and s['phase']=='needs_upgrade' and plain(a.reason,1000),'only explicit reviewed escalation of the current failed/scope card may continue')
    req=s['request'];exact_checkout(Path(req['repo']),req['commit'],req['tree'])
    w,r=checked_scope(sorted(set(s['write']+a.write)), sorted(set(s['read']+a.read)-set(s['write']+a.write)))
    level=s['upgrade']['minimum_level'];s['history'].append(dict(epoch=s['epoch'],mode=s['route']['mode'],card_id=s['card']['card_id'],
                  previous_candidate=s.get('candidate'),previous_verification=s.get('verification'),previous_review=s.get('review'),
                  reason=s['upgrade'],supervisor_observation=a.reason))
    s['epoch']+=1;s['write']=w;s['read']=r;s['card']=None
    for k in ('candidate','candidate_contents','verification','verification_attempt','review','upgrade','wait_receipt'):s.pop(k,None)
    s['route']=route(s,root,level);issue(s);save(root,s)
    if s['route']['mode']=='complex':full_begin(root,s)
    return view(root,s)


def observe(root,s,a):
    need(a.accept_local_supervisor and s['route']['mode']!='complex' and s['card'] and a.card_id==s['card']['card_id']
         and a.observed_worker==s['request']['worker'] and type(a.expected_seq) is int and a.expected_seq==s['host_seq']
         and plain(a.note,256),'exact original host observation or current sequence required')
    if a.observed_state=='approval_wait':need(s['phase']=='awaiting_implementation','only current running card can enter approval wait');s['phase']='approval_wait'
    else:need(s['phase']=='approval_wait','only original observed approval wait can resume');s['phase']='awaiting_implementation'
    s['host_seq']+=1
    s.setdefault('host_observations',[]).append(dict(epoch=s['epoch'],seq=s['host_seq'],state=a.observed_state,note=a.note,card_id=a.card_id))
    save(root,s);return view(root,s)


def recover(root,s,a):
    attempt=s.get('verification_attempt')
    need(a.accept_local_supervisor and attempt and attempt['status']=='running' and attempt['id']==a.attempt_id
         and plain(a.note,256),'exact uncertain verification attempt and actual termination observation required')
    if s['route']['mode']!='complex':
        need(s['phase']=='verifying' and s['candidate']['tree']==attempt['tree'],'scoped verifier candidate changed')
        s['phase']='awaiting_verification'
    else:
        p,c,_=full_view(root,s);need(c and p['phase']=='examiner' and c['job_id']==attempt['job'] and p['candidate_tree']==attempt['tree'],
                                  'full examiner changed; never retry stale verification')
    attempt['status']='reconciled';attempt['observation']=a.note
    s.setdefault('verification_recoveries',[]).append(dict(attempt))
    save(root,s);return view(root,s)


def seal_full_snapshot(root,s):
    p,_,_=full_view(root,s)
    if p['phase']!='accepted':return
    if s.get('snapshot'):
        root_path=Path(s['snapshot']);manifest=root_path/'manifest.json'
        need(root_path.parent==root/'full' and rawsha(manifest.read_bytes())==s['snapshot_manifest_sha256'],
             'existing accepted snapshot manifest drifted')
        record=read_json(manifest)
        need(record['commit']==p['candidate_commit'] and record['tree']==p['candidate_tree'] and
             set(x.name for x in root_path.iterdir())==set(record['files'])|{'manifest.json'} and
             all(not (root_path/name).is_symlink() and rawsha((root_path/name).read_bytes())==digest
                 for name,digest in record['files'].items()),'accepted snapshot contents drifted')
        return
    from .autonomy_artifacts import publish
    from .autonomy_outbox import Outbox
    out=Outbox(root/'full')
    try:
        with out.transaction():
            fresh=json.loads(out.conn.execute('SELECT body FROM pipeline WHERE id=1').fetchone()[0])
            need(fresh==p,'full candidate changed during archive request')
            archive=publish(out,p)
    finally:out.conn.close()
    s['snapshot']=archive;s['snapshot_manifest_sha256']=rawsha((Path(archive)/'manifest.json').read_bytes());save(root,s)


def result_wire(a):
    card=read_json(a.card)
    need(card.get('schema')==CARD and sha({k:v for k,v in card.items() if k!='card_id'})==card.get('card_id'),'invalid scoped task card')
    files=[];seen=set()
    for spec in a.file:
        path,sep,source=spec.partition('=')
        need(sep and path in card['write_paths'] and path not in seen,'result file must be an exact unique card write path')
        seen.add(path);p=Path(source);need(p.is_file() and not p.is_symlink(),'candidate source must be an ordinary local file')
        from .windows_paths import regular_fd
        fd=regular_fd(p)
        with os.fdopen(fd,'rb') as f:
            obj=os.fstat(f.fileno());need(stat.S_ISREG(obj.st_mode) and obj.st_nlink==1,'candidate input must be one ordinary local file')
            data=f.read(96001)
        need(len(data)<=96000,'candidate file exceeds cap');files.append(dict(path=path,content_b64=base64.b64encode(data).decode()))
    need(files,'provide at least one candidate file')
    return dict(schema=RESULT,**{k:card[k] for k in ('task_id','epoch','card_id','worker')},decision='candidate',files=files)


def advance_full(root, s):
    from .autonomy_tick import advance
    need(s['route']['mode']=='complex','scoped task uses submit/review/verify; run advances one existing full actor step')
    full_view(root,s)
    advance(root/'full')
    seal_full_snapshot(root,s)
    return view(root,s)


def add_request_arguments(a,op,*,coordinated=False):
    a.add_argument('--brief',required=True)
    a.add_argument('--repo',required=op=='preflight')
    for x in ('oracle','oracle-kind'):a.add_argument('--'+x)
    for x in ('write','read','check','require'):a.add_argument('--'+x,action='append',default=[])
    a.add_argument('--force-complex',action='store_true')
    if coordinated or op=='preflight':
        a.add_argument('--regression-test',help='pair one source with tests/test_<module>.py')
    if op=='start':
        a.add_argument('--kind',choices=('read','change'),required=not coordinated)
        a.add_argument('--state')
        a.add_argument('--worker',default='current-host')
        a.add_argument('--accept-local-supervisor',action='store_true')


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='op',required=True)
    c=sub.add_parser('capabilities')
    rr=sub.add_parser('result');rr.add_argument('--card',required=True);rr.add_argument('--file',action='append',required=True)
    for op in ('start','preflight'):
        a=sub.add_parser(op)
        add_request_arguments(a,op)
    for op in ('status','card','submit','review','verify','upgrade','observe','recover','run'):
        q=sub.add_parser(op);q.add_argument('--state',required=True)
        if op in ('submit','review','verify','upgrade','observe','recover'):q.add_argument('--accept-local-supervisor',action='store_true')
        if op=='submit':q.add_argument('--receipt',required=True);q.add_argument('--observed-worker',required=True)
        if op=='review':
            for x in ('reviewer','commit','tree','reason'):q.add_argument('--'+x,required=True)
            q.add_argument('--decision',choices=('accept','block'),required=True)
        if op=='upgrade':
            q.add_argument('--reason',required=True)
            for x in ('write','read'):q.add_argument('--'+x,action='append',default=[])
        if op=='observe':
            for x in ('card-id','observed-worker','note'):q.add_argument('--'+x,required=True)
            q.add_argument('--observed-state',choices=('approval_wait','running'),required=True)
            q.add_argument('--expected-seq',type=int,required=True)
        if op=='recover':
            q.add_argument('--attempt-id',required=True);q.add_argument('--note',required=True)
    a=p.parse_args(argv)
    try:
        if a.op=='capabilities':
            from .task_capabilities import CATALOG
            value=dict(schema='cpc.task-capability-catalog.v1',capabilities=CATALOG,probed=False,external_plugin_loading=False,native_dispatch=False)
        elif a.op=='preflight':
            from .coordinator import preflight
            value=preflight(a)
        elif a.op=='start':value=start(a)
        elif a.op=='result':value=result_wire(a)
        else:
            from .windows_paths import reject_reparse
            reject_reparse(a.state)
            root=Path(a.state).resolve(strict=True)
            if a.op in ('status','card'):
                s=load(root);value=view(root,s) if a.op=='status' else current_card(root,s)
            else:
                need(not (root.parent.parent.parent/'managed.json').exists(),'managed child requires project run')
                with locked(root):
                    s=load(root)
                    if a.op=='run':
                        value=advance_full(root,s)
                    else:value={'submit':submit,'review':review,'verify':verify,'upgrade':upgrade,'observe':observe,'recover':recover}[a.op](root,s,a)
        print(json.dumps(value,ensure_ascii=False,sort_keys=True))
        if a.op=='verify' and value.get('verification') and not value['verification']['passed']:
            return 69 if value['verification'].get('reason')=='guard_unavailable' else 1
        return 0
    except (OSError,ValueError,TypeError,KeyError,SyntaxError,sqlite3.Error,subprocess.SubprocessError) as exc:
        p.exit(2,f'CPC adaptive task rejected: {exc}\n')
