"""Deterministic advisory routing of explicitly approved task DAGs."""
import argparse
import hashlib
import hmac
import json
from pathlib import PurePosixPath
import re

MAX_TASKS, MAX_PROFILES = 256, 32


def ident(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value):
        raise ValueError("invalid identifier")
    return value


def paths(values):
    if not isinstance(values, list) or not values:
        raise ValueError("explicit write scope required")
    out = set()
    for p in values:
        if not isinstance(p, str) or any(c in p for c in "\\:*?[]\x00"):
            raise ValueError("write scope must be a literal relative path")
        path = PurePosixPath(p)
        if any(part in ("", ".", "..") for part in p.split("/")) or path.is_absolute():
            raise ValueError("write scope must be a literal relative path")
        out.add(path.as_posix().casefold())
    return out


def list_ids(values):
    if not isinstance(values, list) or len(values) > MAX_TASKS:
        raise ValueError("invalid list of identifiers")
    return set(map(ident, values))


def integer(value, maxval=10**12):
    if type(value) is not int or not 0 <= value <= maxval:
        raise ValueError("invalid nonnegative integer")
    return value


def table(entries, limit):
    if not isinstance(entries, list) or len(entries) > limit:
        raise ValueError("invalid list size")
    out = {}
    for row in entries:
        if not isinstance(row, dict) or "id" not in row:
            raise ValueError("missing identifier")
        key = ident(row["id"])
        if key in out:
            raise ValueError("duplicate identifier")
        out[key] = row
    return out


def overlap(a, b):
    return any(x == y or x.startswith(y + "/") or y.startswith(x + "/") for x in a for y in b)


def schedule(tasks, profiles, budget, completed=(), attempts=None, max_parallel=2):
    """Route a single snapshot of ready tasks (future waves require rescheduling).

    Each wave serializes overlapping writes; it is a suggestion, not a lease.
    Cost is an integer in caller-defined units. A failed attempt increases the
    minimum profile rank by one. Only a validated host should dispatch a wave.
    """
    t, p = table(tasks, MAX_TASKS), table(profiles, MAX_PROFILES)
    budget = integer(budget)
    if not 1 <= integer(max_parallel, 2):
        raise ValueError("max_parallel must be 1 or 2")
    attempts = {} if attempts is None else attempts
    if not isinstance(attempts, dict) or set(attempts) - t.keys():
        raise ValueError("unknown attempt")
    if not isinstance(completed, (tuple, list)):
        raise ValueError("completed must be a list")
    done = list_ids(list(completed))
    if done - t.keys():
        raise ValueError("unknown completed task")
    deps, scopes, skills, ranks = {}, {}, {}, {}
    for name, row in t.items():
        deps[name] = list_ids(row.get("deps", []))
        if deps[name] - t.keys():
            raise ValueError("unknown dependency")
        scopes[name] = paths(row.get("writes"))
        skills[name] = list_ids(row.get("requires", []))
        ranks[name] = integer(row.get("rank", 0), 100) + integer(attempts.get(name, 0), 100)
        checks = row.get("checks")
        if not isinstance(checks, list) or not checks or not all(
            isinstance(item, str) and item.strip() for item in checks
        ):
            raise ValueError("explicit checks required")
        if type(row.get("approved")) is not bool:
            raise ValueError("explicit approval state required")
    remaining = set(t)
    while remaining:
        resolved = {name for name in remaining if not deps[name].intersection(remaining)}
        if not resolved:
            raise ValueError("dependency cycle")
        remaining -= resolved
    if any(t[n]["approved"] is not True or deps[n] - done for n in done):
        raise ValueError("completed tasks must have been approved with complete dependencies")
    offers = {
        name: (integer(row.get("cost")), integer(row.get("rank"), 100),
               list_ids(row.get("capabilities", [])))
        for name, row in p.items()
    }
    ready, blocked, assigned = [], {}, {}
    waves = []
    for name in sorted(t):
        if name in done:
            continue
        if not t[name]["approved"]:
            blocked[name] = "unapproved"
            continue
        if deps[name] - done:
            blocked[name] = "dependency"
            continue
        ready.append(name)
        eligible = sorted((cost, rank, key) for key, (cost, rank, caps) in offers.items()
                          if rank >= ranks[name] and skills[name] <= caps)
        if not eligible:
            blocked[name] = "no_capable_profile"
            continue
        cost, rank, key = eligible[0]
        if cost > budget:
            blocked[name] = "budget"
            continue
        budget -= cost
        assigned[name] = dict(profile=key, rank=rank, cost=cost)
        if "model" in p[key]:
            assigned[name]["model"] = p[key]["model"]
        # Only pack into the current wave, preserving lexicographic task order.
        if (not waves or len(waves[-1]) == max_parallel or
                any(overlap(scopes[name], scopes[prior]) for prior in waves[-1])):
            waves.append([])
        waves[-1].append(name)
    return dict(ready=ready, waves=waves, assigned=assigned, blocked=blocked,
                remaining_budget=budget)


