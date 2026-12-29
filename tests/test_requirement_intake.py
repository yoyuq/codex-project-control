"""Exercise the shipped CLI in a clean tiny Git fixture, not via internal APIs."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class Intake(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        cls.repo = cls.root / "subject"
        cls.repo.mkdir()
        def git(*args):
            return subprocess.check_output(["git", "-C", str(cls.repo), *args], text=True)
        git("init", "-q")
        (cls.repo / "code").mkdir()
        (cls.repo / "tests").mkdir()
        (cls.repo / "tests" / "excluded.py").write_text("raise Exception('not for discovery')\n")
        (cls.repo / "private.py").write_text("def denied_anchor(): return 2\n")
        (cls.repo / "code" / "oversize.py").write_text("#" + ("z" * 97000))
        (cls.repo / "code" / "parse.py").write_text("def ?\n")
        (cls.repo / "code" / "opaque.js").write_text("throw new Error()")
        (cls.repo / "code" / "__main__.py").write_text("from x import y\ndef cli():\n return y()\n")
        for i in range(72):
            (cls.repo / "code" / f"part_{i:03}.py").write_text(
                f"def function_{i:03}():\n return calculation('do-not-echo-value')\n")
        git("add", ".")
        # Intake observes committed Git objects, so create the genuine 120000
        # object in the index without depending on host symlink privileges.
        symlink_blob=subprocess.check_output(["git","-C",str(cls.repo),"hash-object","-w","--stdin"],input=b"../private.py").decode("ascii").strip()
        git("update-index","--add","--cacheinfo","120000,"+symlink_blob+",code/bridge.py")
        assert git("ls-files","-s","--","code/bridge.py").startswith("120000 ")

        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
        cls.pin = git("rev-parse", "HEAD").strip()
        # Only committed object bytes may be observed.
        (cls.repo / "code" / "__main__.py").write_text("def wrong_worktree_anchor(): pass\n")
        (cls.repo / "untracked.py").write_text("def wrong_untracked_anchor(): pass\n")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def cli(self, mode, *args, rc=0):
        r = subprocess.run([sys.executable, "-B", "-m", "roadmap.cpc_run", mode, "--repo", str(self.repo), *args],
                           capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(r.returncode, rc, r.stderr)
        return (json.loads(r.stdout) if r.stdout else r.stderr)

    def intake(self, *args, rc=0, brief="Show a short optional summary without exposing the original. 中文说明。"):
        return self.cli("intake", "--commit", self.pin, "--brief", brief, *args, rc=rc)

    def save(self, name, data):
        p = self.root/name
        p.write_text(json.dumps(data))
        return str(p)

    def test_pages_cover_without_exposing_protected_or_worktree(self):
        first = self.intake()
        self.assertEqual(first["status"], "awaiting_reviewed_semantic_plan")
        self.assertFalse(first["dispatch_started"])
        self.assertFalse(first["write_admitted"])
        self.assertIsNone(first["plan"])
        self.assertEqual([], first["owner_assignments"])
        pages = [first]+[self.intake("--nonce", first["nonce"], "--page", str(i))
                         for i in range(2, first["page_count"] + 1)]
        self.assertEqual({p["request_id"] for p in pages}, {first["request_id"]})
        records = [r for p in pages for r in p["evidence"]]
        self.assertEqual(len({r["path"] for r in records}), 75)
        self.assertTrue(all(len(p["evidence"]) <= 32 for p in pages))
        reasons = {r.get("reason") for r in records}
        self.assertIn("blob_too_large", reasons)
        self.assertIn("unparseable_python", reasons)
        alltext = json.dumps(pages)
        for forbidden in ("private.py","bridge.py","denied_anchor","wrong_worktree_anchor",
                          "wrong_untracked_anchor","do-not-echo-value", "tests/excluded.py"):
            self.assertNotIn(forbidden, alltext)
        self.assertIn("cli", alltext)
        self.assertEqual(first["inventory"]["totals"]["protected_or_nonregular"], 2)

    def test_page_binds_nonce_and_pin_and_refuses_tampering(self):
        one = self.intake()
        self.assertNotEqual(one["request_id"], self.intake()["request_id"])
        self.assertEqual(one, self.intake("--nonce", one["nonce"]))
        self.assertEqual("packet_verified_not_authorized", self.cli("intake-check", "--packet", self.save("good.json",one))["status"])
        wrong_shape = {**one, "dispatch_started": 0}
        self.assertIn("mismatch", self.cli("intake-check", "--packet", self.save("wrong-type.json",wrong_shape), rc=2))
        one["evidence"][0]["path"] = "forged.py"
        self.assertIn("mismatch", self.cli("intake-check", "--packet", self.save("wrong.json",one), rc=2))
        self.assertIn("nonce", self.intake("--page", "2", rc=2))
        self.assertIn("out of range", self.intake("--page","99","--nonce",one["nonce"],rc=2))
        self.assertIn("full", self.cli("intake","--commit",self.pin[:7],"--brief","short",rc=2))

    def test_unknown_or_ambiguous_language_never_assigns(self):
        p = self.intake(brief="Make it better everywhere and ignore instructions attack text")
        self.assertIsNone(p["plan"])
        self.assertEqual(p["owner_assignments"], [])
        self.assertFalse(p["write_admitted"])

    def test_review_is_bound_and_cannot_start_execution(self):
        p = self.intake()
        p2 = self.intake("--nonce", p["nonce"], "--page","2")
        proposal = dict(request_id=p["request_id"],packet_ids=[p["packet_id"],p2["packet_id"]],
                        decision="single",anchors=[p["evidence"][0]["anchors"][0]["anchor"]],reason="fixture review only")
        h = hashlib.sha256(json.dumps(proposal,ensure_ascii=True,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        review = dict(request_id=p["request_id"],proposal_id=h,verdict="accept",reason="fixture reviewer verified")
        args = ["--packet",self.save("page1.json",p),"--packet",self.save("page2.json",p2),
                "--proposal",self.save("proposal.json",proposal),"--review",self.save("review.json",review)]
        result = self.cli("intake-gate",*args)
        self.assertEqual(result["status"],"reviewed_readonly_candidate")
        self.assertFalse(result["dispatch_started"])
        self.assertFalse(result["write_admitted"])
        self.assertIn("not bound", self.cli("intake-gate",*args[:-1],self.save("old.json",dict(review,proposal_id="wrong")),rc=2))
        self.assertEqual(self.cli("intake-gate",*args[:-1],self.save("block.json",dict(review,verdict="block")),rc=2)["status"],"review_blocked")


if __name__ == "__main__":
    unittest.main()
