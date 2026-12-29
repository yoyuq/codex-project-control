"""A bounded external-host implementation admission checkpoint; never applies writes."""
import argparse
import base64
import json
from pathlib import Path, PurePosixPath
import re
import secrets
from contextlib import closing
import sqlite3
import subprocess
import sys

from .feature_autoplan import NONPROD
from .organize import safe
from .requirement_intake import HEX, encoded, gate_candidate, load_small, local_git, sha
from .scoped_host import is_tag, plain
from .semantic_plan import need

MAX_FILE = 96_000
MAX_TOTAL = 200_000
MAX_PATHS = 8
DENIED_TEXT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|password)\s*[:=]\s*['\"][^'\"]{8,}",
    re.IGNORECASE,
)


def exact(value, keys):
    return type(value) is dict and set(value) == set(keys.split())


def gitstr(repo, *args):
    return local_git(repo, *args).decode("ascii").strip()


def validpath(p):
    return type(p) is str and len(p) <= 220 and safe(p) and p.endswith(".py")


def prodpath(p):
    x = PurePosixPath(p)
    return not (any(k.casefold() in NONPROD for k in x.parts[:-1]) or
                x.name.startswith("test_") or x.name.endswith("_test.py"))


def listpaths(items):
    need(type(items) is list and len(items) <= MAX_PATHS and all(map(validpath, items))
         and len(set(items)) == len(items), "invalid approved context paths")
    return items


def pin_blob(repo, pin, path):
    need(validpath(path), "unapproved path type")
    raw = local_git(repo, "ls-tree", "-lz", "--full-tree", pin, "--", ":(literal)" + path)
    entries = raw.rstrip(b"\0").split(b"\0")
    need(len(entries) == 1 and b"\t" in entries[0], "approved path must exist")
    head, name = entries[0].split(b"\t", 1)
    mode, kind, oid, size = head.decode("ascii").split()
    need(name.decode("ascii") == path and mode in ("100644", "100755")
         and kind == "blob" and HEX.fullmatch(oid) and int(size) <= MAX_FILE,
         "approved path must be a bounded ordinary tracked blob")
    return dict(path=path, mode=mode, blob=oid, size=int(size))


def resolve_paths(repo, packet, gate, c, cr, approval):
    need(exact(c, "schema request_id proposal_id source_review_id commit interface version roles")
         and c["schema"] == "cpc.implementation-contract.v1", "bad implementation contract")
    need(c["request_id"] == gate["request_id"] and c["proposal_id"] == gate["proposal_id"]
         and c["source_review_id"] == gate["review_id"] and c["commit"] == packet["commit"]
         and plain(c["interface"], 500) and is_tag(c["version"]),
         "contract not bound to the read-only gate")
    need(exact(c["roles"], "provider consumer"), "explicit reviewed direction required")
    cid = sha(c)
    need(exact(cr, "schema contract_id decision reviewer reason")
         and cr["schema"] == "cpc.implementation-contract-review.v1"
         and cr["contract_id"] == cid and cr["decision"] == "accept"
         and is_tag(cr["reviewer"]) and plain(cr["reason"]), "independent host contract review absent")
    crid = sha(cr)
    pin = packet["commit"]
    tree = gitstr(repo, "rev-parse", pin + "^{tree}")
    need(exact(approval, "schema contract_id contract_review_id commit tree repo_root_id approved_paths approver decision")
         and approval["schema"] == "cpc.disposable-host-lab-policy.v1"
         and approval["contract_id"] == cid and approval["contract_review_id"] == crid
         and approval["commit"] == pin and approval["tree"] == tree
         and approval["repo_root_id"] == sha(str(repo))
         and approval["decision"] == "approve_projection_and_candidate_receipts_only"
         and is_tag(approval["approver"]) and approval["approver"] != cr["reviewer"],
         "explicit independent host lab policy required; no write permission inferred")
    approved = set(listpaths(approval["approved_paths"]))
    result = {}
    touched = set()
    for role, r in c["roles"].items():
        need(exact(r, "path read_paths approved_tests") and validpath(r["path"]) and prodpath(r["path"]),
             "implementation roles need a production anchor")
        context = set(listpaths(r["read_paths"]))
        tests = set(listpaths(r["approved_tests"]))
        need(tests and all(not prodpath(x) for x in tests), "explicit approved tracked tests required")
        need(not context & tests and r["path"] not in context | tests, "ambiguous role projection")
        paths = context | tests | {r["path"]}
        need(paths <= approved and len(paths) <= MAX_PATHS, "role exceeds explicit lab scope")
        touched |= paths
        blobs = [pin_blob(repo, pin, p) for p in sorted(paths)]
        need(sum(x["size"] for x in blobs) <= MAX_TOTAL, "approved context exceeds copy cap")
        result[role] = dict(write_path=r["path"], read_paths=sorted(context), tests=sorted(tests), blobs=blobs)

    anchors = {x["path"] for x in gate["proposed_source_anchors"]}
    need(len(anchors) == 2 and anchors == {x["write_path"] for x in result.values()}
         and touched == approved, "write roles must match two source anchors and exact approval")
    for row in gate["proposed_source_anchors"]:
        b = pin_blob(repo, pin, row["path"])
        need(b["blob"] == row["blob"], "evidence drift")
    return pin, tree, cid, crid, result


