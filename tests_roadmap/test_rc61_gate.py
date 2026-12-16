"""Gate parser tests use synthetic records, not live qualification evidence."""
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from roadmap.rc61 import digest, validate


class Gate(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        a = self.phase("a", "2025-01-01T09:00:00+08:00", "2025-01-01T10:00:00+08:00")
        b = self.phase("b", "2025-01-02T09:00:00+08:00", "2025-01-02T10:00:00+08:00")
        b["parent"] = {k:a[k] for k in ("id", "version", "submission_ids")} | {"digest":digest(a)}
        b["requirement"] = dict(id="new", observed_at="2025-01-02T08:00:00+08:00",
                                approved_at="2025-01-02T08:30:00+08:00",
                                approved_by="owner", status="approved", description="synthetic")
        self.manifest = dict(timezone="Asia/Shanghai", phases=[a,b])
        self.a, self.b = a,b

    def phase(self, name, seal, close):
        artifacts = {}
        for k in ("code", "plan", "accept", "proofs"):
            path = self.root / f"{name}-{k}"
            path.write_text(path.name)
            artifacts[k] = dict(path=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        return dict(id=name, status="closed", mode="live", version=name*40, lead_id=f"{name}-lead",
                    worker_ids=[f"{name}-worker"], submission_ids=[f"{name}-sub"],
                    sealed_at=seal, closed_at=close, artifacts=artifacts, parent=None, requirement=None)

    def verify(self, hours=8, **kwargs):
        return validate(self.manifest, self.root, hours,
                        now=datetime(2025, 1, 3, tzinfo=timezone.utc), **kwargs)

    def test_live_happy_cli(self):
        self.assertTrue(self.verify()["eligible"])
        p = self.root / "campaign.json"
        p.write_text(json.dumps(self.manifest))
        run = subprocess.run([sys.executable,"-B","-m","roadmap.rc61",str(p),"--overnight-hours","8"],
                             capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(run.stdout)["phase_count"],2)

    def test_simulated_clock_is_not_live_overnight(self):
        self.b.update(sealed_at="2025-01-01T14:00:00+08:00", closed_at="2025-01-01T15:00:00+08:00")
        r = self.b["requirement"]
        r.update(observed_at="2025-01-01T11:00:00+08:00", approved_at="2025-01-01T12:00:00+08:00")
        before = json.dumps(self.manifest)
        with self.assertRaisesRegex(ValueError, "Shanghai date"):
            self.verify(12)
        result = self.verify(12, simulate_clock=True)
        self.assertTrue(result["eligible"])
        self.assertEqual(result["clock_mode"], "simulated")
        self.assertIs(result["actual_live_overnight"], False)
        self.assertGreaterEqual(result["virtual_transitions"][0]["virtual_gap_hours"], 12)
        self.assertEqual(json.dumps(self.manifest), before)
        r["approved_at"] = self.b["sealed_at"]
        with self.assertRaisesRegex(ValueError, "next seal"):
            self.verify(12, simulate_clock=True)
        r["approved_at"] = "2025-01-01T12:00:00+08:00"
        (self.root/"a-plan").write_text("drift")
        with self.assertRaisesRegex(ValueError, "hash drift"):
            self.verify(12, simulate_clock=True)

    def test_prior_artifact_drift(self):
        (self.root/"a-accept").write_text("changed")
        with self.assertRaisesRegex(ValueError,"hash drift"):
            self.verify()

    def test_refusals(self):
        cases = [
            ("mode", "simulated", "simulated evidence"),
            ("lead_id", self.a["lead_id"], "fresh"),
            ("submission_ids", self.a["submission_ids"], "repeated"),
            ("parent", None, "parent digest"),
            ("parent", dict(self.b["parent"], version="c"*40), "parent digest"),
            ("parent", dict(self.b["parent"], submission_ids=["forged"]), "parent digest"),
            ("sealed_at", "2025-01-01T23:00:00+08:00", "Shanghai date"),
            ("closed_at", "2025-01-04T09:00:00+08:00", "future"),
            ("requirement", dict(self.b["requirement"], status="draft"), "not approved"),
            ("requirement", dict(self.b["requirement"], observed_at=self.a["sealed_at"]), "prior close"),
            ("requirement", dict(self.b["requirement"], approved_at=self.b["sealed_at"]), "next seal"),
            ("artifacts", dict(self.b["artifacts"], plan=copy.copy(self.a["artifacts"]["plan"])), "plan hash reused"),
        ]
        for key, val, reason in cases:
            with self.subTest(key=key,val=val):
                old = self.b[key]
                self.b[key] = val
                try:
                    with self.assertRaisesRegex(ValueError, reason):
                        self.verify()
                finally:
                    self.b[key] = old
        with self.assertRaisesRegex(ValueError,"overnight gap"):
            self.verify(24)


if __name__ == "__main__":
    unittest.main()
