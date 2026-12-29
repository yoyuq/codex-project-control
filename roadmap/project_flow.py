"""Versioned orchestration of scoped and independently planned Python work in one project."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import re
import subprocess
import sys

from . import autonomy_compose as composition
from . import scheduling
from .knowledge_adapter import Snapshot
from . import contract, delivery, host_adapter, single, task
from .contract import Blocked
from .implementation_handoff import DENIED_TEXT
from .requirement_intake import local_git
from .task import atomic, need, plain, rawsha, read_json, sha
from .workspace_delivery import head

ID = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,46}\Z')
SCHEMA = 'cpc.managed-project.v2'


def save(root, project):
    atomic(root/'managed.json', project)


def lane_root(root, lane):
    return root/'requests'/(lane['id'] + '.' + str(lane['generation']))


def key(project, lane):
    return sha([project['project_id'],lane['id'],lane['generation'],lane['brief'],lane['deps'],
                lane['mode'],project['pin']])


def start(root, args):
    repo=Path(args.repo).resolve(strict=True)
    need(not root.is_relative_to(repo) and not repo.is_relative_to(root),'project state overlaps target')
    need(Path(local_git(repo,'rev-parse','--show-toplevel').decode().strip()).samefile(repo),'exact Git root required')
    need(not (root/'managed.json').exists() and {p.name for p in root.iterdir()}=={'.task.lock'},
         'use a fresh project directory')
    actors={role:host_adapter.identity(getattr(args,role),repo,root)
            for role in ('host','reviewer','examiner','integrator')}
    digests=[v['digest'] for v in actors.values() if v]
    need(len(digests)==len(set(digests)), 'project roles require distinct adapters')
    pin=head(repo)
    p=dict(schema=SCHEMA,root=str(root),repo=str(repo),pin=pin,
           tree=local_git(repo,'rev-parse',pin+'^{tree}').decode().strip(),
           actors=actors,project_id=sha([str(root),str(repo),pin,actors]),lanes={},history=[],final=None)
    save(root,p)
    return p


def check_graph(lanes):
    complete=set()
    while len(complete)<len(lanes):
        ready={n for n,l in lanes.items() if set(l['deps'])<=complete} - complete
        need(ready,'unknown or cyclic dependency')
        complete.update(ready)


def revise(project, args):
    lanes=project['lanes']
    name=args.id
    need(not single.READ_ONLY.search(args.brief),'read-only request cannot authorize changes')
    need(ID.fullmatch(name) and plain(args.brief) and not DENIED_TEXT.search(args.brief),'invalid project request')
    old=lanes.get(name)
    deps=sorted(set(args.depends_on if args.depends_on is not None else old['deps'] if old else []))
    mode=args.mode or (old['mode'] if old else 'local')
    if args.op=='change':
        need(old and args.generation==old['generation'],'stale request generation')
    if old and old['brief']==args.brief and old['deps']==deps and old['mode']==mode:
        return
    if args.op=='add':
        need(not old and len(lanes)<32 and name.casefold() not in {k.casefold() for k in lanes},'different or duplicate request ID')
    affected={name}
    while True:
        more={n for n,row in lanes.items() if set(row['deps']) & affected}-affected
        if not more:
            break
        affected |= more
    retired=[]
    for n in sorted(affected):
        row=lanes.get(n)
        if row:
            need(not list(host_adapter.pending(lane_root(Path(project['root']),row)/'exchange',row['job']))
                 and row['phase']!='in_flight',
                 'reconcile the original host before retiring its work')
            retired.append(dict(id=n,job=row['job'],generation=row['generation'],phase=row['phase'],
                                brief=row['brief'],receipt=row.get('seal')))
        new=dict(id=n,brief=args.brief if n==name else row['brief'],generation=row['generation']+1 if row else 1,
                 deps=deps if n==name else row['deps'],mode=mode if n==name else row['mode'],phase='queued')
        new['job']=key(project,new)
        lanes[n]=new
    check_graph(lanes)
    project['history'].append(dict(op=args.op,id=name,retired=retired,
                  retained={n:l['job'] for n,l in lanes.items() if n not in affected},
                  previous_final=(project.get('final') or {}).get('composition_id')))
    project['final']=None


def approved(actor, action, data):
    if not actor:
        raise Blocked('missing_host', f'{action} requires an independent configured host.')
    answer=host_adapter.invoke(actor,action,data)
    need(plain(answer.get('reason'),1000),'independent review needs a reason')
    if answer.get('decision')!='accept':
        raise Blocked('review_rejected',answer['reason'])
    return answer


def plan_lane(root, project, lane, repo, cache):
    path=lane_root(root,lane)
    actors=project['actors']
    if (path/'flow.json').exists():
        flow=read_json(path/'flow.json')
        need(flow['request_id']==lane['job'] and flow['pin']==project['pin'],'stale work plan')
        return flow
    if not actors['examiner'] or not actors['integrator']:
        raise Blocked('missing_host','Configure independent examiners before dispatch.')
    if lane['mode']=='full' and not all(actors.values()):
        raise Blocked('missing_host','Full plans require an implementation host, independent reviewer and both examiners.')
    choose=(lambda op,data:host_adapter.invoke(actors['host'],op,data)) if actors['host'] else None
    index=Snapshot(root/'knowledge',project['repo'],cache)
    try:
        plan=contract.discover(repo,project['pin'],lane['brief'],choose,knowledge=index)
    finally:
        lane['knowledge']=index.stats
    originals=single.read_original(repo,project['pin'],plan)
    approval=None
    if lane['mode']=='full':
        approval=approved(actors['reviewer'],'review_plan',dict(job=lane['job'],plan=plan,
                       brief=lane['brief'],paths=[plan['path'],plan['test']],
                       operation='create' if originals[plan['test']] is None else 'append',
                       required=['behavior','regression'],dependencies=lane['deps'],inputs=lane['inputs']))
    flow=dict(schema=single.SCHEMA,managed=True,providers=project.get('providers',{}),plan=plan,pin=project['pin'],brief=lane['brief'],request_id=lane['job'],
              target_mode='patch',history=[],attempts=0,state=str(path),repo=str(repo),
              review_kind='external-review' if actors['reviewer'] else 'ast-policy',
              host=actors['host'],reviewer=actors['reviewer'],approval=approval,
              baseline_hash=rawsha(contract.oracle(plan,False)),oracle_hash=rawsha(contract.oracle(plan,True)))
    single.record(path,flow,'planned','prepare_checks','Scope bound to current project generation.')
    return flow


def guarded_exam(root, repo, projection, plans, extra):
    """Run frozen cases and extra independent exam cases in a fresh combined projection."""
    from .task_capabilities import oracle_runner
    code=['import json, importlib, runpy','checks=[]']
    ids=[]
    need(set(extra)==set(plans),'independent exam must cover every included request')
    for name,plan in sorted(plans.items()):
        cases=extra[name]
        need(type(cases) is list and 1<=len(cases)<=20,'independent cases required')
        code.append(f"fn=getattr(importlib.import_module({plan['module']!r}),{plan['function']!r})")
        for i,c in enumerate(plan['cases']+cases):
            need(type(c) is dict and type(c.get('args')) is list and 'expected' in c,'invalid independent example')
            expected=c['expected']
            k=f'{name}_{i}'
            ids.append(k)
            code.append(f"value=fn(*{c['args']!r})\nexpected={expected!r}\nchecks.append(dict(id={k!r},passed=type(value) is type(expected) and value==expected))")
        k=name+'_regression'
        ids.append(k)
        code.append(f'''tests=runpy.run_path({plan['test']!r})
for name in sorted(tests):
    if name.startswith("test_") and callable(tests[name]):
        tests[name]()
checks.append(dict(id={k!r},passed=callable(tests.get({plan["test_name"]!r}))))''')
    code.append('print(json.dumps(dict(checks=checks)))')
    data='\n'.join(code).encode()
    need(len(data)<=96000 and 0<len(ids)<=120 and sum(map(len,projection.values()))<=1_000_000,
         'independent projection exceeds verification budget')
    proof=oracle_runner('oracle.python',repo,root,projection,data,ids)
    if not proof['passed']:
        raise Blocked('independent_exam_failed',proof['reason'])
    return dict(checks=proof['checks'],guard=proof['guard'],script=rawsha(data),projection=sha(
        {p:rawsha(v) for p,v in projection.items()}))


def contents(repo, commit, paths):
    return {p:local_git(repo,'show',commit+':'+p) for p in paths}


def perform(root,project,lane,repo,flow,authorized):
    path=lane_root(root,lane)
    plan=flow['plan']
    originals=single.read_original(repo,project['pin'],plan)
    if not (path/'task/task.json').exists():
        single.setup(path,flow,repo,originals,authorized)
    outputs,proof=single.drive(path,flow,originals,authorized)
    patch=delivery.export_patch(path/'task',authorized)
    need(proof['oracle_sha256']==flow['oracle_hash'] and proof['tree']==patch['tree'] and set(outputs)==set(patch['changed_paths']),'candidate evidence mismatch')
    name=lane['id']
    exam=approved(project['actors']['examiner'],'examine',dict(job=lane['job'],brief=lane['brief'],
                  plan=plan,commit=patch['commit'],tree=patch['tree'],source=outputs[plan['path']].decode()))
    projection=outputs | {k:v.encode() for k,v in flow.get('providers',{}).items()}
    independently=guarded_exam(path,repo,projection,{name:plan},{name:exam.get('cases')})
    result=dict(id=name,phase='accepted',base_commit=project['pin'],base_tree=project['tree'],
                commit=patch['commit'],tree=patch['tree'],paths=patch['changed_paths'],impact_unknowns=[],
                job_id=lane['job'],acceptance=dict(decision='pass',candidate_commit=patch['commit'],
                candidate_tree=patch['tree'],evidence_id=sha([exam,independently]),summary=exam['reason'],
                checks=independently['checks']))
    record=dict(inputs=lane['inputs'],fact=result,proof=independently,exam=exam,plan=plan,approval=flow['approval'],
                added=originals[plan['test']] is None,task=sha(task.load(path/'task')))
    atomic(path/'accepted.json',record)
    return dict(phase='accepted',seal=sha(record),tree=patch['tree'],paths=patch['changed_paths'])


def checked(root,p,lane,repo):
    path=lane_root(root,lane)
    record=read_json(path/'accepted.json')
    fact=record['fact']
    need(lane['job']==key(p,lane)==fact['job_id'] and sha(record)==lane['seal']
         and sha(task.load(path/'task'))==record['task'],'lane acceptance or generation changed')
    need(record['inputs']==lane['inputs']=={d:p['lanes'][d]['job'] for d in scheduling.closure(p['lanes'],lane['id'])},'stale dependency generation')
    need(fact['tree']==lane['tree'] and fact['paths']==lane['paths'],'candidate changed since admission')
    need(lane['mode']!='full' or record['approval'],'missing plan approval')
    return record


def combine(p,repo,records):
    upstream={n:scheduling.closure(p['lanes'],n) for n in records if p['lanes'][n]['deps']}
    return composition.compose(repo,base_commit=p['pin'],base_tree=p['tree'],expected_lane_ids=sorted(records),
            lanes=[r['fact'] for r in records.values()],upstream=upstream,
            reviewed_tests={n:r['plan']['test'] for n,r in records.items() if r['added']})


def advance(root,p,repo,authorized,jobs,cache):
    lanes=p['lanes']
    for lane in lanes.values():
        if lane['phase']=='accepted':
            checked(root,p,lane,repo)

    def prepare(lane):
        path=lane_root(root,lane)
        path.mkdir(parents=True,exist_ok=True)
        parents=scheduling.closure(lanes,lane['id'])
        lane['inputs']={d:lanes[d]['job'] for d in parents}
        view=p.copy()
        source=repo
        if parents:
            records={n:checked(root,p,lanes[n],repo) for n in parents}
            c=combine(p,repo,records)
            source=path/'input'
            view.update(pin=c['candidate_commit'],tree=c['candidate_tree'])
            if not source.exists():
                local_git(repo,'-c','core.autocrlf=false','-c','core.hooksPath='+str(root/'no-hooks'),
                          'worktree','add','--detach',str(source),view['pin'])
            task.exact_checkout(source,view['pin'],view['tree'])
            paths=[r['plan']['path'] for r in records.values()]
            view['providers']={k:v.decode() for k,v in contents(repo,view['pin'],paths).items()}
        lane.update(input_tree=view['tree'],context_bytes=sum(len(v.encode()) for v in view.get('providers',{}).values()))
        with host_adapter.channel(path/'exchange',lane['job']):
            flow=plan_lane(root,view,lane,source,cache)
        need(flow['providers']==view.get('providers',{}),'stale provider projection')

        def worker():
            with host_adapter.channel(path/'exchange',lane['job']):
                return perform(root,view,lane,source,flow,authorized)
        return [flow['plan'][k] for k in ('path','test')],path,worker

    scheduling.schedule(lanes,jobs,prepare,lambda:save(root,p))


def finalize(root,p,repo):
    lanes=p['lanes']
    need(lanes and all(l['phase']=='accepted' for l in lanes.values()),'pending or failed project requirements')
    records={n:checked(root,p,l,repo) for n,l in lanes.items()}
    plans={n:r['plan'] for n,r in records.items()}
    c=combine(p,repo,records)
    modules=[dict(id=n,owner='project-host',paths=l['paths']) for n,l in lanes.items()]
    links=[dict(provider=d,consumer=n,contract=lanes[d]['job']) for n,l in lanes.items() for d in l['deps']]
    artifacts=composition.build_final_artifacts(repo,c,modules=modules,links=links)
    card=dict(plans=plans,candidate_commit=c['candidate_commit'],candidate_tree=c['candidate_tree'],
              composition_id=c['composition_id'],artifact_id=artifacts['artifact_id'])
    folder=root/'integration'/c['composition_id']
    folder.mkdir(parents=True,exist_ok=True)
    seal_path=folder/'receipt.json'
    if p.get('final'):
        need(p['final']['seal']==sha(read_json(seal_path)) and p['final']['composition_id']==c['composition_id'],
             'previous integration changed')
        target=folder/'project.patch'
        need(not target.is_symlink() and str(target)==p['final']['patch'] and
             rawsha(target.read_bytes())==read_json(seal_path)['patch']==p['final']['sha256'],'project patch changed')
        return
    projection=contents(repo,c['candidate_commit'],c['changed_paths'])
    p['integration_pending']=dict(folder=c['composition_id'],binding=sha(card))
    save(root,p)
    with host_adapter.channel(folder/'exchange',sha(card)):
        exam=approved(p['actors']['integrator'],'integrate',card)
    p.pop('integration_pending',None)
    save(root,p)
    evidence=guarded_exam(folder,repo,projection,plans,exam.get('cases',{}))
    verdict=dict(schema='cpc.project-integration-verdict.v1',decision='pass',examiner='integration-host',
                 evidence_id=sha([exam,evidence]),checks=evidence['checks'],
                 **{k:v for k,v in card.items() if k!='plans'})
    receipt=composition.verify_final(repo,c,artifacts,verdict,observed_examiner='integration-host',
                     excluded_actors=['project-host','examiner','reviewer'])
    patch=local_git(repo,'diff','--no-textconv','--no-ext-diff','--binary','--full-index','--no-renames',
                    '--src-prefix=a/','--dst-prefix=b/',p['pin'],c['candidate_commit'],'--')
    import tempfile
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        need(delivery.replay(repo,Path(tmp),p['pin'],patch)==c['candidate_tree'],'project patch replay mismatch')
    target=folder/'project.patch'
    if not target.exists():
        with target.open('xb') as f:
            f.write(patch)
    need(not target.is_symlink() and target.read_bytes()==patch,'unexpected existing project patch')
    sealed=dict(composition=c,artifacts=artifacts,verdict=verdict,proof=evidence,receipt=receipt,patch=rawsha(patch))
    atomic(seal_path,sealed)
    need(head(Path(p['repo']))==p['pin'],'checkout moved during integration')
    p['final']=dict(receipt,composition_id=c['composition_id'],seal=sha(sealed),
                    patch=str(target),sha256=rawsha(patch),applied=False)
    save(root,p)


def split(root,p,args):
    name=args.id
    need(ID.fullmatch(name) and plain(args.brief) and not single.READ_ONLY.search(args.brief)
         and not DENIED_TEXT.search(args.brief) and not contract.RISK.search(args.brief),'invalid parent request')
    parents=p.setdefault('requests',{})
    if name in parents:
        need(parents[name]['brief']==args.brief,'different parent request')
        return
    need(all(p['actors'].values()),'decomposition requires full host roles')
    binding=sha([p['project_id'],name,args.brief,p['pin']])
    with host_adapter.channel(root/'plans'/binding,binding):
        result=host_adapter.invoke(p['actors']['host'],'decompose',dict(id=name,brief=args.brief,pin=p['pin']))
        parts=result['parts']
        need(type(parts) is list and 1<=len(parts)<=16,'invalid task count')
        names=[part['id'] for part in parts]
        need(all(type(n) is str and ID.fullmatch(n) for n in names) and len(set(names))==len(names),
             'invalid task identifiers')

    graph={}
    for item in parts:
        n=item['id']
        deps=item['deps']
        need(type(deps) is list and set(deps)<=set(names),'foreign dependency')
        graph[n]=item
    check_graph(graph)
    full=[dict(id=name+'_'+n,brief=graph[n]['brief'],deps=[name+'_'+d for d in graph[n]['deps']])
          for n in sorted(names)]
    with host_adapter.channel(root/'plans'/binding,binding):
        approval=approved(p['actors']['reviewer'],'review_graph',dict(brief=args.brief,parts=full,pin=p['pin']))
    pending=set(names)
    while pending:
        for n in sorted(pending):
            item=graph[n]
            if pending.intersection(item['deps']):
                continue
            ident=name+'_'+n
            need(ident not in p['lanes'],'task identifier collision')
            revise(p,argparse.Namespace(op='add',id=ident,brief=item['brief'],mode='full',
                   depends_on=[name+'_'+d for d in item['deps']]))
            pending.remove(n)
    parents[name]=dict(brief=args.brief,parts=parts,approval=approval,binding=binding,
                       jobs={name+'_'+n:p['lanes'][name+'_'+n]['job'] for n in names})


def review_updates(root,p):
    for name,request in p.get('requests',{}).items():
        members=sorted(name+'_'+part['id'] for part in request['parts'])
        jobs={n:p['lanes'][n]['job'] for n in members}
        if request.get('jobs')==jobs:
            continue
        parts=[dict(id=n,brief=p['lanes'][n]['brief'],deps=p['lanes'][n]['deps']) for n in members]
        binding=sha([request['binding'],jobs])
        with host_adapter.channel(root/'plans'/binding,binding):
            request['approval']=approved(p['actors']['reviewer'],'review_graph',
                                        dict(brief=request['brief'],parts=parts,jobs=jobs,pin=p['pin']))
        request['jobs']=jobs
        save(root,p)


def refresh(root,p):
    repo=Path(p['repo'])
    pin=head(repo)
    if pin==p['pin']:
        return
    retired=[]
    for lane in p['lanes'].values():
        need(lane['phase'] not in ('in_flight','paused','cancelled','uncertain_attempt')
             and not list(host_adapter.pending(lane_root(root,lane)/'exchange',lane['job'])),
             'reconcile original work before changing baseline')
        retired.append(dict(lane))
    p['history'].append(dict(op='refresh',pin=p['pin'],retired=retired,previous_final=p['final']))
    p.update(pin=pin,tree=local_git(repo,'rev-parse',pin+'^{tree}').decode().strip(),final=None)
    for old in retired:
        lane={k:old[k] for k in ('id','mode','brief','deps')}
        lane.update(generation=old['generation']+1,phase='queued')
        lane['job']=key(p,lane)
        p['lanes'][lane['id']]=lane


def run(args):
    from .windows_paths import reject_reparse
    reject_reparse(args.state)
    root=Path(args.state).resolve()
    if args.op!='status':
        need(args.accept_local_supervisor,'local supervision must be explicitly enabled')
    if args.op=='init':
        need(not root.is_relative_to(Path(args.repo).resolve()),'project state overlaps target')
        root.mkdir(parents=True,exist_ok=True)
    with (nullcontext() if args.op=='status' else task.locked(root)):
        if args.op=='init':
            return start(root,args)
        p=read_json(root/'managed.json')
        need(p['schema']==SCHEMA and p['root']==str(root),'foreign project')
        check_graph(p['lanes'])
        for n,l in p['lanes'].items():
            need(ID.fullmatch(n) and n==l['id'] and key(p,l)==l['job'],'invalid project binding')
        if args.op=='status':
            return p
        if args.op=='probe':
            return {k:host_adapter.invoke(v,'capabilities',{}) if v else None for k,v in p['actors'].items()}
        if args.op=='run' and args.brief:
            args.id=args.id or 'R'+sha(args.brief)[:12]
        pending=p.get('integration_pending')
        if pending and (args.op in ('split','add','change','refresh') or
                        (args.op=='run' and args.brief and args.id not in p.get('requests',{}))):
            directory=root/'integration'/pending['folder']/'exchange'
            need(not list(host_adapter.pending(directory,pending['binding'])),'reconcile pending integration first')
            p.pop('integration_pending')
        if args.op=='split':
            split(root,p,args)
        elif args.op=='refresh':
            refresh(root,p)
        elif args.op=='recover':
            lane=p['lanes'][args.id]
            need(lane['generation']==args.generation and lane['phase'] in ('uncertain_attempt','in_flight'),
                 'wrong recovery generation or phase')
            inner=lane_root(root,lane)/'task'
            with task.locked(inner):
                state=task.load(inner)
                need(state['request']['spec']['request_id']==lane['job'],'foreign verifier')
                task.recover(inner,state,args)
            lane['phase']='queued'
        elif args.op in ('add','change'):
            revise(p,args)
        elif args.op in ('pause','cancel','resume'):
            lane=p['lanes'][args.id]
            need(lane['generation']==args.generation,'stale control action')
            if args.op=='resume':
                need(lane['phase']=='paused','request is not paused')
                lane['phase']=lane.pop('previous')
            else:
                need(lane['phase'] not in ('accepted','cancelled','paused'),'cannot stop request')
                if args.op=='cancel':
                    host_adapter.cancel_pending(lane_root(root,lane)/'exchange',lane['job'],p['actors'].values())
                lane['previous']=lane['phase']
                lane['phase']='paused' if args.op=='pause' else 'cancelled'
        else:
            target=Path(p['repo'])
            need(head(target)==p['pin'],'baseline drift, replan against the new checkout')
            if args.brief:
                split(root,p,args)
                save(root,p)
            review_updates(root,p)
            checkout=root/'baselines'/p['pin']
            checkout.mkdir(parents=True,exist_ok=True)
            repo=single.mirror(target,p['pin'],checkout)
            advance(root,p,repo,True,args.jobs,not args.no_cache)
            if p['lanes'] and all(l['phase']=='accepted' for l in p['lanes'].values()):
                finalize(root,p,repo)
        save(root,p)
        return p


def main(argv):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='op',required=True)
    for op in ('init','probe','split','refresh','recover','add','change','pause','resume','cancel','status','run'):
        q=commands.add_parser(op)
        q.add_argument('--state',required=True)
        if op!='status':
            q.add_argument('--accept-local-supervisor',action='store_true')
        if op=='split':
            q.add_argument('--id',required=True)
            q.add_argument('--brief',required=True)
        if op=='run':
            q.add_argument('--id')
            q.add_argument('--brief')
            q.add_argument('--jobs',type=int,choices=range(1,5),default=1)
            q.add_argument('--no-cache',action='store_true')
        if op=='init':
            q.add_argument('--repo',default='.')
            for actor in ('host','reviewer','examiner','integrator'):
                q.add_argument('--'+actor)
        if op in ('pause','resume','cancel','add','change','recover'):
            q.add_argument('--id',required=True)
        if op in ('pause','resume','cancel','change','recover'):
            q.add_argument('--generation',type=int,required=True)
        if op=='recover':
            q.add_argument('--attempt-id',required=True)
            q.add_argument('--note',required=True)
        if op in ('add','change'):
            q.add_argument('--brief',required=True)
            q.add_argument('--mode',choices=('local','full'))
            q.add_argument('--depends-on',action='append')
    args=parser.parse_args(argv)
    try:
        result=run(args)
    except (OSError,ValueError,TypeError,KeyError,SyntaxError,subprocess.SubprocessError) as exc:
        print(json.dumps(dict(phase=getattr(exc,'code','blocked'),reason=str(exc))))
        return 2
    print(json.dumps(result,sort_keys=True))
    return int(args.op=='run' and not result['final'])
