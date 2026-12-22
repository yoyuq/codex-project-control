"""PEP 621 source declarations plus restricted AST enumeration/match/load proof.

No package installation, metadata lookup or object import happens here.
"""
import ast
import re
import tomllib
from collections import defaultdict

from . import organization_entrypoint_flow as flow
from . import organization_entrypoint_fields as fields
from . import organization_metadata_provenance as provenance
from . import organization_entrypoint_specialization as specialization
from .organization_entrypoint_factory import Factories
from . import organization_entrypoint_context as call_context
from .organization_dynamic import (
    FUN, anchor, argnames, bindings, hazard, local_walk,
    module_name, strings,
)

GROUP_NAME = re.compile(r"\w+(?:\.\w+)*\Z", re.ASCII)
ENTRY_NAME = re.compile(r"[A-Za-z0-9_.-]+\Z")
TARGET = re.compile(r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*):([A-Za-z_]\w*)\Z", re.ASCII)
STDLIB = "importlib.metadata"
BACKPORT = "importlib_metadata"
TABLE_LINE = re.compile(r"\s*\[\s*project\s*\.\s*entry-points\s*\.\s*(.*?)\s*\]\s*(?:#.*)?\Z")


def parse_declarations(path, blob, raw):
    """Read a single already-approved Git blob, not arbitrary virtualenv TOML."""
    where = {"path": path, "blob": blob}
    reports = []
    try:
        text = raw.decode("utf-8")
        data = tomllib.loads(text)
    except (UnicodeError, ValueError):
        return [], [{**where, "reason": "invalid_pyproject_entrypoints_source"}]
    project = data.get("project", {})
    tables = project.get("entry-points", {}) if isinstance(project, dict) else None
    if not isinstance(tables, dict):
        return [], [{**where, "reason": "invalid_project_entrypoints_table"}]
    anchors = {}
    group = None
    original_lines = text.splitlines(keepends=True)
    work_budget = 256
    for lineno, line in enumerate(original_lines, 1):
        line = line.rstrip("\r\n")
        stripped = line.lstrip()
        if stripped.startswith("["):
            group = None
            m = TABLE_LINE.fullmatch(line)
            if m:
                token = m.group(1)
                try:
                    group, = tomllib.loads(f"{token} = true")
                except (ValueError, TypeError):
                    continue
                if not GROUP_NAME.fullmatch(group) or group not in tables:
                    group = None
            continue
        if group is None or not stripped or stripped.startswith("#"):
            continue
        try:
            one = tomllib.loads(line)
        except (ValueError, TypeError):
            continue
        if len(one) != 1 or not isinstance(tables[group], dict):
            continue
        name, value = next(iter(one.items()))
        if name not in tables[group] or value != tables[group][name] or work_budget == 0:
            continue
        work_budget -= 1
        # Semantic proof prevents a comment/string that only looks like a
        # declaration from supplying a source line. Both prefixes must parse.
        try:
            left = tomllib.loads("".join(original_lines[:lineno-1]))
            right = tomllib.loads("".join(original_lines[:lineno]))
            before = left.get("project", {}).get("entry-points", {}).get(group, {})
            after = right.get("project", {}).get("entry-points", {}).get(group, {})
        except (TypeError, ValueError, AttributeError):
            continue
        if isinstance(before, dict) and isinstance(after, dict) and name not in before and after.get(name) == value:
            anchors.setdefault((group, name), []).append(lineno)
    rows = []
    for group, entries in sorted(tables.items()):
        if not GROUP_NAME.fullmatch(group) or not isinstance(entries, dict):
            reports.append({**where, "reason": "unrecognized_entrypoint_group", "group": group})
            continue
        for name, value in sorted(entries.items()):
            loc = anchors.get((group, name), [])
            match = TARGET.fullmatch(value) if isinstance(value, str) else None
            if not ENTRY_NAME.fullmatch(name) or not match or len(loc) != 1:
                reports.append({**where, "line": loc[0] if len(loc) == 1 else 1,
                                "reason": "entrypoint_declaration_unanchored_or_unresolved", "group": group, "name": name})
                continue
            rows.append((group, name, *match.groups(), {**where, "line": loc[0]}))
    return rows, reports


