"""Read-only by default; independently authorized two-stage consumer closure."""
import base64
from pathlib import Path
import stat

from .implementation_handoff import exact, gitstr, make_projection, pin_blob, receipt_candidate
from .implementation_provider import PROFILE, apply_schema, bounded_payload, digest, expected_files
from .requirement_intake import load_small, sha
from .scoped_host import is_tag
from .semantic_plan import need


def access(a, d):
    repo = Path(a.repo).resolve(strict=True)
    need(d["repo_root_id"] == sha(str(repo)), "different source repository")
    x = load_small(a.input)
    need(type(x) is dict and is_tag(x.get("actor")) and is_tag(x.get("event_id"))
         and x["actor"] == a.observed_sender and x["event_id"] == a.observed_event
         and x["event_id"] not in d["inbox"], "unbound actor or duplicate event")
    r = d.get("consumer_rebound", {})
    w = d.get("consumer_work", {})
    common = "schema actor event_id trial_id offer_id"
    need(x.get("trial_id") == d["trial_id"] and r, "missing provider-verified rebound")
    kind = a.action.removeprefix("implementation-consumer-")
    data = dict(payload=x, observed_sender=a.observed_sender,
                observed_event=a.observed_event, receipt_id=sha(x))

    def record():
        d["inbox"][x["event_id"]] = data
        d["events"].append(dict(seq=len(d["events"]) + 1, kind="consumer_" + kind, receipt_id=sha(x)))

    path = d["consumer_path"]
    if kind == "authorize":
        need(d["status"] == "consumer_rebound_readonly"
             and exact(x, common + " commit tree path provider_review worker")
             and x["schema"] == "cpc.consumer-approve-candidate-only.v1"
             and x["offer_id"] == r["offer_id"] and x["commit"] == r["source_commit"]
             and x["tree"] == r["source_tree"] and x["path"] == path
             and x["provider_review"] == r["independent_receipt_id"]
             and is_tag(x["worker"]) and x["worker"] not in (x["actor"], d["sender"]),
             "explicit consumer scope approval required at reviewed provider tree")
        need(gitstr(repo, "rev-parse", x["commit"] + "^{tree}") == x["tree"], "provider tree drifted")
        w = r | dict(schema="cpc.consumer-work-packet.v1", scope_receipt=sha(x),
                     worker=x["worker"], rebound_offer=r["offer_id"])
        del w["offer_id"]
        w["offer_id"] = sha(w)
        record()
        d.update(status="consumer_candidate_expected", consumer_work=w, consumer_scope_actor=x["actor"])
        return w

    need(w and x.get("offer_id") == w["offer_id"], "stale consumer work offer")
    view = {k: w[k] for k in ("source_commit", "source_tree", "offer_id")} | dict(
        authoritative_blob=next(b for b in w["projection"] if b["path"] == path), approved_path=path)
    if kind == "receive":
        need(d["status"] == "consumer_candidate_expected" and exact(x, common + " candidate")
             and x["schema"] == "cpc.consumer-candidate.v1" and x["actor"] == w["worker"],
             "live consumer candidate and authorized worker required")
        cand = receipt_candidate(repo, view, x["candidate"])
        record()
        d.update(status="consumer_attested_not_applied", consumer_candidate=cand)
        return result(d)

    c = d["consumer_candidate"]
    need(x.get("commit") == c["commit"] and x.get("tree") == c["tree"], "consumer commit/tree mismatch")
    root = Path(a.state).resolve()
    if kind == "apply":
        need(d["status"] == "consumer_attested_not_applied"
             and apply_schema(x, common + " commit tree path profile scope_receipt")
             and x["schema"] == "cpc.consumer-approve-disposable-apply.v1"
             and x["path"] == path and x["profile"] == PROFILE and x["scope_receipt"] == w["scope_receipt"]
             and x["actor"] not in (w["worker"], d["sender"]),
             "fresh separate consumer apply approval required; never replay")
        need(receipt_candidate(repo, view, {k: c[k] for k in ("commit", "tree", "base", "base_tree", "changed_paths")}) == c,
             "consumer candidate drifted")
        need(expected_files(root / "provider_projection", d["projection_hashes"]), "provider projection drifted")
        paths = {b["path"] for b in d["provider_blobs"] + d["consumer_blobs"]}
        blobs = [pin_blob(repo, w["source_commit"], p) for p in sorted(paths)]
        need(len(blobs) <= 8 and sum(b["size"] for b in blobs) <= 200_000, "combined projection exceeds cap")
        old = make_projection(repo, blobs)
        after = make_projection(repo, [pin_blob(repo, c["commit"], path)])[0]
        wire = bounded_payload(path, after, x)
        record()
        d.update(status="consumer_apply_pending_never_retry", consumer_apply_actor=x["actor"])
        return view | dict(candidate=c, apply_policy_id=sha(x)), (old, after, wire)

    need(kind == "settle" and d["status"] == "consumer_awaiting_independent_settlement"
         and exact(x, common + " commit tree validation_id")
         and x["schema"] == "cpc.consumer-accept-fixed-validation-only.v1"
         and x["validation_id"] == sha(d["consumer_validation"])
         and x["actor"] not in (w["worker"], d["sender"], d["apply_host_approver"],
                                d["consumer_scope_actor"], d["consumer_apply_actor"]),
         "independent exact settlement required")
    hashes = d["consumer_hashes"]
    target = root / "consumer_projection"
    blobs = [pin_blob(repo, c["commit"], p) for p in sorted(hashes)]
    for b in blobs:
        mode = (target / b["path"]).lstat().st_mode
        need(stat.S_ISREG(mode) and bool(mode & stat.S_IXUSR) == (b["mode"] == "100755"),
             "final projection file type or mode drifted")
    final = make_projection(repo, blobs)
    need(gitstr(repo, "rev-parse", c["commit"] + "^{tree}") == c["tree"]
         and {b["path"]: digest(base64.b64decode(b["content_b64"], validate=True)) for b in final} == hashes
         and expected_files(target, hashes),
         "final projection drifted from exact candidate tree")
    record()
    d.update(status="disposable_projection_settled", final_projection=dict(
        candidate_commit=c["commit"], candidate_tree=c["tree"], approved_paths=sorted(hashes),
        projection_digest=sha(hashes), independent_receipt=sha(x), whole_repository_verified=False))
    return result(d)


def result(d):
    return dict(status=d["status"], work_offer_id=d.get("consumer_work", {}).get("offer_id"),
                candidate=d.get("consumer_candidate"), final_projection=d.get("final_projection"),
                fixed_validation_id=sha(d["consumer_validation"]) if "consumer_validation" in d else None,
                graph_exported=False, approved_tests_observed=False, dispatch_started=False,
                product_authenticates_platform_identity=False, write_admitted=False)