def make_projection(repo, blobs):
    projected = []
    for item in blobs:
        body = local_git(repo, "cat-file", "blob", item["blob"])
        need(len(body) == item["size"], "projection size mismatch")
        text = body.decode("utf8")
        need("\0" not in text and not DENIED_TEXT.search(text),
             "possible sensitive material in authorized projection; review locally")
        projected.append(dict(**item, content_b64=base64.b64encode(body).decode("ascii")))
    return projected


def report(d):
    return {k: d[k] for k in ("trial_id", "offer_id", "status", "source_commit", "source_tree",
                             "contract_id", "contract_review_id", "policy_id", "events")} | {
        "sender": d.get("sender"),
        "candidate": d.get("candidate"),
        "consumer_offer": None,
        "guarded_apply_completed": False,
        "approved_tests_observed": False,
        "dispatch_started": False,
        "write_admitted": False,
        "product_authenticates_platform_identity": False,
        "limitations": [
            "Trusted host inputs attest observation; no platform identity or permission authentication.",
            "No direct target application or tests: both are required before any consumer is released.",
            "Projection omits all unapproved paths; external agent OS isolation is not attested.",
        ],
    }


def create(a):
    repo = Path(a.repo).resolve(strict=True)
    state = Path(a.state).resolve()
    need(not state.is_relative_to(repo) and not repo.is_relative_to(state), "state overlaps Git root")
    need(len(a.packet) in range(1, 5), "offer requires one to four reviewed packet pages")
    pages = [load_small(x) for x in a.packet]
    proposal, reviewed, c, cr, approval = (
        load_small(x) for x in (a.proposal, a.review, a.contract, a.contract_review, a.policy)
    )
    g = gate_candidate(repo, pages, proposal, reviewed)
    need(g["status"] == "reviewed_readonly_candidate" and proposal["decision"] == "cross",
         "bound cross review required")
    pin, tree, cid, crid, roles = resolve_paths(repo, pages[0], g, c, cr, approval)
    need(not DENIED_TEXT.search(pages[0]["brief"]) and not DENIED_TEXT.search(c["interface"]),
         "possible sensitive material in task brief or interface; review locally")
    permissions = roles["provider"]
    projection = make_projection(repo, permissions["blobs"])
    maybe_tests = permissions["tests"]
    policy_id = sha(approval)
    trial = sha([g["review_id"], cid, crid, policy_id, secrets.token_hex(16)])
    card = dict(schema="cpc.implementation-preflight-offer.v1", trial_id=trial,
                source_commit=pin, source_tree=tree, contract_id=cid, contract_review_id=crid,
                policy_id=policy_id, role="provider", approved_tests=maybe_tests,
                proposed_path=permissions["write_path"], projection=projection,
                interface=c["interface"], interface_version=c["version"], brief=pages[0]["brief"],
                transport="explicit_trusted_host_only", dispatch_started=False,
                write_admitted=False, consumer_offer=None)
    card["offer_id"] = sha(card)
    status = dict(trial_id=trial, offer_id=card["offer_id"], source_commit=pin, source_tree=tree,
                  contract_id=cid, contract_review_id=crid, policy_id=policy_id,
                  status="awaiting_host_readonly_claim", approved_path=permissions["write_path"],
                  authoritative_blob=next(x for x in permissions["blobs"] if x["path"] == permissions["write_path"]),
                  repo_root_id=sha(str(repo)), events=[], inbox={},
                  provider_blobs=permissions["blobs"], consumer_blobs=roles["consumer"]["blobs"],
                  consumer_path=roles["consumer"]["write_path"])
    state.mkdir(mode=0o700)
    with closing(sqlite3.connect(state / "admission.db")) as conn, conn:
        conn.execute("CREATE TABLE ledger (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL)")
        conn.execute("INSERT INTO ledger VALUES(1, ?)", (encoded(status).decode(),))
    return card


