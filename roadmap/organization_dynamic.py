"""Conservative, repository-only Python dynamic import evidence.

Recognizes literal loaders and a unique literal mapping consumed by a loop
over .values() through one same-file helper. Does not execute project code.
"""
import ast
import re
from collections import defaultdict
from dataclasses import dataclass
from importlib.util import resolve_name

DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\Z", re.ASCII)
FUN = (ast.FunctionDef, ast.AsyncFunctionDef)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
BRANCH_SCOPE = FUN + (ast.ClassDef, ast.Lambda) + COMPREHENSIONS


def local_walk(body):
    """Walk one lexical scope. Nested declarations and lambdas are opaque."""
    items = list(reversed(body))
    while items:
        n = items.pop()
        yield n
        if not isinstance(n, BRANCH_SCOPE):
            items.extend(reversed(list(ast.iter_child_nodes(n))))


def bindings(body):
    found = defaultdict(list)
    for n in local_walk(body):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            found[n.id].append(n)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                found[a.asname or a.name.split(".")[0]].append(n)
        elif isinstance(n, FUN + (ast.ClassDef,)):
            found[n.name].append(n)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            for name in n.names:
                found[name].append(n)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            found[n.name].append(n)
        elif isinstance(n, (ast.MatchAs, ast.MatchStar, ast.MatchMapping)):
            name = getattr(n, "name", None) or getattr(n, "rest", None)
            if name:
                found[name].append(n)
    return found


def strings(n):
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None


def anchor(doc, n):
    return {"path": doc["path"], "line": getattr(n, "lineno", 1), "blob": doc["blob"]}


def argnames(f):
    return {a.arg for a in [*f.args.posonlyargs, *f.args.args, *f.args.kwonlyargs,
                           *([f.args.vararg] if f.args.vararg else []),
                           *([f.args.kwarg] if f.args.kwarg else [])]}


def module_name(doc, n):
    base = n.module or ""
    if not n.level:
        return base
    package = doc["name"] if doc["is_pkg"] else doc["name"].rpartition(".")[0]
    try:
        return resolve_name("." * n.level + base, package)
    except ImportError:
        return ""


def scope_walk(tree):
    yield None, list(local_walk(tree.body))
    # Direct module functions only; methods, closures and comprehensions do not
    # contribute flow evidence. Broad scanner diagnostics remain independently.
    for n in tree.body:
        if isinstance(n, FUN):
            yield n, list(local_walk(n.body))


def hazard(nodes):
    return any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in nodes)


@dataclass
class Registry:
    doc: dict
    assignment: ast.Assign
    rows: dict


def collect_registries(docs, top):
    tables = {}
    for d in docs:
        tree = d["tree"]
        for n in tree.body:
            if not (isinstance(n, ast.Assign) and len(n.targets) == 1 and
                    isinstance(n.targets[0], ast.Name) and isinstance(n.value, ast.Dict)):
                continue
            name = n.targets[0].id
            if top[d["path"]].get(name) != [n.targets[0]] or hazard(tree.body):
                continue
            rows = {}
            for key, value in zip(n.value.keys, n.value.values):
                k = strings(key)
                if k is None or k in rows:
                    rows = {}
                    break
                rows[k] = value
            if rows:
                tables[d["path"], name] = Registry(d, n, rows)
    return tables


def registry_for(doc, name, globals_, local, tables, names):
    if local.get(name):
        return None
    own = tables.get((doc["path"], name))
    if own:
        return own
    refs = globals_.get(name, [])
    if len(refs) != 1 or refs[0] not in doc["tree"].body or not isinstance(refs[0], ast.ImportFrom):
        return None
    ref = refs[0]
    target = names.get(module_name(doc, ref), [])
    if len(target) != 1:
        return None
    for a in ref.names:
        if (a.asname or a.name) == name:
            return tables.get((target[0]["path"], a.name))
    return None


