"""Small lexical IR for exact metadata queries and typed instance-field flows.

Tracks named collection/point origins in one class only; no runtime imports,
MRO, externally mutated state, inferred execution order or arbitrary call graph.
"""
import ast
from collections import defaultdict
from dataclasses import dataclass

from .organization_dynamic import COMPREHENSIONS, anchor, bindings, hazard, local_walk
from .organization_entrypoint_flow import Query, name_terms, simple_assignment
from . import organization_entrypoint_selector as named_selector

MAX_METHODS = 96
MAX_METHOD_NODES = 4096
MAX_CACHE_FIELDS = 32


@dataclass(frozen=True)
class Fact:
    query: Query
    point: bool
    names: tuple[str, ...] | None
    parameter: str | None
    anchors: tuple
    partial: bool = False


@dataclass(frozen=True)
class CacheLoad:
    query: Query
    names: tuple[str, ...] | None
    match: ast.AST
    load: ast.Call
    anchors: list


def idx_zero(n):
    return isinstance(n, ast.Constant) and type(n.value) is int and n.value == 0


def load_receiver(n):
    if isinstance(n, ast.Call) and not n.args and not n.keywords and isinstance(n.func, ast.Attribute) and n.func.attr == "load":
        return n.func.value
    return None


def read_query(source, node, scope, preceding, strings, groups, names):
    if not isinstance(node, ast.Call) or node.args or not source.metadata_name(node.func, scope, preceding):
        return None
    options = {k.arg: k.value for k in node.keywords}
    if len(options) != len(node.keywords):
        return None
    g=options.get("group")
    group = source.group_constant(g, scope)
    if group is None and isinstance(g,ast.Name):
        binding=next((n for n in scope.body[:preceding] if simple_assignment(n)[0]==g.id and stable_single_local(g.id,n,scope)),None)
        if binding is not None:
            group=strings(binding.value)
    if group is None or not groups.fullmatch(group) or not set(options) <= {"group", "name"}:
        return None
    name = options.get("name")
    literal = strings(name)
    wanted = (literal,) if literal is not None and names.fullmatch(literal) else None
    parameter = name.id if isinstance(name, ast.Name) and name.id in scope.args and not scope.local.get(name.id) else None
    if name is not None and wanted is None and parameter is None:
        return None
    anchored=list(source.metadata_witness(node.func,scope,preceding) or [])
    group_expr = options.get("group")
    if isinstance(group_expr, ast.Name):
        refs = scope.local.get(group_expr.id) or source.globals.get(group_expr.id, [])
        if len(refs) == 1:
            anchored.append(anchor(source.doc, refs[0]))
    elif isinstance(group_expr, ast.Attribute) and isinstance(group_expr.value, ast.Name):
        marker = getattr(scope, "constant_anchors", {}).get((group_expr.value.id, group_expr.attr))
        if marker is not None:
            anchored.append(marker)
    return Fact(Query(group, anchor(source.doc, node)), False, wanted, parameter, tuple(anchored))


def statement_trace(body):
    """Yield nodes with owner index; analyze only the first iterable of a comprehension."""
    count = 0
    for i, st in enumerate(body):
        for n in local_walk([st]):
            yield i, n
            count += 1
            if count > MAX_METHOD_NODES:
                return
            if isinstance(n, COMPREHENSIONS) and n.generators:
                for outer in local_walk([n.generators[0].iter]):
                    yield i, outer
                    count += 1
                    if count > MAX_METHOD_NODES:
                        return


def stable_single_local(name, statement, scope):
    return (name is not None and isinstance(statement, ast.Assign) and len(statement.targets) == 1
            and scope.local.get(name) == [statement.targets[0]])


def first_of(node, expected):
    return (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name)
            and node.value.id == expected and idx_zero(node.slice))


def field(n, receiver, dotted):
    if isinstance(n, ast.Subscript):
        root, attrs = dotted(n.value)
        if root == receiver and len(attrs) == 1:
            return attrs[0], n.slice
    return None, None


