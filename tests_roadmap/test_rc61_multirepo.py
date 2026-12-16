import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from roadmap.rc61_multirepo import release


class MultiRepoTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.state = self.root / "route"
        self.plan = self.root / "plan.json"
        self.repos = {role: self.root / role for role in ("provider", "consumer")}
        for repo in self.repos.values():
            repo.mkdir()
            self.git(repo, "init", "-q")
        self.first = self.commit_pair("v1")
        self.write_plan(self.first)

    def git(self, repo, *args):
        return subprocess.check_output(["git", "-C", str(repo), "-c", "user.name=Tester",
                                        "-c", "user.email=test@example.invalid", *args], text=True).strip()

    def commit_pair(self, version):
        pair = {}
        for role, repo in self.repos.items():
            (repo / "api").write_text(version)
            self.git(repo, "add", "api")
            self.git(repo, "commit", "-qm", version)
            pair[role] = self.git(repo, "rev-parse", "HEAD")
        return pair

    def write_plan(self, pair, expected=None):
        command = [
            sys.executable, "-c",
            "import os; from pathlib import Path; "
            "a,b=[Path(os.environ['RC61_'+r]) for r in ('PROVIDER','CONSUMER')]; "
            "assert a!=b and not (a/'.git').exists() and not (b/'.git').exists(); "
            "assert (a/'api').read_text()==(b/'api').read_text()!='dirty'",
        ]
        body = dict(scope="local-test", expected=expected, gate=command,
                    **{r: dict(repo=str(self.repos[r]), commit=s) for r, s in pair.items()})
        self.plan.write_text(json.dumps(body))

    def apply(self):
        return release(self.state, "apply", "local-test", self.plan)

    def active(self):
        return json.loads((self.state / "active.json").read_text())

    def kill(self, barrier, action="apply"):
        marker = self.root / "marker"
        marker.unlink(missing_ok=True)
        cli = Path(__file__).resolve().parents[1] / "roadmap" / "rc61_multirepo.py"
        args = [sys.executable, str(cli), "--state", str(self.state),
                action, "--approve", "local-test"]
        if action == "apply":
            args += ["--plan", str(self.plan)]
        proc = subprocess.Popen(args, env=dict(os.environ, RC61_BARRIER=barrier,
                                               RC61_BARRIER_FILE=str(marker)))
        try:
            until = time.monotonic() + 10
            while not marker.exists() and proc.poll() is None and time.monotonic() < until:
                time.sleep(.01)
            self.assertTrue(marker.exists(), "worker did not reach crash point")
        finally:
            if proc.poll() is None:
                proc.kill()
            self.assertEqual(proc.wait(), -9)

    def test_two_real_crashes_and_rollback(self):
        original = self.apply()
        unrelated = self.state / "other.txt"
        unrelated.write_text("keep")
        second = self.commit_pair("v2")
        for repo in self.repos.values():
            (repo / "api").write_text("dirty")
        self.write_plan(second, self.first)
        self.kill("after_intent")
        self.assertEqual(self.active(), original)
        with self.assertRaisesRegex(ValueError, "scope"):
            release(self.state, "recover", "bad")
        self.kill("after_replace", "recover")
        actual = self.active()
        for action in ("recover", "recover"):
            self.assertEqual(release(self.state, action, "local-test"), actual)
        self.assertEqual(actual["pair"], second)
        self.assertEqual(actual["proof"]["pair"], second)
        self.assertEqual(unrelated.read_text(), "keep")
        for repo in self.repos.values():
            self.assertEqual((repo / "api").read_text(), "dirty")
        self.assertEqual(self.apply(), actual)
        rolled = release(self.state, "rollback", "local-test")
        self.assertEqual(rolled["pair"], self.first)
        self.assertEqual(rolled["proof"], original["proof"])
        self.assertEqual(release(self.state, "rollback", "local-test"), rolled)

    def test_scope_drift_and_incompatible_mixed_pins(self):
        original = self.apply()
        second = self.commit_pair("v2")
        self.write_plan(second)
        with self.assertRaisesRegex(ValueError, "drift"):
            self.apply()
        self.write_plan(dict(provider=self.first["provider"], consumer=second["consumer"]),
                        self.first)
        with self.assertRaisesRegex(ValueError, "gate failed"):
            self.apply()
        self.assertEqual(self.active(), original)
        self.assertFalse((self.state / "intent.json").exists())

    def test_gate_file_hash_pre_and_post_and_proof(self):
        import hashlib

        script = self.root / "gate.py"
        script.write_text("raise SystemExit(0)\n")
        plan = json.loads(self.plan.read_text())
        plan["gate"] = [sys.executable, str(script)]
        pin = hashlib.sha256(script.read_bytes()).hexdigest()
        plan["gate_files"] = {str(script): pin}
        self.plan.write_text(json.dumps(plan))
        script.write_text("raise SystemExit(1)\n")
        with self.assertRaisesRegex(ValueError, "file hash mismatch"):
            self.apply()
        self.assertFalse((self.state / "active.json").exists())

        script.write_text("from pathlib import Path\nPath(__file__).write_text('changed')\n")
        plan["gate_files"][str(script)] = hashlib.sha256(script.read_bytes()).hexdigest()
        self.plan.write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError, "file hash mismatch"):
            self.apply()
        self.assertFalse((self.state / "intent.json").exists())
        script.write_text("raise SystemExit(0)\n")
        plan["gate_files"][str(script)] = pin
        self.plan.write_text(json.dumps(plan))
        self.assertEqual(self.apply()["proof"]["gate_files"], {str(script): pin})

    def test_quality_rejection_then_promotion_and_no_downgrade(self):
        import hashlib
        from uuid import uuid4

        original = self.apply()
        second = self.commit_pair("v2")
        self.write_plan(second, self.first)
        plan = json.loads(self.plan.read_bytes())
        pins = {}

        def put(name, obj):
            path = self.root / name
            path.write_text(json.dumps(obj))
            pins[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
            return str(path)

        runtime = {"os": "fixture"}
        inventory = put("inventory", {"version": 1, "suite": "fixture",
                        "baseline_revision": self.first["provider"], "lanes": {
                        "x": {"runtime": runtime, "cases": ["a"]}}})
        receipts = {}
        for role, pair in (("baseline", self.first), ("candidate", second)):
            receipts[role] = {"version": 1, "suite": "fixture", "lane": "x",
                              "revision": pair["provider"], "runtime": runtime,
                              "reported_tests": 1, "exit_code": 0, "run_id": uuid4().hex,
                              "stdout_sha256": "0"*64, "stderr_sha256": "0"*64,
                              "tests": [{"id": "a", "outcome": "passed"}]}
        names = {"baseline": {"x": put("base", receipts["baseline"])},
                 "candidate": {"x": put("cand", receipts["candidate"])}}
        plan["test_matrix"] = {"inventory": inventory, "receipts": names}
        plan["gate_files"] = pins
        receipts["candidate"]["tests"][0]["outcome"] = "skipped"
        put("cand", receipts["candidate"])
        self.plan.write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError, "non-passing case"):
            self.apply()
        self.assertEqual(self.active(), original)
        self.assertFalse((self.state / "intent.json").exists())
        receipts["candidate"]["tests"][0]["outcome"] = "passed"
        put("cand", receipts["candidate"])
        self.plan.write_text(json.dumps(plan))
        active = self.apply()
        self.assertTrue(active["matrix_required"])
        self.assertEqual(active["proof"]["test_matrix"]["lanes"]["candidate"]["x"]["passed"], 1)
        self.write_plan(self.first, second)
        with self.assertRaisesRegex(ValueError, "test_matrix required"):
            self.apply()
        self.assertEqual(self.active(), active)
        rolled = release(self.state, "rollback", "local-test")
        self.assertEqual(rolled["pair"], self.first)
        self.assertTrue(rolled["matrix_required"])
        self.write_plan(second, self.first)
        with self.assertRaisesRegex(ValueError, "test_matrix required"):
            self.apply()