def loader(doc, call, env, top):
    f = call.func
    def unique_import(name):
        if name in doc["mutated_import_roots"]:
            return None
        found = env.get(name, []) or top.get(name, [])
        return found[0] if len(found) == 1 and found[0] in doc["tree"].body else None
    if isinstance(f, ast.Name):
        if f.id == "__import__" and not env.get(f.id) and not top.get(f.id) and not top.get("__builtins__") and "__builtins__" not in doc["mutated_import_roots"]:
            # __import__ defaults to absolute; reject any custom level.
            if len(call.args) <= 4 and not call.keywords:
                return "__import__"
        ref = unique_import(f.id)
        if isinstance(ref, ast.ImportFrom) and not ref.level:
            if any((a.asname or a.name) == f.id and a.name == "import_module" for a in ref.names) and ref.module == "importlib":
                return "importlib.import_module"
            if any((a.asname or a.name) == f.id and a.name == "entry_points" for a in ref.names) and ref.module == "importlib.metadata":
                return "importlib.metadata.entry_points"
    if isinstance(f, ast.Attribute):
        parts = []
        while isinstance(f, ast.Attribute):
            parts.append(f.attr)
            f = f.value
        if isinstance(f, ast.Name):
            ref = unique_import(f.id)
            if isinstance(ref, ast.Import):
                for a in ref.names:
                    if (a.asname or a.name.split(".")[0]) != f.id:
                        continue
                    base = a.name if a.asname else a.name.split(".")[0]
                    full = ".".join([base, *reversed(parts)])
                    if full == "importlib.import_module" and a.name == "importlib":
                        return full
                    if full == "importlib.metadata.entry_points" and a.name == "importlib.metadata":
                        return full
            if isinstance(ref, ast.ImportFrom) and not ref.level and ref.module == "importlib":
                if parts == ["entry_points"] and any(a.name == "metadata" and (a.asname or a.name) == f.id for a in ref.names):
                    return "importlib.metadata.entry_points"
    return None


def loader_arg(call, kind):
    if kind is None or 'entry_points' in kind or not call.args or isinstance(call.args[0], ast.Starred):
        return None
    if kind == "importlib.import_module" and (len(call.args) != 1 or call.keywords):
        return None
    return call.args[0]


def flow_eligible(nodes):
    # Comprehensions are separate lexical scopes. Skip this entire narrow flow
    # instead of treating their stores as ordinary assignments.
    return not hazard(nodes) and not any(isinstance(n, COMPREHENSIONS)
                                        for n in nodes)


def mentions_mutation(nodes, name, shadowed):
    # A passed/aliased object can only be read safely in the narrowly modeled
    # uses. Unexpected escapes remain unresolved rather than presumed immutable.
    parent = {id(ch): p for p in nodes for ch in ast.iter_child_nodes(p)}
    for n in nodes:
        if isinstance(n, COMPREHENSIONS) and any(isinstance(x, ast.Name) and x.id == name for x in ast.walk(n)):
            return True
        if not isinstance(n, ast.Name) or n.id != name or not isinstance(n.ctx, ast.Load):
            continue
        p = parent.get(id(n))
        if isinstance(p, ast.Subscript) and p.value is n and isinstance(p.ctx, ast.Load):
            continue
        if isinstance(p, ast.Attribute) and p.value is n and p.attr in {"get", "values", "keys", "items"}:
            consumer = parent.get(id(p))
            if isinstance(consumer, ast.Call) and consumer.func is p:
                continue
        if isinstance(p, ast.Call) and isinstance(p.func, ast.Name) and p.func.id in {"list", "len", "sorted", "tuple", "iter"} and not shadowed(p.func.id):
            continue
        if isinstance(p, (ast.For, ast.AsyncFor)) and p.iter is n:
            continue
        if isinstance(p, ast.Compare) and all(isinstance(op, (ast.In, ast.NotIn)) for op in p.ops):
            continue
        return True
    return False


