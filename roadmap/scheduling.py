"""Bounded ready waves. Only the calling supervisor mutates the project ledger."""
from concurrent.futures import ThreadPoolExecutor, as_completed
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


def schedule(lanes,jobs,prepare,save):
    owners={}
    for name,lane in lanes.items():
        if lane['phase']!='cancelled':
            for path in lane.get('reserved',[]):
                need(path.casefold() not in owners,'duplicate reservation')
                owners[path.casefold()]=name
    attempted=set()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        while True:
            ready=[v for n,v in sorted(lanes.items()) if n not in attempted and v['phase'] not in
                   ('accepted','paused','cancelled') and all(lanes[d]['phase']=='accepted' for d in v['deps'])]
            if not ready:
                return
            futures={}
            for lane in ready[:jobs]:
                name=lane['id']
                attempted.add(name)
                lane.update(phase='in_flight',reason=None)
                save()
                try:
                    writes,path,worker=prepare(lane)
                    conflicts={owners[x.casefold()] for x in writes if owners.get(x.casefold(),name)!=name}
                    if conflicts:
                        raise Blocked('conflict','Shared write paths with '+','.join(sorted(conflicts)))
                    need(lane.get('reserved',writes)==writes,'reservation changed on restart')
                    owners.update({x.casefold():name for x in writes})
                    lane['reserved']=writes
                    save()
                    futures[pool.submit(execute,worker,path)]=lane
                except ERRORS as exc:
                    lane.update(failure(exc))
                    save()
            for f in as_completed(futures):
                lane=futures[f]
                lane.update(f.result())
                save()
