"""New shipped consumer CLI follows independent provider rebinding in a synthetic Git fixture."""
import argparse
from unittest.mock import patch
import test_implementation_provider as provider_fixture
from roadmap import implementation_handoff as handoff
from roadmap.implementation_provider import PROFILE


class Consumer(provider_fixture.GuardedProvider):
    test_guard_and_independent_consumer_rebind = None
    test_failed_validation_quarantines_without_rebound = None
    test_failed_baseline_never_writes_candidate = None
    test_unavailable_guard_never_falls_back = None
    test_large_file_needs_explicit_stdin_and_is_not_echoed = None
    test_oversize_candidate_cannot_reserve_or_project = None

    def cli(self, action, x, *, rc=0):
        return self.run_cpc("implementation-consumer-" + action, "--repo", self.repo, "--state", self.state,
                            "--input", self.save("consumer-event", x), "--observed-sender", x["actor"],
                            "--observed-event", x["event_id"], rc=rc)

    def ready(self):
        self.require_guard()
        candidate, offer, policy = self.arrange()
        applied = self.apply(policy)
        r = self.release_receipt(self.validation(candidate, offer, applied))["consumer_offer"]
        x = dict(schema="cpc.consumer-approve-candidate-only.v1", actor="consumer-approver", event_id="scope",
                 trial_id=offer["trial_id"], offer_id=r["offer_id"], commit=r["source_commit"],
                 tree=r["source_tree"], path=self.consumer, provider_review=r["independent_receipt_id"],
                 worker="consumer-worker")
        return r, x

    def candidate_on(self, r, changes, *, wrong_parent=False):
        if not wrong_parent:
            self.git("reset", "--hard", r["source_commit"])
        try:
            v = self.candidate(changes)
        finally:
            self.git("reset", "--hard", self.pin)
        return v | dict(base=r["source_commit"], base_tree=r["source_tree"], changed_paths=[self.consumer])

    def phases(self, r, x, body, *, negatives=False):
        receipts = dict(schema="cpc.consumer-candidate.v1", actor=x["worker"], event_id="receipt",
                        trial_id=r["trial_id"], offer_id=r["offer_id"],
                        candidate=self.candidate_on(r, {self.consumer: body}))
        if negatives:
            self.assertIn("stale", self.cli("receive", receipts, rc=2))
            self.assertIn("explicit consumer scope", self.cli("authorize", x | {"tree": self.tree}, rc=2))
        w = self.cli("authorize", x)
        self.assertFalse(w["write_admitted"])
        self.assertNotEqual(w["offer_id"], r["offer_id"])
        if negatives:
            self.assertIn("stale", self.cli("receive", receipts, rc=2))
        receipts["offer_id"] = w["offer_id"]
        if negatives:
            self.assertIn("lineage", self.cli("receive", receipts | {
                "candidate":self.candidate_on(r, {self.consumer: body}, wrong_parent=True)}, rc=2))
            self.assertIn("scope", self.cli("receive", receipts | {
                "candidate":self.candidate_on(r, {self.consumer: body, self.provider: "X=9\n"})}, rc=2))
        self.cli("receive", receipts)
        c = receipts["candidate"]
        apply = dict(schema="cpc.consumer-approve-disposable-apply.v1", actor=x["actor"], event_id="apply",
                     trial_id=r["trial_id"], offer_id=w["offer_id"], commit=c["commit"], tree=c["tree"],
                     path=self.consumer, profile=PROFILE, scope_receipt=w["scope_receipt"])
        if negatives:
            self.assertIn("separate", self.cli("apply", apply | {"schema": x["schema"]}, rc=2))
            self.assertFalse((self.state / "consumer_projection").exists())
        return apply

    def test_independent_guard_and_full_approved_projection(self):
        r, x = self.ready()
        body = "raise RuntimeError('must never execute')\nX=7\n"
        apply = self.phases(r, x, body, negatives=True)
        guarded = self.cli("apply", apply)
        self.assertIsNone(guarded["final_projection"])
        s = {k: apply[k] for k in ("trial_id", "offer_id", "commit", "tree")} | dict(
            schema="cpc.consumer-accept-fixed-validation-only.v1", actor="independent-review-fixture",
            event_id="close", validation_id=guarded["fixed_validation_id"])
        self.assertIn("independent", self.cli("settle", s | {"actor":"consumer-worker"}, rc=2))
        self.assertIn("independent", self.cli("settle", s | {"validation_id":"not-exact"}, rc=2))
        file = self.state / "consumer_projection" / self.consumer
        file.chmod(0o755)
        self.assertIn("mode drifted", self.cli("settle", s, rc=2))
        file.chmod(0o644)
        final = self.cli("settle", s)
        self.assertEqual(final["status"], "disposable_projection_settled")
        self.assertEqual(final["final_projection"]["candidate_tree"], apply["tree"])
        self.assertEqual((self.state / "consumer_projection" / self.consumer).read_text(), body)
        self.assertEqual((self.state / "consumer_projection" / self.provider).read_text(), "def provide(): return 5\n")
        self.assertFalse(final["graph_exported"])
        self.assertFalse(final["approved_tests_observed"])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.pin)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_invalid_guarded_closure_quarantines(self):
        r, x = self.ready()
        apply = self.phases(r, x, "def invalid(:\n")
        self.assertIn("fixed post-apply validation failed", self.cli("apply", apply, rc=2))
        status = self.run_cpc("implementation-status","--state",self.state)["consumer_progress"]
        self.assertEqual(status["status"], "consumer_apply_quarantined")
        self.assertIsNone(status["final_projection"])
        self.assertIn("never replay", self.cli("apply", apply | {"event_id":"retry"}, rc=2))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_missing_consumer_guard_never_applies_or_retries(self):
        r, x = self.ready()
        approval = self.phases(r, x, "X=9\n")
        a = argparse.Namespace(repo=self.repo, state=self.state,
                               input=self.save("consumer-apply", approval),
                               observed_sender=approval["actor"], observed_event=approval["event_id"],
                               action="implementation-consumer-apply")
        with patch("roadmap.implementation_provider.run_private", side_effect=FileNotFoundError("guard unavailable")):
            with self.assertRaisesRegex(FileNotFoundError, "guard unavailable"):
                handoff.access(a)
        status = self.run_cpc("implementation-status", "--state", self.state)["consumer_progress"]
        self.assertEqual(status["status"], "consumer_apply_quarantined")
        self.assertEqual((self.state / "consumer_projection" / self.consumer).read_text(),
                         (self.repo / self.consumer).read_text())
        self.assertFalse((self.state / "consumer_guard.db").exists())
        self.assertIn("never replay", self.cli("apply", approval | {"event_id": "retry"}, rc=2))

    def test_large_consumer_uses_guarded_stdin_only_with_explicit_policy(self):
        r, x = self.ready()
        body = "# consumer-no-echo-" + "x" * 66_000 + "\nRESULT=8\n"
        apply = self.phases(r, x, body)
        self.assertIn("payload exceeded", self.cli("apply", apply, rc=2))
        self.assertFalse((self.state / "consumer_projection").exists())
        guarded = self.cli("apply", apply | {"transfer":"bounded-stdin-v1"})
        self.assertEqual(guarded["status"], "consumer_awaiting_independent_settlement")
        self.assertNotIn("consumer-no-echo", str(guarded))
        self.assertEqual((self.state / "consumer_projection" / self.consumer).read_text(), body)
        self.assertEqual(self.git("status", "--porcelain"), "")