def transfer_arg(n, target, env):
    if isinstance(target, ast.Name):
        if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id == target.id and env.get(target.id) == [target]:
            idx = n.slice
            if isinstance(idx, ast.Constant) and type(idx.value) is int and 0 <= idx.value <= 32:
                return idx.value
        if isinstance(n, ast.Name) and n.id == target.id and env.get(target.id) == [target]:
            return "value"
    elif isinstance(target, (ast.List, ast.Tuple)) and isinstance(n, ast.Name):
        if any(not isinstance(ch, ast.Name) for ch in target.elts):
            return None
        for i, child in enumerate(target.elts):
            if child.id == n.id and env.get(child.id) == [child]:
                return i
    return None


def resolve_python(docs, names):
    top = {d["path"]: bindings(d["tree"].body) for d in docs}
    tables = collect_registries(docs, top)
    rows, unknown = [], []
    for d in docs:
        tree = d["tree"]
        mutated = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Subscript, ast.Attribute)) and isinstance(node.ctx, (ast.Store, ast.Del)):
                base = node.value
                while isinstance(base, (ast.Subscript, ast.Attribute)):
                    base = base.value
                if isinstance(base, ast.Name):
                    mutated.add(base.id)
        d = {**d, "mutated_import_roots": mutated}
        mod = top[d["path"]]
        if hazard(tree.body):
            continue
        scopes = list(scope_walk(tree))
        shadows = {id(f): bindings(f.body) if f is not None else mod for f, _ in scopes}
        helpers = {}
        for f, nodes in scopes[1:]:
            if mod.get(f.name) != [f] or f.decorator_list or not flow_eligible(nodes):
                continue
            params = [*f.args.posonlyargs, *f.args.args]
            if len(params) != 1 or f.args.vararg or f.args.kwarg or f.args.defaults or f.args.kwonlyargs:
                continue
            name = params[0].arg
            local = shadows[id(f)]
            if local.get(name):
                continue
            for call in nodes:
                if isinstance(call, ast.Call):
                    kind = loader(d, call, {**local, name: [f]}, mod)
                    arg = loader_arg(call, kind)
                    if isinstance(arg, ast.Name) and arg.id == name:
                        helpers.setdefault(f.name, []).append((call, kind))
        for f, nodes in scopes:
            local = {} if f is None else shadows[id(f)]
            params = argnames(f) if f is not None else set()
            for n in nodes:
                if not isinstance(n, ast.Call):
                    continue
                k = loader(d, n, {**local, **{p: [f] for p in params}}, mod)
                if k and 'entry_points' in k:
                    unknown.append({**anchor(d, n), "reason": "installed_entrypoint_target_unknown"})
                value = strings(loader_arg(n, k))
                if value is not None:
                    rows.append((d, n, None, value, [anchor(d, n)], k))
            if not flow_eligible(nodes):
                continue
            env = {**(mod if f is None else local), **{p: [f] for p in params}}
            for loop in nodes:
                if not isinstance(loop, ast.For):
                    continue
                it = loop.iter
                if not (isinstance(it, ast.Call) and not it.args and not it.keywords and
                        isinstance(it.func, ast.Attribute) and it.func.attr == "values" and
                        isinstance(it.func.value, ast.Name)):
                    continue
                table_name = it.func.value.id
                table = registry_for(d, table_name, mod, env if f is not None else {}, tables, names)
                if table is None:
                    continue
                if any(mentions_mutation(nodes_, table_name, lambda k: bool(mod.get(k) or (fn and (shadows[id(fn)].get(k) or k in argnames(fn)))))
                       for fn, nodes_ in scopes):
                    continue
                if table.doc["path"] != d["path"]:
                    foreign_name = table.assignment.targets[0].id
                    foreign_top = top[table.doc["path"]]
                    if any(mentions_mutation(nodes_, foreign_name, lambda k: bool(foreign_top.get(k) or (fn and (k in argnames(fn) or bindings(fn.body).get(k)))))
                           for fn, nodes_ in scope_walk(table.doc["tree"])):
                        continue
                for call in local_walk(loop.body):
                    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and
                            len(call.args) == 1 and not call.keywords):
                        continue
                    if f is not None and env.get(call.func.id):
                        continue
                    sites = helpers.get(call.func.id, [])
                    if len(sites) != 1:
                        continue
                    idx = transfer_arg(call.args[0], loop.target, env)
                    if idx is None:
                        continue
                    site, kind = sites[0]
                    for key, row in table.rows.items():
                        value_node = row if idx == "value" else (row.elts[idx] if isinstance(row, ast.Tuple) and idx < len(row.elts) else None)
                        value = strings(value_node)
                        origin = anchor(table.doc, value_node or row)
                        if value is None:
                            unknown.append({**origin, "reason": "registry_target_dynamic_expression", "registry_key": key})
                            continue
                        rows.append((d, call, origin, value, [anchor(d, loop), anchor(d, site)], kind))
    return rows, unknown


