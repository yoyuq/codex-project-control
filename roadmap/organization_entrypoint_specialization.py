"""Conservative value/summary proof for finite source entry-point group instantiations.

Only literals are specialized; typed external objects, execution and arbitrary
method/call evaluation are not involved.
"""
import ast
from collections import defaultdict
from dataclasses import dataclass

from .organization_dynamic import FUN, anchor, bindings, local_walk, module_name

MAX_BINDINGS = 48
MAX_INSTANCES = 32
MAX_SCOPES = 256
MAX_DEPTH = 4
MAX_GROUP_CHARS = 160


@dataclass(frozen=True)
class GroupHelper:
    parameter: str
    query: dict
    proof: tuple


@dataclass(frozen=True)
class Action:
    call: ast.Call
    selection: ast.AST
    group: str
    names: tuple[str,...] | None
    query: dict
    evidence: list


def by_name(doc, expr, source, namespace, dotted):
    root, attrs = dotted(expr)
    if not root or root in source.mutated_roots:
        return None, None
    entry = source.global_binding(root)
    if not attrs and isinstance(entry, (ast.ClassDef, *FUN)):
        return doc, entry
    if isinstance(entry, ast.ImportFrom):
        base = module_name(doc,entry)
        matches=[a for a in entry.names if (a.asname or a.name)==root]
        if len(matches)!=1:
            return None,None
        a,=matches
        if not attrs:
            module, symbol=base,a.name
        elif len(attrs)==1:
            module, symbol=f"{base}.{a.name}",attrs[0]
        else:
            return None,None
    elif isinstance(entry,ast.Import) and attrs:
        aliases=[a for a in entry.names if (a.asname or a.name.split(".")[0])==root]
        if len(aliases)!=1:
            return None,None
        alias,=aliases
        module=".".join([alias.name if alias.asname else root,*attrs[:-1]])
        symbol=attrs[-1]
    else:
        return None,None
    choices=namespace.get(module,[])
    if len(choices)!=1:
        return None,None
    owner=choices[0]
    target=owner.global_binding(symbol)
    return (owner.doc,target) if isinstance(target,(ast.ClassDef,*FUN)) else (None,None)


def role_params(func):
    args=func.args
    if args.vararg or args.kwarg:
        return None
    pos=[*args.posonlyargs,*args.args]
    return pos,args.kwonlyargs,{x.arg: value for x,value in [
        *zip(pos[len(pos)-len(args.defaults):],args.defaults),
        *((p,v) for p,v in zip(args.kwonlyargs,args.kw_defaults) if v is not None)]}


def helper_summary(source, func, Scope, dotted):
    params=role_params(func)
    if params is None or len(params[0])!=1 or params[1] or params[2] or not all(source.allowed_decorator(d) for d in func.decorator_list):
        return None
    param=params[0][0].arg
    parts=[x for x in func.body if not (isinstance(x,ast.Expr) and isinstance(x.value,ast.Constant) and isinstance(x.value.value,str))]
    if len(parts)!=1 or not isinstance(parts[0],ast.Return) or not isinstance(parts[0].value,ast.DictComp):
        return None
    value=parts[0].value
    if len(value.generators)!=1:
        return None
    row,=value.generators
    if not isinstance(row.target,ast.Name) or row.target.id==param or row.ifs or row.is_async:
        return None
    name=row.target.id
    if dotted(value.key)!=(name,("name",)) or not isinstance(value.value,ast.Name) or value.value.id!=name:
        return None
    q=row.iter
    scope=Scope(func.body,func)
    if (not isinstance(q,ast.Call) or q.args or len(q.keywords)!=1 or q.keywords[0].arg!="group"
            or not isinstance(q.keywords[0].value,ast.Name) or q.keywords[0].value.id!=param):
        return None
    authority=source.metadata_witness(q.func,scope,0)
    if authority is None:
        return None
    return GroupHelper(param,anchor(source.doc,q),tuple(authority))


