"""Read-only business-requirement intake; this is not a semantic planner or dispatcher."""
import argparse
import ast
from collections import Counter
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import subprocess
import sys

from .feature_autoplan import NONPROD, words
from .organize import safe
from .semantic_plan import need, strict_pairs

HEX = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
NONCE = re.compile(r"[a-f0-9]{32}\Z")
SCHEMA = "cpc.requirement-intake.v1"
MAX_TRACKED, MAX_SOURCE_FILES, MAX_TOTAL_SOURCE_BYTES = 50000, 1024, 12_000_000
MAX_BLOB, PAGE_FILES, MAX_PACKET_BYTES = 96_000, 32, 120_000
MAX_PER_FILE, MAX_ANCHOR_BYTES = 24, 20_000


def encoded(obj):
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(obj):
    return hashlib.sha256(encoded(obj)).hexdigest()


def local_git_env():
    search_path = os.pathsep.join(p for p in os.environ.get("PATH", os.defpath).split(os.pathsep)
                                  if os.path.isabs(p)) or os.defpath
    env = {"PATH": search_path, "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_NO_REPLACE_OBJECTS": "1",
           "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "",
           "GIT_TERMINAL_PROMPT": "0"}
    if os.name == "nt" and "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    return env


@lru_cache(maxsize=8)
def _git_backend(exe):
    """Avoid spawning a second process per Git read via the Windows cmd shim."""
    shim=Path(exe)
    if os.name!='nt' or shim.parent.name.lower()!='cmd':
        return exe
    from .windows_paths import reject_reparse
    root=shim.parent.parent
    result=subprocess.run([exe,'--exec-path'],cwd=shim.parent,env=local_git_env(),
                          capture_output=True,timeout=15)
    if result.returncode:
        return exe
    reported=Path(os.fsdecode(result.stdout.strip()))
    for distribution in ('ucrt64','mingw64','mingw32'):
        prefix=root/distribution
        backend=prefix/'bin'/'git.exe'
        if reported==prefix/'libexec'/'git-core' and backend.is_file():
            reject_reparse(backend)
            return str(backend)
    return exe


def _git_launcher():
    exe = shutil.which("git", path=local_git_env()["PATH"])
    need(exe and os.path.isabs(exe), "trusted Git executable is not installed on PATH")
    return exe


def local_git_executable():
    return _git_backend(_git_launcher())


def local_git(repo, *args):
    # No working-tree reads, checkout, submodule walking, textconv, or lazy remote fetches.
    r = subprocess.run([local_git_executable(), "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
                       env=local_git_env(), check=False, capture_output=True, timeout=15)
    if r.returncode:
        # Keep paths, refs, config values and raw stderr out of user-facing errors.
        command=args[0] if args and re.fullmatch('[a-z-]+',args[0]) else 'plumbing'
        need(False, f"committed local Git evidence unavailable ({command}, exit={r.returncode}, "
                    f"stderr_sha256={hashlib.sha256(r.stderr).hexdigest()})")
    return r.stdout


def identifiers(node):
    def chain(x, depth=0):
        if isinstance(x, ast.Name):
            return x.id[:80]
        if isinstance(x, ast.Attribute) and depth < 3:
            stem = chain(x.value, depth + 1)
            return stem + "." + x.attr[:80] if stem else None
        return None
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        # Names only: never emit literal values, comments or body text.
        refs = sorted({ref for n in ast.walk(node) if isinstance(n, ast.Call) if (ref := chain(n.func))})
        return node.name, refs[:12]
    if isinstance(node, ast.Import):
        return "import", [n.name[:100] for n in node.names[:12]]
    module = "." * min(node.level, 10) + (node.module or "")[:80]
    return "importfrom", [module, *[n.name[:80] for n in node.names[:11]]]


def extract(path, oid, body):
    t = ast.parse(body, filename=path)
    nodes = [n for n in t.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom))]
    nodes += [v for n in nodes if isinstance(n, ast.ClassDef) for v in n.body
              if isinstance(v, (ast.FunctionDef, ast.AsyncFunctionDef))]
    rows = []
    for n in nodes[:MAX_PER_FILE]:
        symbol, refs = identifiers(n)
        datum = {"line": n.lineno, "kind": type(n).__name__, "symbol": symbol[:100], "references": refs}
        rows.append({"anchor": sha([path, oid, datum]), **datum})
    return {"path": path, "blob": oid, "anchors": rows,
            "anchors_omitted": len(nodes) - len(rows)}


