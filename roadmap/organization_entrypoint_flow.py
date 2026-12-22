"""Bounded AST facts for metadata queries, selections and load sites.

No assignment/return graph is inferred outside explicitly modeled lexical
blocks. Conditional facts describe candidate source relationships only.
"""
import ast
from dataclasses import dataclass


MAX_STATEMENTS = 2048
MAX_BLOCK_DEPTH = 4
MAX_EXPORT_HOPS = 4
MAX_NAME_TERMS = 4


@dataclass(frozen=True)
class Query:
    group: str
    at: dict


@dataclass(frozen=True)
class Selection:
    query: Query | None
    matches: tuple[str, ...] | None
    statement: ast.Assign
    exact_match: bool


@dataclass(frozen=True)
class Load:
    selection: Selection
    call: ast.Call


def paired_imports(statements, refs, predicate):
    """Same qualified API on both complete arms; no unmodeled branch writes."""
    if len(refs) != 2:
        return False
    for prior in statements:
        if not isinstance(prior, ast.If) or len(prior.body) != 1 or len(prior.orelse) != 1:
            continue
        left, right = prior.body[0], prior.orelse[0]
        if set(refs) == {left, right} and predicate((left, right)):
            return True
    return False


def conventional_blocks(body):
    """Visit independent straight-line regions, including conventional try bodies."""
    pending = [(body, 0, None)]
    scanned = 0
    while pending:
        current, depth, origin = pending.pop()
        scanned += len(current)
        if scanned > MAX_STATEMENTS:
            return
        yield current, origin
        if depth >= MAX_BLOCK_DEPTH:
            continue
        for node in reversed(current):
            if isinstance(node, ast.Try) and node.body:
                pending.append((node.body, depth + 1, origin or node))


def simple_assignment(node):
    return (node.targets[0].id, node.value) if (
        isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
    ) else (None, None)


def name_terms(expression, item, scope, dotted, strings, validate_name):
    """Equality against an explicit literal or a parameter, optionally lowercased.

    Simple string normalization is accepted only when all writes preceding
    the filter are assigning literal strings to that parameter.
    """
    parts = expression.values if isinstance(expression, ast.BoolOp) and isinstance(expression.op, ast.Or) else [expression]
    if not 0 < len(parts) <= MAX_NAME_TERMS:
        return False, None
    terms = set()
    dynamic = False
    for n in parts:
        if not (isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], ast.Eq)):
            return False, None
        found = False
        for field, value in ((n.left, n.comparators[0]), (n.comparators[0], n.left)):
            if dotted(field) != (item, ("name",)):
                continue
            s = strings(value)
            if s is not None and validate_name(s):
                terms.add(s)
                found = True
                break
            if isinstance(value, ast.Call) and not value.args and not value.keywords:
                v, attrs = dotted(value.func)
                if attrs != ("lower",):
                    continue
            elif isinstance(value, ast.Name):
                v = value.id
            else:
                continue
            if v == item or v not in scope.args or not scope.literal_parameter_before(v, n.lineno):
                continue
            dynamic = found = True
            break
        if not found:
            return False, None
    return True, None if dynamic else tuple(sorted(terms))


def discover_collections(source, function, scope, hop, load_sink, dotted, strings, validate_name):
    """Produce Load facts before resolving TOML or known provider objects."""
    for block, origin in conventional_blocks(scope.body):
        observed = {}
        for i, n in enumerate(block):
            key, val = simple_assignment(n)
            # A recognized sink may be inside an expression assignment; only
            # a first-level statement is considered, never an arbitrary call.
            call = n.value if isinstance(n, (ast.Assign, ast.Return, ast.Expr)) else None
            selected, indexed = load_sink(call)
            if indexed and isinstance(observed.get(selected), Selection):
                fact = observed[selected]
                if key != selected:
                    yield Load(fact, call)
            if key is None or scope.local.get(key) != [n.targets[0]] or key in source.mutated_roots:
                observed.clear()
                continue
            preceding = scope.body.index(origin or n)
            if isinstance(val, ast.ListComp) and len(val.generators) == 1:
                gen, = val.generators
                if not (isinstance(gen.target, ast.Name) and isinstance(val.elt, ast.Name) and
                        val.elt.id == gen.target.id and not gen.is_async and len(gen.ifs) == 1):
                    observed.clear()
                    continue
                query = observed.get(gen.iter.id) if isinstance(gen.iter, ast.Name) else hop(gen.iter, preceding)
                match, names = name_terms(gen.ifs[0], gen.target.id, scope, dotted, strings, validate_name)
                if isinstance(query, Query):
                    observed = {key: Selection(query, names, n, match)}
                else:
                    observed.clear()
                continue
            query = hop(val, preceding)
            observed = {key: query} if query is not None else {}


def resolve_local_object(source, symbol, names, bindings, module_name, anchor):
    """Resolve a unique source symbol and explicit package re-exports only."""
    visited = set()
    via = []
    for _ in range(MAX_EXPORT_HOPS + 1):
        if (source["path"], symbol) in visited:
            return None
        visited.add((source["path"], symbol))
        refs = bindings(source["tree"].body).get(symbol, [])
        if len(refs) != 1 or refs[0] not in source["tree"].body:
            return None
        hit = refs[0]
        if isinstance(hit, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return source, anchor(source, hit), via
        if not source["is_pkg"] or not isinstance(hit, ast.ImportFrom):
            return None
        base = module_name(source, hit)
        matching = [a for a in hit.names if (a.asname or a.name) == symbol]
        if len(matching) != 1 or len(names.get(base, [])) != 1:
            return None
        via.append(anchor(source, hit))
        source, symbol = names[base][0], matching[0].name
    return None
