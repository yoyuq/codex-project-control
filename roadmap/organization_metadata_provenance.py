"""Bounded proof that an imported Git symbol is the public metadata API."""
import ast
from .organization_dynamic import anchor, hazard, module_name

MAX_HOPS = 4


def arms(refs, statements):
    if len(refs) == 1 and refs[0] in statements and isinstance(refs[0], (ast.Import, ast.ImportFrom)):
        return refs
    if len(refs) == 2:
        for n in statements:
            if (isinstance(n, ast.If) and len(n.body) == len(n.orelse) == 1
                    and set(refs) == {n.body[0], n.orelse[0]}
                    and all(isinstance(x, (ast.Import, ast.ImportFrom)) for x in refs)):
                return refs
    return ()


def reference(doc, node, alias, attrs):
    for a in node.names:
        if a.name == '*':
            continue
        if isinstance(node, ast.Import):
            local = a.asname or a.name.split('.')[0]
            prefix = a.name if a.asname else local
            path = '.'.join([prefix,*attrs])
            if path.startswith("importlib.metadata.") and not a.name.startswith("importlib.metadata"):
                continue
        else:
            local = a.asname or a.name
            base = module_name(doc,node)
            if not base:
                continue
            path = '.'.join([base,a.name,*attrs])
        if local == alias:
            return path
    return None


def prove(source, name, attrs, scope, preceding, member):
    if not name or name in scope.args or len(attrs)>6:
        return None
    local = scope.local.get(name)
    choices = arms(local,scope.body[:preceding]) if local else arms(source.globals.get(name,[]),source.tree.body)
    if not choices or source.metadata_mutated(name,scope if local else None):
        return None
    known = {f"importlib.metadata.{member}",f"importlib_metadata.{member}"}
    namespace = source.local_sources

    def path_proof(path, seen, depth):
        if not path or depth > MAX_HOPS:
            return None
        bits = path.split(".")
        if len(bits)>16:
            return None
        if path in known:
            if any(p in namespace and path.startswith(p+".") for p in ("importlib","importlib.metadata","importlib_metadata")):
                return None
            return []
        for j in range(len(bits)-1,0,-1):
            k = ".".join(bits[:j])
            if k not in namespace:
                continue
            if len(namespace[k])!=1:
                return None
            dst, = namespace[k]
            symbol, tail = bits[j],bits[j+1:]
            token = (k,symbol,tuple(tail))
            if token in seen or hazard(dst.tree.body) or dst.metadata_mutated(symbol):
                return None
            return follow(dst,arms(dst.globals.get(symbol,[]),dst.tree.body),symbol,tail,seen|{token},depth+1)
        return None

    def follow(src, branches, symbol, tail, seen, depth):
        if not branches:
            return None
        result=[]
        for n in branches:
            proof = path_proof(reference(src.doc,n,symbol,tail),seen,depth)
            if proof is None:
                return None
            for z in [anchor(src.doc,n),*proof]:
                if z not in result:
                    result.append(z)
        return result

    return follow(source,choices,name,attrs,set(),0)