def read_blobs(repo, selected):
    """One bounded Git stream for the already selected exact blob identities."""
    if not selected:
        return []
    requested = [(oid, size) for _, oid, size in selected]
    need(all(HEX.fullmatch(oid) and type(size) is int and 0 <= size <= MAX_BLOB
             for oid,size in requested) and sum(size for _,size in requested) <= MAX_TOTAL_SOURCE_BYTES,
         "invalid committed blob batch")
    # A one-shot batch must not spawn an extra process to discover the backend.
    process = subprocess.run([_git_launcher(), "--no-optional-locks", "-c", "core.fsmonitor=false",
                              "-C", str(repo), "cat-file", "--batch"], env=local_git_env(),
                             input=b"".join(oid.encode("ascii")+b"\n" for oid,_ in requested),
                             capture_output=True, check=False, timeout=30)
    need(process.returncode == 0, "committed local Git blob batch unavailable")
    raw=process.stdout; offset=0; result=[]
    need(len(raw) <= sum(size for _,size in requested)+len(requested)*100,
         "Git blob batch exceeds bound")
    for oid,size in requested:
        end=raw.find(b"\n",offset,offset+100)
        need(end>=offset and raw[offset:end]==f"{oid} blob {size}".encode("ascii"),
             "Git blob batch identity/size mismatch")
        begin=end+1;end=begin+size
        need(raw[end:end+1]==b"\n", "Git blob batch framing mismatch")
        result.append(raw[begin:end]);offset=end+1
    need(offset==len(raw), "unexpected Git blob batch trailer")
    return result


def collect(repo, commit, brief):
    need(HEX.fullmatch(commit), "full lowercase immutable commit required")
    reported = Path(local_git(repo, "rev-parse", "--show-toplevel").decode().strip())
    need(reported.is_absolute() and reported.samefile(repo), "use a committed Git root")
    need(local_git(repo, "rev-parse", "--verify", commit + "^{commit}").decode().strip() == commit, "not exact commit")
    raw = local_git(repo, "ls-tree", "-rlz", "--full-tree", commit)
    need(raw.count(b"\0") <= MAX_TRACKED, "tracked inventory exceeds 50000 entries; admission stopped")
    totals, scopes, gaps = Counter(), Counter(), []
    candidates = []
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        meta, name = entry.split(b"\t", 1)
        mode, kind, oid, sz = meta.decode().split()
        totals["tracked_entries"] += 1
        # Protected names never appear in a packet. Only a hashed aggregate commits to the inventory.
        path = name.decode("utf-8", "surrogateescape")
        if len(path) > 220 or not safe(path) or kind != "blob" or mode not in ("100644", "100755"):
            totals["protected_or_nonregular"] += 1
            continue
        p = PurePosixPath(path)
        if not path.endswith(".py"):
            totals["unsupported_language_or_asset"] += 1
            continue
        if any(x.casefold() in NONPROD for x in p.parts[:-1]) or p.name.startswith("test_") or p.name.endswith("_test.py"):
            totals["test_or_documentation"] += 1
            continue
        need(HEX.fullmatch(oid), "invalid tree object id")
        size = int(sz)
        totals["eligible_python"] += 1
        scopes[p.parts[0] if len(p.parts) > 1 else "(root)"] += 1
        if size > MAX_BLOB:
            totals["blob_too_large"] += 1
            gaps.append({"path": path, "blob": oid, "reason": "blob_too_large"})
            continue
        candidates.append((path, oid, size))

    query = words(brief)
    candidates.sort(key=lambda x: (-len(query & words(x[0])), x[0]))
    records, selected, read_bytes = [], [], 0
    for path, oid, size in candidates:
        if len(selected) >= MAX_SOURCE_FILES or read_bytes + size > MAX_TOTAL_SOURCE_BYTES:
            totals["source_read_budget"] += 1
            gaps.append({"path": path, "blob": oid, "reason": "source_read_budget"})
            continue
        selected.append((path,oid,size))
        read_bytes += size
    for (path,oid,size),body in zip(selected,read_blobs(repo,selected),strict=True):
        need(len(body) == size, "Git evidence size mismatch")
        try:
            row = extract(path, oid, body)
        except (ValueError, UnicodeError, SyntaxError, RecursionError):
            totals["unparseable_python"] += 1
            gaps.append({"path": path, "blob": oid, "reason": "unparseable_python"})
            continue
        if len(encoded(row)) > MAX_ANCHOR_BYTES:
            totals["source_summary_budget"] += 1
            gaps.append({"path": path, "blob": oid, "reason": "source_summary_budget"})
            continue
        totals["summarized_python"] += 1
        totals["structural_anchors_omitted"] += row["anchors_omitted"]
        target = words(path + " " + " ".join(x["symbol"] for x in row["anchors"]))
        # This is an ordering aid only, not proof of the correct module.
        records.append((len(target & query), row))
    def inspection_order(item):
        matches, row = item
        p = PurePosixPath(row["path"])
        # Mix generic entry surfaces into early packets so lexical matches don't obscure the package boundary.
        surface = ((len(p.parts) <= 3 and p.name in {"__init__.py", "__main__.py"})
                   or (len(p.parts) <= 3 and p.stem in {"cli", "cmdline", "main", "app"}))
        return (-int(surface), -matches, len(p.parts), row["path"])
    records.sort(key=inspection_order)
    manifest = dict(totals=totals, roots=[{"root": k, "eligible_python": v} for k, v in scopes.most_common(24)],
                    roots_omitted=max(0, len(scopes) - 24), raw_tree_sha256=hashlib.sha256(raw).hexdigest(),
                    inspected_blob_bytes=read_bytes)
    return manifest, [r for _, r in records] + sorted(gaps, key=lambda r: r["path"])