def method_defs(cls):
    all_defs = [n for n in cls.body if isinstance(n, ast.FunctionDef)]
    if len(all_defs) > MAX_METHODS:
        return []
    b = bindings(cls.body)
    return [n for n in all_defs if b.get(n.name) == [n]]


def signature(source, fn):
    args = [a.arg for a in [*fn.args.posonlyargs, *fn.args.args]]
    if not fn.decorator_list:
        return (args[0], args[1:]) if args else (None, [])
    if (len(fn.decorator_list) == 1 and isinstance(fn.decorator_list[0], ast.Name)
            and fn.decorator_list[0].id == "staticmethod" and not source.globals.get("staticmethod")):
        return None, args
    return None, []


def class_strings(cls, strings, source, dotted):
    seen = bindings(cls.body)
    out = {}
    for n in cls.body:
        if not isinstance(n, (ast.Assign, ast.AnnAssign)):
            continue
        targets = n.targets if isinstance(n, ast.Assign) else [n.target]
        if len(targets) == 1 and isinstance(targets[0], ast.Name) and seen.get(targets[0].id) == targets:
            text = strings(n.value)
            if text is not None:
                out[targets[0].id] = text
    for fn in method_defs(cls):
        receiver, _ = signature(source, fn)
        for n in local_walk(fn.body):
            if isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del)):
                root, attrs = dotted(n)
                if root in {receiver, cls.name} and len(attrs) == 1:
                    out.pop(attrs[0], None)
    return out


def typed_cache_fields(source, klass, Scope, dotted, bind_import):
    result = {}
    scope = Scope([], None)
    class_symbols = bindings(klass.body)
    for n in klass.body:
        if not (isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and
                isinstance(n.value, ast.Dict) and not n.value.keys and class_symbols.get(n.target.id) == [n.target]
                and isinstance(n.annotation, ast.Subscript) and isinstance(n.annotation.slice, ast.Tuple)
                and len(n.annotation.slice.elts) == 2):
            continue
        root, attrs = dotted(n.annotation.value)
        if root in class_symbols:
            continue
        base, _ = bind_import(source.global_binding(root), root)
        is_dict = root == "dict" and not attrs and not source.globals.get(root)
        is_typed_dict = base and '.'.join([base, *attrs]) == "typing.Dict"
        key, point = n.annotation.slice.elts
        origin, _ = dotted(point)
        if not ((is_dict or is_typed_dict) and isinstance(key, ast.Name) and key.id == "str"
                and not source.globals.get("str") and "str" not in class_symbols and origin not in class_symbols
                and source.metadata_name(point, scope, 0, member="EntryPoint")):
            continue
        if len(result) == MAX_CACHE_FIELDS:
            return {}
        result[n.target.id] = n
    return result


def method_summary(source, fn, scope, query_at, receiver, args):
    """Direct returned collection or guarded first item; fallback stays unknown."""
    for i, st in enumerate(fn.body):
        if isinstance(st, ast.Return):
            q = query_at(st.value, scope, i)
            if q:
                return q
            continue
        name, value = simple_assignment(st)
        q = query_at(value, scope, i)
        if not q or not stable_single_local(name, st, scope) or i + 1 >= len(fn.body):
            continue
        guard = fn.body[i + 1]
        if (isinstance(guard, ast.If) and isinstance(guard.test, ast.Name) and guard.test.id == name and guard.body
                and isinstance(guard.body[0], ast.Return) and first_of(guard.body[0].value, name)):
            ret = guard.body[0]
            other_returns = any(isinstance(x, ast.Return) and x is not ret for x in local_walk(fn.body))
            return Fact(q.query, True, q.names, q.parameter, (*q.anchors, anchor(source.doc, ret)), other_returns)
    return None


