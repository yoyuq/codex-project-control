import argparse, base64, json, sqlite3, subprocess
from pathlib import Path, PurePosixPath
from .autonomy_outbox import Outbox
from .autonomy_bounded import MODE, bounded_build, bounded_pin, planner_scopes, profile, raw_text
from .implementation_handoff import gitstr, pin_blob, validpath, prodpath
from .portable_exchange import build_candidate
from .requirement_intake import encoded, sha, local_git
from .scoped_host import is_tag, plain
from .semantic_plan import need


PLANNER_BLOCK_CODES = frozenset({
    'missing_evidence', 'ambiguous_requirements', 'unsupported_scope',
    'unsafe_execution', 'approval_required',
})
PLANNER_BLOCK_EXPLANATION_BYTES = 1024


def planner_outcomes(allow_bounded_candidates=False):
    out = dict(plan=dict(required_fields=['modules','links','tasks','unknowns']),
                blocked=dict(required_fields=['decision','reason_code','explanation'], no_other_fields=True,
                             decision='blocked', reason_codes=sorted(PLANNER_BLOCK_CODES),
                             explanation_max_utf8_bytes=PLANNER_BLOCK_EXPLANATION_BYTES),
                either_outcome_grants_authority=False)
    if allow_bounded_candidates:
        out["large_file_candidate_profile"] = profile() | {"task_field": "result_mode", "single_path": True}
    return out


def as_fields(v, keys):
    return type(v) is dict and set(v) == set(keys.split())


def planner_block_valid(result):
    need(as_fields(result, 'decision reason_code explanation')
         and result['decision'] == 'blocked', 'invalid planner blocked result fields')
    reason_code = result['reason_code']
    need(type(reason_code) is str and reason_code in PLANNER_BLOCK_CODES,
         'invalid planner blocked reason code')
    explanation = result['explanation']
    need(type(explanation) is str and bool(explanation.strip()) and explanation.isprintable()
         and len(explanation.encode('utf-8')) <= PLANNER_BLOCK_EXPLANATION_BYTES,
         'invalid planner blocked explanation')


def plan_valid(plan, repo, revision, allow_bounded_candidates=False, approved_paths=None):
    need(as_fields(plan,'modules links tasks unknowns'), 'invalid planner shape')
    mods, links, tasks, unknown = [plan[k] for k in ('modules','links','tasks','unknowns')]
    need(all(type(x) is list for x in (mods,links,tasks,unknown)) and 0<len(mods)<=40 and 0<len(tasks)<=12
         and len(links)<=60 and len(unknown)<=60, 'planner scope cap')
    tracked = {v.decode('utf-8') for v in local_git(repo,'ls-tree','-r','--name-only','-z',revision).split(b'\0') if v}
    def contains(raw):
        return type(raw) is str and bool(raw) and not raw.startswith('/') and '..' not in PurePosixPath(raw).parts and (
            raw in tracked or any(p.startswith(raw.rstrip('/') + '/') for p in tracked))
    ownership={}
    for v in mods:
        need(as_fields(v,'id paths responsibility') and is_tag(v['id']) and v['id'] not in ownership
             and type(v['paths']) is list and 0<len(v['paths'])<=100 and all(map(contains,v['paths']))
             and plain(v['responsibility']), 'module must have unique id and committed evidence')
        ownership[v['id']]=v['paths']
    actions={}
    for v in tasks:
        bounded = (type(v) is dict and v.get('result_mode') == MODE)
        fields = 'id module description paths depends_on' + (' result_mode' if bounded else '')
        need(as_fields(v,fields) and (not bounded or allow_bounded_candidates) and
             is_tag(v['id']) and v['id'] not in actions
             and isinstance(v['module'],str) and v['module'] in ownership and plain(v['description'])
             and type(v['paths']) is list and 0<len(v['paths'])<=8 and type(v['depends_on']) is list
             and all(isinstance(x,str) for x in v['depends_on']), 'task must belong to a planned module')
        need(not bounded or len(v['paths']) == 1, 'bounded task requires one approved path')
        for file in v['paths']:
            need(approved_paths is None or file in approved_paths, "task exceeds exact adaptive approved write scope")
            need(validpath(file) and prodpath(file) and file in tracked and any(
                file == root or file.startswith(root.rstrip('/') + '/') for root in ownership[v['module']]),
                'write proposal outside current production module')
            if bounded:
                raw_text(repo,bounded_pin(repo,revision,file))
            else:
                pin_blob(repo,revision,file)
        need(len(set(v['paths']))==len(v['paths']),'duplicate source path')
        actions[v['id']]=v
    need(len({p for task in tasks for p in task['paths']}) == sum(len(task['paths']) for task in tasks),
         'two implementation roles cannot own the same write path')
    for v in links:
        need(as_fields(v,'provider consumer contract') and isinstance(v['provider'],str)
             and isinstance(v['consumer'],str) and v['provider'] in ownership and v['consumer'] in ownership
             and v['provider']!=v['consumer'] and plain(v['contract']), 'invalid module contract')
    for u in unknown:
        need(plain(u),'invalid unknown')
    seen=set()
    while len(seen)<len(actions):
        possible={tag for tag,v in actions.items() if set(v['depends_on'])<=seen}-seen
        need(possible, 'dependency cycle/settings unknown')
        seen.update(possible)


