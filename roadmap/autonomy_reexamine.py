"""Trusted-supervisor, one-time same-candidate examiner retry (never an override).

The project ledger durably reserves the authorization before touching the child.
The child commits the new epoch and card atomically; the next project step can
reconcile a committed child after interruption without minting another card.
"""
from hashlib import sha256
import json
from pathlib import Path
import re

from . import autonomy_selective as selective
from . import reexamination_evidence as execution
from .autonomy_outbox import JOB, RESULT, Outbox
from .implementation_handoff import gitstr
from .portable_paradigm import read_object
from .requirement_intake import HEX, encoded, sha
from .scoped_host import is_tag, plain
from .semantic_plan import need, strict_pairs

SCHEMA = 'cpc.project-reexamination.v1'
DIGEST = re.compile(r'[a-f0-9]{64}\Z')
MAX_EVIDENCE = execution.CAP
FIELDS = set('schema lane failed_job failed_receipt_sha256 candidate_commit candidate_tree oracle_evidence_sha256 reviewer decision reason'.split())


def digest(value):
    return type(value) is str and DIGEST.fullmatch(value)


def validate_proof(proof, evidence):
    need(type(proof) is dict and set(proof) == FIELDS and proof['schema'] == SCHEMA
         and proof['decision'] == 'retest_same_candidate'
         and type(proof['lane']) is str
         and all(digest(proof[k]) for k in ('failed_job', 'failed_receipt_sha256', 'oracle_evidence_sha256'))
         and all(type(proof[k]) is str and HEX.fullmatch(proof[k]) for k in ('candidate_commit', 'candidate_tree'))
         and is_tag(proof['reviewer']) and not re.match(r'^(planner|reviewer|implementer|examiner)(?:$|[:./_-])', proof['reviewer'], re.I)
         and plain(proof['reason'], 1024), 'invalid independently reviewed same-candidate reexamination proof')
    need(type(evidence) is bytes and 0 < len(evidence) <= MAX_EVIDENCE and bool(evidence.strip())
         and sha256(evidence).hexdigest() == proof['oracle_evidence_sha256'],
         'oracle evidence bytes are absent, oversized or do not match the supplied SHA256')


def _bound_candidate(project, view, proof, pin, tree):
    project.check_pin()
    need((pin, tree) == selective.current(project), 'current project baseline changed; reexamination is not allowed')
    commit, candidate_tree = proof['candidate_commit'], proof['candidate_tree']
    need((view.get('candidate_commit'), view.get('candidate_tree')) == (commit, candidate_tree)
         and gitstr(project.repo, 'rev-parse', commit+'^{commit}') == commit
         and gitstr(project.repo, 'rev-parse', commit+'^{tree}') == candidate_tree
         and gitstr(project.repo, 'merge-base', pin, commit) == pin,
         'same-candidate retry does not bind the exact frozen candidate commit/tree')


def _pipeline(child):
    row = child.conn.execute('SELECT body FROM pipeline WHERE id=1').fetchone()
    need(row, 'missing child pipeline')
    return json.loads(row[0])


