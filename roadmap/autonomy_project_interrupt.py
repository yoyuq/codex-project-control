"""Durable trusted interruption of one *pending* project-owned actor card."""
import json
import re
from pathlib import Path

from . import autonomy_selective as selective
from .autonomy_outbox import JOB, ROLES, Outbox
from .implementation_handoff import gitstr
from .requirement_intake import encoded, sha
from .scoped_host import plain
from .semantic_plan import need

SCHEMA='cpc.project-interruption.v1'
DIGEST=re.compile(r'[a-f0-9]{64}\Z')
ACTIVE={'planner':'planner','reviewer':'reviewer','implementer':'implementer',
        'examiner':'examiner','oracle_review':'reviewer'}


def _table(project):
    project.conn.execute('''CREATE TABLE IF NOT EXISTS interruptions(
        id TEXT PRIMARY KEY, lane TEXT NOT NULL, generation INTEGER NOT NULL,
        old_job TEXT NOT NULL UNIQUE, proof BLOB NOT NULL)''')


def pipeline(child):
    row=child.conn.execute('SELECT body FROM pipeline WHERE id=1').fetchone()
    need(row,'missing project child pipeline')
    return json.loads(row[0])


def _candidate(project,s,view,pin):
    commit,tree=s.get('candidate_commit'),s.get('candidate_tree')
    need((commit,tree)==(view.get('candidate_commit'),view.get('candidate_tree')),
         'candidate changed before interruption')
    need((commit is None)==(tree is None),'incomplete frozen candidate identity')
    if commit is not None:
        need(gitstr(project.repo,'rev-parse',commit+'^{commit}')==commit
             and gitstr(project.repo,'rev-parse',commit+'^{tree}')==tree
             and gitstr(project.repo,'merge-base',pin,commit)==pin,
             'interruption candidate does not bind exact authorized Git tree')


def _bind(project,child,s,view,brief,pin,tree):
    project.check_pin()
    need(selective.current(project)==(pin,tree)
         and child.current()[0]==pin
         and s['base']['repo']==str(project.repo) and s['base']['source_tree']==tree and s['base']['brief']==brief,
         'project base or child route changed')
    _candidate(project,s,view,pin)


def _old_card(child,proof,pin):
    row=child.conn.execute('SELECT record,status,epoch,result FROM jobs WHERE job=?',(proof['job'],)).fetchone()
    need(row and row[3] is None and row[1] in ('pending','retired'),'only an unconsumed pending card may be interrupted')
    card=json.loads(row[0])
    need(card['schema']==JOB and card['job_id']==proof['job'] and card['role']==proof['role']
         and card['revision']==pin and card['epoch']==proof['epoch']==row[2],
         'interruption does not bind exact original job/role/revision/epoch')
    return card,row[1]


def _receipt_present(child,proof):
    # Do not retire any result already present, even malformed or a symlink.
    # The normal actor receipt gate is responsible for handling it.
    try:
        child.path(proof['role'],'out',proof['job']).lstat()
    except FileNotFoundError:
        return False
    return True


def _execution_registered(project,job):
    return bool(project.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reexamination_executions'").fetchone()
                and project.conn.execute('SELECT 1 FROM reexamination_executions WHERE job=?',(job,)).fetchone())


def public(s):
    if not s.get('last_interrupt'):return None
    return {k:v for k,v in s['last_interrupt'].items() if k!='reason'}


def reserve(project, *, lane, job, role, epoch, reason, authorized):
    need(authorized,'explicit trusted local supervisor required to interrupt project actor')
    need(type(lane) is str and type(job) is str and DIGEST.fullmatch(job)
         and type(role) is str and role in ROLES and type(epoch) is int and epoch>0
         and plain(reason,1024),'invalid explicit expected pending actor identity or reason')
    proof=dict(schema=SCHEMA,lane=lane,job=job,role=role,epoch=epoch,reason=reason)
    iid=sha(proof)
    with project.transaction():
        project.check_pin()
        _table(project)
        row=project.conn.execute('SELECT brief,phase,body FROM lanes WHERE id=?',(lane,)).fetchone()
        need(row,'unknown project lane')
        brief,phase,body=row;view=json.loads(body)
        gen,pin,tree,_=selective.route(project,lane)
        prior=project.conn.execute('SELECT generation,proof FROM interruptions WHERE id=?',(iid,)).fetchone()
        if prior:
            need(prior==(gen,encoded(proof)) and view.get('interrupt',{}).get('id')==iid,
                 'interruption intent is stale or no longer current')
            return iid,True,view
        need(phase in ACTIVE and view['phase']==phase and ACTIVE[phase]==role and view.get('job')==job,
             'only the exact currently pending project actor may be interrupted; sealed or terminal results cannot reopen')
        need(not project.conn.execute('SELECT 1 FROM interruptions WHERE old_job=?',(job,)).fetchone(),
             'this old ticket already has a different interruption intent')
        from .autonomy_host import require_terminal_host
        require_terminal_host(project.conn,job)
        need(not _execution_registered(project,job),'actual reexamination execution evidence already registered; consume its verdict normally')
        child=Outbox(project.child(lane,gen),project_context=project.db)
        try:
            with child.transaction():
                s=pipeline(child);_bind(project,child,s,view,brief,pin,tree)
                _,status=_old_card(child,proof,pin)
                need(s['phase']==phase and s['job']==job and status=='pending' and child.current()[1]==epoch
                     and child.conn.execute("SELECT job FROM jobs WHERE status='pending'").fetchall()==[(job,)],
                     'old actor has already moved or been consumed')
                need(not _receipt_present(child,proof),'actor result already present; consume or quarantine it normally before interrupting')
        finally:child.conn.close()
        marker=dict(id=iid,old_job=job,role=role,old_epoch=epoch,previous_phase=phase,status='reserved')
        updated=view|dict(phase='interrupt_pending',interrupt=marker)
        project.conn.execute('INSERT INTO interruptions VALUES(?,?,?,?,?)',(iid,lane,gen,job,encoded(proof)))
        project.conn.execute("UPDATE lanes SET phase='interrupt_pending',body=? WHERE id=?",(encoded(updated),lane))
        project.event(lane,'pending_interruption_authorized',dict(**marker,reason=reason,
            candidate_commit=view.get('candidate_commit'),candidate_tree=view.get('candidate_tree')))
        return iid,False,updated


