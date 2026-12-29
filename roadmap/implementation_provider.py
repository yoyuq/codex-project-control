"""No-fallback disposable provider projection and independent consumer rebinding."""
import base64
import hashlib
from pathlib import Path

from .implementation_handoff import (exact, gitstr, make_projection, pin_blob,
                                     receipt_candidate, report)
from .requirement_intake import encoded, load_small, sha
from .runtime_guard import MAX_GUARDED_INPUT, Ledger, execute_lease, run_private
from .scoped_host import is_tag
from .semantic_plan import need

PROFILE = "python-ast-exact-projection-v1"
WRITE_SCRIPT = (
    "import base64,json,pathlib,sys; "
    "d=json.loads(sys.argv[1]); pathlib.Path(d['path']).write_bytes(base64.b64decode(d['source'],validate=True))"
)
STDIN_TRANSFER = "bounded-stdin-v1"
STDIN_SCRIPT = (
    "import hashlib,pathlib,sys; data=sys.stdin.buffer.read(int(sys.argv[3])+1); "
    "assert len(data) <= int(sys.argv[3]) and hashlib.sha256(data).hexdigest()==sys.argv[2]; "
    "pathlib.Path(sys.argv[1]).write_bytes(data)"
)
CHECK_SCRIPT = (
    "import ast,hashlib,json,pathlib,sys; "
    "rows=json.loads(sys.argv[1]); "
    "out={n:hashlib.sha256(pathlib.Path(n).read_bytes()).hexdigest() for n in sorted(rows)}; "
    "assert out==rows; "
    "[ast.parse(pathlib.Path(n).read_bytes(),filename=n) for n in sorted(rows)]; "
    "print(json.dumps(out,sort_keys=True,separators=(',',':')))"
)


def digest(body):
    return hashlib.sha256(body).hexdigest()


def apply_schema(value, fields):
    return exact(value, fields) or (exact(value, fields + " transfer") and value["transfer"] == STDIN_TRANSFER)


def bounded_payload(path, after, approval):
    if approval.get("transfer") == STDIN_TRANSFER:
        data = base64.b64decode(after["content_b64"], validate=True)
        need(len(data) <= MAX_GUARDED_INPUT, "bounded guarded stdin payload exceeded")
        return data
    wire = encoded({"path": path, "source": after["content_b64"]}).decode()
    need(len(wire.encode()) <= 48000, "bounded guarded write payload exceeded")
    return wire


def validate_policy(repo, d, policy):
    need(apply_schema(policy, "schema trial_id offer_id contract_id preflight_policy_id source_commit source_tree candidate_commit candidate_tree path profile decision approver")
         and policy["schema"] == "cpc.disposable-provider-apply-policy.v1"
         and policy["trial_id"] == d["trial_id"] and policy["offer_id"] == d["offer_id"]
         and policy["contract_id"] == d["contract_id"] and policy["preflight_policy_id"] == d["policy_id"]
         and policy["source_commit"] == d["source_commit"] and policy["source_tree"] == d["source_tree"]
         and policy["candidate_commit"] == d["candidate"]["commit"]
         and policy["candidate_tree"] == d["candidate"]["tree"]
         and policy["path"] == d["approved_path"] and policy["profile"] == PROFILE
         and policy["decision"] == "apply_disposable_projection_only"
         and is_tag(policy["approver"]) and policy["approver"] != d["sender"]
         and d["repo_root_id"] == sha(str(repo)),
         "separate bound disposable apply approval required")
    observed = receipt_candidate(repo, d, {k: d["candidate"][k] for k in
                                 ("commit", "tree", "base", "base_tree", "changed_paths")})
    need(observed == d["candidate"], "candidate attestation has drifted")


def expected_files(root, expected):
    actual = {str(p.relative_to(root)): digest(p.read_bytes())
              for p in root.rglob("*") if p.is_file() and not p.is_symlink()}
    return actual == expected and not any(p.is_symlink() for p in root.rglob("*"))


def watch_files(root, expected):
    result = run_private(root, [], ["/usr/bin/python3", "-I", "-S", "-c", CHECK_SCRIPT,
                                    encoded(expected).decode()], timeout=10)
    return result.returncode == 0 and result.stdout == encoded(expected) + b"\n" and expected_files(root, expected)


def emit_report(d):
    return report(d) | {
        "apply_policy_id": d.get("apply_policy_id"),
        "guarded_apply_completed": "fixed_validation" in d,
        "fixed_validation_observed": "fixed_validation" in d,
        "fixed_validation": d.get("fixed_validation"),
        "fixed_validation_id": sha(d["fixed_validation"]) if "fixed_validation" in d else None,
        "independent_validation_receipt": d.get("independent_validation_receipt"),
        "consumer_offer": d.get("consumer_rebound"),
        "approved_tests_observed": False,
        "limitations": [
            "Only approved, bounded Git blobs in a newly created disposable projection were written under a guard.",
            "Fixed read-only checks validate byte identity and parse Python syntax; they do not execute or certify business tests.",
            "Host records and hashes are not platform identity authentication or production write authorization.",
            "Consumer offer is explicitly read-only, never a launch or write authorization.",
        ],
    }


def prepare_apply(a, d):
    need(d["status"] == "provider_candidate_attested_not_applied" and "provider_blobs" in d,
         "fresh provider attestation and projection required; never replay uncertain work")
    repo = Path(a.repo).resolve(strict=True)
    policy = load_small(a.policy)
    validate_policy(repo, d, policy)
    old = make_projection(repo, d["provider_blobs"])
    after = make_projection(repo, [pin_blob(repo, d["candidate"]["commit"], d["approved_path"])])[0]
    need(after["blob"] == d["candidate"]["after_blob"], "approved candidate blob mismatch")
    wire = bounded_payload(d["approved_path"], after, policy)
    d.update(status="provider_guarded_apply_pending_never_retry", apply_policy_id=sha(policy),
             apply_host_approver=policy["approver"])
    return old, after, wire