def bind_import(n, local):
    if isinstance(n, ast.Import):
        for a in n.names:
            if (a.asname or a.name.split('.')[0]) == local:
                return (a.name if a.asname else a.name.split('.')[0], a.name)
    if isinstance(n, ast.ImportFrom) and not n.level and n.module:
        for a in n.names:
            if (a.asname or a.name) == local:
                full = f"{n.module}.{a.name}"
                return (full, full)
    return (None, None)


def dotted(expr):
    fields = []
    while isinstance(expr, ast.Attribute):
        fields.append(expr.attr)
        expr = expr.value
    return (expr.id, tuple(reversed(fields))) if isinstance(expr, ast.Name) else (None, ())


class Source:
    def __init__(self, doc):
        self.doc = doc
        self.tree = doc["tree"]
        self.globals = bindings(self.tree.body)
        self.mutated_roots = set()
        self.local_sources = {}
        self.metadata_writes_cache = {}
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(node.ctx, (ast.Store, ast.Del)):
                base = node.value
                while isinstance(base, (ast.Attribute, ast.Subscript)):
                    base = base.value
                if isinstance(base, ast.Name):
                    self.mutated_roots.add(base.id)

    def global_binding(self, name):
        refs = self.globals.get(name, [])
        return refs[0] if len(refs) == 1 and refs[0] in self.tree.body else None

    @staticmethod
    def attribute_writes(body):
        roots=set()
        for n in local_walk(body):
            if isinstance(n,(ast.Attribute,ast.Subscript)) and isinstance(n.ctx,(ast.Store,ast.Del)):
                obj=n.value
                while isinstance(obj,(ast.Attribute,ast.Subscript)):
                    obj=obj.value
                if isinstance(obj,ast.Name):
                    roots.add(obj.id)
        return roots

    def metadata_mutated(self,name,scope=None):
        if scope is not None and scope.local.get(name):
            return name in self.attribute_writes(scope.body)
        if name not in self.mutated_roots:
            return False
        if name not in self.metadata_writes_cache:
            value=name in self.attribute_writes(self.tree.body)
            for n in self.tree.body:
                functions=([n] if isinstance(n,FUN) else [m for m in n.body if isinstance(m,FUN)] if isinstance(n,ast.ClassDef) else [])
                for fn in functions:
                    loc=bindings(fn.body).get(name,[])
                    shadow=name in argnames(fn) or bool(loc) and not any(isinstance(k,ast.Global) for k in loc)
                    if not shadow and name in self.attribute_writes(fn.body):
                        value=True
            self.metadata_writes_cache[name]=value
        return self.metadata_writes_cache[name]

    def metadata_witness(self,expression,scope,preceding,member="entry_points"):
        name,attrs=dotted(expression)
        return provenance.prove(self,name,attrs,scope,preceding,member)

    def metadata_name(self,expression,scope,preceding,member="entry_points"):
        return self.metadata_witness(expression,scope,preceding,member) is not None

    def group_constant(self, expr, scope):
        literal = strings(expr)
        if literal is not None:
            return literal
        base, attrs = dotted(expr)
        if len(attrs) == 1 and base in scope.constants and not scope.local.get(base):
            return scope.constants[base].get(attrs[0])
        if not isinstance(expr, ast.Name) or expr.id in scope.args or scope.local.get(expr.id):
            return None
        for n in self.tree.body:
            if (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                    and n.targets[0].id == expr.id and self.globals.get(expr.id) == n.targets):
                return strings(n.value)
        return None

    def group_query(self, node, scope, preceding):
        if (not isinstance(node, ast.Call) or node.args or len(node.keywords) != 1
                or node.keywords[0].arg != "group" or not self.metadata_name(node.func, scope, preceding)):
            return None
        group = self.group_constant(node.keywords[0].value, scope)
        return (group, anchor(self.doc, node)) if isinstance(group, str) and GROUP_NAME.fullmatch(group) else None

    def allowed_decorator(self, dec):
        if isinstance(dec, ast.Call):
            dec = dec.func
        name, attrs = dotted(dec)
        if name is None:
            return False
        b, _ = bind_import(self.global_binding(name), name)
        return b is not None and '.'.join([b, *attrs]) == "functools.lru_cache" and name not in self.mutated_roots

    def helpers(self):
        for n in self.tree.body:
            if (not isinstance(n, FUN) or not self.global_binding(n.name) is n
                    or not all(self.allowed_decorator(d) for d in n.decorator_list) or argnames(n)):
                continue
            scope = Scope(n.body, n)
            if hazard(n.body) or not n.body or not isinstance(n.body[-1], ast.Return):
                continue
            if any(isinstance(k, (ast.Return, ast.Yield, ast.YieldFrom)) for k in list(local_walk(n.body)) if k is not n.body[-1]):
                continue
            value = self.group_query(n.body[-1].value, scope, len(n.body) - 1)
            if value:
                yield n.name, value

    def hop(self, expression, scope, preceding, sources, helpers):
        query = self.group_query(expression, scope, preceding)
        if query:
            return query
        if not isinstance(expression, ast.Call) or expression.args or expression.keywords:
            return None
        base, attrs = dotted(expression.func)
        if base is None or base in scope.args or scope.local.get(base) or base in self.mutated_roots:
            return None
        ref = self.global_binding(base)
        if not attrs and (self.doc["path"], base) in helpers and isinstance(ref, FUN):
            return helpers[self.doc["path"], base]
        if isinstance(ref, ast.ImportFrom):
            mod = module_name(self.doc, ref)
            for a in ref.names:
                if (a.asname or a.name) != base:
                    continue
                if not attrs and len(sources.get(mod, [])) == 1:
                    value = helpers.get((sources[mod][0]["path"], a.name))
                    if value:
                        return value
                if len(attrs) == 1 and len(sources.get(mod + '.' + a.name, [])) == 1:
                    return helpers.get((sources[mod + '.' + a.name][0]["path"], attrs[0]))
        if isinstance(ref, ast.Import):
            for a in ref.names:
                if (a.asname or a.name.split('.')[0]) != base:
                    continue
                b, _ = bind_import(ref, base)
                full = '.'.join([b, *attrs])
                mod, _, fn = full.rpartition('.')
                if len(sources.get(mod, [])) == 1:
                    return helpers.get((sources[mod][0]["path"], fn))
        return None


