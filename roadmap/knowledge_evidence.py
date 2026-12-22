"""Keep Git-source evidence distinct from single-probe Python call observations."""
from __future__ import annotations

import ast
from collections import Counter
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory

TYPING = {"typing", "typing_extensions"}


def bound_names(node):
    """Whole-file conservative shadowing: uncertainty beats a spurious type guard."""
    if isinstance(node, ast.Import):
        return [a.asname or a.name.split(".", 1)[0] for a in node.names]
    if isinstance(node, ast.ImportFrom):
        return [a.asname or a.name for a in node.names]
    if isinstance(node, ast.arg):
        return [node.arg]
    if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
        return [node.id]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar, ast.TypeAlias)):
        name = node.name
        return [name] if isinstance(name, str) else []  # An AST Var name is counted separately.
    if isinstance(node, ast.MatchMapping) and node.rest:
        return [node.rest]
    if isinstance(node, (ast.TypeVar, ast.TypeVarTuple, ast.ParamSpec)):
        return [node.name]
    return []


def source_module(node, package):
    target = node.module or ""
    return importlib.util.resolve_name("." * node.level + target, package) if node.level else target


def catalog(raw, repo, selected):
    """Analyze only immutable tracked Python entries, using RC56 names for concrete modules."""
    known = set(raw["graph"])
    files = repo.files(repo.head)
    for p in sorted(set(selected)):
        if p in raw["files"] and p in files:
            entry = raw["files"][p]
            try:
                tree = ast.parse(repo.run("cat-file", "blob", files[p]))
            except (ValueError, SyntaxError, RecursionError):
                yield p, ([], [], [])  # rc56 already preserves its unknown for unparseable files.
                continue
            package = entry["module"] if entry["package"] else entry["module"].rpartition(".")[0]
            yield p, classify(tree, entry["module"], package, known)


def classify(tree, module, package, known):
    nodes = list(ast.walk(tree))
    counts = Counter(name for n in nodes for name in bound_names(n))
    typemodule, typeflag, bindings = set(), set(), {}
    imports, calls, notes = [], [], []

    def targets(n):
        if isinstance(n, ast.Import):
            for a in n.names:
                yield a.name, None, (a.asname or a.name if "." not in a.name else a.asname)
        else:
            try:
                target = source_module(n, package)
            except ImportError:
                return
            for a in n.names:
                child = target + "." + a.name
                if a.name != "*" and child in known:
                    yield child, None, a.asname or a.name
                else:
                    yield target, a.name, a.asname or a.name

    for n in tree.body:
        if not isinstance(n, (ast.Import, ast.ImportFrom)):
            continue
        for target, symbol, name in targets(n):
            if name is None or counts[name] != 1 or counts['*']:
                continue
            if target in TYPING and target not in known:
                if symbol is None:
                    typemodule.add(name)
                elif symbol == "TYPE_CHECKING":
                    typeflag.add(name)
            if target in known and symbol != "*":
                bindings[name] = (target, symbol, n.lineno)

    def guard(n):
        if isinstance(n, ast.Name) and n.id in typeflag:
            return True
        if (isinstance(n, ast.Attribute) and n.attr == "TYPE_CHECKING"
                and isinstance(n.value, ast.Name) and n.value.id in typemodule):
            return True
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            v = guard(n.operand)
            return None if v is None else not v
        return None

    def walk(n, type_only=False):
        if isinstance(n, ast.If):
            v = guard(n.test)
            if v is None and any((isinstance(a, ast.Attribute) and a.attr == 'TYPE_CHECKING') or (isinstance(a, ast.Name) and a.id == 'TYPE_CHECKING') for a in ast.walk(n.test)):
                notes.append((n.lineno, 'unproved TYPE_CHECKING guard; possible ordinary import'))
            walk(n.test, type_only)
            for part in n.body:
                walk(part, type_only or v is True)
            for part in n.orelse:
                walk(part, type_only or v is False)
            return
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            for dst, symbol, _ in targets(n):
                if dst in known and dst != module:
                    imports.append(("type_only" if type_only else "import", dst, symbol, n.lineno))
        if isinstance(n, ast.Call) and not type_only:
            name, suffix = None, None
            if isinstance(n.func, ast.Name):
                name = n.func.id
            elif isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name):
                name, suffix = n.func.value.id, n.func.attr
            if name in bindings:
                dst, symbol, line = bindings[name]
                # A bound import is not proof against monkeypatching/dispatch. Limit
                # the candidate to from-imported symbols and explicit module attrs.
                if dst != module and ((symbol is None) != (suffix is None)):
                    calls.append((dst, symbol or suffix, n.lineno, line))
        for part in ast.iter_child_nodes(n):
            walk(part, type_only)

    walk(tree)
    return (sorted(set(imports),key=lambda row: (row[3],row[0],row[1],row[2] or "")),
            sorted(set(calls)), sorted(set(notes)))