def receipt_candidate(repo, status, payload):
    need(exact(payload, "commit tree base base_tree changed_paths")
         and isinstance(payload["commit"], str) and HEX.fullmatch(payload["commit"])
         and payload["base"] == status["source_commit"] and
         payload["base_tree"] == status["source_tree"],
         "candidate must bind exact base commit and tree")
    commit = payload["commit"]
    actual = gitstr(repo, "rev-parse", "--verify", commit + "^{commit}")
    need(actual == commit and commit != status["source_commit"], "candidate not an exact new commit")
    actual_tree = gitstr(repo, "rev-parse", commit + "^{tree}")
    headers = local_git(repo, "cat-file", "commit", commit).split(b"\n\n", 1)[0].splitlines()
    parents = [line[7:].decode("ascii") for line in headers if line.startswith(b"parent ")]
    need(parents == [status["source_commit"]] and payload["tree"] == actual_tree,
         "candidate lineage or canonical tree does not match")
    path = status["approved_path"]
    need(payload["changed_paths"] == [path], "role can attest exactly one approved modification")
    diff = local_git(repo, "diff-tree", "--no-commit-id", "--no-abbrev", "--no-renames", "-r", "--raw", "-z",
                     status["source_commit"], commit).split(b"\0")
    need(len(diff) == 3 and diff[2] == b"" and diff[1].decode("ascii") == path,
         "canonical Git change exceeds role scope")
    oldmode, newmode, oldoid, newoid, how = diff[0].decode("ascii").split()
    before = status["authoritative_blob"]
    after = pin_blob(repo, commit, path)
    need(how == "M" and oldmode == ":" + before["mode"] and newmode == before["mode"] == after["mode"]
         and oldoid == before["blob"] and newoid == after["blob"] and oldoid != newoid,
         "only existing same-mode ordinary source changes may be attested")
    make_projection(repo, [after])
    return dict(commit=actual, tree=actual_tree, base=status["source_commit"], base_tree=status["source_tree"],
                changed_paths=[path], before_blob=oldoid, after_blob=newoid)


def event(a, d):
    x = load_small(a.input)
    need(exact(x, "trial_id offer_id role worker event_id kind payload")
         and all(is_tag(x[k]) for k in ("worker", "event_id"))
         and is_tag(a.observed_sender) and is_tag(a.observed_event)
         and x["worker"] == a.observed_sender and x["event_id"] == a.observed_event,
         "host-observed event and sender not bound")
    need(x["trial_id"] == d["trial_id"] and x["offer_id"] == d["offer_id"] and x["role"] == "provider",
         "stale trial, offer or wrong role")
    need(x["event_id"] not in d["inbox"], "duplicate external receipt")
    kind = x["kind"]
    if kind == "claim":
        need(d["status"] == "awaiting_host_readonly_claim" and x["payload"] == {}, "claim not available")
        d.update(status="provider_claim_observed", sender=a.observed_sender)
    elif kind == "attest_imported_commit":
        need(d["status"] == "provider_claim_observed" and d.get("sender") == a.observed_sender,
             "matching live claim required")
        repo = Path(a.repo).resolve(strict=True)
        need(d["repo_root_id"] == sha(str(repo)), "receipt source repository mismatch")
        d.update(status="provider_candidate_attested_not_applied",
                 candidate=receipt_candidate(repo, d, x["payload"]))
    elif kind == "uncertain":
        need(d["status"] == "provider_claim_observed" and d.get("sender") == a.observed_sender
             and exact(x["payload"], "reason") and plain(x["payload"]["reason"]),
             "cannot quarantine unrelated host claim")
        d["status"] = "quarantined_never_reissued"
    else:
        raise ValueError("unsupported host event; no write/apply/dispatch requested or allowed")
    receipt = sha(x)
    d["inbox"][x["event_id"]] = dict(payload=x, observed_sender=a.observed_sender,
                                    observed_event=a.observed_event, receipt_id=receipt)
    d["events"].append(dict(seq=len(d["events"]) + 1, kind=kind, receipt_id=receipt,
                            observed_sender=a.observed_sender))
    return report(d)


