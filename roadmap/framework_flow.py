"""Natural language package repairs with independently pinned unittest contracts."""
import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
import difflib
import json
from pathlib import Path
import subprocess
import tempfile
import time

from . import framework_runtime as runtime, framework_repair as regions, host_adapter, model_worker
from .implementation_handoff import DENIED_TEXT
from .task import atomic, locked, need, plain, rawsha, read_json, sha, wire
from .obligations import READ_ONLY, TARGET
from .task_capabilities import RISK
from .windows_paths import reject_reparse


def catalog(sources):
    index={}
    for path,data in sorted(sources.items()):
        if DENIED_TEXT.search(data.decode('utf8')):
            continue
        names={}
        for obj in ast.parse(data).body:
            if isinstance(obj,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                names[obj.name]=[n.name for n in obj.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))]
        if names:
            index[path]=names
    need(index,'no eligible source definitions')
    return index


def allocate(tasks,index,problems):
    need(0<len(tasks)<=8,'unresolved package scope')
    assigned=[]
    paths=set()
    for row in tasks:
        path=row['path']
        need(path not in paths and row['symbol'] in index.get(path,{}),
             'unknown symbol or shared-file plan requires replanning')
        paths.add(path)
        need(row['failures'],'unverified task')
        assigned.extend(row['failures'])
    need(sorted(assigned)==sorted(problems),'partial or duplicated test ownership')


def replace(source,edits):
    spans=[]
    for edit in edits:
        old,new=edit['before'],edit['after']
        need(old and source.count(old)==1 and old!=new,'ambiguous or empty replacement')
        i=source.index(old)
        spans.append((i,i+len(old),new))
    need(spans,'no edits')
    limit=len(source)
    for i,end,new in sorted(spans,reverse=True):
        need(end<=limit,'overlapping replacements')
        source=source[:i]+new+source[end:]
        limit=i
    return source


def patch_for(repo,out,pin,changes,sources):
    content=[]
    for path,data in sorted(changes.items()):
        original=sources[path].decode()
        need(original.endswith('\n') and data.endswith(b'\n'),'unsupported file ending')
        content.extend(difflib.unified_diff(original.splitlines(True),data.decode().splitlines(True),
                                           fromfile='a/'+path,tofile='b/'+path))
    patch=''.join(content).encode()
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        index=Path(tmp)/'check'
        runtime.git(repo,'read-tree',pin,index=index)
        runtime.git(repo,'apply','--cached','--whitespace=error','-',index=index,data=patch)
        names=runtime.git(repo,'diff','--cached','--name-only',pin,index=index).decode().splitlines()
        need(sorted(names)==sorted(changes) and all(
            runtime.git(repo,'show',':'+p,index=index)==data for p,data in changes.items()),
             'delivery != validated candidate')
        tree=runtime.git(repo,'write-tree',index=index).decode().strip()
    return patch,tree


def lane(folder,binding,actors,row,profile,files,baseline,brief):
    path,symbol=row['path'],row['symbol']
    original=files[path].decode()
    snippet=regions.region(original,symbol)[1]
    need(len(snippet.encode())<=32000,'definition too large')
    plan=dict(task=row,request=brief,contract='Only this independent part of the request is assigned. '
              'Review the full provided definition for semantic compatibility and unrelated edits.')
    feedback=[]
    attempts=[]
    with host_adapter.channel(folder/'exchange',binding):
        for i in range(3):
            edits=host_adapter.invoke(actors['host'],'revise',dict(task=plan,source=snippet,
                                                               feedback=feedback))['edits']
            try:
                new=replace(snippet,edits)
                candidate=regions.splice(original,symbol,new).encode()
            except (ValueError,SyntaxError):
                feedback.append(dict(attempt=i,reason='Use unique literal anchors in the original. '
                                     'Preserve adjacent text, decorators, signatures, methods and imports.'))
                continue
            verdict=host_adapter.invoke(actors['reviewer'],'review',dict(
                plan=plan,original=snippet,source=new,regression='Independent frozen source tests follow.'))
            if verdict['decision']!='accept':
                feedback.append(dict(attempt=i,edits=edits,reason=verdict['reason']))
                continue
            proof=runtime.check(folder,files|{path:candidate},profile)
            attempts.append(proof['metrics'])
            atomic(folder/('proof-%d.json'%i),proof)
            need(proof['tests']==baseline['tests'] and proof['oracle']==baseline['oracle'],'suite drift')
            remaining={k:v for k,v in baseline['problems'].items() if k not in row['failures']}
            if proof['problems']==remaining:
                return path,candidate,dict(path=path,symbol=symbol,attempt=i+1,checks=attempts,
                                          expected_remaining=remaining,archive=proof['archive'])
            feedback.append(dict(attempt=i,edits=edits,observed=proof['problems'],expected=remaining))
    raise ValueError('repair exhausted for '+path)


