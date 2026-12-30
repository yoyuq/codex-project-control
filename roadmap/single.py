"""One supervised, persistent Python defect repair, from original brief to verified delivery."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from types import SimpleNamespace

from .knowledge_adapter import Snapshot
from . import impact, obligations, acceptance, contract, delivery, host_adapter, task, workspace_delivery as workspace
from .contract import Blocked
from .implementation_handoff import DENIED_TEXT
from .requirement_intake import local_git, local_git_env, local_git_executable
from .task import need, rawsha, sha
from .task_capabilities import oracle_runner
from .windows_paths import reject_reparse

SCHEMA = 'cpc.single.v1'
READ_ONLY = obligations.READ_ONLY


def mirror(repo, pin, root):
    copy = root/'checkout'
    if not copy.exists():
        env = local_git_env()
        scratch = root/'checkout.tmp'
        if scratch.exists():
            # Never discard an orphaned checkout after a crash.
            scratch=root/('checkout.'+os.urandom(8).hex()+'.tmp')
        # Copy only reachable objects. Direct plumbing avoids transport helpers,
        # hard links, hooks and accidental reuse of another checkout's refs.
        def git(*args,stdin=None,stdout=subprocess.PIPE,data=None):
            proc=subprocess.run([local_git_executable(),'-c','core.hooksPath='+os.devnull,
                                 '-c','core.fsmonitor=false',*args],env=env,stdin=stdin,
                                stdout=stdout,stderr=subprocess.PIPE,input=data,timeout=120)
            need(not proc.returncode,'pinned Git copy failed: '+proc.stderr.decode('utf8','replace')[-300:])
            return proc.stdout
        need(re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}',pin),'invalid mirror revision')
        git('init','-q','--template=','--object-format='+('sha256' if len(pin)==64 else 'sha1'),str(scratch))
        with tempfile.TemporaryFile(dir=root) as pack:
            git('-C',str(repo),'pack-objects','--revs','--stdout',data=(pin+'\n').encode(),stdout=pack)
            pack.seek(0)
            git('-C',str(scratch),'index-pack','--stdin',stdin=pack)
        git('-C',str(scratch),'-c','core.autocrlf=false','checkout','--detach',pin)
        need(task.exact_checkout(scratch)[0]==pin,'copied checkout differs from requested revision')
        scratch.rename(copy)
    reject_reparse(copy)
    need(not copy.is_symlink() and task.exact_checkout(copy)[0]==pin,'mirror baseline changed')
    return copy


def report(flow):
    if flow.get('phase')=='completed' and 'obligations' not in flow:
        flow=flow | dict(phase='legacy_completed_unchecked',reason_code='legacy_scope_unknown',
                         next_action='review_original_request')
    if flow.get('phase')=='completed' and 'obligations' in flow:
        try:
            artifact=Path(flow['patch']['path'])
            reject_reparse(artifact)
            need(not artifact.is_symlink() and rawsha(artifact.read_bytes())==flow['patch']['sha256'],'patch changed')
            need(flow['receipt']==receipt(flow),'delivery evidence changed')
            if flow['output']['applied']:
                need(all(workspace.signature(workspace.snapshot(Path(flow['repo']),path))==digest
                         for path,digest in flow['delivered'].items()),'delivered files changed')
        except (ValueError,KeyError,TypeError,OSError) as exc:
            flow=flow | dict(phase='delivery_drift',reason_code='delivery_drift',
                             next_action='reconcile_delivery',message=str(exc))
    return {k:v for k,v in flow.items() if k in
            ('schema','request_id','phase','reason_code','message','next_action','pin','target_mode',
             'attempts','coverage','patch','journal','state','review_kind','history','baseline_checks',
             'output','question','obligations','delivered','intent','receipt','failed_checks','last_failure')}


def receipt(flow):
    return sha([flow[k] for k in ('request_id','brief','intent','plan','pin','target_mode','delivered',
                                   'patch','output','coverage','obligations')])


def save(root, flow):
    task.atomic(root/'flow.json',flow)


def record(root, flow, phase, action, message):
    flow.update(phase=phase,next_action=action,message=message,reason_code=phase)
    flow['history'].append(phase)
    save(root,flow)


def checkpoint(root, flow):
    control = root/'control.json'
    if control.exists():
        op = task.read_json(control)['op']
        if op in ('pause','cancel'):
            raise Blocked('paused' if op=='pause' else 'cancelled','Stopped at a safe step boundary.')


def read_original(repo, pin, plan):
    paths = [plan['path'], plan['test'], *plan.get('documents',{})]
    return {p:local_git(repo,'show',pin+':'+p) if local_git(repo,'ls-tree','-z',pin,'--',p)
            else None for p in paths}


def check_guard(proof,operation):
    if proof.get('reason')=='guard_unavailable':
        diagnostic=proof.get('diagnostic',{})
        fields=('stage','reason','exit','winerror','errno','hresult','elapsed_ms','total_ms','limit_ms')
        detail=' '.join(f'{k}={diagnostic[k]}' for k in fields if k in diagnostic)
        raise Blocked('blocked_capability',f'Protected execution unavailable during {operation}. {detail}'.strip())


def run_check(root, flow, repo, projection, *, baseline=False):
    plan = flow['plan']
    code = contract.oracle(plan,not baseline)
    ids = [c['id'] for c in plan['cases']] if baseline else obligations.check_ids(plan)
    need(rawsha(code)==flow['baseline_hash' if baseline else 'oracle_hash'], 'frozen check changed')
    proof = oracle_runner('oracle.python',repo,root,projection,code,ids)
    check_guard(proof,'baseline' if baseline else 'candidate')
    if proof.get('exit') != 0 or [item['id'] for item in proof['checks']] != ids:
        raise Blocked('invalid_check','Check execution did not produce the required observations.')
    return dict(passed=proof['passed'],checks=proof['checks'],guard=proof['guard'],sha256=rawsha(code),
                sources={p:rawsha(data) for p,data in projection.items()})


def setup(root, flow, repo, original, authorized):
    plan = flow['plan']
    script = contract.oracle(plan,True)
    need(rawsha(script)==flow['oracle_hash'],'oracle drift')
    path = root/'acceptance.py'
    if not path.exists():
        with path.open('xb') as f:
            f.write(script)
    need(not path.is_symlink() and path.read_bytes()==script,'frozen oracle modified')
    scope=plan.get('scope')
    test=plan['test'] if not scope or scope['write_test'] else None
    clauses=scope['intent']['clauses'] if scope else []
    args = SimpleNamespace(kind='change',brief=flow['brief'],repo=repo,state=root/'task',
                           write=[plan['path'],*plan.get('documents',{})],regression_test=test,scope=scope,read=list(flow.get('providers',{})),
                           oracle=path,oracle_kind='python',check=obligations.check_ids(plan),
                           worker='configured-host' if flow['host'] else 'local-operator',
                           force_complex=False,require=[],accept_local_supervisor=authorized,
                           request_id=flow['request_id'],deliverable=[r['id']+' '+r['text'] for r in clauses if r['kind']!='constraint'] or ['behavior','regression'],
                           constraint=['Preserve public signature and existing tests']+[r['id']+' '+r['text'] for r in clauses if r['kind']=='constraint'],assumption=[])
    from .coordinator import preflight
    from .request_spec import build
    preview=preflight(args)
    if preview['issues'] or preview['mode']!='standard':
        raise Blocked('unsupported_scope',str(preview['issues'] or preview['mode']))
    if 'baseline_checks' not in flow:
        record(root,flow,'reproducing','run_baseline','Checking the original revision.')
        baseline=run_check(root,flow,repo,{plan['path']:original[plan['path']],
                             **{k:v.encode() for k,v in flow.get('providers',{}).items()}},baseline=True)
        flow['baseline_checks']=baseline['checks']
        flow['baseline_evidence']=baseline
        save(root,flow)
    if not any(not c['passed'] for c in flow['baseline_checks']):
        raise Blocked('not_reproduced','No failing example on the pinned source. Clarify the missing case.')
    task.start(args,spec=build(args),preview=preview)


def drive(root,flow,original,authorized):
    inner=root/'task'
    plan=flow['plan']
    path,test=plan['path'],plan['test']
    source=original[path].decode('utf8')
    extra=obligations.additions(plan,original)
    tests=extra.get(test,contract.regression(plan,''))
    writes=[path,*extra]
    with task.locked(inner):
        state=task.load(inner)
        req=state['request']
        need(req['spec']['request_id']==flow['request_id'] and req['commit']==flow['pin']
             and req['oracle']['sha256']==flow['oracle_hash'] and set(state['write'])==set(writes)
             and req.get('scope')==plan.get('scope')
             and state['route']['mode']=='standard','wrong task binding')
        for _ in range(18):
            checkpoint(root,flow)
            phase=state['phase']
            flow['attempts']=state['epoch']
            if phase=='awaiting_implementation':
                if state['epoch']>1:
                    from .project_metrics import event
                    event('retry',epoch=state['epoch'])
                record(root,flow,'implementing','prepare_candidate','Preparing a bounded candidate.')
                card=task.current_card(inner,state)
                if state['epoch']==1 and flow.get('retained'):
                    changed=flow['retained']['source']
                    need(rawsha(changed.encode())==flow['retained']['digest'],'retained source changed')
                elif flow['host']:
                    response=host_adapter.invoke(flow['host'],'implement',dict(
                        brief=flow['brief'],plan=plan,original=source,
                        providers=flow.get('providers',{}),input_commit=flow['pin'],epoch=state['epoch'],
                        card_id=card['card_id'],failed_checks=flow.get('failed_checks',[])))
                    changed=response['source']
                    need(isinstance(changed,str) and len(changed.encode())<=96000,'invalid host source')
                else:
                    changed=host_adapter.propose(plan,source,state['epoch']-1)
                files=[dict(path=p,content_b64=base64.b64encode(v.encode()).decode('ascii'))
                       for p,v in ({path:changed}|extra).items()]
                receipt=root/f"receipt-{state['epoch']}.json"
                task.atomic(receipt,dict(schema=task.RESULT,decision='candidate',files=files,
                            **{k:card[k] for k in ('task_id','epoch','card_id','worker')}))
                checkpoint(root,flow)
                task.submit(inner,state,SimpleNamespace(receipt=receipt,observed_worker=req['worker'],
                                                       accept_local_supervisor=authorized))
            elif phase=='awaiting_review':
                record(root,flow,'reviewing','review_candidate','Reviewing exact candidate changes.')
                c=state['candidate']
                changed=local_git(req['repo'],'show',c['commit']+':'+path).decode()
                for p,v in extra.items():
                    need(local_git(req['repo'],'show',c['commit']+':'+p)==v.encode(),'companion artifact changed')
                decision, reason=host_adapter.review(flow['reviewer'],plan,source,changed,tests,c)
                task.review(inner,state,SimpleNamespace(reviewer=flow['review_kind'],decision=decision,
                            commit=c['commit'],tree=c['tree'],reason=reason,accept_local_supervisor=authorized))
            elif phase in ('awaiting_verification','blocked_capability'):
                record(root,flow,'verifying','run_checks','Running frozen checks and regression tests.')
                task.verify(inner,state,SimpleNamespace(accept_local_supervisor=authorized))
                if state['phase']=='blocked_capability':
                    check_guard(state.get('verification') or {},'candidate')
                    raise Blocked('blocked_capability','Protected execution must be restored.')
            elif phase=='verifying':
                raise Blocked('uncertain_attempt','Reconcile the exact verification attempt with task recover before retrying.')
            elif phase=='needs_upgrade':
                proof=state.get('verification')
                if not proof:
                    raise Blocked('review_scope',state['upgrade']['reason'])
                flow['failed_checks']=[item['id'] for item in proof['checks'] if not item['passed']]
                flow['last_failure']=dict(epoch=state['epoch'],checks=flow['failed_checks'],reason=proof['reason'])
                if not acceptance.repair(inner,state):
                    raise Blocked('verification_failed','No safe local retry remains. Inspect failed checks.')
                record(root,flow,'repairing','prepare_candidate','Superseded the failed card. Frozen checks retained.')
            elif phase=='verified_candidate':
                outputs={p:local_git(req['repo'],'show',state['candidate']['commit']+':'+p) for p in writes}
                need(all(outputs[p]==v.encode() for p,v in extra.items()),'required artifact missing')
                return outputs, state['verification']
            else:
                raise Blocked(phase,'Reconcile the original task before resuming.')
    raise Blocked('budget_exhausted','Controller step limit reached.')


def execute(root, flow, authorized):
    checkpoint(root,flow)
    target=Path(flow['repo'])
    repo=mirror(target,flow['pin'],root)
    if 'plan' not in flow:
        if workspace.head(target)!=flow['pin']:
            raise Blocked('baseline_drift','Original checkout moved before planning.')
        record(root,flow,'planning','discover_contract','Locating the affected function and acceptance evidence.')
        intent=flow['intent']=obligations.parse(flow['brief'])
        if intent['target']=='patch' and flow['target_mode']!='patch':
            raise Blocked('scope_conflict','Patch only. Workspace writes forbidden.')
        if intent['target']=='workspace' and flow['target_mode']!='workspace':
            raise Blocked('workspace_authorization','Explicit workspace authorization required before dispatch')
        choose=(lambda op,data:host_adapter.invoke(flow['host'],op,data)) if flow['host'] else None
        snapshot=Snapshot(root/'knowledge',str(target),enabled=False)
        plan=contract.discover(repo,flow['pin'],flow['brief'],choose,flow.get('answer'),snapshot,trace=True)
        plan['documents']=intent['documents']
        original=read_original(repo,flow['pin'],plan)
        plan['scope']=obligations.bind(intent,plan,original)
        flow['providers']=impact.context(repo,flow['pin'],plan)
        flow.update(plan=plan,baseline_hash=rawsha(contract.oracle(plan,False)),
                    oracle_hash=rawsha(contract.oracle(plan,True)))
        flow['target']=workspace.initial(target,flow['pin'],{p:original[p] for p in plan['scope']['paths']}) if flow['target_mode']=='workspace' else None
        save(root,flow)
    plan=flow['plan']
    original=read_original(repo,flow['pin'],plan)
    need(flow.get('intent')==obligations.parse(flow['brief']) and
         plan.get('scope')==obligations.bind(flow['intent'],plan,original),'missing or changed authorization')
    need(flow['providers']==impact.context(repo,flow['pin'],plan),'dependency inputs changed')
    need(rawsha(original[plan['path']])==plan['source_sha256'],'source evidence drift')
    checkpoint(root,flow)
    if not (root/'task'/'task.json').exists():
        setup(root,flow,repo,original,authorized)
    outputs, proof=drive(root,flow,original,authorized)
    checkpoint(root,flow)
    patch=delivery.export_patch(root/'task',authorized)
    need(proof['tree']==patch['tree'] and proof['oracle_sha256']==flow['oracle_hash'],'candidate proof changed')
    flow['obligations']=obligations.verify(plan,original,outputs,proof,patch)
    flow['patch']=patch
    flow['delivered']={p:rawsha(v) for p,v in outputs.items()}
    flow['coverage']=[dict(id=c['id'],source=c['evidence'],line=c['line'],passed=True)
                      for c in plan['cases']]+[dict(id='regression',source=plan['test'] if plan['scope']['write_test'] else 'isolated',passed=True)]
    for i,p in enumerate(sorted(plan['documents'])):
        flow['coverage'].append(dict(id='document_'+str(i),source=p,passed=True))
    for key,p in zip(impact.checks(plan),impact.test_paths(plan)):
        flow['coverage'].append(dict(id=key,source=p,passed=True))
    if flow['target_mode']=='workspace':
        def verify_workspace(data):
            projection=dict(data)
            for p,expected in flow['providers'].items():
                raw=workspace.snapshot(target,p)
                need(raw is not None and raw.replace(b'\r\n',b'\n')==expected.encode().replace(b'\r\n',b'\n'),
                     'read dependency differs from verified baseline: '+p)
                projection[p]=raw
            return run_check(root,flow,repo,projection)
        checkpoint(root,flow)
        record(root,flow,'applying','apply_verified_candidate','Reconciling target files.')
        workspace.apply(target,flow,original,outputs,lambda:save(root,flow),
                        verify_workspace,lambda:checkpoint(root,flow))
    flow['output']=dict(paths=sorted(outputs),applied=flow['target_mode']=='workspace',
                        candidate_tree=patch['tree'],checks=proof['checks'],guard=proof['guard'])
    flow['receipt']=receipt(flow)
    record(root,flow,'completed','none','Workspace verified.' if flow['output']['applied'] else 'Verified patch exported.')



def initialize(args, root):
    need(task.plain(args.brief) and not DENIED_TEXT.search(args.brief), 'invalid or sensitive request')
    reject_reparse(args.repo)
    repo=Path(args.repo).resolve(strict=True)
    need(not root.is_relative_to(repo) and not repo.is_relative_to(root),'separate state directory required')
    need(Path(local_git(repo,'rev-parse','--show-toplevel').decode().strip()).samefile(repo),
         'expected exact project root')
    host=host_adapter.identity(args.host,repo,root)
    reviewer=host_adapter.identity(args.reviewer,repo,root)
    need((host,reviewer)==getattr(args,'expected_roles',(host,reviewer)),'configured roles changed during intake')
    need(not host or not reviewer or host['digest']!=reviewer['digest'],'reviewer must be separate from implementation')
    identity=dict(repo=str(repo),brief=args.brief,host=host,reviewer=reviewer,
                  target_mode='workspace' if args.apply else 'patch')
    if args.request_id:
        need(task.LABEL.fullmatch(args.request_id),'invalid request identifier')
        identity['message_id']=args.request_id
    if (root/'flow.json').exists():
        flow=task.read_json(root/'flow.json')
        need(flow.get('message_id')==args.request_id and all(flow[k]==v for k,v in identity.items()),'state belongs to a different request')
        return flow
    need({p.name for p in root.iterdir()}=={'.task.lock'},'fresh supervisor directory required')
    flow=dict(**identity,schema=SCHEMA,pin=workspace.head(repo),request_id=sha([str(root),identity]),
              state=str(root),attempts=0,history=[],review_kind='external-review' if reviewer else 'ast-policy')
    need(flow['pin']==getattr(args,'expected_pin',flow['pin']),'baseline moved during intake')
    record(root,flow,'queued','discover_contract','Request recorded.')
    return flow


def run(args):
    if args.op=='auto' and re.search(r'不(?:要)?写入|仅生成补丁|只(?:给|要|生成)补丁|patch only|do not apply',args.brief,re.I):
        args.apply=False
    if args.op=='auto' and READ_ONLY.search(args.brief):
        return dict(phase='host_read_only',next_action='answer_request',project_state_created=False)
    if args.op=='auto' and not args.state:
        project=Path(args.repo).resolve(strict=True)
        key=sha([str(project),workspace.head(project),args.brief,args.apply,args.host,args.reviewer,args.request_id])
        args.state=str(project.parent/'.cpc-runs'/key)
    reject_reparse(args.state)
    root=Path(args.state).resolve()
    need(not (root.parent.parent/'managed.json').exists(),'managed child requires project run')
    if args.op=='auto':
        need(args.accept_local_supervisor,'trusted local supervision required')
        repo=Path(args.repo).resolve(strict=True)
        need(not root.is_relative_to(repo) and not repo.is_relative_to(root),'separate state directory required')
        root.mkdir(mode=0o700,exist_ok=True)
    else:
        flow=task.read_json(root/'flow.json')
        need(flow['schema']==SCHEMA and flow['state']==str(root),'foreign or moved request')
        if args.op=='status' or flow['phase'] in ('completed','cancelled'):
            return report(flow)
    need(args.accept_local_supervisor,'trusted local supervision required')
    if args.op in ('pause','cancel'):
        control=root/'control.json'
        if control.exists() and task.read_json(control)['op']=='cancel':
            return report(flow) | dict(next_action='cancel_requested')
        task.atomic(control,dict(op=args.op))
        return report(flow) | dict(next_action=args.op+'_requested')
    with task.locked(root):
        flow=initialize(args,root) if args.op=='auto' else task.read_json(root/'flow.json')
        if flow['phase'] in ('completed','cancelled'):
            return report(flow)
        if args.op=='resume':
            if args.answer is not None:
                from .obligations import DENY, ONLY, ACTION
                need(not any(regex.match(args.answer.strip()) for regex in (DENY,ONLY,ACTION))
                     and not READ_ONLY.search(args.answer),'clarification cannot change the requested scope')
                need(flow['phase']=='waiting_user' and 'plan' not in flow and task.plain(args.answer,2000)
                     and not DENIED_TEXT.search(args.answer),'no matching pending clarification')
                flow.setdefault('clarifications',[]).append(dict(question=flow.pop('question'),answer=args.answer))
                flow['answer']=args.answer
                record(root,flow,'clarified','discover_contract','Resuming the original request with clarification.')
            flag=root/'control.json'
            if flag.exists() and task.read_json(flag)['op']=='pause':
                flag.unlink()
        try:
            if (root/'control.json').exists() and task.read_json(root/'control.json')['op']=='cancel':
                host_adapter.cancel_pending(root/'exchange',flow['request_id'],[flow['host'],flow['reviewer']])
            with host_adapter.channel(root/'exchange',flow['request_id']):
                execute(root,flow,args.accept_local_supervisor)
        except (ValueError,OSError,KeyError,TypeError,SyntaxError,subprocess.SubprocessError) as exc:
            code=exc.code if isinstance(exc,Blocked) else 'execution_blocked'
            phase='partial' if flow.get('patch') else 'blocked'
            if code in ('paused','cancelled','approval_wait','running'):
                phase=code
            if code in ('ambiguous_requirements','missing_contract') and 'plan' not in flow:
                phase='waiting_user'
            record(root,flow,phase,'clarify_requirement' if phase=='waiting_user' else
                   'none' if phase=='cancelled' else 'inspect_and_resume',str(exc)[:600])
            flow['reason_code']=code
            if phase=='waiting_user':
                flow['question']=str(exc)[:600]
            save(root,flow)
        return report(flow)


def main(argv):
    parser=argparse.ArgumentParser(prog='cpc')
    sub=parser.add_subparsers(dest='op',required=True)
    for op in ('auto','resume','status','pause','cancel'):
        command=sub.add_parser(op)
        command.add_argument('--state',required=op!='auto')
        if op!='status':
            command.add_argument('--accept-local-supervisor',action='store_true')
        if op=='resume':
            command.add_argument('--answer')
        if op=='auto':
            command.add_argument('--brief',required=True)
            command.add_argument('--request-id',help='independent intake identifier supplied by the host')
            command.add_argument('--repo',default='.')
            command.add_argument('--apply',action='store_true',help='apply only after scope checks and verification')
            command.add_argument('--host',help='explicit trusted Python planning and implementation adapter')
            command.add_argument('--reviewer',help='separate trusted Python review adapter')
    args=parser.parse_args(argv)
    try:
        result=run(args)
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
        parser.exit(2,f'CPC single request rejected: {exc}\n')
    print(json.dumps(result,ensure_ascii=False,sort_keys=True))
    if args.op in ('status','pause','cancel') or result['phase'] in ('completed','host_read_only'):
        return 0
    return 1