def helper_call(source, node, definitions, summaries, klass, receiver, scope, dotted, strings, names):
    if not isinstance(node, ast.Call) or node.keywords:
        return None
    root, attrs = dotted(node.func)
    if len(attrs) != 1 or root not in {klass.name, receiver}:
        return None
    if root == klass.name and (scope.local.get(root) or root in scope.args):
        return None
    if root == receiver and scope.local.get(root):
        return None
    summary = summaries.get(attrs[0])
    if summary is None:
        return None
    fn = definitions[attrs[0]]
    other_receiver, args = signature(source, fn)
    if (root == klass.name and other_receiver is not None) or len(node.args) != len(args):
        return None
    wanted, param = summary.names, summary.parameter
    if param in args:
        candidate = node.args[args.index(param)]
        literal = strings(candidate)
        if literal is not None and names.fullmatch(literal):
            wanted, param = (literal,), None
        elif isinstance(candidate, ast.Name) and candidate.id in scope.args and not scope.local.get(candidate.id):
            param = candidate.id
        else:
            return None
    return Fact(summary.query, summary.point, wanted, param, (*summary.anchors, anchor(source.doc, node)), summary.partial)


def ordinary_loop(source, fn, scope, query_at, dotted, strings, names):
    """One direct, non-escaped metadata collection feeding an actual loop load."""
    parents={id(ch):n for n in local_walk(fn.body) for ch in ast.iter_child_nodes(n)}
    for i,loop in enumerate(fn.body):
        if not isinstance(loop,ast.For) or not isinstance(loop.target,ast.Name):
            continue
        item=loop.target.id
        if scope.local.get(item)!=[loop.target] or item in source.attribute_writes(loop.body):
            continue
        expr=loop.iter
        index=i
        if isinstance(expr,ast.Name):
            var=expr.id
            refs=scope.local.get(var,[])
            if len(refs)!=1:
                continue
            node=parents.get(id(refs[0]))
            if not isinstance(node,ast.Assign) or node not in fn.body[:i] or simple_assignment(node)[0]!=var:
                continue
            readonly={id(expr)}
            # Diagnostics may enumerate names/values without passing a live
            # collection or its EntryPoint objects to an arbitrary callee.
            for projection in ast.walk(fn):
                if not (isinstance(projection,(ast.ListComp,ast.GeneratorExp)) and len(projection.generators)==1):
                    continue
                readonly_iter,=projection.generators
                if (isinstance(readonly_iter.iter,ast.Name) and readonly_iter.iter.id==var and isinstance(readonly_iter.target,ast.Name)
                        and not readonly_iter.ifs and not readonly_iter.is_async and isinstance(projection.elt,ast.Attribute)
                        and isinstance(projection.elt.value,ast.Name) and projection.elt.value.id==readonly_iter.target.id
                        and projection.elt.attr in {"name","value","group"}):
                    readonly.add(id(readonly_iter.iter))
            if any(isinstance(x,ast.Name) and x.id==var and isinstance(x.ctx,ast.Load) and id(x) not in readonly for x in ast.walk(fn)):
                continue
            expr=node.value
            index=fn.body.index(node)
        if (isinstance(expr,ast.Call) and isinstance(expr.func,ast.Name) and expr.func.id=="list"
                and len(expr.args)==1 and not expr.keywords and not source.globals.get("list")
                and "list" not in scope.args and not scope.local.get("list")):
            expr=expr.args[0]
        fact=query_at(expr,scope,index)
        if fact is None:
            continue
        for n in local_walk(loop.body):
            obj=load_receiver(n)
            if not isinstance(obj,ast.Name) or obj.id!=item:
                continue
            narrowed=fact.names
            okay=True
            cursor=n
            while cursor is not loop and id(cursor) in parents:
                parent=parents[id(cursor)]
                if isinstance(parent,ast.If):
                    cond=parent.test
                    if isinstance(cond,ast.Constant) and type(cond.value) is bool:
                        okay=cond.value if cursor in parent.body else not cond.value
                    if any(dotted(x)==(item,("name",)) for x in ast.walk(cond)):
                        valid, wanted=name_terms(cond,item,scope,dotted,strings,names.fullmatch)
                        if valid and cursor in parent.body:
                            if wanted is not None:
                                narrowed=wanted if narrowed is None else tuple(sorted(set(narrowed)&set(wanted)))
                        elif not (isinstance(cond,ast.Compare) and len(cond.ops)==1 and isinstance(cond.ops[0],(ast.In,ast.NotIn))
                                  and isinstance(cond.comparators[0],ast.Attribute)):
                            okay=False
                if not okay:
                    break
                cursor=parent
            if okay and narrowed != ():
                yield CacheLoad(fact.query,narrowed,loop,n,list(fact.anchors))


