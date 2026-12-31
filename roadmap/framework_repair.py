"""Scoped AST repairs for trusted framework adapters with external test contracts.

The caller owns the pinned package, upstream test oracle and delivery policy.
Do not route untrusted repositories here in place of the local task engine.
"""
import ast
import difflib
import re

from . import host_adapter
from .contract import Blocked
from .task import atomic, need, rawsha
from .organize import safe


def select_regions(files, brief):
    """Scan a pinned production package, not its tests or its Git worktree."""
    terms = set(re.findall(r'[a-zA-Z_]\w*', brief))
    options = []
    total = 0
    need(0 < len(files) <= 5000, 'framework package size limit')
    for path, data in sorted(files.items()):
        total += len(data)
        need(total <= 32000000, 'framework read limit')
        if not safe(path) or not path.endswith('.py') or not all(
                p.isidentifier() for p in path[:-3].split('/')):
            continue
        names = re.findall(rb'(?m)^(?:class|def) (\w+)', data)
        if not any(word.decode('ascii') in terms for word in names):
            continue
        text = data.decode('utf-8')
        for node in ast.parse(text).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in terms:
                options.append(dict(path=path, function=node.name, kind=type(node).__name__,
                                    description=(ast.get_docstring(node) or '')[:300]))
    need(0 < len(options) <= 60, 'ambiguous or missing named API')
    return options


def region(text, name):
    nodes = [n for n in ast.parse(text).body
             if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name]
    need(len(nodes) == 1, 'nonunique symbol')
    node = nodes[0]
    lines = text.splitlines(keepends=True)
    start = min([node.lineno] + [n.lineno for n in node.decorator_list]) - 1
    return ''.join(lines[:start]), ''.join(lines[start:node.end_lineno]), ''.join(lines[node.end_lineno:])


def shape(source):
    nodes = ast.parse(source).body
    need(len(nodes) == 1 and isinstance(nodes[0], (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)), 'additional definition')
    obj = nodes[0]
    for n in ast.walk(obj):
        need(not isinstance(n, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal)), 'unsupported side effects')
        if isinstance(n, ast.Call):
            need(not isinstance(n.func, ast.Name) or n.func.id not in
                 ('eval','exec','open','compile','__import__','globals','locals','breakpoint'),
                 'unsupported runtime call')
    def header(fn):
        fn.body = []
        return ast.dump(fn)
    if isinstance(obj, ast.ClassDef):
        for item in obj.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                header(item)
        return ast.dump(obj)
    return header(obj)


def splice(original, name, proposed):
    prefix, before, suffix = region(original, name)
    need(shape(before) == shape(proposed), 'API or decorator drift')
    need(proposed != before and proposed.endswith('\n') == before.endswith('\n'), 'invalid region boundary')
    result = prefix + proposed + suffix
    need(region(result, name) == (prefix, proposed, suffix), 'neighbor changed')
    return result


def validate_run(result, expected, reference=None):
    names = result['tests']
    errors = result.get('errors', [])
    need(all(e['test'] in result['failed'] for e in errors),'unaccounted test errors')
    need(names and len(set(names)) == len(names) and set(result['failed']) <= set(names),
         'invalid upstream observations')
    if reference is None:
        need(not errors, 'baseline contains errors')
        failed = [name.rsplit('.', 1)[-1] for name in result['failed']]
        need(sorted(expected) == sorted(failed) and failed, 'wrong baseline failures')
    else:
        need(reference['oracle'] == result['oracle'] and sorted(names) == sorted(reference['tests']),
             'changed oracle or test collection')


def repair(folder, roles, pin, brief, sources, verify):
    """Return one verified candidate. verify(path, bytes) must run immutable trusted tests."""
    options = select_regions(sources, brief)
    chosen = host_adapter.invoke(roles['host'], 'plan', dict(
        brief=brief, clarification='Choose the named top-level definition including a class if applicable.',
        options=options))
    matches = [r for r in options if (r['path'], r['function']) ==
               (chosen.get('path'), chosen.get('function'))]
    need(len(matches) == 1, 'no unique selected region')
    path, name = matches[0]['path'], matches[0]['function']
    original = sources[path].decode('utf8')
    _, snippet, _ = region(original, name)
    need(len(snippet.encode()) < 32000, 'region exceeds worker limit')
    plan = dict(pin=pin, path=path, function=name, brief=brief, source_sha256=rawsha(sources[path]),
                scope='Only the provided Python definition. Return that complete definition with decorators '
                      'and final newline, preserving API. No extra imports, no other definitions.')
    verdict = host_adapter.invoke(roles['reviewer'], 'review_plan', dict(
        plan=plan, brief=brief, paths=[path], required=['Pass unchanged upstream regression suite'],
        dependencies=['Existing module namespace and public signatures are frozen.']))
    if verdict['decision'] != 'accept':
        raise Blocked('plan_rejected', verdict['reason'])
    failures = []
    for attempt in range(1, 4):
        answer = host_adapter.invoke(roles['host'], 'implement', dict(
            brief=brief, plan=plan, original=snippet, providers={}, failed_checks=failures))
        try:
            candidate = splice(original, name, answer['source'])
        except (ValueError, SyntaxError):
            failures.append(dict(attempt=attempt, reason='Return just the original definition with unchanged '
                                 'signature, decorators, members and final newline. No added imports.'))
            continue
        review = host_adapter.invoke(roles['reviewer'], 'review', dict(
            plan=plan, original=snippet, source=answer['source'],
            regression='Independent frozen upstream suite follows. Review semantic correctness and scope.'))
        if review['decision'] != 'accept':
            failures.append(dict(attempt=attempt, reason=review['reason'], previous=answer['source']))
            continue
        proof = verify(path, candidate.encode())
        atomic(folder / ('attempt-%d.json' % attempt), proof)
        failed = sorted({test for run in proof for test in run['failed']})
        if failed:
            errors = [err for run in proof for err in run.get('errors', [])]
            failures.append(dict(attempt=attempt, failed=failed, errors=errors[:8], previous=answer['source']))
            continue
        need(proof, 'no independent verification')
        patch = ''.join(difflib.unified_diff(original.splitlines(True), candidate.splitlines(True),
                                             fromfile='a/'+path, tofile='b/'+path))
        return path, candidate.encode(), patch.encode(), proof, attempt
    raise Blocked('attempts_exhausted', 'No accepted upstream repair after three attempts')