class Scope:
    def __init__(self, body, function):
        self.body = body
        self.local = bindings(body)
        self.args = argnames(function) if function is not None else set()
        self.constants = {}
        self.literal_parameter_writes = set()
        for n in local_walk(body):
            if isinstance(n, ast.Assign) and strings(n.value) is not None:
                self.literal_parameter_writes.update(id(t) for t in n.targets if isinstance(t, ast.Name))

    def literal_parameter_before(self, name, line):
        return all(not isinstance(n, (ast.Global, ast.Nonlocal)) and
                   (n.lineno > line or id(n) in self.literal_parameter_writes)
                   for n in self.local.get(name, []))


def compare_name(node, item, scope):
    if (not isinstance(node, ast.Compare) or len(node.ops) != 1 or not isinstance(node.ops[0], ast.Eq)
            or len(node.comparators) != 1):
        return False, None
    a, b = node.left, node.comparators[0]
    for field, desired in ((a, b), (b, a)):
        if dotted(field) == (item, ("name",)):
            if (isinstance(desired, ast.Name) and desired.id != item and desired.id in scope.args
                    and not any(isinstance(k, (ast.Global, ast.Nonlocal)) or k.lineno <= node.lineno
                                for k in scope.local.get(desired.id, []))):
                return True, None
            literal = strings(desired)
            if literal is not None and ENTRY_NAME.fullmatch(literal):
                return True, literal
    return False, None


def load_sink(call):
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and call.func.attr == "load" and not call.args and not call.keywords):
        return None, False
    obj = call.func.value
    if isinstance(obj, ast.Name):
        return obj.id, False
    if (isinstance(obj, ast.Subscript) and isinstance(obj.value, ast.Name) and
            isinstance(obj.slice, ast.Constant) and type(obj.slice.value) is int and obj.slice.value == 0):
        return obj.value.id, True
    return None, False