def _sealed_failure(child, proof, s, pin):
    job_id = proof['failed_job']
    row = child.conn.execute('SELECT record,epoch,status,result FROM jobs WHERE job=?', (job_id,)).fetchone()
    need(row and row[2] == 'accepted' and row[3], 'original examiner failure is not sealed')
    card, response = json.loads(row[0]), json.loads(row[3])
    need(card.get('schema') == JOB and card.get('kind') == 'independent_business_acceptance'
         and card.get('role') == 'examiner' and card.get('job_id') == job_id
         and card.get('revision') == pin and card.get('epoch') == row[1]
         and response.get('schema') == RESULT and set(response) == {'schema', 'job_id', 'role', 'revision', 'epoch', 'result'}
         and all(response.get(k) == card.get(k) for k in ('job_id', 'role', 'revision', 'epoch'))
         and sha(response) == proof['failed_receipt_sha256']
         and child.conn.execute("SELECT detail FROM audit WHERE event='accepted' AND item=?", (job_id,)).fetchall()
             == [(proof['failed_receipt_sha256'],)], 'original examiner failure seal or audit digest differs')
    result = response['result']
    commit, tree = proof['candidate_commit'], proof['candidate_tree']
    need(type(result) is dict and set(result) == {'decision','candidate_commit','candidate_tree','evidence_id','summary','checks'}
         and result['decision'] == 'fail' and plain(result['summary']) and is_tag(result['evidence_id'])
         and type(result['checks']) is list and 0 < len(result['checks']) <= 120
         and all(type(x) is dict and set(x) == {'id','passed'} and is_tag(x['id'])
                 and type(x['passed']) is bool for x in result['checks'])
         and not all(x['passed'] for x in result['checks'])
         and (result['candidate_commit'],result['candidate_tree']) == (commit,tree)
         and (card['payload']['candidate_commit'],card['payload']['candidate_tree']) == (commit,tree)
         and (s.get('candidate_commit'),s.get('candidate_tree')) == (commit,tree)
         and s.get('review',{}).get('decision') == 'accept'
         and s.get('plan_id') == sha(s.get('plan'))
         and card['payload']['plan_id'] == s['plan_id'],
         'original outcome is not a verified failing examiner on this reviewed candidate')
    return card, result


def _summary(intent_id, proof, old, manifest):
    # Do not copy the independent evidence bytes into model cards or snapshots.
    # Supervisor-authored reason is intentionally visible to the new examiner.
    return dict(id=intent_id, failed_job=proof['failed_job'],
                failed_receipt_sha256=proof['failed_receipt_sha256'],
                oracle_evidence_sha256=proof['oracle_evidence_sha256'], reviewer=proof['reviewer'],
                reason=proof['reason'], previous_failure=old,
                evidence_authentication='trusted_supervisor_attestation_only',
                candidate_unchanged=True, prior_failure_not_overridden=True, **manifest,
                instruction='Re-run full business acceptance independently on the exact same candidate; run exactly the independently approved fresh test artifact and command for every check ID; correct the oracle without hiding any checks; use fresh evidence. A real production failure must still fail. The review evidence hash is not proof of correctness or identity.')


def public_summary(s):
    if not s.get('reexamination'):
        return None
    marker={k:s['reexamination'][k] for k in ('id','failed_job','failed_receipt_sha256',
                'oracle_evidence_sha256','candidate_unchanged','prior_failure_not_overridden','check_manifest_sha256','failed_checks','approved_manifest_sha256','correction_manifest_sha256')}
    if s.get('oracle_review_receipt_sha256'):
        marker['oracle_review_receipt_sha256']=s['oracle_review_receipt_sha256']
    if s.get('fresh_execution_sha256'):
        marker['fresh_execution_sha256']=s['fresh_execution_sha256']
    return marker


def _bind_child(project, child, s, pin, tree, brief):
    need(child.current()[0] == pin and s['base']['repo'] == str(project.repo)
         and s['base']['source_tree'] == tree and s['base']['brief'] == brief,
         'foreign or moved project child')


def _table(project):
    project.conn.execute('''CREATE TABLE IF NOT EXISTS reexaminations(
        id TEXT PRIMARY KEY, lane TEXT NOT NULL, generation INTEGER NOT NULL,
        candidate_tree TEXT NOT NULL, failed_job TEXT NOT NULL UNIQUE,
        proof BLOB NOT NULL, oracle_evidence BLOB NOT NULL, UNIQUE(lane,candidate_tree))''')