def apply_projection(state, d, plan, role="provider"):
    """Call only after a durable pending record. Never rerun a pending operation."""
    old, after, wire = plan
    root = state / f"{role}_projection"
    root.mkdir(mode=0o700)
    expect = {}
    for row in old:
        dest = root / row["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        assert not dest.exists()
        body = base64.b64decode(row["content_b64"], validate=True)
        with dest.open("xb") as stream:
            stream.write(body)
        dest.chmod(0o755 if row["mode"] == "100755" else 0o644)
        expect[row["path"]] = digest(body)
    with (state / f"{role}_projection.marker").open("x") as stream:
        stream.write(sha(expect) + "\n")
    need(watch_files(root, expect), "fixed pristine validation failed; no apply")
    after_expect = expect | {d["approved_path"]: digest(base64.b64decode(after["content_b64"], validate=True))}
    guard = Ledger(state / f"{role}_guard.db")
    try:
        slot = f"{role}_apply"; revision = d["source_commit"]; attempt = d["offer_id"]
        binding = guard.binding(role, attempt, revision)
        need(guard.reserve(slot, role, attempt, revision), "provider guard lease already reserved")
        use_stdin = type(wire) is bytes
        argv = [STDIN_SCRIPT, d["approved_path"], digest(wire), str(MAX_GUARDED_INPUT)] if use_stdin else [WRITE_SCRIPT, wire]
        ok = execute_lease(
            guard, slot=slot, role=role, attempt=attempt, revision=revision,
            checkout=root, allowed=[d["approved_path"]],
            argv=["/usr/bin/python3", "-I", "-S", "-c", *argv], timeout=15,
            input_bytes=wire if use_stdin else None,
            validate=lambda result: sha(after_expect) if not result.stdout and expected_files(root, after_expect) else None,
        )
        need(ok and guard.accepted(slot, binding), "guard failed closed; no fallback")
    finally:
        guard.db.close()
    need(watch_files(root, after_expect), "fixed post-apply validation failed")
    d["fixed_validation"] = dict(profile=PROFILE, before=sha(expect), after=sha(after_expect),
                                 committed_candidate=d["candidate"]["commit"],
                                 candidate_tree=d["candidate"]["tree"], apply_policy_id=d["apply_policy_id"])
    if use_stdin:
        d["fixed_validation"]["transfer"] = STDIN_TRANSFER
    d.update(status=f"{role}_guarded_applied_awaiting_review",
             projection_hashes=after_expect)
    return emit_report(d) if role == "provider" else None


def release(a, d):
    need(d["status"] == "provider_guarded_applied_awaiting_review", "no independently reviewable guarded result")
    repo = Path(a.repo).resolve(strict=True)
    need(d["repo_root_id"] == sha(str(repo)), "receipt source repository mismatch")
    x = load_small(a.input)
    need(exact(x, "schema trial_id provider_offer provider_commit provider_tree fixed_validation_id profile reviewer event_id verdict")
         and x["schema"] == "cpc.independent-provider-validation.v1" and x["trial_id"] == d["trial_id"]
         and x["provider_offer"] == d["offer_id"] and x["provider_commit"] == d["candidate"]["commit"]
         and x["provider_tree"] == d["candidate"]["tree"] and x["profile"] == PROFILE
         and x["fixed_validation_id"] == sha(d["fixed_validation"]) and x["verdict"] == "accept_fixed_validation_only"
         and is_tag(x["reviewer"]) and is_tag(x["event_id"]) and x["reviewer"] == a.observed_sender
         and x["event_id"] == a.observed_event and x["event_id"] not in d["inbox"]
         and x["reviewer"] not in (d["sender"], d["apply_host_approver"]),
         "independent observed test receipt missing, stale, or foreign")
    # Recheck source custody before reading a bounded consumer projection.
    need(gitstr(repo, "rev-parse", d["candidate"]["commit"] + "^{tree}") == d["candidate"]["tree"],
         "verified provider object missing")
    need(expected_files(Path(a.state).resolve() / "provider_projection", d["projection_hashes"]),
         "guarded projection drifted after validation")
    blobs = [pin_blob(repo, d["candidate"]["commit"], b["path"]) for b in d["consumer_blobs"]]
    need(sum(b["size"] for b in blobs) <= 200_000, "consumer projection exceeds copy cap")
    projection = make_projection(repo, blobs)
    offer = dict(schema="cpc.implementation-consumer-rebound-readonly.v1", role="consumer",
                 trial_id=d["trial_id"], prior_provider_offer=d["offer_id"], contract_id=d["contract_id"],
                 source_commit=d["candidate"]["commit"], source_tree=d["candidate"]["tree"],
                 fixed_validation_id=x["fixed_validation_id"], independent_receipt_id=sha(x),
                 proposed_path=d["consumer_path"], projection=projection, dispatch_started=False,
                 write_admitted=False)
    offer["offer_id"] = sha(offer)
    d["inbox"][x["event_id"]] = dict(payload=x, observed_sender=a.observed_sender,
                                    observed_event=a.observed_event, receipt_id=sha(x))
    d["events"].append(dict(seq=len(d["events"]) + 1, kind="independent_fixed_validation",
                            receipt_id=sha(x), observed_sender=a.observed_sender))
    d.update(status="consumer_rebound_readonly", independent_validation_receipt=sha(x),
             consumer_rebound=offer)
    return emit_report(d)
