import hashlib
import json
from datetime import datetime, timezone

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from roadmap.rc61 import digest
from roadmap.rc61_engineering import validate

NOW = datetime(2026, 12, 22, 17, tzinfo=timezone.utc)


def artifact(root, name, content):
    data = json.dumps(content).encode()
    (root / name).write_bytes(data)
    return {"path": name, "sha256": hashlib.sha256(data).hexdigest()}


def campaign(root):
    phases = []
    for i in range(3):
        version = str(i) * 40
        p = dict(id=str(i), version=version, status="closed", mode="live", lead_id=f"l{i}",
                 worker_ids=[f"w{i}"], submission_ids=[f"s{i}"],
                 sealed_at=f"2026-12-22T08:0{i * 3}:00+08:00",
                 closed_at=f"2026-12-22T08:0{i * 3 + 1}:00+08:00")
        p["artifacts"] = {k: artifact(root, f"{k}{i}.json", [k, i])
                          for k in ("code", "plan", "proofs", "accept")}
        p["engineering"] = {"status": "accepted", "rounds": [
            {"id": f"r{i}-{j}", "status": "accepted", "submission_id": f"s{i}", "modules": [f"m{i}", f"n{j}"]}
            for j in range(3)], "dependencies": [{"from": f"m{i}", "to": "n0"}]}
        if phases:
            prev = phases[-1]
            d = digest(prev)
            p["parent"] = {k: prev[k] for k in ("id", "version", "submission_ids")} | {"digest": d}
            ts = f"2026-12-22T08:0{i * 3 - 1}:00+08:00"
            p["requirement"] = dict(status="approved", id=f"q{i}", approved_by="host",
                                    description=f"Observed change {i}", observed_at=ts, approved_at=ts)
            p["engineering"]["prior_artifacts"] = {k: prev["artifacts"][k]["sha256"] for k in ("plan", "proofs")}
            p["engineering"]["change_artifact"] = artifact(root, f"change{i}.json",
                 dict(requirement_id=f"q{i}", parent_digest=d, observed_at=ts, approved_at=ts,
                      host_attestation="fixture", observation=f"change {i}"))
        phases.append(p)
    controls = artifact(root, "controls.json", {k: dict(command=k, version=version, exit_code=0)
                        for k in ("suite", "baseline")})
    recovery = artifact(root, "recovery.json", dict(signal="SIGKILL", mode="live", interrupted=True,
                        delivery_id="d1", killed_exit_code=-9, host_attestation="fixture",
                        ref_before="a"*40, ref_after="b"*40, retry_ref="b"*40, ref_update_count=1,
                        unrelated_before="unchanged", unrelated_after="unchanged"))
    return {"phases": phases, "engineering": {"controls": controls, "recovery": recovery}}


class EngineeringGate(unittest.TestCase):
    def test_same_day_minutes_apart_qualifies(self):
        with TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            result = validate(campaign(tmp_path), tmp_path, now=NOW)
            assert result["eligible"] and result["round_count"] == 9
            assert not any("clock" in key or "overnight" in key for key in result)

    def test_rejects_insufficient_engineering_evidence(self):
        for case, reason in [
            ("few_phases", "three accepted"), ("few_rounds", "eight accepted"),
            ("few_modules", "six affected"), ("reverse_links", "two distinct links"),
            ("open", "closed live"), ("round_pending", "incomplete round"),
            ("prior", "prior plan"), ("parent", "wrong parent"), ("change_time", "observed after"),
            ("change_hash", "hash drift"), ("control", "baseline not verified"),
            ("simulated", "SIGKILL"), ("double_ref", "exactly-once"), ("unrelated", "state preservation"),
        ]:
            with self.subTest(case=case), TemporaryDirectory() as folder:
                self.reject_case(Path(folder), case, reason)

    def reject_case(self, tmp_path, case, reason):
        c = campaign(tmp_path)
        p = c["phases"][-1]
        e = p["engineering"]
        if case == "few_phases":
            c["phases"].pop()
        elif case == "few_rounds":
            del e["rounds"][:2]
        elif case == "few_modules":
            for row in e["rounds"]:
                row["modules"] = ["m1"]
        elif case == "reverse_links":
            # Change all three to the same dependency in alternating directions;
            # update the chain and corresponding host evidence.
            for i, phase in enumerate(c["phases"]):
                phase["engineering"]["dependencies"] = [
                    {"from": "n0", "to": "m0"} if i % 2 else {"from": "m0", "to": "n0"}]
                if i:
                    d = digest(c["phases"][i-1])
                    phase["parent"]["digest"] = d
                    path = phase["engineering"]["change_artifact"]["path"]
                    ev = json.loads((tmp_path / path).read_text())
                    ev["parent_digest"] = d
                    phase["engineering"]["change_artifact"] = artifact(tmp_path, path, ev)
        elif case == "open":
            p["status"] = "pending"
        elif case == "round_pending":
            e["rounds"][0]["status"] = "pending"
        elif case == "prior":
            e["prior_artifacts"]["proofs"] = "invalid"
        elif case == "parent":
            p["parent"]["version"] = "f" * 40
        elif case == "change_time":
            p["requirement"]["observed_at"] = "2026-12-22T07:55:00+08:00"
        elif case == "change_hash":
            (tmp_path / e["change_artifact"]["path"]).write_text("{}")
        elif case == "control":
            run = json.loads((tmp_path / "controls.json").read_text())
            run["baseline"]["exit_code"] = False
            c["engineering"]["controls"] = artifact(tmp_path, "controls.json", run)
        else:
            run = json.loads((tmp_path / "recovery.json").read_text())
            key, val = {"simulated": ("mode", "simulated"), "double_ref": ("ref_update_count", 2),
                        "unrelated": ("unrelated_after", "changed")}[case]
            run[key] = val
            c["engineering"]["recovery"] = artifact(tmp_path, "recovery.json", run)
        with self.assertRaisesRegex(ValueError, reason):
            validate(c, tmp_path, now=NOW)