def contextual_loads(source,fn, scope, context, dotted, group_pattern, limit_name_pattern):
    """Only name-guarded loads on an exact collection under one frozen call context."""
    if len(list(statement_trace(fn.body)))>MAX_METHOD_NODES:
        return
    for index,st in enumerate(fn.body):
        coll,val=simple_assignment(st)
        if (not stable_single_local(coll,st,scope) or not isinstance(val,ast.Call) or val.args
                or len(val.keywords)!=1 or val.keywords[0].arg!="group"
                or not isinstance(val.keywords[0].value,ast.Name)):
            continue
        param=val.keywords[0].value.id
        if (param not in scope.args or scope.local.get(param) or param not in context.values
                or not group_pattern.fullmatch(context.values[param])):
            continue
        witness=source.metadata_witness(val.func,scope,index)
        if witness is None or coll in source.attribute_writes(fn.body):
            continue
        query=Query(context.values[param],anchor(source.doc,val))
        anchors=[*context.evidence,*witness]
        valid_uses=set()
        site_list=[]
        for loop in fn.body[index+1:]:
            if not (isinstance(loop,ast.For) and isinstance(loop.iter,ast.Name) and loop.iter.id==coll and isinstance(loop.target,ast.Name)):
                continue
            name=loop.target.id
            declarations=scope.local.get(name,[])
            siblings=[x.target for x in fn.body[index+1:] if isinstance(x,ast.For) and isinstance(x.iter,ast.Name) and x.iter.id==coll and isinstance(x.target,ast.Name) and x.target.id==name]
            if set(siblings)!=set(declarations) or name in source.attribute_writes(loop.body):
                continue
            parents={id(ch):a for a in local_walk(loop.body) for ch in ast.iter_child_nodes(a)}
            for x in local_walk(loop.body):
                if not isinstance(x,ast.Name) or x.id!=name or not isinstance(x.ctx,ast.Load):
                    continue
                p=parents.get(id(x))
                if isinstance(p,ast.Attribute) and p.value is x and p.attr in {"name","value","group"}:
                    continue
                if (isinstance(p,ast.Attribute) and p.value is x and p.attr=="load"
                        and load_receiver(parents.get(id(p))) is x):
                    continue
                break
            else:
                valid_uses.add(id(loop.iter))
                for site in local_walk(loop.body):
                    received=load_receiver(site)
                    if not isinstance(received,ast.Name) or received.id!=name:
                        continue
                    cursor=site
                    guards=[]
                    allowed=True
                    selected=None
                    while id(cursor) in parents:
                        p=parents[id(cursor)]
                        if isinstance(p,ast.If):
                            condition=p.test
                            if isinstance(condition,ast.Constant) and type(condition.value) is bool:
                                allowed=condition.value if cursor in p.body else not condition.value
                            if any(dotted(y)==(name,("name",)) for y in ast.walk(condition)):
                                if cursor not in p.body:
                                    allowed=False
                                elif (isinstance(condition,ast.Compare) and len(condition.ops)==1
                                      and isinstance(condition.ops[0],ast.Eq)
                                      and dotted(condition.left)==(name,("name",))
                                      and isinstance(condition.comparators[0],ast.Constant)
                                      and isinstance(condition.comparators[0].value,str)
                                      and limit_name_pattern.fullmatch(condition.comparators[0].value)):
                                    selected=(condition.comparators[0].value,)
                                else:
                                    alternatives=condition.values if isinstance(condition,ast.BoolOp) and isinstance(condition.op,ast.Or) else [condition]
                                    def permissible(term):
                                        if not isinstance(term,ast.Compare) or len(term.ops)!=1:
                                            return False
                                        right=term.comparators[0]
                                        return (isinstance(term.ops[0],ast.In) and dotted(term.left)==(name,("name",))
                                                and isinstance(right,(ast.Name,ast.Attribute)) or
                                                isinstance(term.ops[0],ast.Is) and isinstance(term.left,ast.Name)
                                                and isinstance(right,ast.Constant) and right.value is None)
                                    if not all(permissible(y) for y in alternatives):
                                        allowed=False
                                guards.append(anchor(source.doc,p))
                        cursor=p
                        if not allowed:
                            break
                    if allowed:
                        site_list.append(CacheLoad(query,selected,loop,site,[*anchors,*guards]))
        all_parents={id(ch):x for x in local_walk(fn.body) for ch in ast.iter_child_nodes(x)}
        for x in ast.walk(fn):
            if not isinstance(x,ast.Name) or x.id!=coll or not isinstance(x.ctx,ast.Load) or id(x) in valid_uses:
                continue
            p=all_parents.get(id(x))
            if (isinstance(p,ast.Call) and isinstance(p.func,ast.Name) and p.func.id=="len" and not p.keywords and p.args==[x]
                    and not source.globals.get("len") and not scope.local.get("len") and "len" not in scope.args):
                continue
            break
        else:
            yield from site_list