def review_valid(result, plan_id, repo, revision, bounded_scopes=()):
    fields = 'decision plan_id facts unknowns reason' + (' bounded_approvals' if bounded_scopes else '')
    need(as_fields(result,fields) and result['plan_id']==plan_id
         and result['decision'] in ('accept','block') and type(result['facts']) is list
         and 0<len(result['facts'])<=24 and type(result['unknowns']) is list and plain(result['reason'])
         and all(plain(u) for u in result['unknowns']), 'review does not bind the exact plan')
    if bounded_scopes:
        need(result['bounded_approvals'] == (list(bounded_scopes) if result['decision']=='accept' else []),
             'independent review must explicitly approve every exact bounded task/path/blob')
    by_path = {x['path']:x['base_blob'] for x in bounded_scopes}
    for f in result['facts']:
        need(as_fields(f,'path line message') and validpath(f['path']) and type(f['line']) is int
             and f['line']>=1 and plain(f['message']), 'review citation invalid')
        blob = (bounded_pin(repo,revision,f['path']) if f['path'] in by_path else pin_blob(repo,revision,f['path']))['blob']
        need(f['path'] not in by_path or blob == by_path[f['path']], 'bounded review evidence drift')
        need(f['line']<=len(local_git(repo,'cat-file','blob',blob).splitlines()), 'review citation line missing')
    if bounded_scopes and result['decision'] == 'accept':
        need(set(by_path) <= {f['path'] for f in result['facts']}, 'bounded approval requires a source citation for every large path')


def revised_fields(base, **values):
    return base | values


