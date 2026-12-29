"""Trusted host/session coordination metadata, never an actor receipt or authority."""
import argparse
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import subprocess

from .autonomy_outbox import JOB, Outbox
from .implementation_handoff import gitstr
from .requirement_intake import encoded, sha
from .semantic_plan import need

SCHEMA = 'cpc.autonomy-host.v1'
ACTIVE = {'planner': 'planner', 'reviewer': 'reviewer', 'implementer': 'implementer',
          'examiner': 'examiner', 'oracle_review': 'reviewer'}
TOKEN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z')
SESSION = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}\Z')
STATES = ('running', 'approval_wait', 'finished', 'failed')
TRANSITIONS = {'bound': set(STATES), 'running': set(STATES),
               'approval_wait': set(STATES), 'finished': set(), 'failed': set()}
TERMINAL_HOST = {'finished', 'failed'}


def present(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def db_connect(path, write=False):
    need(path.is_file() and not path.is_symlink(), 'missing or unsafe controller ledger')
    return sqlite3.connect(path.as_uri() + ('?mode=rw' if write else '?mode=ro'),
                           uri=True, timeout=60, isolation_level=None)


def one(conn, sql, parameters=()):
    return conn.execute(sql, parameters).fetchone()


def table_exists(conn):
    return bool(one(conn,"SELECT 1 FROM sqlite_master WHERE type='table' AND name='host_bindings'"))


def install(conn):
    # Do not use executescript: it implicitly commits the controller lock.
    conn.execute('''CREATE TABLE IF NOT EXISTS host_bindings(
      job TEXT PRIMARY KEY, lane TEXT NOT NULL, generation INTEGER NOT NULL,
      role TEXT NOT NULL, revision TEXT NOT NULL, epoch INTEGER NOT NULL,
      host TEXT NOT NULL, session TEXT NOT NULL, binding_id TEXT NOT NULL UNIQUE)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS host_observations(
      job TEXT NOT NULL, seq INTEGER NOT NULL, state TEXT NOT NULL, note TEXT NOT NULL,
      observation_id TEXT NOT NULL UNIQUE, PRIMARY KEY(job,seq))''')


def metadata(conn, job):
    if not table_exists(conn):
        return None
    row = one(conn, 'SELECT lane,generation,role,revision,epoch,host,session,binding_id FROM host_bindings WHERE job=?', (job,))
    if not row:
        return None
    keys = ('lane','generation','role','revision','epoch','host','session','binding_id')
    result = dict(zip(keys, row)) | {'job_id':job}
    last = one(conn, 'SELECT seq,state,note,observation_id FROM host_observations WHERE job=? ORDER BY seq DESC LIMIT 1', (job,))
    need(last, 'incomplete host binding')
    return result | dict(zip(('seq','host_state','note','observation_id'),last))


def awaiting_approval(conn, job):
    binding=metadata(conn,job)
    return bool(binding and binding['host_state']=='approval_wait')


def require_terminal_host(conn, job):
    binding=metadata(conn,job)
    need(not binding or binding['host_state'] in TERMINAL_HOST,
         'host session has not been observed terminated; reconcile in original host before retiring its card')


def checkout_matches(repo,pin,tree):
    try:
        return gitstr(repo,'rev-parse','HEAD^{commit}')==pin and gitstr(repo,'rev-parse',pin+'^{tree}')==tree
    except (OSError,ValueError,subprocess.SubprocessError):
        return False


@contextmanager
def ledger(state, write=False):
    state = Path(state).resolve(strict=True)
    # A project child must not create an independent host ledger. Ownership
    # metadata is managed by CPC, and the project DB serializes all lanes.
    need(not present(state/'project-owner.json'), 'use the owning project state, not its child lane')
    project = present(state/'project.sqlite')
    need(not (project and present(state/'autonomy.sqlite')), 'ambiguous controller state')
    with closing(db_connect(state/('project.sqlite' if project else 'autonomy.sqlite'),write)) as conn:
        conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        try:
            yield state,conn,project
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def card_view(conn, state, lane, generation, phase=None, job_id=None, pin=None, tree=None):
    """Return only the authoritative current identity, never a work payload."""
    base = dict(lane=lane or None,generation=generation)
    row = one(conn,'SELECT body FROM pipeline WHERE id=1')
    need(row,'missing controller pipeline')
    body = json.loads(row[0]); p = body['phase']; j = body.get('job')
    if phase is not None and (p,j)!=(phase,job_id):
        return base|dict(phase=phase, action='controller_reconcile', job=None)
    if p not in ACTIVE:
        return base|dict(phase=p,action='no_active_actor',job=None)
    rev,epoch = one(conn,'SELECT revision,epoch FROM meta WHERE id=1')
    if pin is not None:
        need(rev==pin and body['base']['source_tree']==tree,'child baseline differs from current route')
    jobs = conn.execute("SELECT record,epoch,job FROM jobs WHERE status='pending'").fetchall()
    need(len(jobs)==1 and jobs[0][1:]==(epoch,j),'controller does not have exactly one current pending card')
    raw=jobs[0][0]; card=json.loads(raw)
    role=ACTIVE[p]
    need(card['schema']==JOB and (card['job_id'],card['role'],card['revision'],card['epoch'])==(j,role,rev,epoch)
         and isinstance(j,str) and bool(re.fullmatch('[0-9a-f]{64}',j)), 'card identity does not match the current pipeline')
    job=dict(job_id=j,role=role,revision=rev,epoch=epoch,kind=card['kind'])
    if 'worker_slot' in card['payload']:
        job['worker_slot']=card['payload']['worker_slot']
    target=state/'exchange'/role/'in'/(j+'.json'); receipt=state/'exchange'/role/'out'/(j+'.json')
    base|=dict(phase=p,job=job,card_path=str(target),receipt_path=str(receipt))
    # Receipt presence does not imply validity. Do not parse actor content here.
    if present(receipt):
        return base|dict(action='verify_receipt')
    try:
        actual=Outbox.bytes_at(target)
    except FileNotFoundError:
        return base|dict(action='controller_publish_card')
    except (OSError,ValueError):
        return base|dict(action='inspect_controller_card')
    if actual!=raw+b'\n':
        return base|dict(action='inspect_controller_card')
    return base|dict(action='dispatch_unbound')


def current(state,conn,project):
    if not project:
        view=card_view(conn,state,'',0)
        body=json.loads(one(conn,'SELECT body FROM pipeline WHERE id=1')[0]); original=body.get('provenance') or {}
        rev=one(conn,'SELECT revision FROM meta WHERE id=1')[0]
        if not checkout_matches(body['base']['repo'],original.get('original_commit',rev),
                                original.get('original_tree',body['base']['source_tree'])):
            view['checkout_drift']=True
        return [view]
    base=one(conn,'SELECT repo,base,tree FROM meta WHERE id=1')
    need(base,'missing project baseline')
    drift=not checkout_matches(base[0],base[1],base[2])
    result=[]
    for lane,phase,raw in conn.execute('SELECT id,phase,body FROM lanes ORDER BY seq'):
        need(TOKEN.fullmatch(lane),'invalid persisted lane identity')
        view=json.loads(raw)
        need(view['id']==lane and view['phase']==phase,'inconsistent project lane projection')
        route=one(conn,'SELECT generation,pin,tree FROM routes WHERE lane=?',(lane,))
        generation,pin,tree=route or (0,base[1],base[2])
        need(type(generation) is int and generation>=0,'invalid lane generation')
        if phase not in ACTIVE:
            # In particular queued, impact_hold, interrupt_pending and
            # reexamine_pending must not reveal stale child cards as dispatchable.
            result.append(dict(lane=lane,generation=generation,phase=phase,job=None,
                action='controller_reconcile' if phase in ('queued','interrupt_pending','reexamine_pending') else 'no_active_actor'))
            continue
        path=state/'lanes'/(lane if generation==0 else f'{lane}.g{generation}')
        try:
            need(not path.is_symlink() and not path.parent.is_symlink(),'unsafe project lane directory')
            expected=encoded(dict(schema='cpc.project-owned-lane.v1',project_db=str(state/'project.sqlite')))+b'\n'
            need(Outbox.bytes_at(path/'project-owner.json')==expected,'lane not owned by this project')
            with closing(db_connect(path/'autonomy.sqlite')) as child:
                child.execute('BEGIN')
                result.append(card_view(child,path,lane,generation,phase,view.get('job'),pin,tree))
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):
            # A single missing/incomplete child is not a reason to dispatch a
            # stale card or prevent unrelated lanes from being observed.
            result.append(dict(lane=lane,generation=generation,phase=phase,job=None,
                               action='controller_reconcile',issue='child_state_unavailable'))
    if drift:
        for view in result:view['checkout_drift']=True
    return result


