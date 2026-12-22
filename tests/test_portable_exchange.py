"""Standalone path, trusted role binding, no source checkout mutation."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys

import test_implementation_consumer as legacy
from roadmap.implementation_provider import PROFILE
from roadmap.requirement_intake import sha


PACKAGE = Path(__file__).absolute().parents[1]
BINDINGS = "attempt_id trial_id offer_id role worker source_commit source_tree proposed_path".split()


class Portable(legacy.Consumer):
    test_independent_guard_and_full_approved_projection = None
    test_invalid_guarded_closure_quarantines = None
    test_missing_consumer_guard_never_applies_or_retries = None
    test_large_consumer_uses_guarded_stdin_only_with_explicit_policy = None

    def run_cpc(self, *args, rc=0):
        cwd = self.base
        env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "PYTHONNOUSERSITE": "1"}
        exe = [os.environ["CPC_TEST_ENTRY"]] if "CPC_TEST_ENTRY" in os.environ else [
            sys.executable, "-B", str(PACKAGE / "cpc.py")]
        result = subprocess.run([*exe, *map(str, args)], cwd=cwd, env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, rc, result.stderr)
        return json.loads(result.stdout) if result.stdout else result.stderr

    def authorize_projection(self):
        self.contract["roles"]["consumer"]["read_paths"] = [self.provider]
        self.contract_review["contract_id"] = sha(self.contract)
        self.policy.update(contract_id=sha(self.contract), contract_review_id=sha(self.contract_review))
        self.save("contract", self.contract)
        self.save("contract-review", self.contract_review)
        self.save("policy", self.policy)
        return self.open()

    def issue(self, card, worker, name, *, rc=0):
        job = self.base / f"{name}.json"
        result = self.run_cpc("exchange-issue", "--state", self.state,
                              "--card", self.save("card-" + name, card), "--worker", worker,
                              "--job", job, rc=rc)
        return job, result

    def transfer(self, job, response, worker, *, rc=0, trust=True):
        return self.run_cpc("exchange-receive", "--repo", self.repo, "--state", self.state,
                            "--job", job, "--response", response, "--observed-worker", worker,
                            *(["--accept-local-supervisor"] if trust else []), rc=rc)

    def worker(self, job, name):
        # A separate real process sees the exchange projection. It derives output
        # only after receiving the actual card and (consumer) provider revision.
        script = """import base64,json,sys
from pathlib import Path
job=json.loads(Path(sys.argv[1]).read_text())
own=job['proposed_path']
files={v['path']:base64.b64decode(v['content_b64']).decode() for v in job['card']['projection']}
if job['role']=='provider':
    body=files[own].replace('return 1', 'return 29')
else:
    provider=next(v for k,v in files.items() if k.endswith('/provider.py'))
    assert 'return 29' in provider
    body=files[own].replace('use(): return provide()', 'use(): return provide() + 1')
