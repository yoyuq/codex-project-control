"""Produce an operator review packet from RC56–59, without authorizing or dispatching."""
import argparse
import json
from pathlib import Path

from .rc56 import sync
from .rc57 import assess
from .rc58 import Ledger
from .rc59 import schedule


def review(root, request, previous=None, ledger=None):
    """A read-only review step; never mutates plans, dispatches models, or updates refs."""
    if not isinstance(request, dict):
        raise ValueError("request must be an object")
    if previous is not None and previous.get("root") != str(Path(root).resolve(strict=True)):
        raise ValueError("snapshot belongs to a different checkout")
    snapshot = sync(root, previous)
    covered = request.get("covered")
    if covered is not None and (not isinstance(covered, list) or not all(isinstance(x, str) for x in covered)):
        raise ValueError("covered must list dotted module names")
    impact = assess(previous, snapshot, covered, root=snapshot["root"]) if previous is not None else None
    policy = request.get("dispatch")
    routing = schedule(**policy) if policy is not None else None
    constraints = []
    if ledger is not None:
        project = request.get("project")
        if not isinstance(project, str) or not project:
            raise ValueError("project required for the approved project memory")
        constraints = ledger.active(project)
        if request.get("module") is not None:
            constraints += ledger.active(project, module=request["module"])
    reasons = ["operator approval and engineering acceptance are required"]
    if impact and impact["uncovered"]:
        reasons.append("declared coverage misses statically identified downstream modules")
    if snapshot["unknowns"]:
        reasons.append("some dependencies are outside the static model")
    if routing and routing["blocked"]:
        reasons.append("one or more tasks are currently blocked by policy")
    return {"mode": "review-only", "reasons": reasons,
            "architecture": {"module_count": len(snapshot["graph"]), "delta": snapshot["delta"],
                             "unknown_file_count": len(snapshot["unknowns"])},
            "impact": impact, "active_constraints": constraints, "routing": routing}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("request", type=Path)
    cli.add_argument("--previous", type=Path)
    cli.add_argument("--ledger", type=Path, help="Existing project ledger, not a private user profile")
    args = cli.parse_args()
    if args.ledger and not args.ledger.is_file():
        cli.error("--ledger must refer to an existing project ledger")
    print(json.dumps(review(args.root, json.loads(args.request.read_text(encoding="utf-8")),
                            json.loads(args.previous.read_text(encoding="utf-8")) if args.previous else None,
                            Ledger(args.ledger, read_only=True) if args.ledger else None),
                     ensure_ascii=True, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