def resume(project,child,view,brief,gen,pin,tree):
    """Under project-then-child locks, apply or reconcile durable intent."""
    marker=view['interrupt'];iid=marker['id'];lane=view['id']
    row=project.conn.execute('SELECT lane,generation,old_job,proof FROM interruptions WHERE id=?',(iid,)).fetchone()
    need(row and row[:3]==(lane,gen,view['job']),'reserved interruption intent is missing or moved')
    proof=json.loads(row[3])
    need(sha(proof)==iid and proof['job']==marker['old_job'] and proof['role']==marker['role']
         and proof['epoch']==marker['old_epoch'],'reserved interruption proof drifted')
    s=pipeline(child);_bind(project,child,s,view,brief,pin,tree)
    card,status=_old_card(child,proof,pin)
    phase=marker['previous_phase'];old=proof['job']
    need(s['phase']==phase and ACTIVE.get(phase)==proof['role'],'child actor phase changed before interruption')
    previous=s.get('last_interrupt')
    if previous and previous['id']==iid:
        # Parent transaction previously failed after child transaction committed.
        if previous['status'] in ('cancelled_receipt_present','cancelled_execution_registered'):
            need(status=='pending' and child.current()[1]==proof['epoch'] and s['job']==old
                 and child.conn.execute("SELECT detail FROM audit WHERE event='project_interrupt_cancelled' AND item=?",(old,)).fetchall()==[(iid,)],
                 'cancelled interruption did not preserve original ticket')
            return
        need(previous['status']=='issued' and status=='retired' and s['job']==previous['new_job']
             and child.current()[1]==proof['epoch']+1,'interrupted child state did not bind new ticket')
        new=child.conn.execute('SELECT record,status,result FROM jobs WHERE job=?',(s['job'],)).fetchone()
        new_card=json.loads(new[0]) if new else {}
        need(new and new[1]=='pending' and new[2] is None and new_card==card|dict(job_id=s['job'],epoch=proof['epoch']+1)
             and child.conn.execute("SELECT detail FROM audit WHERE event='project_interrupt_issued' AND item=?",(s['job'],)).fetchall()==[(iid,)],
             'persisted new actor card differs from original role/payload')
        return
    from .autonomy_host import require_terminal_host
    require_terminal_host(project.conn,old)
    need(status=='pending' and s['job']==old and child.current()[1]==proof['epoch']
         and child.conn.execute("SELECT job FROM jobs WHERE status='pending'").fetchall()==[(old,)],
         'old pending actor moved; refuse to mint another ticket')
    last=marker|dict(reason=proof['reason'])
    # The actor may have delivered a result after project reservation, while
    # the old ticket is still pending. Preserve the result and cancel this
    # interruption; the next ordinary step consumes or quarantines it.
    registered=_execution_registered(project,old)
    if registered or _receipt_present(child,proof):
        last.update(status='cancelled_execution_registered' if registered else 'cancelled_receipt_present')
        child.log('project_interrupt_cancelled',old,iid)
    else:
        child.advance(pin,reason='trusted pending project interruption '+iid)
        nxt=child.issue(role=card['role'],kind=card['kind'],payload=card['payload'],logical='project-resume:'+old)
        last.update(status='issued',new_job=nxt['job_id'],new_epoch=nxt['epoch'])
        s['job']=nxt['job_id']
        child.log('project_interrupt_issued',nxt['job_id'],iid)
    s['last_interrupt']=last
    child.conn.execute('UPDATE pipeline SET body=? WHERE id=1',(encoded(s),))


def command(project, *, lane, job, role, epoch, reason, authorized):
    iid,duplicate,view=reserve(project,lane=lane,job=job,role=role,epoch=epoch,reason=reason,authorized=authorized)
    if view['phase']=='interrupt_pending':
        view=project.step(lane)
    return dict(interruption_id=iid,duplicate=duplicate,lane=view,candidate_changed=False)
