"""One diagnostic record per project run. Never used to authorize execution."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
import time
import uuid

from .task import atomic

_events=ContextVar('project_run_events',default=None)


def event(kind,**values):
    events=_events.get()
    if events is not None:
        events.append(dict(kind=kind,**values))


@contextmanager
def measure(root,project,args):
    start=time.monotonic()
    events=[]
    token=_events.set(events)
    error=None
    previous=len(project['history'])
    try:
        yield
    except Exception as exc:
        error=getattr(exc,'code',type(exc).__name__)
        raise
    finally:
        _events.reset(token)
        lanes=project['lanes'].values()
        totals=Counter()
        calls=Counter()
        for row in events:
            if row['kind']=='scan':
                totals.update(row['counts'])
            if row['kind']=='host':
                calls[row['action']]+=1
        record=dict(schema='cpc.run-metrics.v1',timestamp=time.time(),seconds=round(time.monotonic()-start,3),
                    jobs=args.jobs,cache=not args.no_cache,pin=project['pin'],error=error,
                    delivered=bool(project.get('final') and not error),
                    phases=dict(Counter(l['phase'] for l in lanes)),calls=dict(calls),scan=dict(totals),
                    replans=sum('automatic_dependencies' in row for row in project['history'][previous:]),
                    retries=sum(row['kind']=='retry' for row in events),events=events)
        folder=root/'metrics'
        try:
            folder.mkdir(exist_ok=True)
            atomic(folder/(uuid.uuid4().hex+'.json'),record)
        except (OSError,ValueError):
            import sys
            print('Could not persist project metrics',file=sys.stderr)
