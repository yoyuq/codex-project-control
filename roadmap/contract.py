"""Discover scoped Python examples from pinned sources. Never import project code here."""
import ast
import doctest
import json
import re
from pathlib import PurePosixPath

from .implementation_handoff import DENIED_TEXT, prodpath
from .organize import safe
from .requirement_intake import local_git, read_blobs
from .task import need, rawsha, sha
from .task_capabilities import RISK


class Blocked(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def inventory(repo, pin, knowledge=None):
    selected = []
    total = 0
    for line in local_git(repo, 'ls-tree', '-rlz', pin).split(b'\0'):
        if not line:
            continue
        head, name = line.split(b'\t', 1)
        path = name.decode('utf8', 'replace')
        mode, kind, oid, size = head.split()
        if (kind != b'blob' or mode not in (b'100644', b'100755') or not safe(path)
                or not path.endswith('.py') or int(size) > 96000):
            continue
        total += int(size)
        if total > 4_000_000 or len(selected) >= 512:
            raise Blocked('scope_budget', 'Local inventory exceeds its budget. Use the full intake.')
        selected.append((path, oid.decode(), int(size)))
    files = {}
    blobs=read_blobs(repo,selected) if knowledge is None else knowledge.read(repo,pin,selected)
    for (path, _, _), data in zip(selected, blobs):
        try:
            text = data.decode('utf8')
            if '\0' not in text and not DENIED_TEXT.search(text):
                files[path] = text
        except UnicodeError:
            continue
    return files


def literals(call, expected, name):
    if not isinstance(call, ast.Call) or call.keywords:
        return None
    func = call.func
    if not ((isinstance(func, ast.Name) and func.id == name)
            or (isinstance(func, ast.Attribute) and func.attr == name)):
        return None
    args = [ast.literal_eval(item) for item in call.args]
    result = ast.literal_eval(expected)
    # Round-trip rejects non-JSON contracts such as tuples and sets.
    data = [args, result]
    if json.loads(json.dumps(data, allow_nan=False)) != data:
        return None
    return dict(args=args, expected=result)


def examples(path, fn, files):
    cases = []
    try:
        docs = doctest.DocTestParser().get_examples(ast.get_docstring(fn, clean=False) or '')
    except ValueError:
        docs = []
    for ex in docs:
        try:
            case = literals(ast.parse(ex.source, mode='eval').body, ex.want, fn.name)
            if case:
                cases.append(dict(**case, evidence=path, line=fn.body[0].lineno + ex.lineno))
        except (ValueError, SyntaxError, TypeError):
            continue
    companion = 'tests/test_' + PurePosixPath(path).stem + '.py'
    if files.get(companion):
        tree=ast.parse(files[companion])
        # Only unconditional assertions in discovered test methods may supply new
        # examples. Do not infer a contract from helpers or dead branches.
        module=path[:-3].replace('/','.')
        imported=any(isinstance(n,ast.ImportFrom) and not n.level and n.module==module
                     and any(a.name==fn.name and a.asname in (None,fn.name) for a in n.names)
                     for n in tree.body)
        direct={stmt.value for cls in tree.body if isinstance(cls,ast.ClassDef)
                and len(cls.bases)==1 and ast.unparse(cls.bases[0]) in ('TestCase','unittest.TestCase')
                for method in cls.body if isinstance(method,ast.FunctionDef) and method.name.startswith('test')
                for stmt in method.body if isinstance(stmt,ast.Expr)}
        for node in ast.walk(tree):
            if (imported and node in direct and isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute)
                    and isinstance(node.func.value,ast.Name) and node.func.value.id=='self'
                    and node.func.attr=='assertEqual' and len(node.args) in (2,3)):
                left,right=node.args[:2]
                for call,expected in ((left,right),(right,left)):
                    if not isinstance(call,ast.Call) or not isinstance(call.func,ast.Name):
                        continue
                    try:
                        case=literals(call,expected,fn.name)
                    except (TypeError,ValueError):
                        continue
                    if case:
                        cases.append(dict(**case,evidence=companion,line=node.lineno))
            if not isinstance(node, ast.Assert):
                continue
            t = node.test
            if isinstance(t, ast.Compare) and len(t.ops) == 1 and isinstance(t.ops[0], ast.Eq):
                try:
                    case = literals(t.left, t.comparators[0], fn.name)
                    if case:
                        cases.append(dict(**case, evidence=companion, line=node.lineno))
                except (TypeError, ValueError):
                    continue
    return cases


def score(brief, path, name, doc):
    text = ' '.join((path, name, doc.split('>>>')[0])).lower()
    words = set(re.findall('[a-z][a-z0-9]+', brief.lower()))
    terms = set(re.findall('[a-z][a-z0-9]+', text))
    pairs = set(re.findall(r'(?=([\u4e00-\u9fff]{2}))', brief))
    return (20 * (name.lower() in brief.lower()) + 4 * len(terms & words)
            + sum(2 for pair in pairs if pair in text))


def analyze(path,text,files):
    try:
        nodes=ast.parse(text).body
    except SyntaxError:
        return []
    return [dict(path=path,function=fn.name,cases=examples(path,fn,files),
                 description=ast.get_docstring(fn) or '') for fn in nodes
            if isinstance(fn,ast.FunctionDef) and not fn.decorator_list]


def _collect_example(item,line,name,label,i):
    try:
        check=ast.parse(line.strip().removeprefix('assert '),mode='eval').body
        if isinstance(check,ast.Compare) and len(check.ops)==1 and isinstance(check.ops[0],ast.Eq):
            case=literals(check.left,check.comparators[0],name)
            if case:
                item['cases'].append(dict(case,evidence=label,line=i))
    except (SyntaxError,ValueError,TypeError):
        return