def pages_for(rows):
    pages, active, size = [], [], 0
    for row in rows:
        n = len(encoded(row)) + 1
        if active and (len(active) >= PAGE_FILES or size + n > MAX_PACKET_BYTES - 40000):
            pages.append(active)
            active, size = [], 0
        active.append(row)
        size += n
    return pages + [active]


def packet_pages(repo, commit, brief, nonce):
    need(isinstance(brief, str) and bool(brief.strip()) and len(brief.encode("utf-8")) <= 8000
         and all(c.isprintable() or c in "\n\r\t" for c in brief), "brief must be non-empty plain text (max 8000 UTF-8 bytes)")
    need(re.fullmatch(NONCE, nonce), "invalid request nonce")
    repo = Path(repo).resolve(strict=True)
    manifest, sources = collect(repo, commit, brief)
    pages = pages_for(sources)
    id_payload = {"schema": SCHEMA, "commit": commit, "brief": brief, "nonce": nonce,
                  "inventory": manifest, "evidence_set_sha256": sha(sources)}
    for page in range(1,len(pages)+1):
        body = dict(**id_payload, request_id=sha(id_payload), page=page, page_count=len(pages),
                    next_page=page + 1 if page < len(pages) else None, evidence=pages[page - 1],
                    status="awaiting_reviewed_semantic_plan" if manifest["totals"].get("summarized_python")
                    else "blocked_no_admitted_python_source",
                    dispatch_started=False, write_admitted=False, plan=None, owner_assignments=[],
                    limitations=["Python structural summaries only", "Evidence ordering is heuristic",
                                 "Excluded, unparsed and budget-limited evidence remains unknown",
                                 "Page receipt is integrity binding, not authorization or independent attestation"])
        out = dict(**body, packet_id=sha(body))
        need(len(encoded(out)) <= MAX_PACKET_BYTES, "packet exceeds cap")
        yield out


def packet(repo, commit, brief, nonce, page):
    need(type(page) is int and page >= 1, "evidence page out of range")
    for value in packet_pages(repo,commit,brief,nonce):
        if value["page"] == page:return value
    raise ValueError("evidence page out of range")


def load_small(path):
    with open(path, "rb") as f:
        raw = f.read(MAX_PACKET_BYTES * 2 + 1)
    need(len(raw) <= MAX_PACKET_BYTES * 2, "input exceeds cap")
    value = json.loads(raw, object_pairs_hook=strict_pairs)
    need(isinstance(value, dict), "expected JSON object")
    return value


def verify_packet(repo, supplied):
    rebuilt = packet(repo, supplied["commit"], supplied["brief"], supplied["nonce"], supplied["page"])
    need(encoded(supplied) == encoded(rebuilt), "packet or pinned evidence mismatch")
    return rebuilt