def fields_for(source, cls, dotted):
    methods=[n for n in cls.body if isinstance(n,FUN)]
    by=bindings(cls.body)
    if any(n.name in {"__getattribute__","__setattr__","__delattr__","__new__"} for n in methods):
        return None
    init=by.get("__init__",[])
    if len(init)!=1 or init[0] not in cls.body or not isinstance(init[0],ast.FunctionDef):
        return None
    init=init[0]
    params=role_params(init)
    if params is None or not params[0] or init.decorator_list:
        return None
    receiver,*rest=[x.arg for x in params[0]]
    valid=set(rest)|{x.arg for x in params[1]}
    proposed={}
    seen=bindings(init.body)
    if seen.get(receiver):
        return None
    for n in init.body:
        if (isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.value,ast.Name)
                and n.value.id in valid and not seen.get(n.value.id)):
            root,attrs=dotted(n.targets[0])
            if root==receiver and len(attrs)==1:
                proposed[attrs[0]]=(n.value.id,n.targets[0],n)
    for method in methods:
        signature=role_params(method)
        if signature is None or not signature[0]:
            continue
        owner=signature[0][0].arg
        for n in local_walk(method.body):
            if isinstance(n,ast.Attribute) and isinstance(n.ctx,(ast.Store,ast.Del)):
                root,attrs=dotted(n)
                if root in {owner,cls.name} and len(attrs)==1 and attrs[0] in proposed:
                    target=proposed[attrs[0]][1]
                    if method is not init or n is not target:
                        proposed.pop(attrs[0],None)
            if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id in {"setattr","delattr","vars"} and n.args and isinstance(n.args[0],ast.Name) and n.args[0].id==owner:
                # Unknown direct reflective mutation defeats a frozen field value.
                proposed.clear()
    return init,params,proposed


def bind_values(call, params, strings, *, positional_only=()):
    pos, kw, defaults=params
    if len(call.args)>len(pos)-1 or len(call.args)+len(call.keywords)>MAX_BINDINGS:
        return None
    if any(isinstance(a,ast.Starred) for a in call.args):
        return None
    selected={p.arg:a for p,a in zip(pos[1:],call.args)}
    full={a.arg for a in [*pos[1:],*kw]}
    for k in call.keywords:
        if k.arg not in full or k.arg in selected or k.arg in positional_only:
            return None
        selected[k.arg]=k.value
    if any(name not in selected and name not in defaults for name in full):
        return None
    return {k:strings(selected.get(k,defaults.get(k))) for k in full}


def scalar(expr, fields, receiver, dotted, strings):
    value=strings(expr)
    if value is not None:
        return value
    root,attrs=dotted(expr)
    if root==receiver and len(attrs)==1:
        return fields.get(attrs[0])
    return None


def group_value(expr, fields, receiver, dotted, strings):
    value=scalar(expr,fields,receiver,dotted,strings)
    if value is not None:
        return value
    if not isinstance(expr,ast.JoinedStr) or not 1<=len(expr.values)<=MAX_BINDINGS:
        return None
    terms=[]
    for b in expr.values:
        value=strings(b)
        if value is None and isinstance(b,ast.FormattedValue) and b.conversion==-1 and b.format_spec is None:
            value=scalar(b.value,fields,receiver,dotted,strings)
        if value is None:
            return None
        terms.append(value)
    return "".join(terms)


def blocks(body):
    q=[(body,0)]
    steps=0
    while q:
        body,depth=q.pop()
        steps+=len(body)
        if steps>MAX_SCOPES:
            return
        yield body
        if depth>=MAX_DEPTH:
            continue
        for n in reversed(body):
            if isinstance(n,ast.Try):
                q.extend((b,depth+1) for b in [n.body,n.orelse,*[h.body for h in n.handlers]] if b)
            if isinstance(n,ast.If):
                q.extend((b,depth+1) for b in [n.body,n.orelse] if b)


