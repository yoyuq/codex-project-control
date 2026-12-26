"""Optional, Git-anchored project knowledge protocol (separate from RC63 control)."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import subprocess
import sys
import tempfile

from .rc56 import sync
from .knowledge_diagram import svg_diagram, svg_png, runtime_pairs
from .knowledge_evidence import catalog, static_evidence, observe as runtime_observe

SCHEMA = 1
IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,95}\Z")
HEX = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
PROFILE = set("schema module_id parent_id owner_role paths purpose entrypoints contracts dependencies tests verified_at_commit open_questions".split())
EXCHANGE = set("schema id kind from_module to_modules task_id base_commit target_commit contract_id delta evidence".split())
BLOCKING_HINTS = ("dynamic", "wildcard", "could not parse", "ambiguous", "unresolved relative", "unreadable or unsafe")


def need(condition, message):
    if not condition:
        raise ValueError(message)


def fields(obj, keys, label):
    need(type(obj) is dict and set(obj) == set(keys), f"{label}: expected exactly {', '.join(sorted(keys))}")
    return obj


def sequence(items, label):
    need(type(items) is list, f"{label} must be a list")
    return items


def string(value, label):
    need(type(value) is str and 0 < len(value.strip()) <= 4000 and len(value) <= 6000, f"{label}: expected non-empty text")
    return value


def identifier(value, label):
    need(type(value) is str and IDENT.fullmatch(value), f"{label}: invalid identifier")
    return value


def version(obj):
    need(type(obj.get("schema")) is int and obj["schema"] == SCHEMA, "unsupported schema; expected 1")


def path_name(name):
    string(name, "path")
    p = PurePosixPath(name)
    need(not p.is_absolute() and p.parts and not any(x in {"..", ".git"} for x in p.parts) and p.as_posix() == name and not any(ord(c) < 32 or c == "\\" for c in name), "use a normalized repository-relative path")
    return name


def under(name, prefix):
    return name == prefix or name.startswith(prefix + "/")


def canonical(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=True, indent=2, allow_nan=False) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def unique_keys(pairs):
    obj = {}
    for k, v in pairs:
        need(k not in obj, f"duplicate JSON field: {k}")
        obj[k] = v
    return obj


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


def outside(path, repo):
    p = Path(os.path.abspath(path))
    need(not p.is_symlink() and not p.resolve().is_relative_to(repo.root), "knowledge state/output must be a real location outside the project checkout")
    return p


class Repo:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        reported = Path(self.run("rev-parse", "--show-toplevel").decode().strip())
        need(reported.is_absolute() and reported.samefile(self.root), "use the exact Git root")
        self.head = self.run("rev-parse", "HEAD").decode().strip()
        self.check()
        self._files = {}
        self._cache = {}

    def run(self, *args):
        r = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, check=False)
        if r.returncode:
            raise ValueError(f"Git {args[0]} failed: {r.stderr.decode(errors='replace').strip()}")
        return r.stdout

    def check(self):
        need(self.run("rev-parse", "HEAD").decode().strip() == self.head, "HEAD changed during operation; retry")
        need(not self.run("status", "--porcelain", "--untracked-files=no"), "tracked work tree or index is dirty; commit or use a clean copy")

    def ancestor(self, commit):
        need(type(commit) is str and HEX.fullmatch(commit), "use a full Git object id")
        self.run("merge-base", "--is-ancestor", commit, self.head)

    def files(self, commit):
        if commit not in self._files:
            files = {}
            for item in self.run("ls-tree", "-rz", "--full-tree", commit).split(b"\0"):
                if not item:
                    continue
                meta, name = item.split(b"\t", 1)
                mode, kind, blob = meta.split(b" ")
                if mode in (b"100644", b"100755") and kind == b"blob":
                    files[os.fsdecode(name)] = blob.decode()
            self._files[commit] = files
        return self._files[commit]

    def diff(self, before):
        self.ancestor(before)
        return {os.fsdecode(x) for x in self.run("diff", "--no-renames", "--name-only", "-z", before, self.head, "--").split(b"\0") if x}

    def anchor(self, path, line, commit=None):
        commit = commit or self.head
        path_name(path)
        need(type(line) is int and line > 0, "evidence requires a positive integer line")
        blob = self.files(commit).get(path)
        need(blob, "evidence path is not a regular tracked file at the stated commit: " + path)
        if blob not in self._cache:
            self._cache[blob] = len(self.run("cat-file", "blob", blob).splitlines())
        need(line <= self._cache[blob], "evidence line out of range: " + path)
        return {"path": path, "line": line, "blob": blob}

    def evidence(self, obj, commit=None):
        fields(obj, {"path", "line", "blob"}, "evidence")
        need(obj == self.anchor(obj["path"], obj["line"], commit), "evidence blob does not match the exact Git commit")
        return obj["path"]


def validate_project(cfg, repo):
    fields(cfg, "schema project_id controller_role roles source_paths modules".split(), "project")
    version(cfg)
    identifier(cfg["project_id"], "project_id")
    role = identifier(cfg["controller_role"], "controller_role")
    roles = cfg["roles"]
    need(type(roles) is dict and role in roles, "controller role must have an assigned public key")
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    publics = set()
    for k, pem in roles.items():
        identifier(k, "role")
        string(pem, "role public key")
        pub = load_pem_public_key(pem.encode())
        need(isinstance(pub, Ed25519PublicKey), "role public key must be Ed25519")
        raw = pub.public_bytes_raw()
        need(raw not in publics, "different roles may not share a signing key")
        publics.add(raw)
    source = [path_name(x) for x in sequence(cfg["source_paths"], "source_paths")]
    need(source and len(source) == len(set(source)), "at least one unique source path is required")
    modules = {}
    scopes = []
    for m in sequence(cfg["modules"], "modules"):
        fields(m, "module_id parent_id owner_role paths".split(), "assignment")
        mod = identifier(m["module_id"], "module_id")
        need(mod not in modules and m["owner_role"] in roles, "duplicate module or unassigned owner role")
        modules[mod] = m
        if m["parent_id"] is not None:
            identifier(m["parent_id"], "parent_id")
        for p in sequence(m["paths"], "paths"):
            path_name(p)
            need(any(under(p, a) for a in source), "module paths must be within source_paths")
            need(any(under(f, p) for f in repo.files(repo.head)), "module path has no tracked regular file: " + p)
            need(not any(under(q, p) or under(p, q) for q in scopes), "module path assignments overlap")
            scopes.append(p)
    roots = [m for m in modules.values() if m["parent_id"] is None]
    need(len(roots) == 1 and scopes, "one root and at least one code scope are required")
    for name in modules:
        seen = set()
        p = name
        while p is not None:
            need(p in modules and p not in seen, "invalid or cyclic management parent")
            seen.add(p)
            p = modules[p]["parent_id"]
    return modules


@contextmanager
def store(path, initialize=False):
    path = Path(path)
    if initialize:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=15)
    try:
        db.execute("BEGIN IMMEDIATE")
        if initialize:
            db.execute("CREATE TABLE genesis (document TEXT NOT NULL, commit_id TEXT NOT NULL)")
            db.execute("CREATE TABLE journal (seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, record_id TEXT NOT NULL, role TEXT NOT NULL, payload TEXT NOT NULL, sig TEXT NOT NULL, digest TEXT NOT NULL UNIQUE)")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        if initialize:
            db.close()
            path.unlink(missing_ok=True)
        raise
    finally:
        db.close()


def public_key(conf, role):
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    need(role in conf["roles"], "unknown signing role")
    return load_pem_public_key(conf["roles"][role].encode())


def signing_body(conf, genesis, kind, ident, role, data):
    return canonical(["cpc-project-knowledge-v1", sha(canonical(conf)), genesis, kind, ident, role, data])


def append(db, conf, genesis, key_path, kind, ident, role, data):
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    need(key_path is not None, "this operation requires the assigned --key")
    key = load_pem_private_key(Path(key_path).read_bytes(), password=None)
    need(isinstance(key, Ed25519PrivateKey) and key.public_key().public_bytes_raw() == public_key(conf, role).public_bytes_raw(), "key does not match the assigned role: " + role)
    body = signing_body(conf, genesis, kind, ident, role, data)
    digest = sha(body)
    need(not db.execute("SELECT 1 FROM journal WHERE digest=?", (digest,)).fetchone(), "duplicate record replay")
    db.execute("INSERT INTO journal(kind,record_id,role,payload,sig,digest) VALUES(?,?,?,?,?,?)", (kind, ident, role, canonical(data).decode(), key.sign(body).hex(), digest))
    return digest


def records(db, conf, genesis):
    from cryptography.exceptions import InvalidSignature
    out = []
    for seq, kind, ident, role, payload, sig, digest in db.execute("SELECT * FROM journal ORDER BY seq"):
        val = json.loads(payload, object_pairs_hook=unique_keys)
        body = signing_body(conf, genesis, kind, ident, role, val)
        need(sha(body) == digest, "journal record digest mismatch")
        try:
            public_key(conf, role).verify(bytes.fromhex(sig), body)
        except InvalidSignature as exc:
            raise ValueError("journal signature verification failed") from exc
        out.append({"seq": seq, "kind": kind, "id": ident, "role": role, "data": val, "digest": digest})
    need(out and out[0]["kind"] == "init" and out[0]["role"] == conf["controller_role"] and out[0]["data"] == {"config": conf, "source_commit": genesis}, "missing or mismatched signed initialization")
    return out


def profile(data, cfg, repo):
    fields(data, PROFILE | ({"inventory_review"} if "inventory_review" in data else set()), "module.yaml")
    version(data)
    name = identifier(data["module_id"], "module_id")
    need(name in cfg, "unknown module")
    owner = cfg[name]
    need(all(data[k] == owner[k] for k in ("parent_id", "owner_role", "paths")), "profile crosses its approved ownership or path assignment")
    need(data["verified_at_commit"] == repo.head, "profile belongs to a different revision")
    string(data["purpose"], "purpose")
    for x in sequence(data["open_questions"], "open_questions"):
        string(x, "open question")
    scoped = lambda p: any(under(p, q) for q in owner["paths"])
    for e in sequence(data["entrypoints"], "entrypoints"):
        need(scoped(repo.evidence(e)), "entrypoint outside module scope")
    contracts = set()
    for row in sequence(data["contracts"], "contracts"):
        fields(row, {"id", "summary", "evidence"}, "contract")
        ident = identifier(row["id"], "contract id")
        need(ident not in contracts, "duplicate contract id")
        contracts.add(ident)
        string(row["summary"], "contract summary")
        need(scoped(repo.evidence(row["evidence"])), "contract source outside module scope")
    deps = set()
    for row in sequence(data["dependencies"], "dependencies"):
        fields(row, {"module_id", "contract_id", "evidence"}, "dependency")
        target = identifier(row["module_id"], "dependency module")
        key = (target, identifier(row["contract_id"], "dependency contract"))
        need(target in cfg and target != name and key not in deps, "unknown, reflexive or duplicate dependency")
        deps.add(key)
        need(scoped(repo.evidence(row["evidence"])), "consumer evidence outside module scope")
    for e in sequence(data["tests"], "tests"):
        repo.evidence(e)
    reviewed = set()
    for note in sequence(data.get("inventory_review", []), "inventory_review"):
        fields(note, {"reason", "disposition", "summary", "evidence"}, "inventory review")
        reason = string(note["reason"], "scanner warning")
        need(note["disposition"] in {"explained", "tracked_manually"}, "inventory disposition must be explained or tracked_manually")
        string(note["summary"], "inventory review summary")
        path = repo.evidence(note["evidence"])
        need(scoped(path) and (path, reason) not in reviewed, "inventory review outside scope or duplicate")
        reviewed.add((path, reason))
    need(not owner["paths"] or (data["entrypoints"] and data["tests"]), "code module requires entrypoint and test evidence")
    return owner["owner_role"]


def latest(rows, kind):
    return {row["id"]: row for row in rows if row["kind"] == kind}


def direct_import_targets(facts, inventory):
    """Distinguish an imported module or package API from implicit package prefixes.

    Conserve explicit package consumers (``from pkg import public_symbol``).
    Resolve concrete submodules against the whole RC56 inventory before projecting
    into the selected ownership scope. If an import is unresolved, RC56's own
    warnings and the weaker package-context links remain visible.
    """
    out = set()
    package = facts["module"] if facts["package"] else facts["module"].rpartition(".")[0]
    for level, target, items in facts["imports"]:
        if level:
            try:
                target = importlib.util.resolve_name("." * level + target, package)
            except ImportError:
                continue
        if not items:
            if target in inventory:
                out.add(target)
            continue
        use_target = False
        for item in items:
            child = target + "." + item
            if item != "*" and child in inventory:
                out.add(child)
            else:
                use_target = True
        if use_target and target in inventory:
            out.add(target)
    return out


def source_inventory(repo, conf, cfg, *, include_types=False):
    raw = sync(repo.root)
    repo.check()
    owner = lambda p: next((name for name, a in cfg.items() if any(under(p, s) for s in a["paths"])), None)
    covers = {p: owner(p) for p in repo.files(repo.head) if p.endswith(".py") and any(under(p, s) for s in conf["source_paths"])}
    symbols = {v["module"]: (p, covers[p]) for p, v in raw["files"].items() if covers.get(p)}
    candidates = {}
    package_context = {}
    type_only = {}
    names = set(raw["graph"])
    classifications = {path: imports for path, (imports, _, _) in catalog(raw, repo, (p for p in covers if covers[p]))}
    for src, targets in raw["graph"].items():
        if src not in symbols:
            continue
        location, consumer = symbols[src]
        direct = direct_import_targets(raw["files"][location], names)
        imported = classifications.get(location, [])
        actual = {dst for kind, dst, _, _ in imported if kind == "import"}
        typ = {dst for kind, dst, _, _ in imported if kind == "type_only"} - actual
        for dst in targets:
            if dst in symbols and (producer := symbols[dst][1]) != consumer:
                if dst in direct and dst in typ:
                    edges = type_only
                else:
                    edges = candidates if dst in direct else package_context
                edges.setdefault((consumer, producer), set()).add(location)
    package_context = {edge: paths for edge, paths in package_context.items() if edge not in candidates}
    hints = []
    for loc, reasons in raw["unknowns"].items():
        if loc in covers:
            for why in reasons:
                hints.append({"path": loc, "module_id": covers[loc], "why": why, "blocking": any(x in why for x in BLOCKING_HINTS)})
    for loc, assigned in covers.items():
        if assigned is None:
            hints.append({"path": loc, "module_id": None, "why": "unassigned Python source", "blocking": True})
    payload = (sorted(hints, key=lambda h: (h["path"], h["why"])), candidates, package_context)
    return (*payload, type_only) if include_types else payload


def evidence_paths(p):
    return {x["path"] for x in p["entrypoints"] + p["tests"]} | {x["evidence"]["path"] for x in p["contracts"] + p["dependencies"]}


def pairs(profiles):
    return {(dep["module_id"], consumer, dep["contract_id"]) for consumer, mod in profiles.items() for dep in mod["dependencies"]}


def at_commit(rows):
    return next((r["data"] for r in reversed(rows) if r["kind"] == "checkpoint"), None)


def evaluate(repo, conf, cfg, rows):
    profiles = {k: row["data"] for k, row in latest(rows, "profile").items()}
    baseline = at_commit(rows)
    from_commit = baseline["source_commit"] if baseline else repo.head
    touched = repo.diff(from_commit)
    predicted, guessed, package_context, typed = source_inventory(repo, conf, cfg, include_types=True)
    blockers = []
    stale = []
    def changed(names, files):
        for name in names:
            scopes = cfg[name]["paths"]
            references = evidence_paths(profiles[name]) if name in profiles else set()
            if baseline and name in baseline["profiles"]:
                references |= evidence_paths(baseline["profiles"][name])
            if any(path in references or any(under(path, q) for q in scopes) for path in files):
                return True
        return False
    def manifest_affected(files):
        return bool({"pyproject.toml", "setup.cfg", "setup.py", "requirements.txt"} & files)
    for name in cfg:
        p = profiles.get(name)
        if not p:
            blockers.append(f"missing module profile: {name}")
            continue
        older = repo.diff(p["verified_at_commit"])
        names = {name} | {d["module_id"] for d in p["dependencies"]}
        if changed(names, older) or manifest_affected(older):
            stale.append(name)
            blockers.append(f"stale module profile: {name}")
        if p["open_questions"]:
            blockers.append(f"unresolved module questions: {name}")
    for item in predicted:
        p = profiles.get(item["module_id"], {})
        matched = next((n for n in p.get("inventory_review", []) if n["reason"] == item["why"] and n["evidence"]["path"] == item["path"] and n["evidence"]["blob"] == repo.files(repo.head).get(item["path"])), None)
        if matched:
            item["review"] = matched
        if item["blocking"] and not matched:
            blockers.append(f"unverified inventory: {item['path']}: {item['why']}")
    current_edges = pairs(profiles)
    declared_pairs = {(consumer, provider) for provider, consumer, _ in current_edges}
    for consumer, provider in sorted(guessed.keys() - declared_pairs):
        blockers.append(f"unreviewed static dependency: {consumer} -> {provider}")
    for producer, consumer, contract in sorted(current_edges):
        p = profiles.get(producer, {})
        if contract not in {x["id"] for x in p.get("contracts", [])}:
            blockers.append(f"missing producer contract: {producer}/{contract} referenced by {consumer}")
    requirements = set()
    if baseline:
        historical = pairs(baseline["profiles"])
        for producer, consumer, contract in historical | current_edges:
            if changed({producer, consumer}, touched) or manifest_affected(touched) or (producer, consumer, contract) not in historical & current_edges:
                requirements.add((producer, consumer, contract))
    messages = latest(rows, "exchange")
    replies = latest(rows, "reply")
    satisfied = set()
    comm = []
    for ident, rec in sorted(messages.items()):
        msg = rec["data"]
        relevant = msg["target_commit"] == repo.head and msg["base_commit"] == from_commit
        rr = [replies.get(f"{ident}:{name}") for name in msg["to_modules"]]
        if not relevant:
            status = "closed_at_checkpoint" if baseline and ident in baseline["closed_exchanges"] else "historical"
        elif not all(rr):
            status = "awaiting_reply"
        elif any(r["data"]["decision"] != "accepted" for r in rr):
            status = "not_confirmed"
        elif any(profiles.get(name, {}).get("verified_at_commit") != repo.head for name in [msg["from_module"], *msg["to_modules"]]):
            status = "awaiting_current_profiles"
        else:
            status = "closed"
            for target in msg["to_modules"]:
                if msg["kind"] == "change":
                    satisfied.add((msg["from_module"], target, msg["contract_id"]))
        if relevant and status != "closed":
            blockers.append(f"exchange {ident}: {status}")
        comm.append({**msg, "status": status, "replies": [r["data"] for r in rr if r]})
    for item in sorted(requirements - satisfied):
        blockers.append("missing accepted exchange: " + " -> ".join(item))
    graph = {"schema": SCHEMA, "project_id": conf["project_id"], "source_commit": repo.head, "knowledge_baseline": from_commit,
             "nodes": [{**cfg[name], "purpose": profiles.get(name, {}).get("purpose"), "verified_at_commit": profiles.get(name, {}).get("verified_at_commit"), "status": "stale" if name in stale else "recorded" if name in profiles else "draft"} for name in sorted(cfg)],
             "ownership_edges": [{"from": row["parent_id"], "to": row["module_id"]} for _, row in sorted(cfg.items()) if row["parent_id"] is not None],
             "dependency_edges": [{"from": c, "to": p, "contract_id": k, "status": "recorded"} for p, c, k in sorted(current_edges)] + [{"from": c, "to": p, "status": "candidate", "source_paths": sorted(guessed[c, p])} for c, p in sorted(guessed.keys() - declared_pairs)],
             "package_context_candidates": [{"from": c, "to": p, "status": "not_a_confirmed_contract", "source_paths": sorted(paths)} for (c, p), paths in sorted(package_context.items())],
             "type_only_candidates": [{"from": c, "to": p, "status": "type_evidence_only", "source_paths": sorted(paths)} for (c,p), paths in sorted(typed.items())],
             "inventory_hints": predicted, "changed_paths": sorted(touched), "stale_modules": sorted(stale), "open_exchanges": [e["id"] for e in comm if e["status"] not in {"closed", "closed_at_checkpoint", "historical"}], "exchanges": comm,
             "required_exchanges": [{"from": p, "to": c, "contract_id": k, "accepted": (p, c, k) in satisfied} for p, c, k in sorted(requirements)], "blockers": sorted(set(blockers)), "knowledge_gate": "blocked" if blockers else "passed", "engineering_gate": "external: run real RC63 acceptance and verify"}
    return graph, profiles


def verify_exchange(data, repo, cfg, rows):
    fields(data, EXCHANGE, "exchange")
    version(data)
    ident = identifier(data["id"], "exchange id")
    need(ident not in latest(rows, "exchange"), "exchange id already exists; use the historical record or a new id")
    need(data["kind"] in ("question", "change"), "exchange kind must be question or change")
    provider = identifier(data["from_module"], "from_module")
    recipients = [identifier(x, "recipient") for x in sequence(data["to_modules"], "to_modules")]
    need(provider in cfg and recipients and len(set(recipients)) == len(recipients) and provider not in recipients and set(recipients) <= cfg.keys(), "invalid exchange route")
    identifier(data["task_id"], "RC63 task reference")
    contract = identifier(data["contract_id"], "contract_id")
    string(data["delta"], "delta")
    prior = at_commit(rows)
    expected = prior["source_commit"] if prior else repo.head
    need(data["target_commit"] == repo.head and data["base_commit"] == expected and (data["kind"] != "change" or prior is not None), "exchange uses a wrong base/candidate revision or has no initial checkpoint")
    repo.ancestor(expected)
    curr = latest(rows, "profile")
    possible_owners = [provider] if data["kind"] == "change" else [provider, *recipients]
    contracts = []
    for mod in possible_owners:
        contracts += prior["profiles"].get(mod, {}).get("contracts", []) if prior else []
        contracts += curr.get(mod, {}).get("data", {}).get("contracts", [])
    need(contract in {c["id"] for c in contracts}, "contract not in responsible module dossier")
    anchors = sequence(data["evidence"], "evidence")
    need(anchors, "exchange requires producer evidence")
    for e in anchors:
        path = repo.evidence(e)
        need(any(under(path, prefix) for prefix in cfg[provider]["paths"]), "exchange evidence outside sending module scope")
    return cfg[provider]["owner_role"]


def verify_reply(data, repo, cfg, rows):
    fields(data, "schema exchange_id module_id target_commit decision summary evidence supersedes".split(), "reply")
    version(data)
    ident = identifier(data["exchange_id"], "exchange_id")
    module = identifier(data["module_id"], "responding module")
    messages = latest(rows, "exchange")
    need(ident in messages, "unknown exchange")
    msg = messages[ident]["data"]
    prior = at_commit(rows)
    need(data["target_commit"] == msg["target_commit"] == repo.head and msg["base_commit"] == (prior["source_commit"] if prior else repo.head), "reply belongs to a stale exchange revision")
    need(module in msg["to_modules"], "module is not an intended recipient")
    need(data["decision"] in ("accepted", "needs_change", "unverified"), "reply decision must be accepted, needs_change or unverified")
    string(data["summary"], "reply summary")
    key = f"{ident}:{module}"
    last = latest(rows, "reply").get(key)
    need(data["supersedes"] == (last["digest"] if last else None), "reply already exists or is not replacing the current reply")
    anchors = sequence(data["evidence"], "evidence")
    need(anchors or data["decision"] != "accepted", "acceptance requires consumer evidence")
    for e in anchors:
        p = repo.evidence(e)
        need(any(under(p, prefix) for prefix in cfg[module]["paths"]), "reply evidence outside receiving module scope")
    return key, cfg[module]["owner_role"]


def diagram(graph):
    ids = {n["module_id"]: f"n{i}" for i, n in enumerate(graph["nodes"])}
    lines = ["flowchart TD", "  %% Solid: ownership. Dotted: dependency. Label 'candidate?': unverified."]
    for name, node in ids.items():
        lines.append(f'  {node}["{name}"]')
    for row in graph["ownership_edges"]:
        lines.append(f'  {ids[row["from"]]} -->|owns| {ids[row["to"]]}')
    for row in graph["dependency_edges"]:
        label = "depends: " + row["contract_id"] if row["status"] == "recorded" else "candidate?"
        lines.append(f'  {ids[row["from"]]} -. "{label}" .-> {ids[row["to"]]}')
    return "\n".join(lines) + "\n"


def publish_graph(directory, graph, profiles, *, labels=None, observed=(), png=False):
    svg = svg_diagram(graph, labels, observed)
    data = {"architecture.json": canonical(graph), "architecture.mmd": diagram(graph).encode(), "architecture.svg": svg}
    if png:
        data["architecture.png"] = svg_png(svg)
    directory.mkdir(parents=True, exist_ok=True)
    for name, val in profiles.items():
        data[f"modules/{name}/module.yaml"] = canonical(val)
    for record in graph["exchanges"]:
        data[f'exchanges/{record["id"]}/exchange.json'] = canonical(record)
    hashes = {k: sha(v) for k, v in sorted(data.items())}
    snapshot = sha(canonical(hashes))
    snapshots = directory / "snapshots"
    snapshots.mkdir(exist_ok=True)
    final = snapshots / snapshot
    need(not snapshots.is_symlink() and not final.is_symlink(), "refuse symbolic-linked snapshot destination")
    # The pointer is replaced only after each immutable, content-addressed file is present.
    with tempfile.TemporaryDirectory(prefix=".tmp-", dir=snapshots) as scratch:
        tmp = Path(scratch) / "snapshot"
        tmp.mkdir()
        for rel, payload in sorted(data.items()):
            path = tmp / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        try:
            tmp.rename(final)
        except OSError:
            need(final.is_dir(), "unable to finish knowledge snapshot")
        for rel, payload in data.items():
            existing = final / rel
            need(existing.resolve().is_relative_to(final.resolve()) and existing.is_file() and existing.read_bytes() == payload, "existing snapshot does not match its content address")
    pointer = {"schema": SCHEMA, "source_commit": graph["source_commit"], "knowledge_gate": graph["knowledge_gate"], "snapshot": f"snapshots/{snapshot}", "sha256": hashes}
    with tempfile.NamedTemporaryFile(prefix=".current-", dir=directory, delete=False) as tmp:
        tmp.write(canonical(pointer))
        tmp_name = tmp.name
    try:
        os.replace(tmp_name, directory / "current.json")
    finally:
        Path(tmp_name).unlink(missing_ok=True)
    return pointer


def command(args):
    verb = args.verb
    if verb == "keygen":
        from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption, PublicFormat
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        key = Ed25519PrivateKey.generate()
        fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        sys.stdout.write(key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode())
        return 0
    repo = Repo(args.project)
    if verb == "anchor":
        print(canonical(repo.anchor(args.path, args.line)).decode(), end="")
        return 0
    if verb == "survey":
        prefixes = [path_name(x) for x in args.scope]
        raw = sync(repo.root)
        repo.check()
        selected = {p: v for p, v in raw["files"].items() if not prefixes or any(under(p, x) for x in prefixes)}
        names = {v["module"] for v in selected.values() if v["module"]}
        val = {"schema": SCHEMA, "source_commit": repo.head, "status": "draft_only", "candidates": [{"path": p, "module": v["module"], "source_root": v["source_root"], "sha256": v["sha256"]} for p, v in sorted(selected.items())], "static_import_candidates": [{"from": src, "to": dst} for src in sorted(names) for dst in raw["graph"].get(src, []) if dst in names], "inventory_hints": {p: r for p, r in sorted(raw["unknowns"].items()) if p in selected}, "manifest_inventory": raw["manifest_inventory"]}
        print(canonical(val).decode(), end="")
        return 0
    if verb in {"evidence", "observe"}:
        scope = [path_name(p) for p in args.scope]
        raw = sync(repo.root)
        repo.check()
        if verb == "evidence":
            val = {"schema": SCHEMA, "mode": "static_evidence", "source_commit": repo.head, "scope": scope,
                   **static_evidence(raw, repo, scope, under),
                   "coverage": "source and import binding only, no code was executed"}
        else:
            python_paths = ["." if p == "." else path_name(p) for p in args.python_path] or ["."]
            val = runtime_observe(repo, raw, scope, python_paths, args.probe, args.timeout, args.python, under)
        repo.check()
        print(canonical(val).decode(), end="")
        return 0
    state = outside(args.state, repo)
    if verb == "init":
        conf = read_json(args.input)
        validate_project(conf, repo)
        with store(state, initialize=True) as db:
            db.execute("INSERT INTO genesis VALUES(?,?)", (canonical(conf).decode(), repo.head))
            digest = append(db, conf, repo.head, args.key, "init", conf["project_id"], conf["controller_role"], {"config": conf, "source_commit": repo.head})
            repo.check()
        print(canonical({"schema": SCHEMA, "genesis": repo.head, "digest": digest}).decode(), end="")
        return 0
    with store(state) as db:
        row = db.execute("SELECT document,commit_id FROM genesis").fetchone()
        need(row is not None, "missing knowledge initialization")
        conf, genesis = json.loads(row[0], object_pairs_hook=unique_keys), row[1]
        repo.ancestor(genesis)
        cfg = {m["module_id"]: m for m in conf["modules"]}
        rows = records(db, conf, genesis)
        checkpoint = at_commit(rows)
        if checkpoint:
            repo.ancestor(checkpoint["source_commit"])
        if verb == "draft":
            need(args.module in cfg, "unknown module")
            guess, candidates, package_context, typed = source_inventory(repo, conf, cfg, include_types=True)
            assignment = cfg[args.module]
            val = {"status": "draft", "source_commit": repo.head, "module_template": {"schema": SCHEMA, **assignment, "purpose": "", "entrypoints": [], "contracts": [], "dependencies": [], "tests": [], "verified_at_commit": repo.head, "open_questions": [], "inventory_review": []}, "candidate_dependencies": [{"module_id": provider, "source_paths": sorted(paths)} for (consumer, provider), paths in sorted(candidates.items()) if consumer == args.module], "package_context_candidates": [{"module_id": provider, "source_paths": sorted(paths)} for (consumer, provider), paths in sorted(package_context.items()) if consumer == args.module], "type_only_candidates": [{"module_id": provider, "source_paths": sorted(paths)} for (consumer, provider), paths in sorted(typed.items()) if consumer == args.module], "inventory_hints": [i for i in guess if i["module_id"] in (None, args.module)]}
        elif verb in {"profile", "exchange", "reply"}:
            data = read_json(args.input)
            if verb == "profile":
                role = profile(data, cfg, repo)
                ident = data["module_id"]
            elif verb == "exchange":
                role = verify_exchange(data, repo, cfg, rows)
                ident = data["id"]
            else:
                ident, role = verify_reply(data, repo, cfg, rows)
            digest = append(db, conf, genesis, args.key, verb, ident, role, data)
            val = {"record": verb, "id": ident, "role": role, "digest": digest, "source_commit": repo.head}
        elif verb == "history":
            val = {"schema": SCHEMA, "source_commit": repo.head, "journal": rows}
        else:
            graph, profiles = evaluate(repo, conf, cfg, rows)
            val = graph
            if verb == "export":
                labels = read_json(outside(args.labels, repo)) if args.labels else None
                observed = runtime_pairs(read_json(outside(args.runtime, repo)), graph, repo, under) if args.runtime else ()
                val = publish_graph(outside(args.out, repo), graph, profiles, labels=labels, observed=observed, png=args.png)
            elif verb == "checkpoint":
                need(graph["knowledge_gate"] == "passed", "knowledge gate blocked; inspect `status`")
                need(not checkpoint or checkpoint["source_commit"] != repo.head, "checkpoint already exists at this revision")
                digest = append(db, conf, genesis, args.key, "checkpoint", repo.head, conf["controller_role"], {"source_commit": repo.head, "profiles": profiles, "closed_exchanges": [x["id"] for x in graph["exchanges"] if x["status"] == "closed"]})
                val = {"checkpoint": repo.head, "digest": digest, "engineering_gate": graph["engineering_gate"]}
            elif verb == "verify" and graph["knowledge_gate"] != "passed":
                print(canonical(graph).decode(), end="")
                return 1
        repo.check()
    print(canonical(val).decode(), end="")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="verb", required=True)
    keygen = sub.add_parser("keygen", help="new separate role key; emits public PEM only")
    keygen.add_argument("output", type=Path)
    for verb in ("init", "survey", "evidence", "observe", "anchor", "draft", "profile", "exchange", "reply", "history", "status", "export", "verify", "checkpoint"):
        cmd = sub.add_parser(verb)
        cmd.add_argument("project", type=Path)
        if verb not in {"anchor", "survey", "evidence", "observe"}:
            cmd.add_argument("state", type=Path)
        if verb in {"survey", "evidence", "observe"}:
            cmd.add_argument("--scope", action="append", default=[], help="repeated repository-relative source paths; required for observe")
        if verb == "observe":
            cmd.add_argument("--probe", required=True, type=Path, help="an explicitly approved trusted local Python probe; runs code")
            cmd.add_argument("--python", default=sys.executable, help="Python interpreter already equipped with the project's local dependencies")
            cmd.add_argument("--python-path", action="append", default=[], help="repeat for source roots inside the project (e.g. src)")
            cmd.add_argument("--timeout", type=int, default=30)
        if verb in {"init", "profile", "exchange", "reply"}:
            cmd.add_argument("input", type=Path)
        if verb in {"init", "profile", "exchange", "reply", "checkpoint"}:
            cmd.add_argument("--key", type=Path, required=True)
        if verb == "anchor":
            cmd.add_argument("path")
            cmd.add_argument("line", type=int)
        if verb == "draft":
            cmd.add_argument("module")
        if verb == "export":
            cmd.add_argument("out", type=Path)
            cmd.add_argument("--labels", type=Path, help="optional external schema-1 JSON display aliases")
            cmd.add_argument("--runtime", type=Path, help="optional external R3 observe JSON for the exact Git revision")
            cmd.add_argument("--png", action="store_true", help="also write PNG (requires local Inkscape); SVG is always written")
    try:
        return command(p.parse_args(argv))
    except (ValueError, OSError, TypeError, KeyError, sqlite3.Error) as exc:
        print(f"knowledge: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