def decisions(conn,views):
    for view in views:
        job=view['job']
        if job is None:
            continue
        bound=metadata(conn,job['job_id'])
        if bound is not None:
            need((bound['lane'],bound['generation'])==(view['lane'] or '',view['generation']) and
                 all(bound[k]==job[k] for k in ('job_id','role','revision','epoch')),'host binding does not match current card')
        view['binding']=bound
        if bound and bound['host_state']=='approval_wait':
            view['receipt_present']=view['action']=='verify_receipt'
            view['action']='wait_for_host_approval'
        elif bound and view['action']=='dispatch_unbound':
            view['action']={'bound':'reconcile_host_before_send','running':'continue_existing_host',
                            'approval_wait':'wait_for_host_approval','finished':'recover_missing_receipt',
                            'failed':'inspect_failure_before_interrupt'}[bound['host_state']]
        if view.get('checkout_drift') and view['action']!='wait_for_host_approval':
            view['action']='inspect_checkout_drift'
    return views


def status(state,conn,project):
    return dict(schema=SCHEMA,scope='project' if project else 'standalone',
                authority='trusted_supervisor_observations_only',native_dispatch=False,
                approval_authorized=False, grants_candidate_acceptance=False,
                lanes=decisions(conn,current(state,conn,project)))


def matching(views,a,project):
    need((a.lane is not None)==project, 'specify --lane for project state only')
    found=[v for v in views if v['lane']==a.lane]
    need(len(found)==1,'unknown current lane')
    v=found[0];job=v['job']
    need(job and (job['job_id'],job['role'],job['revision'],job['epoch'])==
         (a.job,a.role,a.revision,a.epoch),'not the exact currently pending job/role/revision/epoch')
    return v,job


