"""Report static Python interface changes and conservative downstream test scope."""
import argparse
import ast
import hashlib
import importlib.util
import json
from pathlib import Path


def _priority(after, impacted, changes, root):
    if root is None:
        return [], {}
    from roadmap.rc56 import _read
    root = Path(root).resolve(strict=True)
    symbols = {(c["module"], c["symbol"]) for c in changes
               if c.get("kind") in {"signature-changed", "removed"} and "symbol" in c}
    findings, evidence_unknown = [], {}
    if not symbols:
        return findings, evidence_unknown
    ambiguous = after.get("ambiguous_modules", {})
    for name, fact in sorted(after["files"].items()):
        importer = fact["module"]
        if importer not in impacted or importer in ambiguous:
            continue
        try:
            data = _read(root, name)
            if hashlib.sha256(data).hexdigest() != fact["sha256"]:
                evidence_unknown[name] = "source differs from snapshot"
                continue
            tree = ast.parse(data)
        except (ValueError, OSError, SyntaxError, RecursionError):
            evidence_unknown[name] = "source unavailable or not parseable"
            continue
        qualified = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    qualified[a.asname or a.name] = a.name
            if not isinstance(n, ast.ImportFrom):
                continue
            module = n.module or ""
            if n.level:
                pkg = importer if fact["package"] else importer.rpartition(".")[0]
                try:
                    module = importlib.util.resolve_name("." * n.level + module, pkg)
                except ImportError:
                    continue
            for alias in n.names:
                if (module, alias.name) in symbols:
                    findings.append(dict(importer=importer, path=name, line=n.lineno,
                                         interface=module + "." + alias.name, reason="matching from-import"))
                child = module + "." + alias.name
                if child in after["graph"]:
                    qualified[alias.asname or alias.name] = child
        for n in ast.walk(tree):
            if not isinstance(n, ast.Attribute):
                continue
            fields = [n.attr]
            value = n.value
            while isinstance(value, ast.Attribute):
                fields.append(value.attr)
                value = value.value
            if not isinstance(value, ast.Name):
                continue
            fields.append(value.id)
            fields.reverse()
            local = ".".join(fields[:-1])
            module = qualified.get(local)
            if (module, fields[-1]) in symbols:
                findings.append(dict(importer=importer, path=name, line=n.lineno,
                                     interface=module + "." + fields[-1], reason="matching qualified AST reference"))
    # This is syntactic evidence only; shadowing/rebindings/runtime are not proved.
    findings = [dict(items) for items in sorted({tuple(x.items()) for x in findings})]
    return findings, evidence_unknown


def assess(before, after, covered=None, *, root=None):
    """Compare RC56 snapshots; covered is an iterable of dotted module names."""
    def inventory(snapshot):
        by_name = {}
        for f in snapshot["files"].values():
            by_name.setdefault(f["module"], []).append(f)
        return {module: entries[0] for module, entries in by_name.items()
                if len(entries) == 1 and module and module not in snapshot.get("ambiguous_modules", {})}
    left, right = inventory(before), inventory(after)
    changed, changes = set(), []
    ambiguities = set(before.get("ambiguous_modules", {})) | set(after.get("ambiguous_modules", {}))
    def identity(snapshot, module):
        return sorted((path, f["sha256"]) for path, f in snapshot["files"].items() if f["module"] == module)
    for module in sorted(ambiguities):
        if identity(before, module) != identity(after, module):
            changed.add(module)
            changes.append({"module": module, "kind": "ambiguous-interface"})
    for module in sorted((left.keys() | right.keys()) - ambiguities):
        old, new = left.get(module), right.get(module)
        if old and new and old["sha256"] == new["sha256"]:
            continue
        changed.add(module)
        if old is None or new is None:
            changes.append({"module": module, "kind": "module-added" if old is None else "module-removed"})
        a, b = (old or {}).get("surface", {}), (new or {}).get("surface", {})
        for symbol in sorted(a.keys() | b.keys()):
            if a.get(symbol) != b.get(symbol):
                finding = {"module": module, "symbol": symbol,
                           "kind": "added" if symbol not in a else "removed" if symbol not in b else "signature-changed"}
                prior, current = a.get(symbol), b.get(symbol)
                if prior and current and prior[0] == current[0] == "ClassDef":
                    prior_methods, current_methods = prior[1][3], current[1][3]
                    finding["public_methods"] = [
                        {"symbol": name, "kind": "added" if name not in prior_methods else
                         "removed" if name not in current_methods else "signature-changed"}
                        for name in sorted(prior_methods.keys() | current_methods.keys())
                        if prior_methods.get(name) != current_methods.get(name)
                        and ((prior_methods.get(name) or current_methods.get(name))[0] in
                             {"FunctionDef", "AsyncFunctionDef"})
                    ]
                changes.append(finding)
    reverse = {}
    for snapshot in (before, after):
        for importer, imports in snapshot["graph"].items():
            for imported in imports:
                reverse.setdefault(imported, set()).add(importer)
    directly_impacted = set().union(*(reverse.get(module, set()) for module in changed)) - changed
    impacted = set(changed)
    stack = list(changed)
    while stack:
        for downstream in reverse.get(stack.pop(), ()):
            if downstream not in impacted:
                impacted.add(downstream)
                stack.append(downstream)
    uncovered = sorted(impacted - set(covered)) if covered is not None else None
    uncertain = {k: sorted(set(before.get("unknowns", {}).get(k, [])) | set(after.get("unknowns", {}).get(k, [])))
                 for k in sorted(before.get("unknowns", {}).keys() | after.get("unknowns", {}).keys())}
    priority, evidence_unknown = _priority(after, impacted, changes, root)
    return {"changes": changes, "ambiguous_modules": sorted(ambiguities),
            "priority_evidence": priority, "priority_modules": sorted({e["importer"] for e in priority}),
            "priority_evidence_unknown": evidence_unknown,
            "impact_limits": "Static graph and syntactic evidence only; unresolved imports, dynamic dispatch and runtime bindings are not proven.", "changed_modules": sorted(changed), "impacted": sorted(impacted),
            "directly_impacted": sorted(directly_impacted),
            "transitive_only": sorted(impacted - changed - directly_impacted),
            "uncovered": uncovered, "uncertain": uncertain, "coverage_satisfies_static_graph": None if uncovered is None else not uncovered}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("before", type=Path)
    p.add_argument("after", type=Path)
    p.add_argument("--covered", nargs="*")
    p.add_argument("--root", type=Path)
    args = p.parse_args()
    print(json.dumps(assess(json.loads(args.before.read_text()), json.loads(args.after.read_text()), args.covered, root=args.root), sort_keys=True))
