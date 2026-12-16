"""Check date-independent, host-attested RC61 engineering evidence.

Checks the manifest and referenced bytes. Does not authenticate the host,
replay commands, or establish that assertions in host records are true.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

from .rc61 import check_artifacts, digest, ids, instant, need, value


def oid(s):
    return isinstance(s, str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", s)


def read_evidence(root, descriptor, used):
    name = Path(descriptor["path"])
    need(not name.is_absolute() and ".." not in name.parts, "invalid evidence path")
    path = (root / name).resolve(strict=True)
    need(path.is_file() and path.is_relative_to(root) and path not in used,
         "invalid or repeated evidence path")
    used.add(path)
    data = path.read_bytes()
    need(hashlib.sha256(data).hexdigest() == descriptor["sha256"], "evidence hash drift")
    return json.loads(data)


def validate(campaign, artifact_root, *, now=None):
    root = Path(artifact_root).resolve(strict=True)
    now = datetime.now(timezone.utc) if now is None else now
    need(now.utcoffset() is not None, "now must be timezone-aware")
    phases = campaign["phases"]
    need(isinstance(phases, list) and len(phases) >= 3, "need three accepted phases")
    phase_ids, people, receipts, plans, requirements, rounds = (set() for _ in range(6))
    modules, links, used = set(), set(), set()
    prev = None
    for phase in phases:
        need(phase.get("status") == "closed" and phase.get("mode") == "live",
             "only closed live phases qualify")
        eng = phase["engineering"]
        need(eng.get("status") == "accepted", "phase not accepted")
        pid, version = phase["id"], phase["version"]
        need(value(pid) and pid not in phase_ids and oid(version), "invalid phase ID or version")
        phase_ids.add(pid)
        lead, workers, submissions = phase["lead_id"], phase["worker_ids"], phase["submission_ids"]
        need(value(lead) and ids(workers) and lead not in workers and not people.intersection([lead, *workers]),
             "lead and workers must be fresh and distinct")
        people.update([lead, *workers])
        need(ids(submissions) and len(submissions) >= len(workers) and not receipts.intersection(submissions),
             "missing or repeated submissions")
        receipts.update(submissions)
        seal, close = instant(phase["sealed_at"]), instant(phase["closed_at"])
        need(seal < close <= now, "invalid or future phase time")
        artifacts = phase["artifacts"]
        check_artifacts(root, artifacts)
        plan = artifacts["plan"]["sha256"]
        need(plan not in plans, "plan hash reused")
        plans.add(plan)
        for descriptor in artifacts.values():
            path = (root / descriptor["path"]).resolve()
            need(path not in used, "reused phase artifact")
            used.add(path)
        if prev is None:
            need(phase.get("parent") is None and phase.get("requirement") is None
                 and eng.get("change_artifact") is None and eng.get("prior_artifacts") is None,
                 "genesis cannot have prior evidence")
        else:
            parent_digest = digest(prev)
            need(phase.get("parent") == {k: prev[k] for k in ("id", "version", "submission_ids")}
                 | {"digest": parent_digest}, "wrong parent digest, version or submissions")
            need(eng.get("prior_artifacts") == {k: prev["artifacts"][k]["sha256"] for k in ("plan", "proofs")},
                 "missing or wrong prior plan/proofs")
            r = phase["requirement"]
            need(r.get("status") == "approved" and all(value(r.get(k)) for k in ("id", "approved_by", "description"))
                 and r["id"] not in requirements, "invalid, reused or unapproved requirement")
            requirements.add(r["id"])
            need(instant(prev["closed_at"]) < instant(r["observed_at"]) <= instant(r["approved_at"]) < seal,
                 "requirement must be observed after prior close and approved before next seal")
            evidence = read_evidence(root, eng["change_artifact"], used)
            need(all(evidence.get(k) == v for k, v in {"requirement_id": r["id"],
                 "parent_digest": parent_digest, "observed_at": r["observed_at"],
                 "approved_at": r["approved_at"]}.items())
                 and value(evidence.get("host_attestation")) and value(evidence.get("observation")),
                 "change evidence does not match approved requirement")
        phase_rounds = eng["rounds"]
        need(isinstance(phase_rounds, list) and phase_rounds, "phase needs accepted rounds")
        for row in phase_rounds:
            need(row.get("status") == "accepted" and value(row.get("id")) and row["id"] not in rounds
                 and row.get("submission_id") in submissions and ids(row.get("modules")),
                 "invalid, repeated or incomplete round")
            rounds.add(row["id"])
            modules.update(row["modules"])
        deps = eng["dependencies"]
        need(isinstance(deps, list), "dependencies must be a list")
        for link in deps:
            a, b = link["from"], link["to"]
            need(value(a) and value(b) and a != b, "not a cross-module dependency")
            links.add((a, b))
        prev = phase
    need(len(rounds) >= 8 and len(modules) >= 6, "need eight accepted rounds and six affected modules")
    need(len({frozenset(link) for link in links}) >= 2 and all(set(link) <= modules for link in links),
         "need two distinct links among affected modules")

    extra = campaign["engineering"]
    controls = read_evidence(root, extra["controls"], used)
    commands = set()
    for name in ("suite", "baseline"):
        run = controls[name]
        need(type(run.get("exit_code")) is int and run["exit_code"] == 0 and value(run.get("command"))
             and run.get("version") == prev["version"],
             f"{name} not verified on final version")
        commands.add(run["command"])
    need(len(commands) == 2, "suite and baseline must be distinct controls")
    recovery = read_evidence(root, extra["recovery"], used)
    before, after, retry = (recovery.get(k) for k in ("ref_before", "ref_after", "retry_ref"))
    need(recovery.get("signal") == "SIGKILL" and recovery.get("mode") == "live"
         and recovery.get("interrupted") is True and recovery.get("killed_exit_code") in (-9, 137)
         and value(recovery.get("delivery_id")) and value(recovery.get("host_attestation"))
         and all(map(oid, (before, after, retry))) and before != after and after == retry
         and type(recovery.get("ref_update_count")) is int and recovery["ref_update_count"] == 1
         and value(recovery.get("unrelated_before"))
         and recovery["unrelated_before"] == recovery.get("unrelated_after"),
         "missing live SIGKILL/retry, exactly-once ref, or state preservation evidence")
    return {"eligible": True, "phase_count": len(phases), "round_count": len(rounds),
            "module_count": len(modules), "dependency_count": len({frozenset(x) for x in links}),
            "last_digest": digest(prev), "evidence": "host-attested; referenced bytes verified"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("campaign", type=Path)
    args = p.parse_args()
    try:
        result = validate(json.loads(args.campaign.read_text(encoding="utf-8")),
                          args.campaign.resolve().parent)
    except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError) as exc:
        print(json.dumps({"eligible": False, "reason": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
