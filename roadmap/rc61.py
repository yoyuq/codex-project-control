"""Offline qualification gate for host-attested live, overnight campaigns."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

CN = ZoneInfo("Asia/Shanghai")
ARTIFACTS = {"code", "plan", "accept", "proofs"}


def digest(phase):
    return hashlib.sha256(json.dumps(phase, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def value(x):
    return isinstance(x, str) and bool(x.strip()) and x == x.strip()


def ids(xs):
    return isinstance(xs, list) and bool(xs) and all(map(value, xs)) and len(xs) == len(set(xs))


def instant(s):
    d = datetime.fromisoformat(s)
    need(d.utcoffset() is not None, "time must have an explicit UTC offset")
    return d.astimezone(timezone.utc)


def check_artifacts(root, entries):
    need(isinstance(entries, dict) and set(entries) == ARTIFACTS, "required artifacts missing")
    paths = set()
    for key, desc in entries.items():
        name = Path(desc["path"])
        need(not name.is_absolute() and ".." not in name.parts, "invalid artifact path")
        p = (root / name).resolve(strict=True)
        need(p.is_file() and p.is_relative_to(root) and p not in paths, "invalid or repeated artifact")
        paths.add(p)
        with p.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        need(actual == desc["sha256"], f"artifact hash drift: {key}")


def validate(campaign, artifact_root, overnight_hours, *, now=None, simulate_clock=False):
    """Validate integrity/eligibility, not the identity of the attesting host."""
    root = Path(artifact_root).resolve(strict=True)
    need(type(overnight_hours) in (int, float) and math.isfinite(overnight_hours)
         and 0 < overnight_hours <= 168, "invalid overnight hours")
    now = datetime.now(timezone.utc) if now is None else now
    need(now.utcoffset() is not None, "now must be timezone-aware")
    need(campaign.get("timezone") == "Asia/Shanghai", "campaign must use Asia/Shanghai")
    phases = campaign["phases"]
    need(isinstance(phases, list) and len(phases) >= 2, "need at least two closed phases")
    phase_ids, people, submissions, plans, requirements = set(), set(), set(), set(), set()
    prev = prev_seal = prev_close = None
    actual_overnight = True
    virtual_transitions = []
    virtual_offset = timedelta()
    for phase in phases:
        need(phase.get("status") == "closed" and phase.get("mode") == "live",
             "only closed live phases qualify; simulated evidence excluded")
        need(value(phase["id"]) and phase["id"] not in phase_ids, "invalid or reused phase ID")
        phase_ids.add(phase["id"])
        need(isinstance(phase["version"], str) and
             re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", phase["version"]), "invalid code version")
        lead, workers, receipts = phase["lead_id"], phase["worker_ids"], phase["submission_ids"]
        need(value(lead) and ids(workers) and lead not in workers and not people.intersection([lead,*workers]),
             "lead and workers must be fresh, distinct identities")
        people.update([lead,*workers])
        need(ids(receipts) and len(receipts) >= len(workers) and not submissions.intersection(receipts),
             "missing or repeated submissions")
        submissions.update(receipts)
        seal, close = instant(phase["sealed_at"]), instant(phase["closed_at"])
        need(seal < close <= now, "invalid or future phase time")
        a = phase["artifacts"]
        check_artifacts(root, a)
        plan_hash = a["plan"]["sha256"]
        need(plan_hash not in plans, "plan hash reused")
        plans.add(plan_hash)
        if prev is None:
            need(phase.get("parent") is None and phase.get("requirement") is None,
                 "genesis cannot have a parent or later requirement")
        else:
            need(phase.get("parent") == {k:prev[k] for k in ("id","version","submission_ids")} |
                 {"digest":digest(prev)}, "missing/wrong parent digest, version, or submissions")
            need(prev_close < seal, "phases overlap")
            crossed_date = seal.astimezone(CN).date() > prev_seal.astimezone(CN).date()
            sufficient_gap = seal - prev_close >= timedelta(hours=overnight_hours)
            actual_overnight &= crossed_date and sufficient_gap
            if simulate_clock:
                virtual_prev_close = prev_close + virtual_offset
                next_date = (prev_seal + virtual_offset).astimezone(CN).date() + timedelta(days=1)
                next_midnight = datetime.combine(next_date, datetime.min.time(), tzinfo=CN)
                virtual_seal = max(seal + virtual_offset, next_midnight.astimezone(timezone.utc),
                                   virtual_prev_close + timedelta(hours=overnight_hours))
                virtual_offset = virtual_seal - seal
                virtual_transitions.append(dict(from_phase=prev["id"], to_phase=phase["id"],
                    actual_gap_hours=(seal-prev_close).total_seconds()/3600,
                    virtual_gap_hours=(virtual_seal-virtual_prev_close).total_seconds()/3600,
                    virtual_seal=virtual_seal.astimezone(CN).isoformat()))
            else:
                need(crossed_date, "phase seals must cross a Shanghai date boundary")
                need(sufficient_gap, "overnight gap too short")
            r = phase.get("requirement")
            need(isinstance(r, dict) and r.get("status") == "approved" and
                 all(value(r.get(k)) for k in ("id","approved_by","description")), "requirement not approved")
            need(r["id"] not in requirements, "requirement reused")
            requirements.add(r["id"])
            need(prev_close < instant(r["observed_at"]) <= instant(r["approved_at"]) < seal,
                 "new requirement must follow the prior close and be approved before the next seal")
        prev, prev_seal, prev_close = phase, seal, close
    return {"eligible":True, "phase_count":len(phases), "last_digest":digest(prev),
            "overnight_hours":overnight_hours, "evidence":"host-attested live; artifacts verified",
            "clock_mode":"simulated" if simulate_clock else "actual",
            "actual_live_overnight":actual_overnight,
            "virtual_transitions":virtual_transitions}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("campaign", type=Path)
    p.add_argument("--overnight-hours", required=True, type=float)
    p.add_argument("--simulate-clock", action="store_true", help="simulate overnight timing only; not live overnight qualification")
    args = p.parse_args()
    try:
        result = validate(json.loads(args.campaign.read_text(encoding="utf-8")),
                          args.campaign.resolve().parent, args.overnight_hours,
                          simulate_clock=args.simulate_clock)
    except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError) as exc:
        print(json.dumps({"eligible":False, "reason":str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