Path(sys.argv[2]).write_text(body)
"""
        source = self.base / f"{name}.py"
        subprocess.run([sys.executable, "-I", "-c", script, job, source], cwd=self.base,
                       env={"PATH": os.environ["PATH"]}, check=True, timeout=5)
        response = self.base / f"{name}-response.json"
        self.run_cpc("exchange-result", "--job", job, "--source", source, "--response", response)
        return response, source.read_text()

    def test_portable_full_guarded_roundtrip(self):
        cap = self.run_cpc("capabilities")
        self.assertFalse(cap["native_dispatch"]["claude_code"])
        self.assertFalse(cap["native_dispatch"]["codex"])
        self.require_guard()
        offer = self.authorize_projection()
        job, _ = self.issue(offer, "worker-codex-slot", "provider-job")
        response, provider_source = self.worker(job, "provider")
        result = self.transfer(job, response, "worker-codex-slot")
        self.assertEqual(result["status"], "provider_candidate_attested_not_applied")
        candidate = result["candidate"]
        policy = dict(schema="cpc.disposable-provider-apply-policy.v1", trial_id=offer["trial_id"],
                      offer_id=offer["offer_id"], contract_id=offer["contract_id"], transfer="bounded-stdin-v1",
                      preflight_policy_id=offer["policy_id"], source_commit=self.pin,
                      source_tree=self.tree, candidate_commit=candidate["commit"],
                      candidate_tree=candidate["tree"], path=self.provider, profile=PROFILE,
                      decision="apply_disposable_projection_only", approver="local-apply-approver")
        applied = self.apply(policy)
        rebind = self.release_receipt(self.validation(candidate, offer, applied))["consumer_offer"]
        _, refuse_readonly = self.issue(rebind, "worker-claude-slot", "too-early", rc=2)
        self.assertIn("independently authorized", refuse_readonly)
        work = self.cli("authorize", dict(schema="cpc.consumer-approve-candidate-only.v1", actor="scope-admitter",
                                          event_id="scope", trial_id=offer["trial_id"], offer_id=rebind["offer_id"],
                                          commit=rebind["source_commit"], tree=rebind["source_tree"],
                                          path=self.consumer, provider_review=rebind["independent_receipt_id"],
                                          worker="worker-claude-slot"))
        job, _ = self.issue(work, "worker-claude-slot", "consumer-job")
        response, consumer_source = self.worker(job, "consumer")
        result = self.transfer(job, response, "worker-claude-slot")
        self.assertEqual(result["status"], "consumer_attested_not_applied")
        candidate2 = result["candidate"]
        self.assertEqual(candidate2["base"], candidate["commit"])
        final_commit = dict(commit=candidate2["commit"], tree=candidate2["tree"])
        original_fields = dict(trial_id=offer["trial_id"], offer_id=work["offer_id"])
        apply = self.cli("apply", original_fields | final_commit | dict(
            schema="cpc.consumer-approve-disposable-apply.v1", actor="consumer-apply-admitter",
            event_id="apply-c", path=self.consumer, profile=PROFILE, scope_receipt=work["scope_receipt"],
            transfer="bounded-stdin-v1"))
        final = self.cli("settle", original_fields | final_commit | dict(
            actor="local-independent-final-observer", event_id="settle",
            schema="cpc.consumer-accept-fixed-validation-only.v1",
            validation_id=apply["fixed_validation_id"]))
        self.assertEqual(final["status"], "disposable_projection_settled")
        self.assertEqual(final["final_projection"]["candidate_tree"], candidate2["tree"])
        self.assertEqual((self.state / "consumer_projection" / self.provider).read_text(), provider_source)
        self.assertEqual((self.state / "consumer_projection" / self.consumer).read_text(), consumer_source)
        self.assertFalse(final["approved_tests_observed"])
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.pin)

    def test_reject_unobserved_wrong_role_revision_attempt_path_and_fake_approval(self):
        offer = self.authorize_projection()
        _, tamper = self.issue(offer | {"brief": "not the current exact offer"}, "worker", "tampered", rc=2)
        self.assertIn("not the exact", tamper)
        job, original = self.issue(offer, "worker", "job")
        job2, exported_again = self.issue(offer, "worker", "job-copy")
        self.assertEqual(original["attempt_id"], exported_again["attempt_id"])
        self.assertEqual(job.read_bytes(), job2.read_bytes())
        _, reassigned = self.issue(offer, "imposter", "different-worker", rc=2)
        self.assertIn("cannot reassign", reassigned)
        response, _ = self.worker(job, "provider")
        parsed = json.loads(response.read_bytes())
        self.assertIn("acknowledgment", self.transfer(job, response, "worker", rc=2, trust=False))
        self.assertIn("does not match", self.transfer(job, response, "someone-else", rc=2))
        for key in ("proposed_path", "offer_id", "attempt_id", "role", "source_commit", "source_tree", "worker"):
            bad = self.save("bad", parsed | {key: "changed"})
            self.assertIn("does not bind", self.transfer(job, bad, "worker", rc=2), key)
        fake = self.save("fake-approval", parsed | {"approve": True})
        self.assertIn("cannot approve", self.transfer(job, fake, "worker", rc=2))
        invalid = self.save("invalid", parsed | {"content_b64": base64.b64encode(b"def invalid(:\n").decode()})
        self.assertIn("syntax", self.transfer(job, invalid, "worker", rc=2))
        untouched = self.run_cpc("implementation-status", "--state", self.state)
        self.assertEqual(untouched["status"], "awaiting_host_readonly_claim")
        accepted = self.transfer(job, response, "worker")
        self.assertEqual(accepted["candidate"]["changed_paths"], [self.provider])
        self.assertIn("not accepting", self.transfer(job, response, "worker", rc=2))
        self.assertEqual(self.git("status", "--porcelain"), "")