def legacy_sinks(source, function, sources, helpers):
    scope = Scope(function.body, function)
    if hazard(scope.body):
        return
    # Restrict to direct statement assignments and guarded list[0].load();
    # arbitrary function calls, helper passthrough and attributes are not proven.
    for i, n in enumerate(scope.body):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                and isinstance(n.value, ast.ListComp) and len(n.value.generators) == 1):
            target = n.targets[0]
            gen, = n.value.generators
            if (scope.local.get(target.id) != [target] or target.id in source.mutated_roots or gen.is_async
                    or not isinstance(gen.target, ast.Name) or not isinstance(n.value.elt, ast.Name)
                    or n.value.elt.id != gen.target.id or len(gen.ifs) != 1):
                continue
            proved, desired = compare_name(gen.ifs[0], gen.target.id, scope)
            if not proved:
                continue
            query = source.hop(gen.iter, scope, i, sources, helpers)
            if not query or i + 1 == len(scope.body):
                continue
            branch = scope.body[i+1]
            if not (isinstance(branch, ast.If) and isinstance(branch.test, ast.Name) and branch.test.id == target.id and branch.body):
                continue
            statement = branch.body[0]
            call = statement.value if isinstance(statement, (ast.Return, ast.Assign, ast.Expr)) else None
            if load_sink(call) == (target.id, True):
                yield query, desired, n, call
        elif isinstance(n, ast.For) and isinstance(n.target, ast.Name) and scope.local.get(n.target.id) == [n.target] and n.body:
            branch = n.body[0]
            if not (isinstance(branch, ast.If) and branch.body):
                continue
            call = branch.body[0].value if isinstance(branch.body[0], (ast.Return, ast.Assign, ast.Expr)) else None
            if load_sink(call) != (n.target.id, False):
                continue
            proved, desired = compare_name(branch.test, n.target.id, scope)
            query = source.hop(n.iter, scope, i, sources, helpers)
            if proved and query:
                yield query, desired, n, call


def sinks(source, function, sources, helpers):
    seen = set()
    for query, name, match, sink in legacy_sinks(source, function, sources, helpers):
        seen.add(id(sink))
        yield flow.Query(*query), None if name is None else (name,), match, sink, True
    scope = Scope(function.body, function)
    if hazard(scope.body):
        return

    def hop(expr, index):
        q = source.hop(expr, scope, index, sources, helpers)
        return flow.Query(*q) if q is not None else None

    for found in flow.discover_collections(source, function, scope, hop, load_sink, dotted, strings, ENTRY_NAME.fullmatch):
        if id(found.call) not in seen:
            yield found.selection.query, found.selection.matches, found.selection.statement, found.call, found.selection.exact_match