def gate_candidate(repo, supplied, proposal, review):
    first = supplied[0]
    need(all(all(p.get(k) == first.get(k) for k in ("commit", "nonce", "brief", "request_id")) for p in supplied),
         "evidence pages belong to different requests")
    per_page = {p["page"]: p for p in supplied}
    need(len(per_page) == len(supplied), "duplicate evidence page")
    # One committed snapshot for every supplied page; preserve v1 wire bytes.
    need(all(type(n) is int and n >= 1 for n in per_page), "evidence page out of range")
    fresh = {p["page"]:p for p in packet_pages(repo,first["commit"],first["brief"],first["nonce"])
             if p["page"] in per_page}
    first_page=fresh.get(first["page"])
    need(first_page is not None and len(fresh)==len(per_page), "evidence page out of range")
    bound = {}
    for n, page in per_page.items():
        need(encoded(page) == encoded(fresh[n]), "packet or pinned evidence mismatch")
        bound.update({a["anchor"]: {"path": row["path"], "blob": row["blob"], "line": a["line"]}
                      for row in fresh[n]["evidence"] if "anchors" in row for a in row["anchors"]})
    ids = [per_page[n]["packet_id"] for n in sorted(per_page)]
    need(set(proposal) == {"request_id", "packet_ids", "decision", "anchors", "reason"}
         and proposal["request_id"] == first_page["request_id"] and proposal["packet_ids"] == ids,
         "proposal is not bound to presented evidence")
    proposal_id = sha(proposal)
    need(set(review) == {"request_id", "proposal_id", "verdict", "reason"}
         and review["request_id"] == first_page["request_id"] and review["proposal_id"] == proposal_id
         and review["verdict"] in {"accept", "block"}, "review is not bound to proposal")
    for reason in (proposal["reason"], review["reason"]):
        need(isinstance(reason, str) and 0 < len(reason.strip()) <= 1500, "invalid evidence rationale")
    counts = {"abstain": 0, "single": 1, "cross": 2}
    decision, anchors = proposal["decision"], proposal["anchors"]
    need(decision in counts and isinstance(anchors, list) and len(anchors) == counts[decision]
         and all(isinstance(a, str) and a in bound for a in anchors), "invalid or unverified anchor selection")
    picks = [bound[a] for a in anchors]
    need(len({a["path"] for a in picks}) == len(picks), "multiple anchors in one file do not prove multiple production scopes")
    return dict(status="review_blocked" if review["verdict"] == "block" or decision == "abstain"
                else "reviewed_readonly_candidate", request_id=first_page["request_id"],
                proposal_id=proposal_id, review_id=sha(review), proposed_source_anchors=picks,
                dispatch_started=False, write_admitted=False,
                limitations=["Review transport is external, verifier does not authenticate reviewer identity",
                             "A cross candidate is not an independently verified handoff or execution authorization"])



def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="mode", required=True)
    plan = sub.add_parser("intake")
    validate = sub.add_parser("intake-check")
    gate = sub.add_parser("intake-gate")
    for c in (plan, validate, gate):
        c.add_argument("--repo", required=True)
    plan.add_argument("--commit", required=True)
    plan.add_argument("--brief", required=True)
    plan.add_argument("--nonce", help="Reuse the first receipt nonce for subsequent pages")
    plan.add_argument("--page", type=int, default=1)
    validate.add_argument("--packet", required=True)
    gate.add_argument("--packet", action="append", required=True)
    gate.add_argument("--proposal", required=True)
    gate.add_argument("--review", required=True)
    args = p.parse_args()
    try:
        if args.mode == "intake":
            need(args.page == 1 or args.nonce is not None, "subsequent pages need original nonce")
            out = packet(args.repo, args.commit, args.brief, args.nonce or secrets.token_hex(16), args.page)
        else:
            if args.mode == "intake-check":
                rebuilt = verify_packet(args.repo, load_small(args.packet))
                out = dict(status="packet_verified_not_authorized", request_id=rebuilt["request_id"],
                           packet_id=rebuilt["packet_id"], dispatch_started=False, write_admitted=False)
            else:
                need(1 <= len(args.packet) <= 4, "submit one to four reviewed evidence pages")
                out = gate_candidate(args.repo, [load_small(x) for x in args.packet],
                                     load_small(args.proposal), load_small(args.review))
        sys.stdout.buffer.write(encoded(out) + b"\n")
        return 2 if out["status"] in {"blocked_no_admitted_python_source", "review_blocked"} else 0
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, RecursionError) as e:
        p.exit(2, f"CPC intake rejected: {e}\n")