def reserve(project, proof, evidence, authorized):
    need(authorized, 'explicit trusted local supervisor authorization required; actor receipts cannot authorize reexamination')
    validate_proof(proof, evidence)
    intent_id = sha(proof); lane = proof['lane']
    with project.transaction():
        project.check_pin()
        _table(project)
        row = project.conn.execute('SELECT brief,phase,body FROM lanes WHERE id=?', (lane,)).fetchone()
        need(row, 'unknown project lane')
        brief, phase, body = row
        view = json.loads(body)
        gen, pin, tree, _ = selective.route(project, lane)
        existing = project.conn.execute('SELECT generation,proof,oracle_evidence FROM reexaminations WHERE id=?', (intent_id,)).fetchone()
        if existing:
            need(existing == (gen, encoded(proof), evidence)
                 and view.get('reexamination', {}).get('id') == intent_id,
                 'prior authorization is stale or evidence drifted')
            return intent_id, True, view
        need(phase == 'blocked' and view.get('phase') == 'blocked' and view.get('job') == proof['failed_job'],
             'only a currently blocked lane with the exact failed examiner job is eligible')
        need(not project.conn.execute('SELECT 1 FROM reexaminations WHERE lane=? AND candidate_tree=?',
                                      (lane,proof['candidate_tree'])).fetchone()
             and not project.conn.execute('SELECT 1 FROM reexaminations WHERE failed_job=?',(proof['failed_job'],)).fetchone(),
             'same lane/candidate reexamination budget exhausted')
        _bound_candidate(project, view, proof, pin, tree)
        child = Outbox(project.child(lane,gen),project_context=project.db)
        try:
            with child.transaction():
                s = _pipeline(child)
                _bind_child(project,child,s,pin,tree,brief)
                card, old = _sealed_failure(child,proof,s,pin)
                need(s['phase']=='blocked' and s['job']==proof['failed_job']
                     and s.get('acceptance')==view.get('acceptance')==old
                     and not s.get('reexamination') and child.current()[1]==card['epoch']
                     and not child.conn.execute("SELECT 1 FROM jobs WHERE status='pending'").fetchone(),
                     'original blocked examiner state changed or already reexamined')
                manifest=execution.validate_oracle(evidence,proof,old,pin,tree)
        finally:
            child.conn.close()
        # Only write the project database here: no child mutation before this
        # durable authorization. Keep full independent evidence in private DB.
        project.conn.execute('INSERT INTO reexaminations VALUES(?,?,?,?,?,?,?)',
                             (intent_id,lane,gen,proof['candidate_tree'],proof['failed_job'],encoded(proof),evidence))
        marker = public_summary({'reexamination':_summary(intent_id,proof,old,manifest)})
        queued = view | dict(phase='reexamine_pending',reexamination=marker)
        project.conn.execute("UPDATE lanes SET phase='reexamine_pending',body=? WHERE id=?", (encoded(queued),lane))
        project.event(lane,'reexamination_authorized',dict(**marker, candidate_commit=proof['candidate_commit'],
                                                          candidate_tree=proof['candidate_tree']))
        return intent_id, False, queued


def resume(project, child, view, brief, gen, pin, tree):
    """Called with both project and child transactions held, project first."""
    intent_id = view['reexamination']['id']
    row = project.conn.execute('SELECT lane,generation,candidate_tree,failed_job,proof,oracle_evidence FROM reexaminations WHERE id=?',
                               (intent_id,)).fetchone()
    need(row and row[:4] == (view['id'],gen,view['candidate_tree'],view['job']), 'missing or stale durable reexamination intent')
    proof, evidence = json.loads(row[4]),row[5]
    validate_proof(proof,evidence)
    need(sha(proof)==intent_id,'persisted authorization hash drifted')
    _bound_candidate(project,view,proof,pin,tree)
    s = _pipeline(child)
    _bind_child(project,child,s,pin,tree,brief)
    card, old = _sealed_failure(child,proof,s,pin)
    manifest=execution.validate_oracle(evidence,proof,old,pin,tree)
    marker = _summary(intent_id,proof,old,manifest)
    payload=card['payload'] | dict(reexamination=marker)
    if s.get('reexamination'):
        # Parent still has the reservation; no receipt may be consumed until
        # the new oracle ticket and parent lane projection are reconciled.
        need(s['reexamination']==marker and s['job']!=proof['failed_job']
             and child.current()[1]==card['epoch']+1 and s['phase']=='oracle_review',
             'child reexamination state differs from durable parent authorization')
        new = child.conn.execute('SELECT record,status FROM jobs WHERE job=?',(s['job'],)).fetchone()
        new_card = json.loads(new[0]) if new else {}
        need(new and new[1]=='pending' and new_card.get('schema')==JOB and new_card.get('role')=='reviewer'
             and new_card.get('job_id')==s['job'] and new_card.get('revision')==pin
             and new_card.get('epoch')==card['epoch']+1 and new_card.get('kind')=='independent_oracle_review'
             and new_card.get('payload')==payload
             and child.conn.execute("SELECT detail FROM audit WHERE event='reexamination_oracle_issued' AND item=?",(s['job'],)).fetchall()==[(intent_id,)],
             'persisted oracle review card differs from bound authorization')
        return
    need(s['phase']=='blocked' and s['job']==proof['failed_job'] and s.get('acceptance')==old
         and child.current()[1]==card['epoch'] and not child.conn.execute("SELECT 1 FROM jobs WHERE status='pending'").fetchone(),
         'original examiner state changed; do not reopen')
    child.advance(pin,reason='trusted same-candidate oracle review '+intent_id)
    new = child.issue(role='reviewer',kind='independent_oracle_review',payload=payload,
                      logical='oracle-review:'+proof['failed_job'])
    s.update(phase='oracle_review', job=new['job_id'], reexamination=marker)
    s.pop('acceptance')
    s.pop('reason',None)
    child.conn.execute('UPDATE pipeline SET body=? WHERE id=1',(encoded(s),))
    child.log('reexamination_oracle_issued',new['job_id'],intent_id)


