"""Project CLI for the composed result; separate from lane acceptance."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess

from . import autonomy_selective as selective
from .autonomy_compose import build_final_artifacts, compose, verify_final
from .autonomy_outbox import RESULT
from .requirement_intake import encoded, local_git, sha
from .semantic_plan import need


def _acceptance(project, view, active):
    from .autonomy_project import reader
    lane = view['id']
    gen, pin, tree, impact = selective.route(project, lane)
    need(view['phase'] == 'accepted' and view.get('generation', 0) == gen
         and not (impact and impact.get('unresolved')), 'required lane is not accepted or impact remains unresolved')
    db = project.child(lane, gen) / 'autonomy.sqlite'
    need(not db.is_symlink(), 'untrusted lane database path')
    job = view['job']
    need(not project.conn.execute('SELECT 1 FROM retired WHERE job=?', (job,)).fetchone(),
         'lane terminal job was retired')
    with closing(reader(db)) as conn:
        conn.execute('BEGIN')
        revision = conn.execute('SELECT revision,epoch FROM meta WHERE id=1').fetchone()
        pip = json.loads(conn.execute('SELECT body FROM pipeline WHERE id=1').fetchone()[0])
        row = conn.execute('SELECT record,status,result FROM jobs WHERE job=?',(job,)).fetchone()
        need(row and row[1] == 'accepted' and row[2], 'accepted child examiner result is not sealed')
        card, receipt = json.loads(row[0]), json.loads(row[2])
        need(revision == (pin, card['epoch']) and card['role'] == 'examiner'
             and receipt['schema'] == RESULT and all(receipt[k] == card[k] for k in
                 ('job_id','role','revision','epoch'))
             and (card['job_id'],card['revision']) == (job,pin)
             and pip['phase'] == 'accepted' and pip['job'] == job
             and pip['base']['repo'] == str(project.repo) and pip['base']['source_tree'] == tree,
             'lane examiner receipt does not bind current ledger entry')
        need(conn.execute("SELECT detail FROM audit WHERE event='accepted' AND item=?",
                          (job,)).fetchall() == [(sha(receipt),)],
             'accepted child examiner audit digest is missing or differs')
        commit, candidate_tree = pip['candidate_commit'], pip['candidate_tree']
        need((view['candidate_commit'],view['candidate_tree']) == (commit,candidate_tree)
             and (card['payload']['candidate_commit'],card['payload']['candidate_tree']) == (commit,candidate_tree)
             and pip['acceptance'] == view['acceptance'] == receipt['result']
             and pip['review']['decision'] == 'accept', 'lane plan or business result drifted')
        plan = pip['plan']
        need(pip['plan_id'] == sha(plan), 'lane reviewed plan identity drifted')
        paths = sorted(view['candidate_path_blobs'])
        need(set(paths) <= set(card['payload']['scoped_paths']), 'lane result exceeds examiner scope')
        result = dict(id=lane,phase='accepted',commit=commit,tree=candidate_tree,base_commit=pin,
                      base_tree=tree,paths=paths,acceptance=receipt['result'],impact_unknowns=[],job_id=job)
        if (pin,tree) != active:
            need(impact and impact.get('disposition') == 'preserved' and view.get('impact') == impact,
                 'historic accepted lane has no current preservation witness')
            witness = project.conn.execute("SELECT body FROM journal WHERE lane=? AND event='contract_preserved'",
                                           (lane,)).fetchall()
            change = project.conn.execute('SELECT output FROM changes WHERE id=? AND new_commit=? AND new_tree=?',
                                          (impact['event_id'], *active)).fetchone()
            need(sum(json.loads(r[0])==impact for r in witness)==1 and change
                 and impact in json.loads(change[0])['outcomes']
                 and not (impact['direct_changed_paths'] or impact['read_changed_paths'] or impact['contract_ids']),
                 'historic lane preservation is not independently recorded for current target')
            former = conn.execute('SELECT status FROM jobs WHERE job=?', (impact['previous_job'],)).fetchone()
            need(former and former[0] == 'accepted' and
                 set(view['reviewed_paths']) <= set(impact['verified_unchanged_paths']),
                 'preservation fails to bind a real old receipt and all write paths')
            result['preservation'] = {k: impact[k] for k in (
                'disposition','event_id','read_review_id','source_base','source_tree','target_commit',
                'target_tree','verified_unchanged_paths','previous_job')}
        return result,pip


def _architecture(project, candidate, facts, pipelines):
    modules, links = [], []
    tracked_raw = local_git(project.repo,'ls-tree','-r','--name-only','-z',candidate['candidate_tree'])
    tracked = {p.decode('utf-8') for p in tracked_raw.split(b'\0') if p}
    changed = set(candidate['changed_paths'])
    for fact,pip in zip(facts,pipelines):
        lane = fact['id']; plan = pip['plan']
        assigned = {}
        idmap = {}
        for task in plan['tasks']:
            for path in (set(task['paths']) & set(fact['paths'])):
                need(path not in assigned,'ambiguous reviewed write owner')
                assigned[path] = task['module']
        need(set(assigned) == set(fact['paths']), 'accepted lane has no reviewed owner for some final changes')
        for item in plan['modules']:
            mod = item['id']
            tag = lane + '.' + mod
            if len(tag)>128: tag = lane + '.' + sha(tag)[:32]
            paths = sorted({p for p in tracked - changed if any(
                p == root or p.startswith(root.rstrip('/') + '/') for root in item['paths']
            )} | {p for p in assigned if assigned[p] == mod})
            if not paths:
                continue
            idmap[mod] = tag
            task_ids = {task['id'] for task in plan['tasks'] if task['module']==mod}
            owners = sorted({str(d.get('worker_slot',0)) for d in pip['done'] if d['id'] in task_ids})
            modules.append(dict(id=tag, owner='worker-slot-'+'-'.join(owners) if owners else 'reviewed-read-scope',
                                paths=paths))
        links += [dict(provider=idmap[v['provider']],consumer=idmap[v['consumer']],contract=v['contract'])
                  for v in plan['links'] if v['provider'] in idmap and v['consumer'] in idmap]
    return build_final_artifacts(project.repo,candidate,modules=modules,links=links)


def _table(project):
    project.conn.execute('''CREATE TABLE IF NOT EXISTS final_integration(
        id TEXT PRIMARY KEY, cards BLOB NOT NULL, status TEXT NOT NULL,
        receipt BLOB)''')


def prepare(project):
    """Issue a deterministic integration examiner card from the live ledger."""
    project.check_pin()
    active = selective.current(project)
    views = project.status()['requirements']
    data = [_acceptance(project,v,active) for v in views]
    facts = [x[0] for x in data]; pipelines = [x[1] for x in data]
    candidate = compose(project.repo, base_commit=active[0],base_tree=active[1],
                        expected_lane_ids=[v['id'] for v in views],lanes=facts)
    artifacts = _architecture(project,candidate,facts,pipelines)
    job = dict(schema='cpc.project-integration-card.v1',role='integration-examiner',
               candidate_commit=candidate['candidate_commit'],candidate_tree=candidate['candidate_tree'],
               composition_id=candidate['composition_id'],artifact_id=artifacts['artifact_id'],
               required_lane_jobs=[v['job_id'] for v in candidate['lanes']])
    # The composition already binds all source and lane receipts; the card adds the exact artifacts.
    job['job_id'] = sha(job)
    item = dict(phase='awaiting_integration_exam',card=job,composition=candidate,artifacts=artifacts,
                project_release_ready=False)
    _table(project)
    seen = project.conn.execute('SELECT cards,status,receipt FROM final_integration WHERE id=?',
                                (job['job_id'],)).fetchone()
    if seen:
        need(seen[0] == encoded(item), 'previous integration card cannot be rebound')
        if seen[1] == 'accepted':
            return item | dict(phase='integration_accepted',receipt=json.loads(seen[2]))
    else:
        project.conn.execute('INSERT INTO final_integration VALUES (?,?,"pending",NULL)',
                             (job['job_id'],encoded(item)))
        project.event(None,'integration_exam_issued',job)
    return item


def summarize(project, lanes):
    if not project.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='final_integration'").fetchone():
        return None
    if not lanes or any(v['phase']!='accepted' for v in lanes):
        return None
    active = selective.current(project)
    jobs = sorted(v['job'] for v in lanes)
    stored = project.conn.execute('SELECT cards,status,receipt FROM final_integration ORDER BY rowid DESC').fetchall()
    for body,status,receipt in stored:
        view = json.loads(body); c = view['composition']; job = view['card']
        if (c['base_commit'],c['base_tree']) == active and sorted(job['required_lane_jobs']) == jobs:
            return {'phase':'integration_accepted' if status=='accepted' else view['phase'],
                    'card_id':job['job_id'],'candidate_commit':c['candidate_commit'],
                    'candidate_tree':c['candidate_tree'],'artifact_id':job['artifact_id'],
                    'project_release_ready':False}
    return None


def finalize(project, response, *, observed_examiner, authorized):
    need(authorized,'explicit trusted local supervisor must observe a distinct integration examiner')
    need(type(response) is dict and set(response) == {'schema','job_id','verdict'}
         and response['schema']=='cpc.project-integration-response.v1','invalid integration response')
    _table(project)
    need(project.conn.execute('SELECT 1 FROM final_integration WHERE id=?',
                              (response['job_id'],)).fetchone(),
         'integration response has no previously issued CPC card')
    # Recompute against the live ledger; a stale result rolls back any state update.
    item = prepare(project)
    job = item['card']
    need(response['job_id']==job['job_id'],'integration response belongs to a stale card')
    accepted = verify_final(project.repo,item['composition'],item['artifacts'],response['verdict'],
                            observed_examiner=observed_examiner,excluded_actors=[
                                'planner','reviewer','implementer','examiner',
                                *(m['owner'] for m in item['artifacts']['graph']['modules'])])
    stored = dict(summary=accepted,response=response,observed_examiner=observed_examiner)
    if item['phase']=='integration_accepted':
        need(item['receipt']==stored,'integration card is already sealed with another receipt')
        return item
    project.conn.execute('UPDATE final_integration SET status="accepted",receipt=? WHERE id=?',
                         (encoded(stored),job['job_id']))
    project.event(None,'integration_exam_accepted',accepted)
    return item | dict(phase='integration_accepted',receipt=stored)


def main(argv=None):
    from .autonomy_project import Project, flush
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('operation',choices=['compose','finalize'])
    p.add_argument('--state',required=True)
    p.add_argument('--verdict')
    p.add_argument('--observed-examiner')
    p.add_argument('--accept-local-supervisor',action='store_true')
    a = p.parse_args(argv)
    try:
        if a.operation=='compose':
            need(not (a.verdict or a.observed_examiner or a.accept_local_supervisor),'unexpected finalization flags')
        else:
            need(a.verdict and a.observed_examiner,'finalize requires a verdict and an observed examiner')
        project = Project(a.state)
        with closing(project.conn), project.transaction():
            if a.operation=='compose':
                result = prepare(project)
            else:
                response = selective.read_event(Path(a.verdict))
                result = finalize(project,response,observed_examiner=a.observed_examiner,
                                  authorized=a.accept_local_supervisor)
        flush(result)
        return 0
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,subprocess.SubprocessError) as exc:
        p.exit(2,f'CPC project integration rejected: {exc}\n')