def add_relations(docs, names, modules, meta, fingerprint, short, lease, blocked_modules=frozenset()):
    declarations, unknown = [], []
    for p, oid, raw in meta:
        candidates, diagnostics = parse_declarations(p, oid, raw)
        declarations.extend(candidates)
        unknown.extend(diagnostics)
    all_sources = [Source(d) for d in docs if not hazard(d["tree"].body)]
    namespace=defaultdict(list)
    for s in all_sources:
        namespace[s.doc["name"]].append(s)
    for s in all_sources:
        s.local_sources=namespace
    helpers = {(s.doc["path"], name): v for s in all_sources for name, v in s.helpers()}
    factories=Factories(all_sources,Scope,dotted,strings,GROUP_NAME)
    contextual,overscope=call_context.collect(all_sources,Scope,dotted,strings,GROUP_NAME,fields.statement_trace)
    by_group = defaultdict(list)
    for entry in declarations:
        by_group[entry[0]].append(entry)
    specialized,specialization_unknown=specialization.discover(all_sources,Scope,dotted,strings,GROUP_NAME,fields.load_receiver)
    for diagnostics in specialization_unknown.values():
        unknown.extend(diagnostics)
    contracts = {}
    for source in all_sources:
        d = source.doc
        direct = [f for f in d["tree"].body if isinstance(f, FUN)]
        methods = [f for c in d["tree"].body if isinstance(c, ast.ClassDef)
                   for f in c.body if isinstance(f, FUN)]
        flows, observations, review_scopes = fields.observe_source(source, Scope, dotted, strings, bind_import, GROUP_NAME, ENTRY_NAME, factories, contextual, overscope)
        unknown.extend(observations)
        candidates = [(*row, []) for f in [*direct, *methods] for row in sinks(source, f, names, helpers)]
        candidates.extend((item.query, item.names, item.match, item.load, True, item.anchors) for item in flows)
        candidates.extend((flow.Query(item.group,item.query),item.names,item.selection,item.call,True,item.evidence)
                          for item in specialized.get(d["path"],()))
        proved_loads={id(item[3]) for item in candidates}
        for trace,qsites in review_scopes:
            for _,n in trace:
                nodes=(local_walk([n.body]) if isinstance(n,ast.Lambda) else [n])
                for load in nodes:
                    if id(load) not in proved_loads and fields.load_receiver(load) is not None:
                        unknown.append({**anchor(d,load),"reason":"entrypoint_query_load_flow_unresolved","query_sites":qsites[:8]})
        for query, wanted, match, sink, proved, flow_anchors in candidates:
            group, query_at = query.group, query.at
            if not proved:
                unknown.append({**anchor(d, sink), "reason":"entrypoint_loader_selection_unproved","group":group})
                continue
            here = anchor(d, sink)
            check = anchor(d, match)
            unknown.append({**here, "reason": "entrypoint_runtime_installation_and_precedence_unknown","group":group,"name":wanted})
            entries = [row for row in by_group.get(group, ()) if wanted is None or row[1] in wanted]
            if not entries:
                unknown.append({**here, "reason": "entrypoint_consumed_local_declaration_absent", "group": group, "name": wanted})
            for _, name, mod, sym, decl in entries:
                ds = names.get(mod, [])
                resolved = flow.resolve_local_object(ds[0], sym, names, bindings, module_name, anchor) if len(ds) == 1 else None
                if resolved is None:
                    reason=("entrypoint_protected_local_provider_unverified" if mod in blocked_modules else
                            "entrypoint_external_or_out_of_scope_target_unverified" if not ds else "entrypoint_local_object_unresolved")
                    unknown.append({**decl,"reason":reason,"group":group,"name":name,"source_load":here,"query":query_at})
                    continue
                provider, there, via = resolved
                a, b = d["module"], provider["module"]
                cid = short(["source_python_entrypoint", d["path"], provider["path"], group, name])
                contract = contracts.setdefault(cid, {
                    "contract_id": cid, "consumer": a, "provider": b, "receiver_role": modules[a]["role"],
                    "sender_role": modules[b]["role"], "cross_domain": modules[a]["domain"] != modules[b]["domain"],
                    "intra_module": a == b, "relation_kind": "source_python_entrypoint",
                    "weight": 5, "weight_basis": {"source_anchored_packaging_entrypoint": 5},
                    "input": "approved Git pyproject entry-point declaration and source match/load flow",
                    "output": "conditional local candidate, not installed plugin identity",
                    "acceptance": "within one owner; graph only" if a == b else "independently verify the source anchors",
                    "condition": "requires this distribution to be installed; runtime precedence, overrides and external candidates unknown",
                    "deadline_seconds": lease, "escalation": "owner_review_required",
                    "signing": "ed25519-host-enrolled-role", "evidence": [], "supporting_evidence": []})
                e = {"consumer": here, "provider": there, "declaration": decl, "symbol": mod + ":" + sym,
                     "kind": "conditional_package_entrypoint", "group": group, "name": name}
                if e not in contract["evidence"]:
                    contract["evidence"].append(e)
                for ev in [query_at, check, decl, *via, *flow_anchors]:
                    if ev not in contract["supporting_evidence"]:
                        contract["supporting_evidence"].append(ev)
    for c in contracts.values():
        c["evidence"].sort(key=lambda x: x["consumer"]["line"])
        c["supporting_evidence"].sort(key=lambda x: (x["path"], x["line"]))
        c["fingerprint"] = fingerprint(c)
    return contracts, unknown
