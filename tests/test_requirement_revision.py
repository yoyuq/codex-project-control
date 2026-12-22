"""Exercise the real CLI revision lifecycle; these responses are deterministic fixtures."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


def digest(x):
    import hashlib
    return hashlib.sha256(json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.repo = self.dir / "subject"
        self.repo.mkdir()
        (self.repo / "package").mkdir()
        sources = {
            "__init__.py": "from package import interface\ndef api():\n return interface.render('secret_literal_marker')\n",
            "cli.py": "from package.interface import render\ndef main():\n return render('script_literal_marker')\n",
            "interface.py": "from package.registry import TYPES\ndef render(s): return printer(s)\n",
            "registry.py": "TYPES = {'unserialized_secret_key': ('package.interface', 'literal_value_marker')}\n",
            "private.py": "def forbidden(): pass\n",
        }
        for p, s in sources.items():
            (self.repo / "package" / p).write_text(s)
        def git(*cmd):
            return subprocess.check_output(["git", "-C", str(self.repo), *cmd], text=True)
        git("init", "-q")
        git("add", ".")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "source")
        pin = git("rev-parse", "HEAD").strip()
        self.packet = self.cpc("intake", "--repo", self.repo, "--commit", pin, "--brief", "Add a small optional audit report.")
        ids = {x["path"]:x["anchors"][0]["anchor"] for x in self.packet["evidence"] if x.get("anchors")}
        self.old = {"request_id":self.packet["request_id"],"packet_ids":[self.packet["packet_id"]],
                    "decision":"cross","anchors":[ids["package/cli.py"],ids["package/__init__.py"]],"reason":"fixture first proposal"}
        self.block = {"request_id":self.packet["request_id"],"proposal_id":digest(self.old),
                      "verdict":"block","reason":"look for existing shared path"}
        self.state = self.dir / "state"

    def save(self, name, data):
        p = self.dir / name
        p.write_text(json.dumps(data))
        return p

    def cpc(self, act, *args, rc=0):
        p = subprocess.run([sys.executable,"-B","-m","roadmap.cpc_run",act,*map(str,args)],capture_output=True,text=True)
        self.assertEqual(p.returncode, rc, p.stderr)
        return json.loads(p.stdout) if p.stdout else p.stderr

    def launch(self, block=None, state=None, rc=0):
        return self.cpc("intake-revision-open", "--repo", self.repo, "--state", state or self.state,
                        "--packet", self.save("input.json",self.packet), "--proposal",self.save("initial.json",self.old),
                        "--review",self.save("block.json",self.block if block is None else block),rc=rc)

    def transition(self, act, body=None, actor=None, rc=0):
        args = ["--state", self.state]
        if body is not None:
            args += ["--input",str(self.save(act+".json",body)),"--actor",actor]
        return self.cpc("intake-revision-"+act,*args,rc=rc)

    def proposal(self, r):
        return {"revision_id":r["revision_id"],"decision":"single","anchors":[r["context"]["sources"][0]["anchor"]],
                "reason":"fixture finds existing common route"}

    def review(self, p, verdict="accept"):
        return {"revision_id":p["revision_id"],"proposal_id":digest(p),"verdict":verdict,"reason":"fixture independent relayed review"}

    def test_block_revise_review_pins_anchors_and_never_authorizes(self):
        initial = self.launch()
        self.assertEqual(initial, self.transition("issue"))
        payload = json.dumps(initial)
        for negative in ("secret_literal_marker","script_literal_marker","literal_value_marker",
                         "unserialized_secret_key","private.py"):
            self.assertNotIn(negative,payload)
        self.assertIn("declared_local_module",payload)
        self.assertIn("interface.render",payload)
        self.assertIn("external_host_relay_required",payload)
        self.assertIn("inside source", self.launch(state=self.repo/"state",rc=2))
        self.assertIn("exists", self.launch(rc=2))
        revised = self.proposal(initial)
        self.assertIn("unknown",self.transition("propose",{**revised,"anchors":["unsupported"]},"planner",rc=2))
        self.assertEqual(self.transition("propose",revised,"planner")["status"],"awaiting_external_review")
        self.assertIn("duplicate",self.transition("propose",revised,"planner",rc=2))
        self.assertIn("self-review",self.transition("review",self.review(revised),"planner",rc=2))
        self.assertIn("unbound",self.transition("review",{**self.review(revised),"proposal_id":"stale"},"reviewer",rc=2))
        out=self.transition("review",self.review(revised),"reviewer")
        self.assertEqual(out["status"],"reviewed_readonly_candidate")
        self.assertFalse(out["dispatch_started"])
        self.assertFalse(out["write_admitted"])
        self.assertFalse(out["actor_identity_verified"])
        self.assertEqual([x["event"] for x in out["audit"]],
                         ["parent_blocked","revised_proposal","reviewed_readonly_candidate"])
        self.assertIn("duplicate",self.transition("review",self.review(revised),"reviewer",rc=2))

    def test_restart_and_renewed_block_invalidates_old_revision(self):
        first=self.launch()
        first_proposal=self.proposal(first)
        self.transition("propose",first_proposal,"planner")
        # Next process can use frozen local state without reading the target repository again.
        self.repo.rename(self.dir/"not-mounted")
        second=self.transition("review",self.review(first_proposal,"block"),"reviewer")
        self.assertEqual(second["round"],2)
        self.assertNotEqual(second["revision_id"],first["revision_id"])
        self.assertEqual(second["context"],first["context"])
        self.assertIn("stale",self.transition("propose",first_proposal,"planner",rc=2))
        second_proposal=self.proposal(second)
        self.transition("propose",second_proposal,"planner")
        third=self.transition("review",self.review(second_proposal,"block"),"reviewer")
        third_proposal=self.proposal(third)
        self.transition("propose",third_proposal,"planner")
        self.assertEqual(self.transition("review",self.review(third_proposal,"block"),"reviewer",rc=2)["status"],
                         "blocked_revision_budget")
        self.assertIn("no open",self.transition("issue",rc=2))

    def test_only_reviewed_block_opens_loop(self):
        review={**self.block,"verdict":"accept"}
        self.assertIn("blocked",self.launch(review,rc=2))
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    unittest.main()