def observe_source(source, Scope, dotted, strings, bind_import, groups, names, factories, contextual, overscope):
    doc = source.doc
    candidates, observations, review_scopes = [], [], []

    def query_at(node, scope, i):
        direct=read_query(source,node,scope,i,strings,groups,names)
        if direct is not None:
            return direct
        summary=factories.observation(source,node,scope,i)
        if summary is None or summary[0] is None:
            return None
        group,proof=summary
        return Fact(Query(group,anchor(source.doc,node)),False,None,None,tuple(proof))

    def observe_calls(scope):
        trace=list(statement_trace(scope.body))
        qsites=[]
        for i,n in trace:
            if not isinstance(n,ast.Call):
                continue
            direct=source.metadata_witness(n.func,scope,i)
            if direct is None:
                alternative=factories.observation(source,n,scope,i)
                if alternative is None:
                    continue
            else:
                alternative=None
            q=query_at(n,scope,i)
            marker = {**anchor(doc,n), "reason": "entrypoint_query_observed_not_evidence_of_load"}
            if q:
                marker["group"] = q.query.group
                marker["selection"] = ("name-filtered" if q.names is not None or q.parameter is not None else "group")
            marker["binding"]=list(direct if direct is not None else alternative[1])
            if marker not in observations:
                observations.append(marker)
            qsites.append(anchor(doc,n))
        if qsites:
            review_scopes.append((trace,qsites))

    # Top-level genuine query calls have no local scope: represent unchanged
    # module bindings as globals, not as a second conflicting namespace.
    root_scope = Scope(source.tree.body, None)
    root_scope.local = {}
    observe_calls(root_scope)
    for node in source.tree.body:
        if isinstance(node, ast.FunctionDef) and not hazard(node.body):
            scope = Scope(node.body, node)
            observe_calls(scope)
            candidates.extend(ordinary_loop(source,node,scope,query_at,dotted,strings,names))
            context_key=(source.doc["path"],node.name,node.lineno)
            if context_key in overscope:
                observations.append({**anchor(source.doc,node),"reason":"entrypoint_call_context_budget_exceeded"})
            assigned_contexts=contextual.get(context_key,())
            if context_key not in overscope:
                def selected_fact(group,query,selected,loop,call,proof):
                    return CacheLoad(Query(group,anchor(doc,query)),selected,loop,call,proof)
                for item in named_selector.load_sites(source,node,scope,factories,assigned_contexts,dotted,names,selected_fact,load_receiver):
                    candidates.append(item)
                    observations.append({**anchor(doc,item.load),"reason":"entrypoint_named_selector_runtime_precedence_unknown",
                        "group":item.query.group,"selector":"runtime-name-unpinned" if item.names is None else list(item.names),
                        "query":item.query.at})
            for context in assigned_contexts:
                for fact in contextual_loads(source,node,scope,context,dotted,groups,names):
                    candidates.append(fact)
                    issue={**anchor(source.doc,fact.load),"reason":"entrypoint_call_context_runtime_gates_unknown",
                           "group":fact.query.group,"call_context":list(context.evidence)}
                    if issue not in observations:
                        observations.append(issue)
            # Independent direct name-selected collection [0].load() path.
            for i, n in statement_trace(scope.body):
                value = load_receiver(n)
                if isinstance(value, ast.Subscript) and idx_zero(value.slice):
                    q = query_at(value.value, scope, i)
                    if q and (q.names is not None or q.parameter is not None):
                        candidates.append(CacheLoad(q.query, q.names, value.value, n, list(q.anchors)))
        if not isinstance(node, ast.ClassDef) or source.global_binding(node.name) is not node:
            continue
        definitions = {f.name: f for f in method_defs(node)}
        constants = class_strings(node, strings, source, dotted)
        fields = typed_cache_fields(source, node, Scope, dotted, bind_import)
        scopes, summaries = {}, {}
        class_incomplete = len(definitions) != sum(isinstance(m,ast.FunctionDef) for m in node.body)
        for name, fn in definitions.items():
            trace = list(statement_trace(fn.body))
            if len(trace) > MAX_METHOD_NODES or hazard(fn.body):
                class_incomplete = True
                continue
            receiver, args = signature(source, fn)
            scope = Scope(fn.body, fn)
            scope.constants[node.name] = constants
            roots = [node.name]
            if receiver is not None:
                scope.constants[receiver] = constants
                roots.append(receiver)
            class_names = bindings(node.body)
            scope.constant_anchors = {(root, k): anchor(doc, class_names[k][0]) for root in roots for k in constants}
            scopes[name] = (scope, trace, receiver, args)
            observe_calls(scope)
            candidates.extend(ordinary_loop(source,fn,scope,query_at,dotted,strings,names))
            if receiver is not None or not fn.decorator_list or (
                len(fn.decorator_list) == 1 and isinstance(fn.decorator_list[0], ast.Name)
                and fn.decorator_list[0].id == "staticmethod" and not source.globals.get("staticmethod")
            ):
                fact = method_summary(source, fn, scope, query_at, receiver, args)
                if fact:
                    summaries[name] = fact
        if not fields:
            continue
        stores, ambiguous, reads = defaultdict(list), set(fields) if class_incomplete else set(), []
        for name, (scope, trace, receiver, _) in scopes.items():
            if receiver is None or scope.local.get(receiver):
                continue
            assignments = defaultdict(list)
            known_writes = set()
            for i, n in trace:
                local, val = simple_assignment(n)
                if stable_single_local(local, n, scope):
                    f = helper_call(source, val, definitions, summaries, node, receiver, scope, dotted, strings, names)
                    if f is not None:
                        assignments[local].append((n, f))
                if isinstance(n, ast.For) and isinstance(n.target, ast.Name) and scope.local.get(n.target.id) == [n.target]:
                    it = n.target.id
                    fact = (query_at(n.iter, scope, i) or
                            helper_call(source, n.iter, definitions, summaries, node, receiver, scope, dotted, strings, names))
                    if fact is not None and not fact.point:
                        for st in n.body:
                            if not isinstance(st, ast.Assign) or len(st.targets) != 1 or not isinstance(st.value, ast.Name) or st.value.id != it:
                                continue
                            k, pick = field(st.targets[0], receiver, dotted)
                            if k in fields and dotted(pick) == (it, ("name",)):
                                stores[k].append((n, st, fact))
                                known_writes.add(id(st.targets[0]))
                if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.value, ast.Name):
                    f, pick = field(n.targets[0], receiver, dotted)
                    if f in fields and n.value.id in assignments and isinstance(pick, ast.Name):
                        for producer, fact in assignments[n.value.id]:
                            if fact.point and fact.parameter == pick.id and producer.lineno < n.lineno:
                                stores[f].append((producer, n, fact))
                                known_writes.add(id(n.targets[0]))
                obj = load_receiver(n)
                f, pick = field(obj, receiver, dotted)
                if f in fields:
                    literal = strings(pick)
                    if literal is not None and names.fullmatch(literal):
                        reads.append((n, f, (literal,)))
                    elif isinstance(pick, ast.Name):
                        reads.append((n, f, None))
                    else:
                        observations.append({**anchor(doc,n),"reason":"entrypoint_cache_load_key_unproved","field":f})
            parent = {id(ch): node_ for _, node_ in trace for ch in ast.iter_child_nodes(node_)}
            for _, n in trace:
                if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load):
                    root, attrs = dotted(n)
                    if root in {receiver, node.name} and len(attrs) == 1 and attrs[0] in fields:
                        p = parent.get(id(n))
                        local_use = (isinstance(p, ast.Subscript) and p.value is n or
                                     isinstance(p, ast.Compare) and all(isinstance(op, (ast.In, ast.NotIn)) for op in p.ops) or
                                     isinstance(p, ast.Attribute) and p.value is n and p.attr in {"items", "values", "keys", "get", "copy"}
                                     and isinstance(parent.get(id(p)), ast.Call) and parent[id(p)].func is p)
                        if not local_use:
                            ambiguous.add(attrs[0])
                if isinstance(n, ast.Subscript) and isinstance(n.ctx, (ast.Store, ast.Del)):
                    f, _ = field(n, receiver, dotted)
                    if f in fields and id(n) not in known_writes:
                        ambiguous.add(f)
                if isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del)):
                    root, attrs = dotted(n)
                    if root == receiver and len(attrs) == 1 and attrs[0] in fields:
                        ambiguous.add(attrs[0])
                if isinstance(n, ast.Call):
                    root, attrs = dotted(n.func)
                    if root == receiver and len(attrs) == 2 and attrs[0] in fields and attrs[1] not in {"items","keys","values","get","copy"}:
                        ambiguous.add(attrs[0])
        for load, f, selected in reads:
            facts = stores[f]
            group_names = {x[2].query.group for x in facts}
            if not facts or len(group_names) != 1 or f in ambiguous:
                observations.append({**anchor(doc,load), "reason":"entrypoint_typed_cache_write_or_group_unproved","field":f})
                continue
            seen = set()
            for origin, stored, fact in facts:
                wanted = selected if fact.names is None else fact.names if selected is None else tuple(sorted(set(selected) & set(fact.names)))
                if wanted == () or (fact.query.group, wanted) in seen:
                    continue
                seen.add((fact.query.group, wanted))
                if any(other.partial for _, _, other in facts):
                    item = {**anchor(doc,load),"reason":"entrypoint_cache_has_unproved_fallback","field":f}
                    if item not in observations:
                        observations.append(item)
                anchors = [anchor(doc, fields[f])]
                for other_origin, other_stored, other in facts:
                    for item in [anchor(doc, other_origin), anchor(doc, other_stored), other.query.at, *other.anchors]:
                        if item not in anchors:
                            anchors.append(item)
                candidates.append(CacheLoad(fact.query, wanted, origin, load, anchors))
            observations.append({**anchor(doc,load),"reason":"entrypoint_cache_runtime_order_or_external_mutation_unknown","field":f})
    return candidates, observations, review_scopes