def tick(out):
    raw=out.conn.execute('SELECT body FROM pipeline WHERE id=1').fetchone()
    need(raw,'missing blind pipeline')
    s=json.loads(raw[0]); phase=s['phase']; base=s['base']; repo=Path(base['repo'])
    revision, _, _=out.current()
    if phase in ('accepted','blocked'):
        return s
    from .autonomy_host import awaiting_approval
    if awaiting_approval(out.conn,s['job']):
        return s
    response=out.observed_result(s['job'])
    if response is None:
        return s
    if base.get('adaptive_task'):
        # The wrapper stages bytes only. Every actual full consumption, even
        # via the legacy CLI, rechecks the original frozen clean checkout.
        from .task import exact_checkout
        exact_checkout(repo,revision,base['source_tree'])
    r=response['result']
    bounded_enabled = base.get('allow_bounded_candidates') is True
    if phase=='planner':
        is_block = type(r) is dict and 'decision' in r
        try:
            if is_block:
                planner_block_valid(r)
            else:
                plan_valid(r,repo,revision,bounded_enabled,base.get("adaptive_task",{}).get("approved_paths"))
        except (ValueError, TypeError, KeyError) as exc:
            failures=s.setdefault('planner_rejections',[])
            failure=dict(job=s['job'],receipt_id=sha(response),reason=str(exc))
            failures.append(failure)
            out.log('planner_rejected',s['job'],json.dumps(failure,sort_keys=True))
            if len(failures)>2:
                out.conn.execute("UPDATE jobs SET status='retired' WHERE job=?",(s['job'],))
                s.update(phase='blocked',reason='planner correction budget exhausted')
            else:
                out.advance(revision,reason='schema/scope validation rejected planner result')
                s['job']=out.issue(role='planner',kind='blind_requirement_plan',payload=base | dict(planner_outcomes=planner_outcomes(bounded_enabled),
                    correction=dict(rejected_job=failure['job'], reason=failure['reason'],
                        rule=('Return a complete new plan with task paths inside the referenced module, or '
                              'a strict blocked result with only decision, reason_code and explanation. '
                              'Do not pad scopes or include authorization in the result.'))),
                    logical='planner-correction:'+str(len(failures)))['job_id']
            out.conn.execute('UPDATE pipeline SET body=? WHERE id=1',(encoded(s),))
            return s
        if is_block:
            # The exact reply is sealed by the outbox in the same DB transaction.
            # Stopping does not create an approval, a reviewer job or a candidate.
            need(out.accept(s['job'],validate=lambda x: need(x==r,'planner file changed')),
                 'planner file disappeared')
            block = dict(reason_code=r['reason_code'], explanation=r['explanation'],
                         receipt_id=sha(response))
            out.log('planner_blocked',s['job'],json.dumps(block,sort_keys=True))
            s.update(phase='blocked',reason='planner reported a blocker',planner_block=block)
        else:
            out.accept(s['job'],validate=lambda x: need(x==r,'planner file changed'))
            plan_id=sha(r); s.update(plan=r,plan_id=plan_id,phase='reviewer')
            scopes=planner_scopes(r,repo,revision)
            extra={'bounded_scopes':scopes,'bounded_profile':profile()} if scopes else {}
            s['job']=out.issue(role='reviewer',kind='independent_plan_check',
                payload=revised_fields(base,plan=r,plan_id=plan_id,**extra),logical='reviewer')['job_id']
    elif phase=='reviewer':
        scopes=planner_scopes(s['plan'],repo,revision)
        need(bounded_enabled or not scopes, 'bounded profile was not explicitly enabled')
        review_valid(r,s['plan_id'],repo,revision,scopes)
        out.accept(s['job'],validate=lambda x: need(x==r,'review file changed'))
        if r['decision']!='accept':
            s.update(phase='blocked',reason=r['reason'])
        else:
            s.update(review=r,done=[],candidate_commit=revision,candidate_tree=base['source_tree'])
            next_job(out,s)
    elif phase=='implementer':
        task=next(t for t in s['plan']['tasks'] if t['id']==s['task'])
        if task.get('result_mode') == MODE:
            need(bounded_enabled and type(r) is dict and plain(r.get('summary')),
                 'bounded candidate requires separate enabled result and summary')
            authority=s['bounded_active']
            head=(s.get('provenance') or {}).get('original_commit') or revision
            built=bounded_build(repo,out.root,authority,r,head)
            need(out.accept(s['job'],validate=lambda x: need(x==r,'bounded worker file changed')),
                 'bounded worker result disappeared')
            s.update(candidate_commit=built['commit'],candidate_tree=built['tree'])
            s.pop('bounded_active')
            s['done'].append(dict(id=task['id'],job=response['job_id'],paths=built['changed_paths'],
                                  commit=built['commit'],tree=built['tree'],worker_slot=s.get('worker_slot',0),
                                  result_mode=MODE, bounded_result=built))
        else:
            need(as_fields(r,'candidate_commit candidate_tree files summary') and plain(r['summary'])
                 and (r['candidate_commit'],r['candidate_tree'])==(s['candidate_commit'],s['candidate_tree'])
                 and type(r['files']) is list and 0<len(r['files'])<=len(task['paths']), 'invalid implementation result')
            work=[]
            for f in r['files']:
                need(as_fields(f,'path content_b64') and f['path'] in task['paths'] and type(f['content_b64']) is str,
                     'candidate outside exact authorized task paths')
                data=base64.b64decode(f['content_b64'],validate=True)
                need(len(data)<=96000 and base64.b64encode(data).decode()==f['content_b64'],'candidate byte cap/encoding')
                work.append((f['path'],data))
            need(len({p for p,_ in work})==len(work),'duplicate candidate path')
            commit,tree=s['candidate_commit'],s['candidate_tree']
            for path,data in sorted(work):
                built=build_candidate(repo,out.root,dict(source_commit=commit,source_tree=tree,proposed_path=path),data)
                commit,tree=built['commit'],built['tree']
            out.accept(s['job'],validate=lambda x: need(x==r,'worker file changed'))
            s.update(candidate_commit=commit,candidate_tree=tree)
            s['done'].append(dict(id=task['id'],job=response['job_id'],paths=[p for p,_ in sorted(work)],commit=commit,tree=tree,
                                      worker_slot=s.get('worker_slot',0)))
        next_job(out,s)
    elif phase=='examiner':
        # An adaptive task may require an actual pre-sealed oracle in addition
        # to independent examiner judgment. Worker output cannot populate it.
        oracle=base.get('adaptive_task',{}).get('oracle')
        if oracle:
            table=out.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='adaptive_oracle'").fetchone()
            row=out.conn.execute('SELECT body FROM adaptive_oracle WHERE job=?',(s['job'],)).fetchone() if table else None
            if row is None:return s
            actual=json.loads(row[0]);need(actual['job_id']==s['job'] and actual['commit']==s['candidate_commit'] and
                actual['tree']==s['candidate_tree'] and actual['oracle_sha256']==oracle['sha256'] and
                actual['capability']==oracle['capability'] and actual['reason']!='guard_unavailable',
                'adaptive oracle proof does not bind current examiner candidate')
            required={x['id']:x['passed'] for x in actual['checks']}
            if actual['passed']:
                need(list(required)==oracle['checks'] and all(required.values()),'adaptive oracle checks drifted')
            else:
                need(r.get('decision')=='fail','failed presealed oracle cannot be overridden by examiner')
                required|={k:False for k in oracle['checks'] if k not in required}
            need(type(r.get('checks')) is list and all(type(x) is dict and type(x.get('id')) is str for x in r['checks']) and
                len({x['id'] for x in r['checks']})==len(r['checks']) and
                all(any(x.get('id')==k and x.get('passed') is v for x in r['checks']) for k,v in required.items()),
                'independent examiner must include exact observed presealed oracle checks')
        need(as_fields(r,'decision candidate_commit candidate_tree evidence_id summary checks') and plain(r['summary'])
             and is_tag(r['evidence_id']) and r['decision'] in ('pass','fail')
             and (r['candidate_commit'],r['candidate_tree'])==(s['candidate_commit'],s['candidate_tree'])
             and type(r['checks']) is list and 0<len(r['checks'])<=120 and all(
                as_fields(x,'id passed') and is_tag(x['id']) and type(x['passed']) is bool for x in r['checks']),
             'examiner result not bound to an exact candidate tree with checks')
        need((r['decision']=='pass')==all(x['passed'] for x in r['checks']),'verdict inconsistent with checks')
        if s.get('reexamination'):
            old=s['reexamination']['previous_failure']
            prior={x['id'] for x in old['checks']}
            fresh={x['id'] for x in r['checks']}
            need(prior <= fresh and len(fresh)==len(r['checks']) and r['evidence_id']!=old['evidence_id'],
                 'reexamination must repeat every original check ID without duplicates and use fresh evidence')
        out.accept(s['job'],validate=lambda x: need(x==r,'examiner result changed'))
        s.update(phase='accepted' if r['decision']=='pass' else 'blocked',acceptance=r)
    out.conn.execute('UPDATE pipeline SET body=? WHERE id=1',(encoded(s),))
    return s