def bind(conn,views,a,project):
    v,job=matching(views,a,project); j=a.job
    need(not v.get('checkout_drift'),'frozen checkout no longer matches controller baseline')
    need(TOKEN.fullmatch(a.host) and SESSION.fullmatch(a.session),'host and session must be bounded opaque labels')
    prior=v['binding']
    if prior:
        need((prior['host'],prior['session'])==(a.host,a.session),'current card already bound to a different session')
        return prior|dict(duplicate=True,action=v['action'])
    need(v['action']=='dispatch_unbound','current card is not ready for dispatch; reconcile or verify first')
    active={x['job']['job_id'] for x in views if x['job']}
    uncertain={x['lane'] or '' for x in views if x['phase'] in ACTIVE and x['job'] is None}
    if table_exists(conn):
        for old,role in conn.execute('SELECT job,role FROM host_bindings WHERE host=? AND session=?',(a.host,a.session)):
            old_binding=metadata(conn,old)
            need(role==job['role'],'session already used for a different role; keep independent review separate')
            need(old not in active and old_binding['lane'] not in uncertain and old_binding['host_state'] in TERMINAL_HOST,
                 'session still assigned or previous attempt lacks observed termination; use a fresh session')
    install(conn)
    exact=dict(job_id=j,lane=v['lane'] or '',generation=v['generation'],role=job['role'],revision=job['revision'],
               epoch=job['epoch'],host=a.host,session=a.session)
    binding_id=sha([SCHEMA,exact]); initial=sha([binding_id,0,'bound',''])
    conn.execute('INSERT INTO host_bindings VALUES(?,?,?,?,?,?,?,?,?)',
                 (j,exact['lane'],v['generation'],job['role'],job['revision'],job['epoch'],a.host,a.session,binding_id))
    conn.execute('INSERT INTO host_observations VALUES(?,?,?,?,?)',(j,0,'bound','',initial))
    return metadata(conn,j)|dict(duplicate=False,action='reconcile_host_before_send')