def method_actions(source, cls, fn, Scope, dotted, strings, summaries, function_names, load_receiver):
    role=role_params(fn)
    if role is None or not role[0] or fn.decorator_list:
        return
    receiver=role[0][0].arg
    scope=Scope(fn.body,fn)
    if scope.local.get(receiver):
        return
    for block in blocks(fn.body):
        for i,st in enumerate(block):
            if (not isinstance(st,ast.Assign) or len(st.targets)!=1 or not isinstance(st.targets[0],ast.Name)
                    or not isinstance(st.value,ast.Call) or len(st.value.args)!=1 or st.value.keywords or i+1>=len(block)):
                continue
            selected=st.targets[0].id
            if scope.local.get(selected)!=st.targets:
                continue
            helper_name,_=dotted(st.value.func)
            if helper_name in scope.args or scope.local.get(helper_name):
                continue
            hdoc,hfn=by_name(source.doc,st.value.func,source,function_names,dotted)
            if hdoc is None:
                continue
            proof=summaries.get((hdoc["path"],hfn.name))
            if proof is None:
                continue
            branch=block[i+1]
            if (not isinstance(branch,ast.If) or not isinstance(branch.test,ast.Compare) or len(branch.test.ops)!=1
                    or not isinstance(branch.test.ops[0],ast.In) or not isinstance(branch.test.comparators[0],ast.Name)
                    or branch.test.comparators[0].id!=selected):
                continue
            key=branch.test.left
            wanted=strings(key)
            if wanted is None and (not isinstance(key,ast.Name) or key.id not in scope.args or scope.local.get(key.id)):
                continue
            matches=[]
            for n in local_walk(branch.body):
                obj=load_receiver(n)
                if (isinstance(obj,ast.Subscript) and isinstance(obj.value,ast.Name) and obj.value.id==selected
                        and ast.dump(obj.slice)==ast.dump(key)):
                    matches.append((n,obj.value))
            if not matches:
                continue
            permitted={id(branch.test.comparators[0]),*[id(lookup) for _,lookup in matches]}
            if any(isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load) and n.id==selected and id(n) not in permitted
                   for n in ast.walk(fn)):
                continue
            for site,_ in matches:
                yield site,st,proof,st.value.args[0],receiver,None if wanted is None else (wanted,)


def discover(sources, Scope, dotted, strings, groups, load_receiver):
    namespace=defaultdict(list)
    for s in sources:
        namespace[s.doc["name"]].append(s)
    summaries={}
    indexed={}
    for s in sources:
        for f in s.tree.body:
            if isinstance(f,ast.FunctionDef) and s.global_binding(f.name) is f:
                z=helper_summary(s,f,Scope,dotted)
                if z is not None:
                    summaries[s.doc["path"],f.name]=z
            if not isinstance(f,ast.ClassDef) or s.global_binding(f.name) is not f:
                continue
            value=fields_for(s,f,dotted)
            indexed[s.doc["path"],f.name]=(s,f,value)
    if not summaries or not indexed:
        return {},{}
    instances=defaultdict(list)
    for s in sources:
        for st in s.tree.body:
            if (not isinstance(st,ast.Assign) or len(st.targets)!=1 or not isinstance(st.targets[0],ast.Name)
                    or not isinstance(st.value,ast.Call) or s.globals.get(st.targets[0].id)!=st.targets):
                continue
            doc,cls=by_name(s.doc,st.value.func,s,namespace,dotted)
            if doc is None:
                continue
            key=(doc["path"],cls.name)
            if key in indexed:
                instances[key].append((s,st))
    actions,unknown=defaultdict(list),defaultdict(list)
    for key,(s,cls,field_proof) in indexed.items():
        calls=instances.get(key,[])
        for fn in cls.body:
            if not isinstance(fn,ast.FunctionDef):
                continue
            for site,selection,proof,expr,receiver,names in method_actions(s,cls,fn,Scope,dotted,strings,summaries,namespace,load_receiver):
                here=anchor(s.doc,site)
                if field_proof is None:
                    unknown[s.doc["path"]].append({**here,"reason":"entrypoint_group_constructor_unproved","query_sites":[proof.query]})
                    continue
                init,params,assigned=field_proof
                if not calls or len(calls)>MAX_INSTANCES:
                    unknown[s.doc["path"]].append({**here,"reason":"entrypoint_group_instance_scope_unproved","query_sites":[proof.query]})
                    continue
                for consumer,st in calls:
                    arguments=bind_values(st.value,params,strings,positional_only={arg.arg for arg in init.args.posonlyargs})
                    if arguments is None:
                        group=None
                    else:
                        values={field:arguments.get(param) for field,(param,_,_) in assigned.items()}
                        group=group_value(expr,values,receiver,dotted,strings)
                    if not group or len(group)>MAX_GROUP_CHARS or not groups.fullmatch(group):
                        unknown[s.doc["path"]].append({**here,"reason":"entrypoint_group_instance_value_unproved","query_sites":[proof.query],"instance":anchor(consumer.doc,st)})
                        continue
                    anchors=[anchor(consumer.doc,st),anchor(s.doc,init),*[anchor(s.doc,decl) for _,_,decl in assigned.values()],*proof.proof]
                    actions[s.doc["path"]].append(Action(site,selection,group,names,proof.query,anchors))
    return actions,unknown