def next_job(out,s):
    prior={d['id'] for d in s['done']}
    common=revised_fields(s['base'],plan_id=s['plan_id'],candidate_commit=s['candidate_commit'],candidate_tree=s['candidate_tree'])
    todo=[t for t in s['plan']['tasks'] if t['id'] not in prior]
    if todo:
        task=min((t for t in todo if set(t['depends_on'])<=prior),key=lambda t:t['id'])
        prior_by_id={d['id']:d for d in s['done']}
        handoffs=[dict(dependency=key, receipt=prior_by_id[key]['job'],
                       provider_commit=prior_by_id[key]['commit'], provider_tree=prior_by_id[key]['tree'],
                       contract_version=sha([s['plan_id'],s['plan']['links']])) for key in task['depends_on']]
        slot=len(s['done']) % 2
        s.update(phase='implementer',task=task['id'],worker_slot=slot)
        extra={}
        kind='implement_module'
        if task.get('result_mode') == MODE:
            need(s['base'].get('allow_bounded_candidates') is True, 'bounded profile disabled')
            path,=task['paths']
            pin=bounded_pin(Path(s['base']['repo']),s['candidate_commit'],path)
            scope=dict(task_id=task['id'],path=path,base_blob=pin['blob'])
            need(scope in s['review'].get('bounded_approvals',[]), 'bounded task path or reviewed blob drifted')
            authority=dict(result_mode=MODE,candidate_commit=s['candidate_commit'],
                           candidate_tree=s['candidate_tree'],path=path,base_blob=pin['blob'])
            authority['authorization_id']=sha([s['plan_id'],sha(s['review']),task['id'],authority])
            s['bounded_active']=authority
            extra=dict(bounded_authority=authority,bounded_profile=profile(),
                       result_fields=sorted([*authority,'hunks','summary']))
            kind='implement_module_bounded_hunks'
        s['job']=out.issue(role='implementer',kind=kind,payload=common | dict(
            task=task,links=s['plan']['links'],handoffs=handoffs,worker_slot=slot) | extra,logical='implement:'+task['id'])['job_id']
    else:
        s.update(phase='examiner')
        provenance=s.get('provenance') or {}
        scope=sorted(set(provenance.get('cumulative_paths',[])) | {p for a in s['done'] for p in a['paths']})
        extras=dict(scoped_paths=scope)
        if provenance:
            original=provenance['original_commit']
            names=local_git(Path(s['base']['repo']),'diff-tree','-r','--no-commit-id','--no-renames','--name-only','-z',
                            original,s['candidate_commit'])
            actual={p.decode('utf-8') for p in names.split(b'\0') if p}
            need(actual<=set(scope),'repair candidate exceeds cumulative reviewed scope')
            extras.update(original_commit=original)
        s['job']=out.issue(role='examiner',kind='independent_business_acceptance',payload=common | extras,logical='examiner')['job_id']


def advance(state):
    from .autonomy_interrupt import audit_retired
    out=Outbox(state)
    try:
        with out.transaction():
            audit_retired(out)
            result=tick(out)
        out.publish_pending()
        return result
    finally:
        out.conn.close()


def main(argv=None):
    p=argparse.ArgumentParser(description='Advance one blind actor pipeline step')
    p.add_argument('--state',required=True)
    a=p.parse_args(argv)
    try:
        s=advance(a.state)
        print(json.dumps({k:v for k,v in s.items() if k in ('phase','job','candidate_commit','candidate_tree','acceptance','planner_block')}))
        return 0
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,subprocess.SubprocessError) as exc:
        p.exit(2,f'CPC blind pipeline rejected: {exc}\n')
