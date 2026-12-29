"""Select tests by a pinned import graph, with read-only local dependencies."""
import ast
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
    for path in tests:
        nodes=ast.parse(files[path]).body
        named=[n for n in nodes if getattr(n,'name','').startswith(('test_','Test'))]
        if any(isinstance(n,ast.ClassDef) for n in nodes) or any(
            not isinstance(n,ast.FunctionDef) or n.decorator_list or n.args.args or n.args.kwonlyargs
            or n.args.posonlyargs or n.args.vararg or n.args.kwarg for n in named):
            raise Blocked('test_runtime_required','Project runner required for '+path)
        if not named and path!=companion:
            raise Blocked('test_runtime_required','No compatible tests discovered in '+path)
    return dict(affected=sorted(affected),tests=tests,inputs={p:rawsha(files[p].encode())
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
    return paths


def checks(plan):
    return ['affected_'+str(i) for i,_ in enumerate(test_paths(plan))]


def script(plan):
    return ''.join(f"""tests=runpy.run_path({p!r})
names=[n for n in sorted(tests) if n.startswith('test_') and callable(tests[n])]
try:
    for name in names:
        tests[name]()
    ok=bool(names)
except AssertionError:
    ok=False
checks.append(dict(id='affected_{i}',passed=ok))
""" for i,p in enumerate(test_paths(plan)))
