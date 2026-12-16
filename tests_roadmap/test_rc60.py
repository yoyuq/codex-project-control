import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from roadmap import rc60


class Integration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        for n in ("a", "b"):
            (self.repo / n).write_text("base")
        self.git("add", ".")
        self.git("commit", "-m", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.lanes = []
        for n in ("a", "b"):
            self.git("switch", "-c", n, self.base)
            (self.repo / n).write_text("lane")
            self.git("commit", "-am", n)
            self.lanes.append({"commit": self.git("rev-parse", "HEAD"), "writes": [n]})
        self.git("switch", "main")
        self.ref = "refs/rc60/demo"
        self.state = self.root / "state"
        self.accept = [sys.executable, "-c", "from pathlib import Path; assert all(Path(x).read_text() == 'lane' for x in ('a','b'))"]

    def git(self, *args):
        return rc60.git(self.repo, *args).stdout.decode().strip()

    def deliver(self):
        return rc60.deliver(self.repo, self.state, self.ref, self.base, self.lanes, self.accept)

    def assert_main_unchanged(self):
        self.assertEqual(self.git("rev-parse", "main"), self.base)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertIn("branch refs/heads/main", self.git("worktree", "list", "--porcelain"))

    def test_cli_and_idempotent_recovery(self):
        plan = self.root / "plan.json"
        plan.write_text(json.dumps(dict(ref=self.ref, base=self.base, lanes=self.lanes, accept=self.accept)))
        p = subprocess.run([sys.executable, "-m", "roadmap.rc60", "--dedicated-repo", "deliver",
                            str(self.repo), str(self.state), str(plan)], capture_output=True, check=True)
        verdict = json.loads(p.stdout)
        self.assertEqual(verdict["candidate"], self.git("rev-parse", self.ref))
        self.assertEqual(rc60.recover(self.repo, self.state)["status"], "delivered")
        self.assert_main_unchanged()

    def test_diverged_multi_commit_lanes(self):
        for i, n in enumerate(("a", "b")):
            self.git("switch", n)
            (self.repo / (n + "2")).write_text("second")
            self.git("add", n + "2")
            self.git("commit", "-m", "second " + n)
            self.lanes[i] = dict(commit=self.git("rev-parse", "HEAD"), writes=[n, n + "2"])
        self.git("switch", "main")
        self.accept = [sys.executable, "-c", "from pathlib import Path; assert all(Path(n).is_file() for n in ('a','a2','b','b2'))"]
        result = self.deliver()
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(self.git("rev-list", "--count", f"{self.base}..{self.ref}"), "4")
        self.assert_main_unchanged()

    def test_overlap_never_updates_ref(self):
        self.lanes[1]["writes"] = ["a", "b"]
        with self.assertRaisesRegex(ValueError, "overlapping scopes"):
            self.deliver()
        self.assertIsNone(rc60.current(self.repo, self.ref))
        self.assert_main_unchanged()

    def test_gate_failure_never_updates_ref(self):
        self.accept = [sys.executable, "-c", "raise SystemExit(8)"]
        self.assertEqual(self.deliver()["status"], "gate_failed")
        self.assertIsNone(rc60.current(self.repo, self.ref))
        self.assert_main_unchanged()

    def test_before_cas_recovery(self):
        with patch.object(rc60, "finish", side_effect=RuntimeError("interrupted before CAS")):
            with self.assertRaises(RuntimeError):
                self.deliver()
        self.assertIsNone(rc60.current(self.repo, self.ref))
        record = rc60.recover(self.repo, self.state)
        self.assertEqual(record["status"], "delivered")
        self.assertEqual(record["candidate"], self.git("rev-parse", self.ref))
        self.assert_main_unchanged()

    def test_after_cas_recovery(self):
        save = rc60.atomic
        def interrupted(path, data):
            if data.get("status") == "delivered":
                raise RuntimeError("interrupted after CAS")
            save(path, data)
        with patch.object(rc60, "atomic", interrupted):
            with self.assertRaises(RuntimeError):
                self.deliver()
        before = self.git("rev-parse", self.ref)
        self.assertEqual(rc60.recover(self.repo, self.state)["candidate"], before)
        self.assertEqual(self.git("rev-parse", self.ref), before)
        self.assert_main_unchanged()

    def test_preserve_drift(self):
        with patch.object(rc60, "finish", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.deliver()
        self.git("update-ref", self.ref, self.lanes[0]["commit"])
        self.assertEqual(rc60.recover(self.repo, self.state)["status"], "drift")
        self.assertEqual(self.git("rev-parse", self.ref), self.lanes[0]["commit"])

    def test_undeclared_file_never_enters_candidate(self):
        self.lanes[0]["writes"] = ["elsewhere"]
        with self.assertRaisesRegex(ValueError, "undeclared files"):
            self.deliver()
        self.assertIsNone(rc60.current(self.repo, self.ref))

    def test_symbolic_managed_ref_never_updates_main(self):
        self.git("symbolic-ref", self.ref, "refs/heads/main")
        with self.assertRaisesRegex(ValueError, "symbolic integration ref refused"):
            self.deliver()
        self.assert_main_unchanged()

    def test_real_conflict_then_human_resolution(self):
        self.git("switch", "-c", "rival", self.base)
        (self.repo / "a").write_text("rival")
        self.git("commit", "-am", "rival")
        self.lanes[1] = dict(commit=self.git("rev-parse", "HEAD"), writes=["a"])
        self.git("switch", "main")
        r = rc60.deliver(self.repo, self.state, self.ref, self.base,
                         self.lanes, self.accept, record_overlap=True)
        self.assertEqual(r["status"], "conflict")
        self.assertEqual(r["conflict_paths"], ["a"])
        old = (self.state / "intent.json").read_bytes()
        self.assertIsNone(rc60.current(self.repo, self.ref))
        self.git("switch", "-c", "resolution", self.base)
        (self.repo / "a").write_text("reviewed")
        self.git("commit", "-am", "approved resolution")
        commit = self.git("rev-parse", "HEAD")
        self.git("switch", "main")
        gate = [sys.executable, "-c", "from pathlib import Path; assert Path('a').read_text() == 'reviewed'"]
        new = self.root / "fixed"
        with self.assertRaisesRegex(ValueError, "explicit human approver"):
            rc60.resolve(self.repo, self.state, new, commit, ["a"], gate, approved_by="")
        with self.assertRaisesRegex(ValueError, "expands"):
            rc60.resolve(self.repo, self.state, new, commit, ["b"], gate, approved_by="reviewer")
        result = rc60.resolve(self.repo, self.state, new, commit, ["a"], gate, approved_by="reviewer")
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(result["resolution"]["approved_by"], "reviewer")
        self.assertEqual((self.state / "intent.json").read_bytes(), old)
        self.assert_main_unchanged()

    def test_main_ref_refused(self):
        self.ref = "refs/heads/main"
        with self.assertRaisesRegex(ValueError, "ref must"):
            self.deliver()
        self.assert_main_unchanged()


if __name__ == "__main__":
    unittest.main()
