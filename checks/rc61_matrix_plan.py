"""Add an operator-selected, already reviewed receipt set to an RC61 plan."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

from roadmap.test_matrix import ROLES, evaluate, unique_keys


def pin(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base_plan", type=Path)
    p.add_argument("inventory", type=Path)
    p.add_argument("receipts_dir", type=Path)
    p.add_argument("--inventory-sha256", required=True, help="expected SHA from an independent seal")
    p.add_argument("--retry-review", type=Path, help="operator-reviewed prior failure links")
    args = p.parse_args()
    try:
        source = args.inventory.resolve(strict=True)
        if pin(source) != args.inventory_sha256:
            p.error("inventory does not match the independent seal")
        loaded = json.loads(source.read_bytes(), object_pairs_hook=unique_keys)
        plan = json.loads(args.base_plan.read_bytes(), object_pairs_hook=unique_keys)
        if "test_matrix" in plan:
            p.error("base plan must not already declare test_matrix")
        # Names are operator-reviewed inputs, not taken from the receipt payloads.
        paths = {role: {lane: str((args.receipts_dir / f"{role}-{lane}.json").resolve(strict=True))
                        for lane in loaded["lanes"]} for role in ROLES}
        pins = dict(plan.get("gate_files", {}))
        pins[str(source)] = args.inventory_sha256
        for value in paths.values():
            for name in value.values():
                pins[name] = pin(Path(name))
        config = {"inventory": str(source), "receipts": paths}
        if args.retry_review is not None:
            rows = json.loads(args.retry_review.read_bytes(), object_pairs_hook=unique_keys)
            if not isinstance(rows, list):
                p.error("retry review file must contain a list")
            for row in rows:
                path = Path(row["receipt"]).resolve(strict=True)
                row["receipt"] = str(path)
                pins[str(path)] = pin(path)
            config["retry_review"] = rows
        plan.update(test_matrix=config, gate_files=pins)
        evaluate(plan["test_matrix"], pins, plan["provider"]["commit"])
        print(json.dumps(plan, sort_keys=True, indent=2))
    except (OSError, TypeError, KeyError, ValueError) as e:
        print(f"could not prepare matrix plan: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
