"""Bounded pure-return metadata collection summaries.

Only complete return paths with the same literal-specializable group are
accepted. No call evaluation or arbitrary API method duck typing occurs.
"""
import ast
from collections import defaultdict
from dataclasses import dataclass

from .organization_dynamic import anchor
from .organization_entrypoint_specialization import by_name, role_params

MAX_HOPS=4
MAX_BLOCKS=24
MAX_STATEMENTS=24


@dataclass(frozen=True)
class Summary:
    parameter: str
    default: str | None
    proof: tuple


class Factories:
    def __init__(self,sources,Scope,dotted,strings,groups):
        self.namespace=defaultdict(list)
        self.paths={}
        for s in sources:
            self.namespace[s.doc["name"]].append(s)
            self.paths[s.doc["path"]]=s
        self.Scope,self.dotted,self.strings,self.groups=Scope,dotted,strings,groups
        self.cache={}

    def resolve(self, source, call, scope):
        if not isinstance(call,ast.Call):
            return None
        root,_=self.dotted(call.func)
        if root is None or root in scope.args or scope.local.get(root):
            return None
        doc,fn=by_name(source.doc,call.func,source,self.namespace,self.dotted)
        return (self.paths[doc["path"]],fn) if doc is not None and isinstance(fn,ast.FunctionDef) else None

    @staticmethod
    def actual_arg(call,parameter):
        if len(call.args)==1 and not call.keywords and not isinstance(call.args[0],ast.Starred):
            return True,call.args[0]
        if not call.args and len(call.keywords)==1 and call.keywords[0].arg==parameter:
            return True,call.keywords[0].value
        return not call.args and not call.keywords,None

    def summary(self,s,fn,seen=()):
        stamp=(s.doc["path"],fn.name)
        if stamp in seen or len(seen)>=MAX_HOPS:
            return None
        if stamp in self.cache:
            return self.cache[stamp]
        r=self._summary(s,fn,(*seen,stamp))
        if r is not None:
            self.cache[stamp]=r
        return r

    def _summary(self,s,fn,seen):
        args=role_params(fn)
        if (args is None or len(args[0])!=1 or args[1] or fn.decorator_list
                or len(fn.body)>MAX_STATEMENTS or s.global_binding(fn.name) is not fn):
            return None
        parameter=args[0][0].arg
        default=self.strings(args[2].get(parameter))
        if parameter in args[2] and default is None:
            return None
        scope=self.Scope(fn.body,fn)
        if scope.local.get(parameter):
            return None
        budget=MAX_BLOCKS

        def arg_group(n):
            return isinstance(n,ast.Name) and n.id==parameter

        def result(expr,before,state):
            if not isinstance(expr,ast.Call):
                return None
            authority=s.metadata_witness(expr.func,scope,before)
            if authority is not None:
                if (not expr.args and len(expr.keywords)==1 and expr.keywords[0].arg=="group"
                        and arg_group(expr.keywords[0].value)):
                    return [anchor(s.doc,expr),*authority]
                return None
            stem,attrs=self.dotted(expr.func)
            if stem in state and attrs==("select",) and not expr.args and len(expr.keywords)==1 and expr.keywords[0].arg=="group" and arg_group(expr.keywords[0].value):
                return [anchor(s.doc,expr),*state[stem]]
            if (stem in state and attrs==("get",) and not expr.keywords and len(expr.args)==2
                    and arg_group(expr.args[0]) and isinstance(expr.args[1],(ast.List,ast.Tuple)) and not expr.args[1].elts):
                return [anchor(s.doc,expr),*state[stem]]
            hop=self.resolve(s,expr,scope)
            if hop is None:
                return None
            other,func=hop
            nested=self.summary(other,func,seen)
            if nested is None:
                return None
            okay,arg=self.actual_arg(expr,nested.parameter)
            return [anchor(s.doc,expr),*nested.proof] if okay and arg_group(arg) else None

        def execute(body,before,state):
            nonlocal budget
            budget-=1
            if budget<0 or len(body)>MAX_STATEMENTS:
                return None
            env=dict(state)
            outcomes=[]
            for j,st in enumerate(body):
                i=before if before is not None else j
                if isinstance(st,ast.Expr) and self.strings(st.value) is not None:
                    continue
                if isinstance(st,ast.Return):
                    proof=result(st.value,i,env)
                    return (outcomes+proof,None) if proof is not None else None
                if (isinstance(st,ast.Assign) and len(st.targets)==1 and isinstance(st.targets[0],ast.Name)
                        and isinstance(st.value,ast.Call) and not st.value.args and not st.value.keywords):
                    target=st.targets[0].id
                    known=s.metadata_witness(st.value.func,scope,i)
                    if known is None or scope.local.get(target)!=st.targets:
                        return None
                    # Exact unfiltered metadata API collection; only explicit
                    # select/get narrowing can turn it into a group proof.
                    env[target]=[anchor(s.doc,st.value),*known]
                    continue
                if isinstance(st,ast.If) and not any(isinstance(x,(ast.Call,ast.NamedExpr,ast.Await)) for x in ast.walk(st.test)):
                    a=execute(st.body,i,env)
                    b=execute(st.orelse,i,env)
                    if a is None or b is None:
                        return None
                    outcomes.extend(a[0]+b[0])
                    reachable=[x[1] for x in (a,b) if x[1] is not None]
                    if not reachable:
                        return outcomes,None
                    if any(x!=reachable[0] for x in reachable):
                        return None
                    env=reachable[0]
                    continue
                if (isinstance(st,ast.Try) and len(st.handlers)==1 and not st.orelse and not st.finalbody
                        and isinstance(st.handlers[0].type,ast.Name) and st.handlers[0].type.id=="AttributeError"
                        and not s.globals.get("AttributeError") and not scope.local.get("AttributeError")
                        and st.handlers[0].name is None):
                    a=execute(st.body,i,env)
                    b=execute(st.handlers[0].body,i,env)
                    if a is None or b is None or a[1] is not None or b[1] is not None:
                        return None
                    return outcomes+a[0]+b[0],None
                return None
            return outcomes,env

        got=execute(fn.body,None,{})
        if got is None or got[1] is not None or not got[0]:
            return None
        ordered=[]
        for z in got[0]:
            if z not in ordered:
                ordered.append(z)
        return Summary(parameter,default,tuple(ordered))

    def observation(self, source, call, scope, preceding):
        target=self.resolve(source,call,scope)
        if target is None:
            return None
        owner,fn=target
        p=self.summary(owner,fn)
        if p is None:
            return None
        okay,arg=self.actual_arg(call,p.parameter)
        if not okay:
            return None
        group=p.default if arg is None else source.group_constant(arg,scope)
        if group is None and isinstance(arg,ast.Name):
            for n in scope.body[:preceding]:
                if (isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id==arg.id
                        and scope.local.get(arg.id)==n.targets):
                    group=self.strings(n.value)
        proof=[anchor(source.doc,call),anchor(owner.doc,fn),*p.proof]
        if group is None or not self.groups.fullmatch(group):
            return None,proof
        return group,proof