def decompose(milestone, slices):
    """Draft module slices and an integration barrier; never approve a draft.

    Slices must explicitly name their write paths and acceptance checks.
    No requirements or model capability are inferred from free-form prose.
    """
    milestone = ident(milestone)
    slices = table(slices, MAX_TASKS - 1)
    if not slices or milestone in slices:
        raise ValueError("integration must have a unique id and at least one slice")
    drafts = []
    for name, row in sorted(slices.items()):
        drafts.append(dict(row, id=name, approved=False))
    drafts.append(dict(id=milestone, approved=False, deps=sorted(slices),
                       writes=["docs/integration-evidence.md"],
                       checks=["Run affected-module regression and review combined behavior."]))
    schedule(drafts, [], 0)  # validate blueprint and dependency DAG
    return drafts


DISPATCH_POLICY = "rc59-dispatch/v1"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def decompose_approved(milestone, slices):
    """Preserve operator approval of exact slices; never approve generated work."""
    by_id = table(slices, MAX_TASKS - 1)
    if any(type(row.get("approved")) is not bool for row in by_id.values()):
        raise ValueError("explicit operator approval state required")
    drafts = decompose(milestone, slices)
    for row in drafts[:-1]:
        row["approved"] = by_id[row["id"]]["approved"]
    return drafts


def issue_dispatch(tasks, profiles, budget, *, job, host_profile, host_model,
                   completed=(), attempts=None, max_parallel=2, revision="initial"):
    """Issue one advisory dispatch from the first wave of an approved snapshot.

    The host supplies a new revision when the same snapshot is reissued. Only
    an authenticated host should supply approvals, verified completions or a
    current packet; the digest binds state but is not an authorization token.
    """
    job, host_profile = map(ident, (job, host_profile))
    if not isinstance(host_model, str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,128}", host_model):
        raise ValueError("invalid host model ID")
    revision = ident(revision)
    report = schedule(tasks, profiles, budget, completed, attempts, max_parallel)
    snapshot = dict(tasks=sorted(tasks, key=lambda r: r["id"]),
                    profiles=sorted(profiles, key=lambda r: r["id"]),
                    budget=budget, completed=sorted(set(completed)),
                    attempts={} if attempts is None else attempts,
                    max_parallel=max_parallel)
    if not report["waves"] or job not in report["waves"][0]:
        raise ValueError("job is not dispatchable in the current wave")
    selected = report["assigned"][job]
    profile = table(profiles, MAX_PROFILES).get(host_profile, {})
    if host_profile != selected["profile"] or profile.get("model") != host_model:
        raise ValueError("host-selected profile or model mismatch")
    packet = dict(policy=DISPATCH_POLICY, revision=revision,
                  snapshot_sha256=digest(snapshot), job=job,
                  host_profile=host_profile, host_model=host_model,
                  estimated_cost_units=selected["cost"], available_budget_units=budget,
                  planned_budget_remaining_units=report["remaining_budget"])
    return dict(packet, dispatch_id=digest(packet))


def validate_receipt(packet, receipt, *, current_packet):
    """Bind an outcome to the active dispatch, not to an arbitrary job/model."""
    fields = ("dispatch_id", "job", "host_profile", "host_model")
    body = {k: v for k, v in packet.items() if k != "dispatch_id"}
    if (packet.get("policy") != DISPATCH_POLICY or
            packet != current_packet or not isinstance(packet.get("dispatch_id"), str)
            or not hmac.compare_digest(packet["dispatch_id"], digest(body))):
        raise ValueError("stale, foreign or altered dispatch packet")
    if not isinstance(receipt, dict) or any(receipt.get(k) != packet[k] for k in fields):
        raise ValueError("foreign receipt")
    if receipt.get("status") not in ("pass", "fail"):
        raise ValueError("receipt lacks explicit outcome")
    evidence = receipt.get("evidence")
    if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 4096:
        raise ValueError("receipt lacks valid evidence")
    return {**{k: packet[k] for k in fields}, "status": receipt["status"],
            "evidence": evidence, "accepted": receipt["status"] == "pass"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=argparse.FileType("r", encoding="utf-8"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--decompose", action="store_true", help="draft unapproved slices")
    mode.add_argument("--decompose-approved", action="store_true")
    mode.add_argument("--dispatch", action="store_true")
    args = parser.parse_args()
    try:
        action = (issue_dispatch if args.dispatch else decompose_approved if args.decompose_approved
                  else decompose if args.decompose else schedule)
        report = action(**json.load(args.input))
    except (TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
