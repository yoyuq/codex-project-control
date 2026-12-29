"""Persist independently reviewed, read-only planning revisions; no execution authority."""
import argparse
import ast
from collections import Counter, deque
from importlib.util import resolve_name
import json
from pathlib import Path, PurePosixPath
import re
import sqlite3
from contextlib import closing
import subprocess
import sys

from .requirement_intake import (HEX, MAX_BLOB, encoded, gate_candidate, load_small,
                                 local_git, safe, sha)
from .feature_autoplan import NONPROD
from .semantic_plan import need

SCHEMA = "cpc.requirement-revision.v1"
ACTOR = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\Z", re.ASCII)
MAX_ROUNDS = 3
MAX_FILES = 14
MAX_SOURCE = 430000
MAX_CONTEXT = 64000


def role_name(label):
    need(isinstance(label, str) and ACTOR.fullmatch(label), "invalid transport actor label")
    return label


def brief_reason(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 1500


def module(path):
    parts = PurePosixPath(path).with_suffix("").parts
    if parts[0] == "src":
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def qname(node, depth=0):
    if isinstance(node, ast.Name) and len(node.id) <= 80:
        return node.id
    if isinstance(node, ast.Attribute) and len(node.attr) <= 80 and depth < 3:
        left = qname(node.value, depth + 1)
        return left + "." + node.attr if left else None
    return None


def read_context(repo, commit, initial):
    """Bounded structural slices of cited Git blobs and resolver adjacency, not runtime edges."""
    tree = {}
    modules = {}
    for row in local_git(repo, "ls-tree", "-rlz", "--full-tree", commit).split(b"\0"):
        if not row:
            continue
        meta, raw = row.split(b"\t", 1)
        mode, typ, oid, size = meta.decode().split()
        path = raw.decode("utf-8", "surrogateescape")
        if typ != "blob" or mode not in {"100644", "100755"} or not path.endswith(".py") or not safe(path):
            continue
        p = PurePosixPath(path)
        if any(x.casefold() in NONPROD for x in p.parts[:-1]) or p.name.startswith("test_") or p.name.endswith("_test.py"):
            continue
        need(HEX.fullmatch(oid), "invalid blob")
        tree[path] = (oid, int(size))
        modules.setdefault(module(path), []).append(path)
    queue = deque((a["path"], 0) for a in initial)
    discovered = set()
    files, gaps, size_budget = [], [], MAX_SOURCE
    preferred = {a["path"]: a["line"] for a in initial}
    while queue and len(discovered) < MAX_FILES:
        path, depth = queue.popleft()
        if path in discovered:
            continue
        discovered.add(path)
        if path not in tree:
            gaps.append({"path": path, "reason": "not approved local Python"})
            continue
        oid, size = tree[path]
        if size > min(MAX_BLOB, size_budget):
            gaps.append({"path": path, "reason": "blob/context budget"})
            continue
        size_budget -= size
        try:
            body = local_git(repo, "cat-file", "blob", oid)
            need(len(body) == size, "blob size changed")
            parsed = ast.parse(body, filename=path)
        except (ValueError, SyntaxError, UnicodeError, RecursionError):
            gaps.append({"path": path, "reason": "unparseable Python"})
            continue
        calls = Counter(n.func.id for n in ast.walk(parsed) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name))
        imports, neighbors, declarations = [], {}, []
        callsites = []
        for n in parsed.body:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                if isinstance(n, ast.ImportFrom):
                    imported = n.module or ""
                    if n.level:
                        pkg = module(path) if PurePosixPath(path).name == "__init__.py" else module(path).rpartition(".")[0]
                        try:
                            imported = resolve_name("." * n.level + imported, pkg)
                        except (ValueError, ImportError):
                            continue
                    pairs = [(a.asname or a.name, imported) for a in n.names]
                else:
                    pairs = [(a.asname or a.name.split(".")[0], a.name) for a in n.names]
                imports.extend({"line": n.lineno, "binding": name[:80], "module": imported[:120]} for name, imported in pairs[:12])
                for name, imported in pairs:
                    paths = modules.get(imported, [])
                    if len(paths) == 1 and paths[0] != path and imported.split(".")[0] == module(path).split(".")[0]:
                        neighbors[paths[0]] = max(neighbors.get(paths[0], 0), calls[name])
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                declarations.append({"line": n.lineno, "name": n.name[:100], "kind": type(n).__name__})
                for inner in ast.walk(n):
                    if not isinstance(inner, ast.Call) or (callee := qname(inner.func)) is None:
                        continue
                    # Show argument SHAPE, not constants/string values.
                    callsites.append({"line": inner.lineno, "in": n.name[:80], "calls": callee,
                                      "positional": len(inner.args), "keywords": [k.arg[:80] for k in inner.keywords[:6] if k.arg]})
        mapping = []
        for n in parsed.body:
            if not (isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict) and
                    len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)):
                continue
            for val in n.value.values[:36]:
                name = val.elts[0] if isinstance(val, (ast.Tuple, ast.List)) and val.elts else val
                if not isinstance(name, ast.Constant) or not isinstance(name.value, str) or len(name.value) > 120 or not DOTTED.fullmatch(name.value):
                    continue
                dst = modules.get(name.value, [])
                if len(dst) == 1 and name.value.split(".")[0] == module(path).split(".")[0]:
                    mapping.append({"line": val.lineno, "table": n.targets[0].id[:100],
                                    "declared_local_module": name.value, "target": dst[0]})
                if len(mapping) >= 12:
                    break
            if len(mapping) >= 12:
                break
        # Prefer a distinct sample per called symbol; then source order and cited-function neighborhood.
        vicinity = preferred.get(path)
        rank = lambda x: (0 if vicinity and abs(x["line"] - vicinity) <= 90 else 1, x["line"], x["calls"])
        picks = {}
        for r in sorted(callsites, key=rank):
            picks.setdefault((r["in"], r["calls"]), r)
        entry = {"path": path, "blob": oid, "imports": imports[:38],
                 "definitions": declarations[:40], "calls": list(picks.values())[:55],
                 "registry_declarations": mapping,
                 "registry_note": "local string destinations are declarations, not verified loads"}
        item = {"anchor": sha(entry), **entry}
        if len(encoded(files + [item])) >= MAX_CONTEXT - 8000:
            gaps.append({"path": path, "reason": "packet size budget"})
            continue
        files.append(item)
        if depth < 2:
            queue.extend((dst, depth + 1) for dst in sorted(neighbors, key=lambda x: (-neighbors[x], x))[:6])
    return {"sources": files, "omitted": gaps, "frontier_not_expanded": len({p for p, _ in queue} - discovered),
            "static_only": True, "parsed_paths_at_most_once": True}


