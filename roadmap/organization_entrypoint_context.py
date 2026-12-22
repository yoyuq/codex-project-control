"""Bounded literal group call contexts for exact approved local functions."""
import ast
import re
from collections import defaultdict
from dataclasses import dataclass

from .organization_dynamic import FUN, anchor
from .organization_entrypoint_specialization import by_name, role_params

MAX_CONTEXTS = 16
MAX_TERMS = 80
LITERAL_TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,160}\Z")


@dataclass(frozen=True)
class Context:
    values: dict
    evidence: tuple


def collect(sources, Scope, dotted, strings, groups, statement_trace):
    namespace=defaultdict(list)
    for source in sources:
        namespace[source.doc["name"]].append(source)
    keyed=defaultdict(list)
    over=set()
    for source in sources:
        module_scope=Scope(source.tree.body,None)
        module_scope.local={}
        regions=[module_scope]
        for n in source.tree.body:
            if isinstance(n,FUN) and source.global_binding(n.name) is n:
                regions.append(Scope(n.body,n))
            elif isinstance(n,ast.ClassDef) and source.global_binding(n.name) is n:
                regions.extend(Scope(f.body,f) for f in n.body if isinstance(f,FUN))
        for scope in regions:
            for index,node in statement_trace(scope.body):
                if (not isinstance(node,ast.Call) or len(node.args)+len(node.keywords)>MAX_TERMS or
                        any(isinstance(a,ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords)):
                    continue
                name,_=dotted(node.func)
                if name is None or name in scope.args or scope.local.get(name):
                    continue
                owner,fn=by_name(source.doc,node.func,source,namespace,dotted)
                if owner is None or not isinstance(fn,ast.FunctionDef) or fn.decorator_list:
                    continue
                sign=role_params(fn)
                if sign is None:
                    continue
                pos,kw,defaults=sign
                if len(node.args)>len(pos):
                    continue
                supplied={p.arg:a for p,a in zip(pos,node.args)}
                permitted={p.arg for p in [*pos,*kw]}
                positional={p.arg for p in fn.args.posonlyargs}
                if any(k.arg in supplied or k.arg not in permitted or k.arg in positional for k in node.keywords):
                    continue
                for k in node.keywords:
                    if k.arg in supplied:
                        break
                    supplied[k.arg]=k.value
                else:
                    if any(k not in supplied and k not in defaults for k in permitted):
                        continue
                    values={}
                    proof=[anchor(source.doc,node),anchor(owner,fn)]
                    for k in permitted:
                        argument=supplied.get(k)
                        value=(strings(defaults.get(k)) if argument is None else source.group_constant(argument,scope))
                        if not value or not LITERAL_TOKEN.fullmatch(value):
                            continue
                        values[k]=value
                        if isinstance(argument,ast.Name):
                            roots=source.globals.get(argument.id,[])
                            if len(roots)==1:
                                proof.append(anchor(source.doc,roots[0]))
                    if not values:
                        continue
                    key=owner["path"],fn.name,fn.lineno
                    if key in over:
                        continue
                    point=Context(values,tuple(proof))
                    if point not in keyed[key]:
                        keyed[key].append(point)
                    if len(keyed[key])>MAX_CONTEXTS:
                        over.add(key)
                        keyed.pop(key,None)
    return keyed,over
