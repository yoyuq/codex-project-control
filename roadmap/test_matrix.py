"""Fail-closed acceptance of an explicitly pinned test inventory and execution receipts.

Only trusted runner hosts and operators may provide receipts and pins. Hashes
bind artifacts; they neither authenticate the host nor sandbox test programs.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from collections import Counter

REV = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
HASH = re.compile(r"[a-f0-9]{64}\Z")
RUN = re.compile(r"[a-f0-9]{32}\Z")
ROLES = ("baseline", "candidate")


def need(ok, message):
    if not ok:
        raise ValueError(message)


def unique_keys(pairs):
    obj = {}
    for k, v in pairs:
        need(k not in obj, f"duplicate JSON key: {k}")
        obj[k] = v
    return obj


def read_pinned(filename, pins):
    need(isinstance(filename, str) and Path(filename).is_absolute(), "absolute evidence path required")
    need(isinstance(pins, dict), "evidence pin map missing")
    pin = pins.get(filename)
    need(isinstance(pin, str) and HASH.fullmatch(pin), f"evidence file is not pinned: {filename}")
    raw = Path(filename).read_bytes()
    need(hashlib.sha256(raw).hexdigest() == pin, f"evidence hash mismatch: {filename}")
    obj = json.loads(raw, object_pairs_hook=unique_keys)
    need(isinstance(obj, dict), "evidence must be a JSON object")
    return obj


def text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def full_revision(value):
    return isinstance(value, str) and REV.fullmatch(value)


def lane_counts(receipt, required, passing=True):
    rows = receipt.get("tests")
    need(isinstance(rows, list), "receipt has no case records")
    ids = set()
    counts = Counter()
    for row in rows:
        need(isinstance(row, dict) and text(row.get("id")) and text(row.get("outcome")),
             "invalid case record")
        case = row["id"]
        need(case not in ids, f"duplicate case: {case}")
        ids.add(case)
        counts[row["outcome"]] += 1
    if ids != required:
        raise ValueError(
            f"case inventory drift: {len(required-ids)} missing, {len(ids-required)} unexpected; "
            f"first missing={min(required-ids, default='-')}, first unexpected={min(ids-required, default='-')}"
        )
    observed = receipt.get("reported_tests")
    need(type(observed) is int and observed == len(ids), "runner count does not match case records")
    need(type(receipt.get("exit_code")) is int, "runner exit code is missing")
    if not passing:
        need(receipt["exit_code"] != 0 or counts != {"passed": len(ids)},
             "prior attempt has no failure to review")
        return dict(counts)
    need(receipt["exit_code"] == 0, f"nonzero runner exit; outcomes={dict(counts)}")
    if counts != {"passed": len(ids)}:
        sample = next(row for row in rows if row["outcome"] != "passed")
        raise ValueError(f"non-passing case: {sample['id']} ({sample['outcome']}); outcomes={dict(counts)}")
    return len(ids)


def evaluate(config, pins, candidate_revision):
    need(isinstance(config, dict) and {"inventory", "receipts"} <= set(config)
         and set(config) <= {"inventory", "receipts", "retry_review"}, "invalid test_matrix config")
    inventory = read_pinned(config["inventory"], pins)
    expected_rev = inventory.get("baseline_revision")
    need(type(inventory.get("version")) is int and inventory["version"] == 1
         and text(inventory.get("suite")) and full_revision(expected_rev), "invalid inventory header")
    need(full_revision(candidate_revision), "candidate revision required")
    lanes = inventory.get("lanes")
    need(isinstance(lanes, dict) and lanes and all(text(lane) for lane in lanes), "required lanes missing")
    supplied = config["receipts"]
    need(isinstance(supplied, dict) and set(supplied) == set(ROLES), "both revision roles required")
    need(all(isinstance(supplied[r], dict) and set(supplied[r]) == set(lanes) for r in ROLES),
         "required receipt lanes missing or extra")
    ids = set()
    proof = {}
    for role, revision in (("baseline", expected_rev), ("candidate", candidate_revision)):
        proof[role] = {}
        for lane, spec in sorted(lanes.items()):
            need(isinstance(spec, dict) and set(spec) == {"runtime", "cases"}, f"{lane}: invalid specification")
            cases = spec["cases"]
            need(isinstance(cases, list) and cases and all(text(case) for case in cases)
                 and len(cases) == len(set(cases)), f"{lane}: empty, invalid or duplicate expected IDs")
            runtime = spec["runtime"]
            need(isinstance(runtime, dict) and runtime, f"{lane}: explicit runtime required")
            file = supplied[role][lane]
            receipt = read_pinned(file, pins)
            prefix = f"{role}/{lane}"
            need(type(receipt.get("version")) is int and receipt["version"] == 1 and
                 (receipt.get("suite"), receipt.get("lane"), receipt.get("revision"))
                 == (inventory["suite"], lane, revision), f"{prefix}: wrong suite, lane or revision")
            need(receipt.get("runtime") == runtime, f"{prefix}: runtime differs from sealed inventory")
            run_id = receipt.get("run_id")
            need(isinstance(run_id, str) and RUN.fullmatch(run_id) and run_id not in ids,
                 f"{prefix}: invalid or reused run ID")
            ids.add(run_id)
            for key in ("stdout_sha256", "stderr_sha256"):
                h = receipt.get(key)
                need(isinstance(h, str) and HASH.fullmatch(h), f"{prefix}: missing output digest")
            try:
                total = lane_counts(receipt, set(cases))
            except ValueError as e:
                raise ValueError(f"{prefix}: {e}") from e
            proof[role][lane] = {"passed": total, "run_id": run_id, "receipt_sha256": pins[file]}
    reviews = config.get("retry_review", [])
    need(isinstance(reviews, list), "retry review must be a list")
    audit = []
    for review in reviews:
        need(isinstance(review, dict)
             and set(review) == {"role", "lane", "receipt", "replacement_run_id", "rationale"}
             and text(review.get("rationale")), "earlier failed attempt needs explicit retry rationale")
        role, lane = review["role"], review["lane"]
        need(role in ROLES and lane in lanes, "retry role or lane unknown")
        replacement = proof[role][lane]["run_id"]
        need(review["replacement_run_id"] == replacement, "retry replacement does not match accepted run")
        file = review["receipt"]
        previous = read_pinned(file, pins)
        rev = expected_rev if role == "baseline" else candidate_revision
        need(type(previous.get("version")) is int and previous["version"] == 1
             and (previous.get("suite"), previous.get("lane"), previous.get("revision"))
             == (inventory["suite"], lane, rev), "prior attempt scope differs from replacement")
        need(previous.get("runtime") == lanes[lane]["runtime"], "prior attempt runtime differs from replacement")
        uid = previous.get("run_id")
        need(isinstance(uid, str) and RUN.fullmatch(uid) and uid not in ids, "prior attempt ID missing or reused")
        ids.add(uid)
        outcomes = lane_counts(previous, set(lanes[lane]["cases"]), passing=False)
        audit.append({"role": role, "lane": lane, "prior_run_id": uid,
                      "prior_receipt_sha256": pins[file], "prior_exit_code": previous["exit_code"],
                      "outcomes": outcomes, "replacement_run_id": replacement,
                      "rationale": review["rationale"]})
    return {"version": 1, "suite": inventory["suite"], "status": "pass",
            "baseline_revision": expected_rev, "candidate_revision": candidate_revision,
            "inventory_sha256": pins[config["inventory"]], "lanes": proof,
            "reviewed_retries": audit}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", type=Path, help="RC61 release plan with pinned test_matrix")
    args = p.parse_args()
    try:
        plan = json.loads(args.plan.read_bytes(), object_pairs_hook=unique_keys)
        print(json.dumps(evaluate(plan["test_matrix"], plan["gate_files"], plan["provider"]["commit"]),
                         sort_keys=True))
    except (OSError, TypeError, KeyError, ValueError) as e:
        print(f"matrix refused: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
