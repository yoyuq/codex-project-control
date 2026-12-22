"""Finite two-selector proof for guarded, trusted metadata collection loaders."""
import ast
from dataclasses import dataclass
from .organization_dynamic import anchor, local_walk
from .organization_entrypoint_specialization import role_params

MAX_FORWARD=4
MAX_REGIONS=24


@dataclass(frozen=True)
class Selector:
    group: ast.AST
    name: ast.AST
    proof: tuple


def simple(n):
    return isinstance(n,ast.Name) or isinstance(n,ast.Constant) and isinstance(n.value,str)


def signature(fn,call):
    role=role_params(fn)
    if role is None or any(isinstance(v,ast.Starred) for v in call.args):
        return None
    pos,kw,defaults=role
    if len(call.args)>len(pos):
        return None
    bound={a.arg:v for a,v in zip(pos,call.args)}
    universe={a.arg for a in [*pos,*kw]}
    posonly={a.arg for a in fn.args.posonlyargs}
    for key in call.keywords:
        if key.arg not in universe or key.arg in bound or key.arg in posonly:
            return None
        bound[key.arg]=key.value
    if any(k not in bound and (k not in defaults or not isinstance(defaults[k],ast.Constant) or not isinstance(defaults[k].value,str))
           for k in universe):
        # An omitted symbolic default belongs to the callee's scope, not
        # to a same-named binding at the caller. Do not substitute it.
        return None
    return {**defaults,**bound}


def normalized_selectors(source,expr,scope,index,factories,stack=()):
    """Every supported pure-return arm forwards the identical group/name pair."""
    if not isinstance(expr,ast.Call):
        return None
    witness=source.metadata_witness(expr.func,scope,index)
    if witness is not None:
        kws={k.arg:k.value for k in expr.keywords}
        if not expr.args and len(expr.keywords)==2 and set(kws)=={"group","name"} and all(simple(n) for n in kws.values()):
            return Selector(kws["group"],kws["name"],tuple([anchor(source.doc,expr),*witness]))
        return None
    got=factories.resolve(source,expr,scope)
    if got is None:
        return None
    other,fn=got
    key=other.doc["path"],fn.name
    if key in stack or len(stack)>=MAX_FORWARD or fn.decorator_list:
        return None
    bound=signature(fn,expr)
    if bound is None or len(fn.body)>MAX_REGIONS:
        return None
    child=factories.Scope(fn.body,fn)

    def returns(body,depth,base=None):
        if depth>MAX_FORWARD or len(body)>MAX_REGIONS:
            return None
        answers=[]
        for i,n in enumerate(body):
            before=i if base is None else base
            if isinstance(n,ast.Expr) and factories.strings(n.value) is not None:
                continue
            if isinstance(n,ast.Return):
                pair=normalized_selectors(other,n.value,child,before,factories,(*stack,key))
                return None if pair is None else (answers+[pair],True)
            if isinstance(n,ast.If) and not any(isinstance(x,(ast.Call,ast.NamedExpr,ast.Await)) for x in ast.walk(n.test)):
                a,b=returns(n.body,depth+1,before),returns(n.orelse,depth+1,before)
                if a is None or b is None:
                    return None
                answers.extend(a[0]+b[0])
                if a[1] and b[1]:
                    return answers,True
                continue
            return None
        return answers,False

    complete=returns(fn.body,0)
    if complete is None or not complete[1] or not complete[0]:
        return None
    values,all_proof=[],[anchor(source.doc,expr),anchor(other.doc,fn)]
    for x in complete[0]:
        if any(isinstance(v,ast.Name) and (v.id not in bound or child.local.get(v.id)) for v in (x.group,x.name)):
            return None
        g=bound[x.group.id] if isinstance(x.group,ast.Name) else x.group
        n=bound[x.name.id] if isinstance(x.name,ast.Name) else x.name
        if not simple(g) or not simple(n):
            return None
        values.append((g,n))
        for note in x.proof:
            if note not in all_proof:
                all_proof.append(note)
    if len({(ast.dump(g),ast.dump(n)) for g,n in values})!=1:
        return None
    return Selector(*values[0],tuple(all_proof))


def regions(body):
    queued=[(body,None,0)]
    total=0
    while queued:
        block,idx,depth=queued.pop()
        total+=len(block)
        if total>MAX_REGIONS or depth>MAX_FORWARD:
            return
        yield block,idx
        for i,n in enumerate(block):
            before=i if idx is None else idx
            if isinstance(n,ast.Try):
                queued.extend((inside,before,depth+1) for inside in [n.body,*[h.body for h in n.handlers],n.orelse] if inside)
            elif isinstance(n,ast.If) and not isinstance(n.test,ast.Constant):
                queued.extend((inside,before,depth+1) for inside in [n.body,n.orelse] if inside)


def load_sites(source,fn,scope,factories,contexts,dotted,valid_names,make_fact,load_receiver):
    """Direct selected query iteration; runtime cache/exception conditions stay unresolved."""
    for block,preceding in regions(fn.body):
        for j,loop in enumerate(block):
            if not isinstance(loop,ast.For) or not isinstance(loop.target,ast.Name):
                continue
            name=loop.target.id
            if scope.local.get(name)!=[loop.target] or name in source.attribute_writes(loop.body):
                continue
            selected=normalized_selectors(source,loop.iter,scope,j if preceding is None else preceding,factories)
            if selected is None:
                continue
            selections=[]
            # When a literal group is inherent in the function, an external
            # invocation may use any stable runtime name formal.
            inherent=source.group_constant(selected.group,scope)
            if inherent is not None and not contexts:
                selections.append((inherent,source.group_constant(selected.name,scope),[]))
            for ctx in contexts:
                gl=inherent
                if gl is None and isinstance(selected.group,ast.Name) and selected.group.id in scope.args and not scope.local.get(selected.group.id):
                    gl=ctx.values.get(selected.group.id)
                nl=source.group_constant(selected.name,scope)
                if nl is None and isinstance(selected.name,ast.Name) and selected.name.id in scope.args and not scope.local.get(selected.name.id):
                    nl=ctx.values.get(selected.name.id)
                selections.append((gl,nl,list(ctx.evidence)))
            if selected.name is None or not (
                source.group_constant(selected.name,scope) is not None or
                isinstance(selected.name,ast.Name) and selected.name.id in scope.args and not scope.local.get(selected.name.id)
            ):
                continue
            # Only direct body load statements, with no escaping point before
            # the actual load. Any inner branch is another unmodeled shape.
            for st in loop.body:
                call=st.value if isinstance(st,(ast.Return,ast.Expr,ast.Assign)) else None
                rec=load_receiver(call)
                if not isinstance(rec,ast.Name) or rec.id!=name:
                    break
                for group,alias,proof in selections:
                    if not group or not factories.groups.fullmatch(group) or alias is not None and not valid_names.fullmatch(alias):
                        continue
                    yield make_fact(group,loop.iter,None if alias is None else (alias,),loop,call,[*proof,*selected.proof])
                break