def access(a):
    from .implementation_provider import apply_projection, emit_report, prepare_apply, release

    from .implementation_consumer import access as consumer_access, result as consumer_result

    state = Path(a.state).resolve()
    ledger = state / "admission.db"
    need(ledger.is_file(), "no implementation ledger")
    with closing(sqlite3.connect(ledger, timeout=5)) as conn, conn:
        def read():
            row = conn.execute("SELECT body FROM ledger WHERE id=1").fetchone()
            need(row is not None, "invalid implementation ledger")
            return json.loads(row[0])

        def store(data):
            conn.execute("UPDATE ledger SET body=? WHERE id=1", (encoded(data).decode(),))

        conn.execute("BEGIN IMMEDIATE")
        d = read()
        if a.action in ("implementation-status", "implementation-audit") and "consumer_work" in d:
            output = emit_report(d) | {"consumer_progress": consumer_result(d)}
            return output | ({"inbox": d["inbox"]} if a.action.endswith("audit") else {})
        if a.action.startswith("implementation-consumer-"):
            output = consumer_access(a, d)
            if a.action != "implementation-consumer-apply":
                store(d)
                return output
            view, plan = output
            store(d)
            conn.commit()
            try:
                apply_projection(state, view, plan, role="consumer")
            except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
                d["status"] = "consumer_apply_quarantined"
                conn.execute("BEGIN IMMEDIATE")
                need(read()["status"] == "consumer_apply_pending_never_retry", "reserved state changed")
                store(d)
                conn.commit()
                raise
            d.update(status="consumer_awaiting_independent_settlement",
                     consumer_validation=view["fixed_validation"], consumer_hashes=view["projection_hashes"])
            conn.execute("BEGIN IMMEDIATE")
            need(read()["status"] == "consumer_apply_pending_never_retry", "reserved state changed")
            store(d)
            return consumer_result(d)
        if a.action == "implementation-status":
            return emit_report(d) if "apply_policy_id" in d else report(d)
        if a.action == "implementation-audit":
            return (emit_report(d) if "apply_policy_id" in d else report(d)) | {"inbox": d["inbox"]}
        if a.action == "implementation-apply-provider":
            plan = prepare_apply(a, d)
            initial = len(d["events"]) + 1
            d["events"].append(dict(seq=initial, kind="guard_attempt_reserved", policy_id=d["apply_policy_id"]))
            store(d)
            conn.commit()
            try:
                apply_projection(state, d, plan)
            except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
                d["status"] = "provider_guarded_apply_quarantined"
                d["events"].append(dict(seq=initial + 1, kind="guard_failed_or_uncertain"))
                conn.execute("BEGIN IMMEDIATE")
                need(read()["status"] == "provider_guarded_apply_pending_never_retry", "reserved state changed")
                store(d)
                conn.commit()
                raise
            d["events"].append(dict(seq=initial + 1, kind="guarded_projection_and_fixed_validation_passed",
                                    fixed_validation_id=sha(d["fixed_validation"])))
            conn.execute("BEGIN IMMEDIATE")
            need(read()["status"] == "provider_guarded_apply_pending_never_retry", "reserved state changed")
            store(d)
            return emit_report(d)
        result = release(a, d) if a.action == "implementation-release-consumer" else event(a, d)
        store(d)
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    p = subs.add_parser("implementation-open")
    for k in ("repo", "state", "proposal", "review", "contract", "contract-review", "policy"):
        p.add_argument("--" + k, required=True)
    p.add_argument("--packet", action="append", required=True)
    for k in ("status", "audit", "receive"):
        p = subs.add_parser("implementation-" + k)
        p.add_argument("--state", required=True)
        if k == "receive":
            for attr in ("repo", "input", "observed-sender", "observed-event"):
                p.add_argument("--" + attr, required=True)
    p = subs.add_parser("implementation-apply-provider")
    for k in ("repo", "state", "policy"):
        p.add_argument("--" + k, required=True)
    p = subs.add_parser("implementation-release-consumer")
    for k in ("repo", "state", "input", "observed-sender", "observed-event"):
        p.add_argument("--" + k, required=True)
    for action in ("authorize", "receive", "apply", "settle"):
        p = subs.add_parser("implementation-consumer-" + action)
        for k in ("repo", "state", "input", "observed-sender", "observed-event"):
            p.add_argument("--" + k, required=True)
    a = parser.parse_args(argv)
    try:
        status = create(a) if a.action == "implementation-open" else access(a)
        sys.stdout.buffer.write(encoded(status) + b"\n")
        return 0
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error,
            subprocess.SubprocessError) as exc:
        parser.exit(2, f"CPC implementation preflight rejected: {exc}\n")