def execute(args,repo,out,profile,actors):
    start=time.time_ns()
    original=runtime.git(repo,'status','--porcelain')
    files,sources=runtime.project(repo,out,profile)
    index=catalog(sources)
    base=runtime.check(out,files,profile)
    need(sorted(base['problems'])==sorted(profile['expected']) and base['problems'],
         'baseline does not reproduce exactly the approved failures')
    atomic(out/'baseline.json',base)
    binding=sha([args.brief,profile,actors,base['oracle'],base['archive']])
    with host_adapter.channel(out/'exchange',binding):
        if len(wire(index))>96000:
            chosen=host_adapter.invoke(actors['host'],'narrow',dict(
                brief=args.brief,paths=list(index),observations=base['problems']))['paths']
            index={path:index[path] for path in chosen}
            need(len(wire(index))<=96000,'selected definitions exceed the scoped prompt limit')
        feedback=[]
        for _ in range(3):
            tasks=host_adapter.invoke(actors['host'],'locate',dict(brief=args.brief,index=index,
                                            observations=base['problems'],feedback=feedback))['tasks']
            try:
                allocate(tasks,index,base['problems'])
            except ValueError as exc:
                feedback.append(dict(plan=tasks,reason=str(exc)))
                continue
            verdict=host_adapter.invoke(actors['reviewer'],'review_plan',dict(
                brief=args.brief,plan=tasks,paths=[t['path'] for t in tasks],required=base['problems'],
                dependencies='Require full coverage of the request and failing tests. Only independent '
                'repairs in separate files can execute. All tests will be run against each change and the union.'))
            if verdict['decision']=='accept':
                break
            feedback.append(dict(plan=tasks,reason=verdict['reason']))
        else:
            raise ValueError('independent plan review exhausted')
    def implement(pair):
        number,row=pair
        root=out/('lane-%d'%number)
        root.mkdir(exist_ok=True)
        return lane(root,sha([binding,row]),actors,row,profile,files,base,args.brief)
    with ThreadPoolExecutor(max_workers=min(len(tasks),args.jobs)) as pool:
        rows=list(pool.map(implement,enumerate(tasks)))
    changes={p:v for p,v,_ in rows}
    final=runtime.check(out,files|changes,profile)
    need(final['tests']==base['tests'] and final['oracle']==base['oracle'] and not final['problems'],
         'integration failed')
    patch,tree=patch_for(repo,out,profile['base'],changes,sources)
    need(runtime.git(repo,'status','--porcelain')==original and
         runtime.git(repo,'rev-parse','HEAD').decode().strip()==profile['base'],'checkout drift')
    result=dict(phase='completed',started_ns=start,finished_ns=time.time_ns(),parallel=min(len(tasks),args.jobs),
                modules=len(sources),baseline=base,lanes=[r for _,_,r in rows],final=final,
                patch_sha256=rawsha(patch),tree=tree)
    result['operations']=receipts(out)
    result['finished_ns']=time.time_ns()
    target=out/'delivery.patch'
    reject_reparse(target)
    if not target.exists():
        with target.open('xb') as stream:
            stream.write(patch)
    need(target.read_bytes()==patch,'changed patch')
    atomic(out/'complete.json',dict(value=result,digest=sha([binding,result])))
    return result


def receipts(out):
    result={}
    for folder in [out/'exchange',*out.glob('lane-*/exchange')]:
        for p in folder.glob('*.json'):
            reject_reparse(p)
            op=read_json(p)
            need(op['state']=='completed' and op['action_id']==p.stem==op['response']['action_id']
                 and sha(op['response'])==op['digest'],'unreconciled worker action')
            result[p.relative_to(out).as_posix()]=sha(op)
    need(result,'missing worker records')
    return result


def main(argv):
    parser=argparse.ArgumentParser(prog='cpc run',allow_abbrev=False)
    for key in ('repo','state','framework-profile','codex','brief'):
        parser.add_argument('--'+key,required=True)
    parser.add_argument('--accept-local-supervisor',action='store_true',required=True)
    parser.add_argument('--jobs',type=int,choices=range(1,5),default=2)
    args=parser.parse_args(argv)
    try:
        need(plain(args.brief) and not DENIED_TEXT.search(args.brief) and not RISK.search(args.brief)
             and not READ_ONLY.search(args.brief) and not TARGET.search(args.brief),
             'unsupported or sensitive request')
        for p in (args.state,args.repo,args.framework_profile):
            reject_reparse(p)
        repo=Path(args.repo).resolve(strict=True)
        out=Path(args.state).resolve()
        controls=Path(args.framework_profile).resolve(strict=True)
        need(not out.is_relative_to(repo) and not repo.is_relative_to(out) and not controls.is_relative_to(repo)
             and not controls.is_relative_to(out),'separate trusted profile and state required')
        need(Path(runtime.git(repo,'rev-parse','--show-toplevel').decode().strip()).samefile(repo),'Git root required')
        profile=read_json(controls)
        actors=model_worker.team(args.codex,repo,out,structured=True,package=True)
        request=sha([profile,actors,str(repo),args.brief,args.jobs])
        out.mkdir(mode=0o700,parents=True,exist_ok=True)
        with locked(out):
            marker=out/'framework.json'
            if not marker.exists():
                need({p.name for p in out.iterdir()}=={'.task.lock'},'fresh directory required')
                atomic(marker,dict(request=request))
            need(read_json(marker)==dict(request=request),'changed request or configuration')
            if (out/'complete.json').exists():
                reject_reparse(out/'delivery.patch')
                stored=read_json(out/'complete.json')
                result=stored['value']
                proof=result['baseline']
                bind=sha([args.brief,profile,actors,proof['oracle'],proof['archive']])
                need(stored['digest']==sha([bind,result]) and
                     receipts(out)==result['operations'] and
                     rawsha((out/'delivery.patch').read_bytes())==result['patch_sha256'] and
                     runtime.git(repo,'rev-parse','HEAD').decode().strip()==profile['base'],'delivery drift')
            else:
                result=execute(args,repo,out,profile,actors)
        print(json.dumps(result))
        return 0
    except (ValueError,KeyError,TypeError,SyntaxError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
        print(json.dumps(dict(phase='blocked',reason=str(exc)[:600])))
        return 1