def discover(repo, pin, brief, choose=None, answer=None, knowledge=None, *, trace=False):
    if RISK.search(brief):
        raise Blocked('full_review_required', 'Sensitive request requires the full reviewed workflow.')
    files = inventory(repo, pin, knowledge)
    options = []
    for path, text in files.items():
        if not prodpath(path) or not all(x.isidentifier() for x in path[:-3].split('/')):
            continue
        rows = analyze(path,text,files) if knowledge is None else knowledge.options(path,text,files,analyze)
        for row in rows:
            doc=row['description']
            options.append(row | dict(description=doc[:600],score=score(brief,path,row['function'],doc)))
    options.sort(key=lambda row: -row['score'])
    if answer:
        named=[row for row in options if row['function'] in answer and row['path'] in answer]
        if len(named)==1:
            options=named
            named[0]['score']=max(1,named[0]['score'])
    if choose:
        picked = choose('plan', dict(brief=brief, clarification=answer, options=options[:30]))
        if picked.get('question'):
            raise Blocked('ambiguous_requirements', picked['question'])
        chosen = [o for o in options[:30] if (o['path'], o['function']) ==
                  (picked.get('path'), picked.get('function'))]
        need(len(chosen) == 1, 'host must select one indexed function')
        item = chosen[0]
    else:
        if not options or not options[0]['score'] or (len(options)>1 and options[0]['score']==options[1]['score']):
            raise Blocked('ambiguous_requirements', 'Which module and behavior should change? No unique evidence match.')
        item = options[0]
    path, name = item['path'], item['function']
    need(len([v for v in options if v['path']==path and v['function']==name]) == 1, 'duplicate function')
    item=dict(item,cases=list(item['cases']))
    by_input = {}
    # An explicit example from the original brief or clarification has provenance
    # separate from the candidate. Only literal calls, never eval or executable text.
    for label, text in [('brief',brief),('clarification',answer or '')]:
        from .obligations import split, unformat
        for i,line in enumerate(text.splitlines(),1):
            if '==' not in line:
                continue
            for clause in split(line):
                _collect_example(item,unformat(clause),name,label,i)
    for case in item['cases']:
        key = sha(case['args'])
        if key in by_input and sha(by_input[key]['expected']) != sha(case['expected']):
            left=by_input[key]
            first=f"{left['evidence']}:{left['line']}"
            second=f"{case['evidence']}:{case['line']}"
            if answer==first:
                continue
            if answer!=second:
                raise Blocked('ambiguous_requirements',
                              f"{name}{case['args']}: {first} expects {left['expected']!r}, "
                              f"{second} expects {case['expected']!r}. Which source applies?")
        by_input[key] = case
    if not by_input:
        raise Blocked('missing_contract', f'No literal examples for {path} / {name}. Supply a trusted example: {name}(...) == expected.')
    need(len(by_input) <= 60, 'too many contract cases for local verification')
    cases = [dict(case, id=f'case_{i+1}') for i,case in enumerate(by_input.values())]
    test = 'tests/test_' + PurePosixPath(path).stem + '.py'
    plan=dict(path=path, function=name, cases=cases, test=test, module=path[:-3].replace('/', '.'),
                source_sha256=rawsha(files[path].encode()), test_name='test_' + name + '_regression')
    if trace:
        from .impact import select
        plan['impact']=select(knowledge,files,path,test)
    return plan


def regression(plan, old):
    name = plan['test_name']
    need(not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
                 for n in ast.walk(ast.parse(old))), 'existing regression test name collision')
    lines = ['', '', 'def ' + name + '():', f"    from {plan['module']} import {plan['function']}"]
    for case in plan['cases']:
        args = ', '.join(map(repr,case['args']))
        lines.append(f"    assert {plan['function']}({args}) == {case['expected']!r}")
    return old + '\n'.join(lines) + '\n'


def oracle(plan, include_test):
    data = repr([(c['id'], c['args'], c['expected']) for c in plan['cases']])
    script = f"""import importlib, json, runpy
fn = getattr(importlib.import_module({plan['module']!r}), {plan['function']!r})
checks = []
for key, args, expected in {data}:
    value = fn(*args)
    checks.append(dict(id=key, passed=type(value) is type(expected) and value == expected))
"""
    scope=plan.get('scope',{})
    if include_test and not scope.get('write_test',True):
        script+=regression(plan,'')+f'''
try:
    {plan['test_name']}()
    ok=True
except AssertionError:
    ok=False
checks.append(dict(id='regression',passed=ok))
'''
    if include_test and scope.get('write_test',True):
        from .test_adapter import script as test_script, catalog
        selection=plan.get('impact',{}).get('suites',{}).get(plan['test'],catalog(plan['test'],''))
        script+=test_script(plan['test'],selection,'regression',plan['test_name'])
    if include_test:
        for i,(path,line) in enumerate(sorted(scope.get('documents',{}).items())):
            old=scope.get('intent',{}).get('replace_lines',{}).get(path)
            if old is not None:
                script+=f"lines=open({path!r},encoding='utf8').read().splitlines()\nchecks.append(dict(id='document_{i}',passed=lines.count({line!r})==1 and {old!r} not in lines))\n"
                continue
            script+=f"checks.append(dict(id='document_{i}',passed={line!r} in open({path!r},encoding='utf8').read().splitlines()))\n"
        from .impact import script as affected_script
        script+=affected_script(plan)
    return (script + "print(json.dumps(dict(checks=checks)))\n").encode()
