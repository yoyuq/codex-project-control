"""Select tests by a pinned import graph, with read-only local dependencies."""
from . import test_adapter
from pathlib import PurePosixPath

from .contract import Blocked
from .task import rawsha, need
from .requirement_intake import local_git


def reachable(edges, seeds):
    visited=set()
    frontier=set(seeds)
    while frontier:
        visited.update(frontier)
        frontier={q for p in frontier for q in edges.get(p,())} - visited
    return visited


def select(snapshot,files,source,companion):
    reverse={}
    for consumer,providers in snapshot.edges.items():
        for provider in providers:
            reverse.setdefault(provider,set()).add(consumer)
    affected=reachable(reverse,[source])
    tests=sorted({p for p in affected if PurePosixPath(p).name.startswith('test_')
                  or p.endswith('_test.py')} | ({companion} if companion in files else set()))
    # Unknown loaders in other test suites can hide a reverse dependency.
    for p in snapshot.stats['unknown']:
        if PurePosixPath(p).name.startswith('test_') or p.endswith('_test.py'):
            raise Blocked('unknown_dependency','Unresolved test imports in '+p)
    opened=reachable(snapshot.edges,[source,*tests])
    # Importing modules may execute package initializers.
    while True:
        initializers={str(parent/'__init__.py') for p in opened for parent in PurePosixPath(p).parents
                      if parent.parts and str(parent/'__init__.py') in files}
        if initializers<=opened:
            break
        opened=reachable(snapshot.edges,opened|initializers)
    if opened-set(files) or opened.intersection(snapshot.stats['unknown']):
        raise Blocked('unknown_dependency','Affected scope has unresolved dependencies or excluded files')
    suites={p:test_adapter.catalog(p,files[p]) for p in tests}
    for path,selection in suites.items():
        if not any(selection.values()) and path!=companion:
            raise Blocked('test_runtime_required','No compatible tests discovered in '+path)
    return dict(suites=suites,affected=sorted(affected),tests=tests,inputs={p:rawsha(files[p].encode())
                for p in sorted(opened-{source})},unknown=snapshot.stats['unknown'])


def context(repo,pin,plan):
    data={}
    for p,digest in plan.get('impact',{}).get('inputs',{}).items():
        if p not in plan['scope']['paths']:
            raw=local_git(repo,'show',pin+':'+p)
            need(rawsha(raw)==digest,'dependency evidence changed')
            data[p]=raw.decode()
    return data


def test_paths(plan):
    paths=plan.get('impact',{}).get('tests',[])
    if plan.get('scope',{}).get('write_test',True):
        paths=[p for p in paths if p!=plan['test']]
    return [p for p in paths if any(plan['impact']['suites'][p].values())]


def checks(plan):
    return ['affected_'+str(i) for i,_ in enumerate(test_paths(plan))]


def script(plan):
    return ''.join(test_adapter.script(p,plan['impact']['suites'][p],check)
                   for check,p in zip(checks(plan),test_paths(plan)))