def observe(conn,views,a,project):
    v,job=matching(views,a,project); prior=v['binding']
    need(prior and prior['binding_id']==a.binding_id,'wrong or absent host binding')
    need(type(a.expected_seq) is int and 0<=a.expected_seq<2**63-1,'invalid observation sequence')
    note=a.note
    need(type(note) is str and len(note.encode('utf-8'))<=256 and (not note or note.isprintable()),'invalid bounded observation note')
    event=sha([a.binding_id,a.expected_seq+1,a.observed_state,note])
    if one(conn,'SELECT 1 FROM host_observations WHERE job=? AND observation_id=?',(a.job,event)):
        return prior|dict(duplicate=True)
    need(prior['seq']==a.expected_seq,'host observation sequence changed; re-read state')
    need(a.observed_state in TRANSITIONS[prior['host_state']],'terminal host observations are sealed; use existing interruption or receipt gate')
    if a.observed_state in TERMINAL_HOST or (prior['host_state']=='approval_wait' and a.observed_state!='approval_wait'):
        need(bool(note.strip()),'terminal observation or leaving approval wait requires a brief observed fact from the original host')
    conn.execute('INSERT INTO host_observations VALUES(?,?,?,?,?)',
                 (a.job,a.expected_seq+1,a.observed_state,note,event))
    return metadata(conn,a.job)|dict(duplicate=False)


def history(conn,a):
    need(a.job and re.fullmatch('[0-9a-f]{64}',a.job),'history requires an exact job ID')
    binding=metadata(conn,a.job)
    return dict(schema=SCHEMA,binding=binding, observations=[] if binding is None else [
        dict(zip(('seq','host_state','note','observation_id'),row)) for row in conn.execute(
             'SELECT seq,state,note,observation_id FROM host_observations WHERE job=? ORDER BY seq',(a.job,))])


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='op',required=True)
    for op in ('status','history','bind','observe'):
        s=sub.add_parser(op);s.add_argument('--state',required=True)
        if op=='history':s.add_argument('--job',required=True)
        if op in ('bind','observe'):
            s.add_argument('--lane');s.add_argument('--job',required=True);s.add_argument('--role',required=True)
            s.add_argument('--revision',required=True);s.add_argument('--epoch',required=True,type=int)
            s.add_argument('--accept-local-supervisor',action='store_true')
        if op=='bind':s.add_argument('--host',required=True);s.add_argument('--session',required=True)
        if op=='observe':
            s.add_argument('--binding-id',required=True);s.add_argument('--expected-seq',required=True,type=int)
            s.add_argument('--observed-state',required=True,choices=STATES);s.add_argument('--note',default='')
    a=p.parse_args(argv);write=a.op in ('bind','observe')
    try:
        need(not write or a.accept_local_supervisor,'explicit trusted local supervisor required for host metadata')
        with ledger(a.state,write) as (state,conn,project):
            if a.op=='status':value=status(state,conn,project)
            elif a.op=='history':value=history(conn,a)
            else:
                views=decisions(conn,current(state,conn,project))
                value=(bind if a.op=='bind' else observe)(conn,views,a,project)
                value=dict(schema=SCHEMA,metadata=value,approval_authorized=False,native_dispatch=False)
        print(json.dumps(value,ensure_ascii=False,sort_keys=True))
        return 0
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,subprocess.SubprocessError) as exc:
        p.exit(2,f'CPC host coordination rejected: {exc}\n')
