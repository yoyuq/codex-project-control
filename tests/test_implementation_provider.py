"""Actual shipped CLI guard and rebinding on local synthetic disposable fixtures."""
import argparse
import base64
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from roadmap import implementation_handoff as handoff
from roadmap.implementation_provider import PROFILE
from roadmap.runtime_guard import run_private
import test_implementation_handoff as fixture


class GuardedProvider(fixture.ImplementationPreflight):
    # Reuse fixture helpers, but don't duplicate its test methods.
    test_projection_and_separate_policy = None
    test_valid_commit_attests_after_claim_without_apply = None
    test_scope_modes_ancestry_and_quarantine = None

    def arrange(self, text="def provide(): return 5\n"):
        # Make the later consumer projection include the provider blob as contested interface context.
        from roadmap.requirement_intake import sha
        self.contract["roles"]["consumer"]["read_paths"] = [self.provider]
        self.contract_review["contract_id"] = sha(self.contract)
        self.policy.update(contract_id=sha(self.contract), contract_review_id=sha(self.contract_review))
        self.save("contract", self.contract)
        self.save("contract-review", self.contract_review)
        self.save("policy", self.policy)
        candidate = self.candidate({self.provider: text})
        offer = self.open()
        self.receive(self.event(offer, "claim", {}))
        self.receive(self.event(offer, "attest_imported_commit", candidate))
        policy = dict(schema="cpc.disposable-provider-apply-policy.v1", trial_id=offer["trial_id"],
                      offer_id=offer["offer_id"], contract_id=offer["contract_id"],
                      preflight_policy_id=offer["policy_id"], source_commit=self.pin,
                      source_tree=self.tree, candidate_commit=candidate["commit"],
                      candidate_tree=candidate["tree"], path=self.provider, profile=PROFILE,
                      decision="apply_disposable_projection_only", approver="lab-apply-approver")
        return candidate, offer, policy

    def apply(self, policy, *, rc=0):
        return self.run_cpc("implementation-apply-provider", "--repo", self.repo,
                            "--state", self.state, "--policy", self.save("apply-policy", policy), rc=rc)

    def validation(self, candidate, offer, applied):
        return dict(schema="cpc.independent-provider-validation.v1", trial_id=offer["trial_id"],
                    provider_offer=offer["offer_id"], provider_commit=candidate["commit"],
                    provider_tree=candidate["tree"], fixed_validation_id=applied["fixed_validation_id"],
                    profile=PROFILE, reviewer="actual-independent-fixture-reviewer",
                    event_id="validation-1", verdict="accept_fixed_validation_only")

    def release_receipt(self, x, *, rc=0):
        return self.run_cpc("implementation-release-consumer", "--repo", self.repo,
                            "--state", self.state, "--input", self.save("reviewed-staged", x),
                            "--observed-sender", x["reviewer"], "--observed-event", x["event_id"], rc=rc)

    def require_guard(self):
        if not shutil.which("bwrap"):
            self.skipTest("real bwrap unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            if run_private(Path(tmp), [], ["/usr/bin/python3", "-I", "-S", "-c", "pass"]).returncode:
                self.skipTest("real runtime guard unavailable")

    def test_guard_and_independent_consumer_rebind(self):
        self.require_guard()
        body = "raise RuntimeError('source was accidentally executed')\ndef provide(): return 5\n"
        candidate, offer, policy = self.arrange(body)
        self.assertIn("separate bound", self.apply(policy | {"approver": "fixture-worker"}, rc=2))
        self.assertFalse((self.state / "provider_projection").exists())
        self.assertIn("separate bound", self.apply(policy | {"path": self.consumer}, rc=2))
        self.assertIn("separate bound", self.apply(policy | {"candidate_tree": self.tree}, rc=2))
        applied = self.apply(policy)
        self.assertEqual(applied["status"], "provider_guarded_applied_awaiting_review")
        self.assertTrue(applied["guarded_apply_completed"])
        self.assertTrue(applied["fixed_validation_observed"])
        self.assertFalse(applied["approved_tests_observed"])
        self.assertIsNone(applied["consumer_offer"])
        projected = self.state / "provider_projection"
        self.assertEqual((projected / self.provider).read_text(), body)
        self.assertFalse((projected / self.consumer).exists())
        self.assertIn("never replay", self.apply(policy, rc=2))
        x = self.validation(candidate, offer, applied)
        self.assertIn("independent observed", self.release_receipt(x | {"provider_commit": self.pin}, rc=2))
        self.assertIn("independent observed", self.release_receipt(x | {"provider_offer": "expired"}, rc=2))
        self.assertIn("independent observed", self.release_receipt(x | {"reviewer": "fixture-worker"}, rc=2))
        self.assertIn("independent observed", self.release_receipt(x | {"reviewer": "lab-apply-approver"}, rc=2))
        out = self.release_receipt(x)
        self.assertEqual(out["status"], "consumer_rebound_readonly")
        card = out["consumer_offer"]
        self.assertEqual(card["source_commit"], candidate["commit"])
        self.assertEqual(card["source_tree"], candidate["tree"])
        self.assertNotEqual(card["offer_id"], offer["offer_id"])
        self.assertFalse(card["write_admitted"])
        self.assertFalse(card["dispatch_started"])
        provider = next(p for p in card["projection"] if p["path"] == self.provider)
        self.assertEqual(base64.b64decode(provider["content_b64"]).decode(), body)
        self.assertIn("no independently reviewable", self.release_receipt(x, rc=2))
        self.assertEqual(self.git("rev-parse", "HEAD"), self.pin)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_failed_validation_quarantines_without_rebound(self):
        self.require_guard()
        candidate, offer, policy = self.arrange("def broken(:\n")
        self.assertIn("fixed post-apply validation failed", self.apply(policy, rc=2))
        status = self.run_cpc("implementation-status", "--state", self.state)
        self.assertEqual(status["status"], "provider_guarded_apply_quarantined")
        self.assertFalse(status["guarded_apply_completed"])
        self.assertIsNone(status["consumer_offer"])
        self.assertIn("no independently reviewable",
                      self.release_receipt(self.validation(candidate, offer, {"fixed_validation_id": "stale"}), rc=2))
        self.assertIn("never replay", self.apply(policy, rc=2))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_failed_baseline_never_writes_candidate(self):
        self.require_guard()
        self.setup_workspace(provider_test_source="def malformed(:\n")
        _, _, policy = self.arrange()
        self.assertIn("fixed pristine validation failed", self.apply(policy, rc=2))
        self.assertFalse((self.state / "provider_guard.db").exists())
        status = self.run_cpc("implementation-status", "--state", self.state)
        self.assertEqual(status["status"], "provider_guarded_apply_quarantined")
        self.assertIsNone(status["consumer_offer"])
        self.assertEqual((self.state / "provider_projection" / self.provider).read_text(),
                         (self.repo / self.provider).read_text())
        self.assertIn("never replay", self.apply(policy, rc=2))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_large_file_needs_explicit_stdin_and_is_not_echoed(self):
        self.require_guard()
        text = "# nonce-not-output-" + ("x" * 66_000) + "\nVALUE = 7\n"
        _, _, policy = self.arrange(text)
        self.assertIn("payload exceeded", self.apply(policy, rc=2))
        self.assertFalse((self.state / "provider_projection").exists())
        self.assertIn("separate bound", self.apply(policy | {"transfer":"unapproved"}, rc=2))
        guarded = self.apply(policy | {"transfer":"bounded-stdin-v1"})
        self.assertEqual(guarded["fixed_validation"]["transfer"], "bounded-stdin-v1")
        self.assertNotIn("nonce-not-output-", str(guarded))
        self.assertEqual((self.state / "provider_projection" / self.provider).read_text(), text)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_oversize_candidate_cannot_reserve_or_project(self):
        offer = self.open()
        self.receive(self.event(offer, "claim", {}))
        candidate = self.candidate({self.provider: "#" + "x" * 96_000 + "\n"})
        self.assertIn("bounded ordinary", self.receive(self.event(offer, "attest_imported_commit", candidate), rc=2))
        current = self.run_cpc("implementation-status", "--state", self.state)
        self.assertEqual(current["status"], "provider_claim_observed")
        self.assertFalse((self.state / "provider_projection").exists())
        self.assertFalse((self.state / "provider_guard.db").exists())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_unavailable_guard_never_falls_back(self):
        _, _, policy = self.arrange()
        a = argparse.Namespace(repo=self.repo, state=self.state,
                                policy=self.save("apply-policy", policy), action="implementation-apply-provider")
        with patch("roadmap.implementation_provider.run_private", side_effect=FileNotFoundError("guard unavailable")):
            with self.assertRaisesRegex(FileNotFoundError, "guard unavailable"):
                handoff.access(a)
        status = self.run_cpc("implementation-status", "--state", self.state)
        self.assertEqual(status["status"], "provider_guarded_apply_quarantined")
        self.assertIsNone(status["consumer_offer"])
        self.assertEqual((self.state / "provider_projection" / self.provider).read_text(),
                         (self.repo / self.provider).read_text())
        self.assertIn("never replay", self.apply(policy, rc=2))
        self.assertEqual(self.git("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