def _fresh_table(project):
    project.conn.execute("""CREATE TABLE IF NOT EXISTS reexamination_executions(
        job TEXT PRIMARY KEY, intent_id TEXT NOT NULL, evidence_sha256 TEXT NOT NULL, evidence BLOB NOT NULL)""")


def submit_fresh(project, lane, raw, authorized):
    need(authorized,'explicit trusted local supervisor must register actual fresh execution evidence')
    with project.transaction():
        project.check_pin()
        row=project.conn.execute('SELECT brief,phase,body FROM lanes WHERE id=?',(lane,)).fetchone()
        need(row and row[1]=='examiner','current lane is not a reexamination examiner')
        view=json.loads(row[2]);gen,pin,tree,_=selective.route(project,lane)
        child=Outbox(project.child(lane,gen),project_context=project.db)
        try:
            s=_pipeline(child)
            _bind_child(project,child,s,pin,tree,row[0])
            marker=s.get('reexamination')
            need(marker and s['phase']=='examiner' and s['job']==view['job'] and s.get('oracle_review_receipt_sha256'),
                 'no current independently reviewed fresh examiner ticket')
            execution.validate_fresh(raw,marker,s['job'],s['candidate_commit'],s['candidate_tree'],s['oracle_review_receipt_sha256'])
            eid=sha256(raw).hexdigest()
            _fresh_table(project)
            old=project.conn.execute('SELECT intent_id,evidence_sha256,evidence FROM reexamination_executions WHERE job=?',(s['job'],)).fetchone()
            if old:
                need(old==(marker['id'],eid,raw),'fresh execution evidence is immutable')
                return dict(examiner_job=s['job'],evidence_id=eid,duplicate=True)
            project.conn.execute('INSERT INTO reexamination_executions VALUES(?,?,?,?)',(s['job'],marker['id'],eid,raw))
            project.event(lane,'reexamination_execution_bound',dict(job=s['job'],evidence_sha256=eid))
            return dict(examiner_job=s['job'],evidence_id=eid,duplicate=False)
        finally:child.conn.close()