def static_evidence(raw, repo, scope, within):
    paths = [p for p in raw["files"] if not scope or any(within(p, prefix) for prefix in scope)]
    out = {"type_only": [], "import": [], "call_candidate": [], "unknown": []}
    for p, (imports, calls, notes) in catalog(raw, repo, paths):
        src = raw["files"][p]["module"]
        for kind, dst, symbol, line in imports:
            out[kind].append({"from": src, "to": dst, "symbol": symbol, "evidence": repo.anchor(p, line)})
        for dst, symbol, line, binding in calls:
            out["call_candidate"].append({"from": src, "to": dst, "symbol": symbol, "evidence": repo.anchor(p, line), "import_evidence": repo.anchor(p, binding), "qualification": "unique source import binding; execution unproven"})
        for line, why in notes:
            out["unknown"].append({"from": src, "why": why, "evidence": repo.anchor(p, line)})
    for p, reasons in sorted(raw["unknowns"].items()):
        if scope and not any(within(p, q) for q in scope):
            continue
        for why in reasons:
            out["unknown"].append({"path": p, "blob": repo.files(repo.head).get(p), "why": why})
    return out


def trace_worker(spec, output):
    """Private subprocess helper. Trusted probe only; this is not a sandbox."""
    opts = json.loads(Path(spec).read_text())
    root, probe = Path(opts['root']), opts['probe']
    sys.path[:0] = [str(root / p) for p in opts['python_paths']]
    sys.argv = [probe]
    tracked = {str(root / p): p for p in opts['files']}
    events = Counter(); dropped = False

    def tracer(frame, event, arg):
        nonlocal dropped
        if event != 'call' or frame.f_back is None or frame.f_code.co_name == '<module>':
            return
        caller, callee = frame.f_back, frame
        if caller.f_code.co_filename not in tracked or callee.f_code.co_filename not in tracked:
            return
        key = (tracked[caller.f_code.co_filename], caller.f_code.co_qualname, caller.f_lineno,
               tracked[callee.f_code.co_filename], callee.f_code.co_qualname, callee.f_code.co_firstlineno)
        if key in events or len(events) < 5000:
            events[key] += 1
        else:
            dropped = True

    sys.setprofile(tracer)
    try:
        runpy.run_path(probe, run_name='__main__')
        if sys.getprofile() is not tracer:
            raise RuntimeError('probe changed the observation hook; no evidence accepted')
    finally:
        sys.setprofile(None)
    Path(output).write_text(json.dumps({'events': [list(k) + [v] for k, v in sorted(events.items())], 'truncated': dropped, 'python': sys.version.split()[0]}))


def hash_file(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def observe(repo, raw, scope, python_paths, probe, timeout, python, within):
    if not scope:
        raise ValueError('observation requires an explicit --scope')
    if not 1 <= timeout <= 90:
        raise ValueError('observation timeout must be 1 to 90 seconds')
    if not probe.is_file() or probe.is_symlink() or probe.suffix != '.py' or probe.stat().st_size > 1_000_000:
        raise ValueError('probe must be an explicit local regular .py file under 1 MB')
    for p in python_paths:
        if not (repo.root/p).is_dir() or not (repo.root/p).resolve().is_relative_to(repo.root):
            raise ValueError('python path must be a directory inside the project Git root')
    sources = {p: v['module'] for p, v in raw['files'].items() if any(within(p,d) for d in scope)}
    if not sources:
        raise ValueError('observation scope did not select a tracked Python file')
    data = probe.read_bytes()
    with TemporaryDirectory(prefix='knowledge-probe-') as tmp:
        t = Path(tmp); script=t/'probe.py'; spec=t/'input.json'; result=t/'trace.json'; out=t/'stdout'; err=t/'stderr'
        script.write_bytes(data)
        home=t/'home'; home.mkdir()
        spec.write_text(json.dumps(dict(root=str(repo.root), probe=str(script), files=sorted(sources), python_paths=python_paths)))
        with out.open('wb') as stdout, err.open('wb') as stderr:
            try:
                p = subprocess.run([str(python), '-I', '-B', str(Path(__file__).resolve()), str(spec), str(result)], cwd=repo.root, stdout=stdout, stderr=stderr, timeout=timeout,
                                   env={**{k: v for k, v in os.environ.items() if k in {'PATH','TZ','LANG','LC_ALL','SYSTEMROOT','WINDIR'}}, 'HOME':str(home),'TMPDIR':str(t)})
            except subprocess.TimeoutExpired as exc:
                raise ValueError('probe timed out; no observations accepted') from exc
        if p.returncode or not result.is_file():
            raise ValueError(f'probe exited {p.returncode} without valid observation; no evidence accepted')
        trace = json.loads(result.read_bytes()); repo.check()
        rows=[]
        for src, calling, line, dst, called, first, n in trace['events']:
            rows.append({'from': sources[src], 'to': sources[dst], 'caller': calling, 'callee': called,
                         'caller_evidence': repo.anchor(src,line), 'callee_evidence': repo.anchor(dst,first), 'profile_events': n,
                         'phase': 'module_body' if calling == '<module>' else 'python_frame'})
        return dict(schema=1, mode='runtime_observation', source_commit=repo.head, scope=scope, python_paths=python_paths,
                    python=trace['python'], probe_sha256=hashlib.sha256(data).hexdigest(), exit_code=0,
                    probe_stdout_sha256=hash_file(out), probe_stderr_sha256=hash_file(err),
                    truncated=trace['truncated'], runtime_observed=rows,
                    coverage='one explicitly selected trusted probe, main thread Python call events with both source endpoints in scope; missing is not disproved')


if __name__ == '__main__':
    trace_worker(*sys.argv[1:])
