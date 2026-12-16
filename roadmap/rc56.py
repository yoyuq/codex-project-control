"""Incremental static architecture inventory of a Git working tree."""
import argparse
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tomllib

SCHEMA = 2


def _read(root, name):
    file = root / name
    if not file.resolve().is_relative_to(root):
        raise ValueError("path escapes root")
    if any(p.is_symlink() for p in (file, *file.parents) if p != root and p.is_relative_to(root)):
        raise ValueError("symbolic link")
    if not file.exists():
        raise FileNotFoundError(name)
    if not file.is_file():
        raise ValueError("not a regular file")
    return file.read_bytes()


def _surface(nodes):
    out = {}
    for n in nodes:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not n.name.startswith("_"):
            if isinstance(n, ast.ClassDef):
                shape = [n.bases, n.keywords, n.decorator_list, _surface(n.body)]
            else:
                shape = [n.args, n.returns, n.decorator_list]
            shape.append(getattr(n, "type_params", []))
            def normalize(v):
                if isinstance(v, ast.AST):
                    return ast.dump(v)
                return [normalize(e) for e in v] if isinstance(v, list) else v
            out[n.name] = [type(n).__name__, normalize(shape)]
    return out


def _facts(data):
    tree = ast.parse(data)
    imports = []
    unknown = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imports.extend((0, a.name, []) for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            imports.append((n.level, n.module or "", [a.name for a in n.names]))
        elif isinstance(n, ast.Call) and (
            getattr(n.func, "id", "") in {"__import__", "exec", "eval", "import_module"}
            or getattr(n.func, "attr", "") == "import_module"
        ):
            unknown.append("dynamic dependency at line " + str(n.lineno))
    return {"imports": [list(x) for x in imports], "surface": _surface(tree.body), "unknown": sorted(set(unknown))}


MANIFESTS = {"pyproject.toml": "python", "setup.py": "python", "setup.cfg": "python",
             "package.json": "javascript", "Cargo.toml": "rust", "go.mod": "go",
             "pom.xml": "java", "Dockerfile": "container", "compose.yaml": "container",
             "docker-compose.yml": "container"}


def _layout(root, paths):
    manifests, components, warnings = {}, {Path("."): set()}, {}
    for name in paths:
        path = Path(name)
        if path.name not in MANIFESTS:
            continue
        try:
            content = _read(root, name)
        except (ValueError, OSError):
            continue
        manifests[name] = {"kind": MANIFESTS[path.name], "directory": path.parent.as_posix()}
        if path.name not in {"pyproject.toml", "setup.cfg", "setup.py"}:
            continue
        roots = components.setdefault(path.parent, set())
        if path.name == "pyproject.toml":
            try:
                tools = tomllib.loads(content.decode()).get("tool", {})
                setuptools = tools.get("setuptools", {})
                location = setuptools.get("package-dir", {}).get("")
                if isinstance(location, str):
                    dest = Path(location)
                    if dest.is_absolute() or ".." in dest.parts:
                        warnings[name] = ["unsafe package-dir ignored"]
                    else:
                        roots.add(path.parent / dest)
                find = setuptools.get("packages", {})
                for where in find.get("find", {}).get("where", []) if isinstance(find, dict) else ():
                    if isinstance(where, str) and not Path(where).is_absolute() and ".." not in Path(where).parts:
                        roots.add(path.parent / where)
            except (ValueError, TypeError, AttributeError):
                warnings[name] = ["invalid or unsupported manifest metadata"]
    keys = sorted(components, key=lambda c: (-len(c.parts), c.as_posix()))
    settings = {}
    for name in paths:
        path = Path(name)
        if path.suffix != ".py":
            continue
        component = next(c for c in keys if path.is_relative_to(c))
        roots = {component, component / "src", *components[component]}
        source = min((r for r in roots if path.is_relative_to(r)),
                     key=lambda r: (-len(r.parts), r.as_posix()))
        settings[name] = (component, source)
    return manifests, settings, warnings

def sync(root, previous=None):
    """Git-index inventory; tracked contents come from the current working tree."""
    root = Path(root).resolve(strict=True)
    paths = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z", "--cached"])
    paths = sorted(x for x in set(paths.decode(errors="surrogateescape").split("\0")) if x)
    manifests, settings, layout_warnings = _layout(root, paths)
    names = [x for x in paths if x.endswith(".py")]
    old = previous.get("files", {}) if previous and previous.get("schema") == SCHEMA and previous.get("root") == str(root) else {}
    files, unknowns = {}, dict(layout_warnings)
    for name in names:
        try:
            data = _read(root, name)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as e:
            unknowns[name] = [type(e).__name__ + ": unreadable or unsafe path"]
            continue
        digest = hashlib.sha256(data).hexdigest()
        component, source = settings[name]
        parts = list(Path(name).relative_to(source).with_suffix("").parts)
        package = parts[-1] == "__init__"
        if package:
            parts.pop()
        module = ".".join(parts)
        facts = None
        if name in old and old[name]["sha256"] == digest:
            facts = {x: old[name][x] for x in ("imports", "surface", "unknown")}
        if facts is None:
            try:
                facts = _facts(data)
            except (SyntaxError, ValueError, RecursionError):
                facts = {"imports": [], "surface": {}, "unknown": ["could not parse"]}
        files[name] = {"sha256": digest, "module": module, "package": package,
                       "component": component.as_posix(), "source_root": source.as_posix(), **facts}
    owners = {}
    for name, f in files.items():
        owners.setdefault(f["module"], []).append(name)
    ambiguous = {m: paths for m, paths in owners.items() if len(paths) > 1}
    graph = {m: [] for m in owners if m and m not in ambiguous}
    for name, f in files.items():
        reasons = list(f["unknown"])
        deps = set()
        if f["module"] not in graph:
            unknowns[name] = sorted(set(reasons + ["unresolved or ambiguous module identity: " + f["module"]]))
            continue
        for level, target, items in f["imports"]:
            if level:
                pkg = f["module"] if f["package"] else f["module"].rpartition(".")[0]
                try:
                    target = importlib.util.resolve_name("." * level + target, pkg)
                except ImportError:
                    reasons.append("unresolved relative import")
                    continue
            candidates = [target, *(target + "." + item for item in items if item != "*")]
            if "*" in items:
                reasons.append("wildcard import: " + target)
            for candidate in candidates:
                parts = candidate.split(".")
                prefixes = [".".join(parts[:i]) for i in range(1, len(parts) + 1)]
                if any(m in ambiguous for m in prefixes):
                    reasons.append("ambiguous import: " + candidate)
                    continue
                deps.update(m for m in prefixes if m in graph)
            if target not in graph and not any(c in graph for c in candidates):
                reasons.append("unresolved or external import: " + target)
        graph[f["module"]] = sorted(set(graph[f["module"]]) | (deps - {f["module"]}))
        if reasons:
            unknowns[name] = sorted(set(reasons))
    return {"schema": SCHEMA, "root": str(root), "files": files, "graph": graph,
            "unknowns": unknowns, "manifest_inventory": manifests, "ambiguous_modules": ambiguous,
            "path_components": {name: f["component"] for name, f in files.items()}, "delta": {
                "added": sorted(files.keys() - old.keys()),
                "deleted": sorted(old.keys() - files.keys()),
                "changed": sorted(k for k in files.keys() & old.keys() if any(files[k][x] != old[k][x] for x in ("sha256", "module", "component", "source_root"))),
                "reused": sum(files[k]["sha256"] == old[k]["sha256"] for k in files.keys() & old.keys())}}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root")
    p.add_argument("--previous", type=Path)
    args = p.parse_args()
    print(json.dumps(sync(args.root, json.loads(args.previous.read_text()) if args.previous else None), sort_keys=True))
