"""Bounded ready waves. Only the calling supervisor mutates the project ledger."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import copy_context
import subprocess
import time
from .contract import Blocked
from .task import need,read_json


def closure(lanes,name):
    result=set()
    stack=list(lanes[name]['deps'])
    while stack:
        n=stack.pop()
        if n not in result:
            result.add(n)
            stack.extend(lanes[n]['deps'])
    need(name not in result,'cyclic task input')
    return sorted(result)


ERRORS=(ValueError,OSError,SyntaxError,TypeError,KeyError,subprocess.SubprocessError)


def failure(exc):
    return dict(phase=exc.code if isinstance(exc,Blocked) else 'blocked',reason=str(exc)[:400])


def execute(work,path):
    start=time.monotonic()
    try:
        result=work()
    except ERRORS as exc:
        result=failure(exc)
    exchanges=list((path/'exchange').glob('*.json'))
    responses=[read_json(p).get('response',{}) for p in exchanges]
    return result | dict(seconds=round(time.monotonic()-start,3),actions=len(exchanges),
                         retries=max(0,sum(read_json(p)['action']=='implement' for p in exchanges)-1),
                         usage=[r['usage'] for r in responses if 'usage' in r])


def compatible(a,b):
    return (a.get('source_path') and a['source_path']==b.get('source_path')
            and a['function']!=b['function'])


def schedule(lanes,jobs,prepare,save,attempted=None):
    owners={}
    for name,lane in lanes.items():
        if lane['phase']!='cancelled':
            for path in lane.get('reserved',[]):
                others=owners.setdefault(path.casefold(),set())
                need(all(compatible(lane,lanes[d]) and (d in closure(lanes,name) or name in closure(lanes,d))
                         for d in others),'duplicate reservation')
                others.add(name)
    attempted=set() if attempted is None else attempted
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        while True:
            ready=[v for n,v in sorted(lanes.items()) if (n,v.get('generation')) not in attempted and v['phase'] not in
                   ('accepted','paused','cancelled') and all(lanes[d]['phase']=='accepted' for d in v['deps'])]
            if not ready:
                return
            futures={}
            for lane in ready[:jobs]:
                name=lane['id']
                attempted.add((name,lane.get('generation')))
                lane.update(phase='in_flight',reason=None)
                save()
                try:
                    writes,path,worker=prepare(lane)
                    parents=closure(lanes,name)
                    conflicts={d for x in writes for d in owners.get(x.casefold(),()) if d!=name
                               and not (d in parents and compatible(lane,lanes[d])
                                        and x in (lane['source_path'],lane['test_path']))}
                    lane['conflicts']=sorted(conflicts)
                    if conflicts:
                        raise Blocked('conflict','Shared write paths with '+','.join(sorted(conflicts)))
                    need(lane.get('reserved',writes)==writes,'reservation changed on restart')
                    for x in writes:
                        owners.setdefault(x.casefold(),set()).add(name)
                    lane['reserved']=writes
                    save()
                    futures[pool.submit(copy_context().run,execute,worker,path)]=lane
                except ERRORS as exc:
                    lane.update(failure(exc))
                    save()
            for f in as_completed(futures):
                lane=futures[f]
                lane.update(f.result())
                save()