def advance(project, child):
    """Consume only verified oracle review, or require actual fresh evidence before normal examiner acceptance."""
    from .autonomy_tick import tick
    s=_pipeline(child)
    from .autonomy_host import awaiting_approval
    if awaiting_approval(project.conn,s['job']):return s
    marker=s.get('reexamination')
    if not marker:return tick(child)
    if s['phase']=='oracle_review':
        response=child.observed_result(s['job'])
        if response is None:return s
        r=response['result']
        need(type(r) is dict and set(r)=={'decision','oracle_evidence_sha256','check_manifest_sha256','approved_manifest_sha256','correction_manifest_sha256','failed_job','failed_checks','summary'}
             and r['decision'] in ('accept','block') and plain(r['summary'])
             and all(r[k]==marker[k] for k in ('oracle_evidence_sha256','check_manifest_sha256','approved_manifest_sha256','correction_manifest_sha256','failed_job','failed_checks')),
             'oracle reviewer must bind exact original failure, frozen checks and reproduction evidence')
        need(child.accept(s['job'],validate=lambda val:need(val==r,'oracle review changed')),'oracle review disappeared')
        s['oracle_review_receipt_sha256']=sha(response)
        if r['decision']=='block':
            s.update(phase='blocked',reason='independent oracle review blocked reexamination',acceptance=marker['previous_failure'])
        else:
            old=child.conn.execute('SELECT record FROM jobs WHERE job=?',(marker['failed_job'],)).fetchone()
            need(old,'original examiner ticket disappeared')
            card=json.loads(old[0]);pin,_,_=child.current()
            child.advance(pin,reason='independent oracle review accepted '+marker['id'])
            payload=card['payload'] | dict(reexamination=marker,oracle_review_receipt_sha256=sha(response))
            new=child.issue(role='examiner',kind=card['kind'],payload=payload,logical='reexamine:'+marker['failed_job'])
            s.update(phase='examiner',job=new['job_id'])
            child.log('reexamination_issued',new['job_id'],marker['id'])
        child.conn.execute('UPDATE pipeline SET body=? WHERE id=1',(encoded(s),))
        return s
    if s['phase']=='examiner':
        response=child.observed_result(s['job'])
        if response is None:return s
        _fresh_table(project)
        row=project.conn.execute('SELECT intent_id,evidence_sha256,evidence FROM reexamination_executions WHERE job=?',(s['job'],)).fetchone()
        if row is None:return s  # actor alone cannot self-authorize execution evidence
        need(row[0]==marker['id'] and row[1]==sha256(row[2]).hexdigest(),'fresh evidence seal drifted')
        checks=execution.validate_fresh(row[2],marker,s['job'],s['candidate_commit'],s['candidate_tree'],s['oracle_review_receipt_sha256'])
        r=response['result']
        need(type(r) is dict and r.get('evidence_id')==row[1] and type(r.get('checks')) is list
             and len(r['checks'])==len(checks) and all(type(x) is dict and set(x)=={'id','passed'} and type(x['passed']) is bool for x in r['checks'])
             and {x['id']:x['passed'] for x in r['checks']}==checks,
             'fresh examiner receipt does not match registered actual execution evidence')
        result=tick(child)
        result['fresh_execution_sha256']=row[1]
        child.conn.execute('UPDATE pipeline SET body=? WHERE id=1',(encoded(result),))
        return result
    return tick(child)


def audit_old_receipt(child):
    """A changed old exchange file can never replace its sealed DB result."""
    s = _pipeline(child)
    marker = s.get('reexamination')
    if not marker:return
    old = marker['failed_job']
    if child.conn.execute("SELECT 1 FROM audit WHERE event='reexamination_old_receipt_rejected' AND item=?",(old,)).fetchone():
        return
    try:
        raw = child.bytes_at(child.path('examiner','out',old))
    except (FileNotFoundError,ValueError):
        return
    try:
        observed = sha(json.loads(raw.decode('utf-8'),object_pairs_hook=strict_pairs))
    except (UnicodeError,ValueError,TypeError,RecursionError):
        observed = None
    if observed != marker['failed_receipt_sha256']:
        child.log('reexamination_old_receipt_rejected',old,sha256(raw).hexdigest())


def command(project, proof_path, evidence_path, authorized):
    # Refuse the request before reading any alleged independent evidence.
    need(authorized,'explicit trusted local supervisor authorization required')
    proof = read_object(Path(proof_path))
    evidence = Outbox.bytes_at(Path(evidence_path))
    intent_id, duplicate, view = reserve(project,proof,evidence,authorized)
    if view['phase']=='reexamine_pending':
        view = project.step(proof['lane'])
    return dict(reexamination_id=intent_id, duplicate=duplicate, lane=view,
                original_failure_retained=True, candidate_changed=False)