def envelope(d):
    x = dict(schema=SCHEMA, transport="external_host_relay_required", subject_commit=d["commit"],
             base_request_id=d["base_request_id"], parent_review_id=d["parent_review_id"], round=d["round"],
             brief=d["brief"], feedback=d["feedback"], context=d["context"], dispatch_started=False,
             write_admitted=False, status="awaiting_external_revision")
    return dict(revision_id=sha(x), **x)


def read_state(db):
    row = db.execute("SELECT body FROM lifecycle WHERE id=1").fetchone()
    need(row is not None, "unknown revision lifecycle")
    return json.loads(row[0])


def save_state(db, d):
    db.execute("INSERT OR REPLACE INTO lifecycle VALUES (1, ?)", (encoded(d).decode(),))


def status(d):
    return {"status": d["phase"], "round": d["round"], "audit": d["audit"],
            "dispatch_started": False, "write_admitted": False,
            "subject_commit": d["commit"], "actor_identity_verified": False}


def launch(a):
    repo = Path(a.repo).resolve(strict=True)
    state = Path(a.state).resolve()
    need(not state.is_relative_to(repo), "revision state must not be inside source")
    need(1 <= len(a.packet) <= 4, "parent review needs one to four exact evidence pages")
    packets = [load_small(x) for x in a.packet]
    proposal, review = (load_small(x) for x in (a.proposal, a.review))
    old = gate_candidate(repo, packets, proposal, review)
    need(old["status"] == "review_blocked" and review["verdict"] == "block", "parent must have been blocked by review")
    initial = old["proposed_source_anchors"]
    need(bool(initial), "blocked plan did not cite a starting anchor")
    d = dict(phase="awaiting_external_revision", round=1, commit=packets[0]["commit"], brief=packets[0]["brief"],
             base_request_id=old["request_id"], parent_review_id=old["review_id"], feedback=review["reason"],
             context=read_context(repo, packets[0]["commit"], initial),
             audit=[{"event": "parent_blocked", "review_id": old["review_id"], "proposal_id": old["proposal_id"]}])
    try:
        state.mkdir()
    except FileExistsError as exc:
        raise ValueError("revision state already exists") from exc
    with closing(sqlite3.connect(state / "revision.db")) as db, db:
        db.execute("CREATE TABLE lifecycle (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        save_state(db, d)
    return envelope(d)


def transition(a):
    path = Path(a.state) / "revision.db"
    need(path.is_file(), "revision state not found")
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        d = read_state(db)
        if a.action == "intake-revision-status":
            return status(d)
        if a.action == "intake-revision-issue":
            need(d["phase"] == "awaiting_external_revision", "no open revision request")
            return envelope(d)
        actor = role_name(a.actor)
        body = load_small(a.input)
        current = envelope(d)
        need(body.get("revision_id") == current["revision_id"], "stale, foreign or tampered revision id")
        if a.action == "intake-revision-propose":
            need(d["phase"] == "awaiting_external_revision", "not accepting proposals; no duplicate input")
            need(set(body) == {"revision_id", "decision", "anchors", "reason"} and brief_reason(body["reason"]),
                 "malformed proposal")
            ids = {s["anchor"] for s in current["context"]["sources"]}
            decisions = {"single": 1, "cross": 2, "abstain": 0}
            need(body["decision"] in decisions and isinstance(body["anchors"], list)
                 and len(body["anchors"]) == decisions[body["decision"]]
                 and all(isinstance(x, str) and x in ids for x in body["anchors"])
                 and len(set(body["anchors"])) == len(body["anchors"]), "unknown, missing or duplicate scope anchor")
            d.update(phase="awaiting_external_review", proposed=body, planner=actor)
            ident = sha(body)
            d["audit"].append({"event": "revised_proposal", "actor_label": actor, "proposal_id": ident})
            out = {"status": d["phase"], "revision_id": current["revision_id"], "proposal_id": ident,
                   "dispatch_started": False, "write_admitted": False}
        else:
            need(d["phase"] == "awaiting_external_review", "not accepting reviews; no duplicate input")
            need(actor != d["planner"], "planner cannot self-review under the same actor label")
            need(set(body) == {"revision_id", "proposal_id", "verdict", "reason"}
                 and body["proposal_id"] == sha(d["proposed"]) and body["verdict"] in {"accept", "block"}
                 and brief_reason(body["reason"]), "malformed or unbound independent review")
            review_id = sha(body)
            accepted = body["verdict"] == "accept" and d["proposed"]["decision"] != "abstain"
            d["audit"].append({"event": "reviewed_readonly_candidate" if accepted else "revised_proposal_blocked",
                               "actor_label": actor, "review_id": review_id, "proposal_id": body["proposal_id"]})
            if accepted:
                d["phase"] = "reviewed_readonly_candidate"
                out = dict(status(d), plan=d["proposed"], review=body)
            elif d["round"] >= MAX_ROUNDS:
                d["phase"] = "blocked_revision_budget"
                out = status(d)
            else:
                d.update(phase="awaiting_external_revision", round=d["round"] + 1, feedback=body["reason"],
                         parent_review_id=review_id, proposed=None, planner=None)
                out = envelope(d)
        save_state(db, d)
        return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    op = sub.add_parser("intake-revision-open")
    for attr in ("repo", "state", "proposal", "review"):
        op.add_argument("--" + attr, required=True)
    op.add_argument("--packet", action="append", required=True)
    for act in ("issue", "propose", "review", "status"):
        op = sub.add_parser("intake-revision-" + act)
        op.add_argument("--state", required=True)
        if act in ("propose", "review"):
            op.add_argument("--input", required=True)
            op.add_argument("--actor", required=True, help="Unverified label of the actual host-relayed responder")
    a = p.parse_args()
    try:
        out = launch(a) if a.action == "intake-revision-open" else transition(a)
        sys.stdout.buffer.write(encoded(out) + b"\n")
        return 2 if out["status"] == "blocked_revision_budget" else 0
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, subprocess.SubprocessError, RecursionError) as e:
        p.exit(2, f"CPC revision rejected: {e}\n")