def scoped_loaders(tree, path):
    """Map explicit importlib calls to absolute literals or None for unresolved calls."""
    aliases={'import_module','__import__'}
    for node in ast.walk(tree):
        if isinstance(node,ast.ImportFrom) and node.module=='importlib':
            aliases.update(a.asname or a.name for a in node.names if a.name=='import_module')
    calls={n:None for n in ast.walk(tree) if isinstance(n,ast.Call)
           and (isinstance(n.func,ast.Name) and n.func.id in aliases
                or isinstance(n.func,ast.Attribute) and n.func.attr=='import_module')}
    if calls:
        doc=dict(tree=tree,path=path,blob=None,name=path[:-3].replace('/','.').removesuffix('.__init__'),
                 is_pkg=path.endswith('/__init__.py'))
        rows,_=resolve_python([doc],{})
        for _,call,origin,value,_,kind in rows:
            if (call in calls and kind=='importlib.import_module' and origin is None
                    and DOTTED.fullmatch(value)):
                calls[call]=value
    return calls


def add_relations(docs, names, modules, fingerprint, short, lease):
    raw, unknown = resolve_python(docs, names)
    relations = {}
    for d, call, origin, value, support, kind in raw:
        here = anchor(d, call)
        if not DOTTED.fullmatch(value) or len(names.get(value, [])) != 1:
            unknown.append({**here, "reason": "dynamic_import_target_unresolved", "symbol": value,
                            **({"declaration": origin} if origin else {})})
            continue
        dest = names[value][0]
        if dest["path"] == d["path"]:
            continue
        there = anchor(dest, dest["tree"].body[0] if dest["tree"].body else None)
        a, b = d["module"], dest["module"]
        cid = short(["source_dynamic_import", here["path"], there["path"]])
        contract = relations.setdefault(cid, {
            "contract_id": cid, "consumer": a, "provider": b,
            "receiver_role": modules[a]["role"], "sender_role": modules[b]["role"],
            "cross_domain": modules[a]["domain"] != modules[b]["domain"], "intra_module": a == b,
            "relation_kind": "source_dynamic_import", "weight": 5,
            "weight_basis": {"source_anchored_dynamic_dispatch": 5},
            "input": "Git-anchored loader and literal module target",
            "output": "static candidate, not a claim of runtime plugin discovery",
            "acceptance": ("within one owner; graph evidence only" if a == b else
                           "review loader, declaration and provider anchors independently"),
            "deadline_seconds": lease, "escalation": "owner_review_required",
            "signing": "ed25519-host-enrolled-role",
            "evidence": [], "supporting_evidence": []})
        ev = {"consumer": here, "provider": there, "symbol": value, "kind": kind}
        if origin:
            ev["declaration"] = origin
        if ev not in contract["evidence"]:
            contract["evidence"].append(ev)
        for item in [*support, *([origin] if origin else [])]:
            if item not in contract["supporting_evidence"]:
                contract["supporting_evidence"].append(item)
    for c in relations.values():
        c["evidence"].sort(key=lambda row: (row["consumer"]["line"], row.get("declaration", {}).get("line", 0)))
        c["supporting_evidence"].sort(key=lambda row: (row["path"], row["line"]))
        c["fingerprint"] = fingerprint(c)
    return relations, unknown
