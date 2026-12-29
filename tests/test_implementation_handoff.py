"""Actual CLI fixture: scoped host attestations do not apply target changes."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from roadmap.requirement_intake import sha


class ImplementationPreflight(unittest.TestCase):
    def setUp(self):
        self.setup_workspace()

    def setup_workspace(self, provider_test_source="def test_one(): pass\n"):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.repo = self.base / "subject"
        self.repo.mkdir()
        (self.repo / "demo").mkdir()
        (self.repo / "tests").mkdir()
        self.provider = "demo/provider.py"
        self.consumer = "demo/consumer.py"
        self.test_provider = "tests/test_provider.py"
        self.test_consumer = "tests/test_consumer.py"
        self.git("init", "-q", "--template=")
        self.git("config", "--local", "core.autocrlf", "false")
        for path, data in {
            self.provider: "def provide(): return 1\n",
            self.consumer: "from .provider import provide\ndef use(): return provide()\n",
            self.test_provider: provider_test_source,
            self.test_consumer: "def test_two(): pass\n",
            "demo/private.py": "def internal_only(): return 59\n",
            "demo/unapproved.py": "def unrelated(): return 42\n",
        }.items():
            (self.repo / path).write_bytes(data.encode("utf8"))
        self.commit("fixture base")
        self.pin = self.git("rev-parse", "HEAD")
        self.tree = self.git("rev-parse", "HEAD^{tree}")
        packet = self.run_cpc("intake", "--repo", self.repo, "--commit", self.pin,
                              "--brief", "Add a small telemetry counter without changing defaults.")
        anchors = {row["path"]: row["anchors"][0]["anchor"]
                   for row in packet["evidence"] if row.get("anchors")}
        proposal = dict(request_id=packet["request_id"], packet_ids=[packet["packet_id"]],
                        decision="cross", anchors=[anchors[self.consumer], anchors[self.provider]],
                        reason="Read-only fixture asks both modules to review the interface.")
        review = dict(request_id=packet["request_id"], proposal_id=sha(proposal),
                      verdict="accept", reason="Independent fixture review.")
        self.contract = dict(schema="cpc.implementation-contract.v1",
                             request_id=packet["request_id"], proposal_id=sha(proposal),
                             source_review_id=sha(review), commit=self.pin,
                             interface="Provider emits the counter and consumer reads it.",
                             version="v1", roles={
                                 "provider": dict(path=self.provider, read_paths=[], approved_tests=[self.test_provider]),
                                 "consumer": dict(path=self.consumer, read_paths=[], approved_tests=[self.test_consumer]),
                             })
        self.contract_review = dict(schema="cpc.implementation-contract-review.v1",
                                    contract_id=sha(self.contract), decision="accept",
                                    reviewer="fixture-reviewer", reason="Check directional fixture contract.")
        self.policy = dict(schema="cpc.disposable-host-lab-policy.v1",
                           contract_id=sha(self.contract), contract_review_id=sha(self.contract_review),
                           commit=self.pin, tree=self.tree, repo_root_id=sha(str(self.repo)),
                           approved_paths=[self.provider, self.test_provider, self.consumer, self.test_consumer],
                           approver="fixture-scope-approver",
                           decision="approve_projection_and_candidate_receipts_only")
        self.files = {k: self.save(k, v) for k, v in {
            "packet": packet, "proposal": proposal, "review": review, "contract": self.contract,
            "contract-review": self.contract_review, "policy": self.policy,
        }.items()}
        self.state = self.base / "state"

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True,env=dict(os.environ,GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull)).strip()

    def commit(self, name, *, executable=None):
        self.git("add", "--all")
        if executable:
            self.git("update-index", "--chmod=+x", "--", executable)
            self.assertTrue(self.git("ls-files", "-s", "--", executable).startswith("100755 "))
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", name)

    def save(self, name, obj):
        p = self.base / f"{name}.json"
        p.write_text(json.dumps(obj))
        return p

    def run_cpc(self, *args, rc=0):
        result = subprocess.run([sys.executable, "-B", "-m", "roadmap.cpc_run", *map(str, args)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, rc, result.stderr)
        return json.loads(result.stdout) if result.stdout else result.stderr

    def open(self, *, rc=0, omit=None):
        f = [str(x) for k, v in self.files.items() if k != omit for x in ("--" + k, v)]
        return self.run_cpc("implementation-open", "--repo", self.repo, "--state", self.state, *f, rc=rc)

    def event(self, card, kind, payload, *, sender="fixture-worker", event_id=None, **updates):
        return dict(trial_id=card["trial_id"], offer_id=card["offer_id"], role="provider",
                    worker=sender, event_id=event_id or kind, kind=kind, payload=payload) | updates

    def receive(self, event, *, rc=0, observed=None):
        return self.run_cpc("implementation-receive", "--repo", self.repo, "--state", self.state,
                            "--input", self.save("event", event), "--observed-sender", observed or event["worker"],
                            "--observed-event", event["event_id"], rc=rc)

    def candidate(self, changes, *, parent_change=False, chmod=False):
        if parent_change:
            (self.repo / "demo/unapproved.py").write_text("SENTINEL = True\n")
            self.commit("unrelated parent")
        for path, body in changes.items():
            (self.repo / path).write_bytes(body.encode("utf8"))
        self.commit("fixture worker artifact",executable=self.provider if chmod else None)
        if chmod:
            self.assertTrue(self.git("ls-tree","HEAD","--",self.provider).startswith("100755 "))
        oid, tree = self.git("rev-parse", "HEAD", "HEAD^{tree}").splitlines()
        self.git("reset", "-q", "--hard", self.pin)
        return dict(commit=oid, tree=tree, base=self.pin, base_tree=self.tree,
                    changed_paths=[self.provider])

    def test_projection_and_separate_policy(self):
        self.assertIn("required", self.open(rc=2, omit="policy"))
        self.assertFalse(self.state.exists())
        self.save("policy", self.policy | {"contract_review_id": "incorrect"})
        self.assertIn("explicit independent", self.open(rc=2))
        self.assertFalse(self.state.exists())
        self.save("policy", self.policy)
        self.save("contract", self.contract | {"version": "tampered"})
        self.assertIn("independent host contract review", self.open(rc=2))
        self.save("contract", self.contract)
        card = self.open()
        self.assertEqual(card["role"], "provider")
        self.assertEqual(card["proposed_path"], self.provider)
        self.assertEqual({x["path"] for x in card["projection"]}, {self.provider, self.test_provider})
        self.assertEqual(base64.b64decode(next(x for x in card["projection"]
                                               if x["path"] == self.provider)["content_b64"]),
                         (self.repo / self.provider).read_bytes())
        self.assertFalse(card["write_admitted"])
        self.assertFalse(card["dispatch_started"])
        self.assertIsNone(card["consumer_offer"])
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_valid_commit_attests_after_claim_without_apply(self):
        body = self.candidate({self.provider: "def provide(): return 2\n"})
        card = self.open()
        claim = self.event(card, "claim", {})
        attest = self.event(card, "attest_imported_commit", body)
        self.assertIn("matching live claim required", self.receive(attest, rc=2))
        self.assertIn("sender not bound", self.receive(claim, rc=2, observed="not-observed-worker"))
        self.assertIn("stale trial", self.receive(claim | {"offer_id": "stale"}, rc=2))
        self.assertEqual(self.receive(claim)["status"], "provider_claim_observed")
        self.assertIn("duplicate", self.receive(claim, rc=2))
        self.assertIn("matching live claim required",
                      self.receive(attest | {"worker": "different-worker"}, rc=2))
        self.assertEqual(self.receive(attest)["status"], "provider_candidate_attested_not_applied")
        for cmd in ("implementation-status", "implementation-audit"):
            out = self.run_cpc(cmd, "--state", self.state)
            self.assertEqual(out["candidate"]["commit"], body["commit"])
            self.assertFalse(out["write_admitted"])
            self.assertFalse(out["guarded_apply_completed"])
            self.assertFalse(out["dispatch_started"])
            self.assertFalse(out["approved_tests_observed"])
            self.assertIsNone(out["consumer_offer"])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.pin)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_scope_modes_ancestry_and_quarantine(self):
        wrong_path = self.candidate({"demo/unapproved.py": "S = 8\n"})
        added = self.candidate({"demo/added.py": "V = 9\n"})
        wrong_mode = self.candidate({self.provider: "def provide(): return 2\n"}, chmod=True)
        wrong_parent = self.candidate({self.provider: "def provide(): return 7\n"}, parent_change=True)
        good = self.candidate({self.provider: "def provide(): return 4\n"})
        card = self.open()
        self.receive(self.event(card, "claim", {}))
        for bad, expected in [(wrong_path, "exceeds role scope"), (added, "exceeds role scope"),
                              (wrong_mode, "same-mode"), (wrong_parent, "lineage")]:
            self.assertIn(expected, self.receive(self.event(card, "attest_imported_commit", bad), rc=2))
        self.assertEqual(self.receive(self.event(card, "uncertain", {"reason": "lost transport"}))["status"],
                         "quarantined_never_reissued")
        self.assertIn("matching live claim required", self.receive(self.event(card, "attest_imported_commit", good), rc=2))
        self.assertEqual(self.run_cpc("implementation-status", "--state", self.state)["status"],
                         "quarantined_never_reissued")
        self.assertEqual(self.git("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
