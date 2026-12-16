import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from roadmap.test_matrix import evaluate, read_pinned


class MatrixTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pins = {}
        self.cfg = {"inventory": str(self.root / "inventory.json"), "receipts": {}}
        self.inv = {"version": 1, "suite": "example", "baseline_revision": "a" * 40,
                    "lanes": {"core": {"runtime": {"os": "Linux", "browser": None}, "cases": ["a"]},
                              "chrome": {"runtime": {"os": "Linux", "browser": "chrome"}, "cases": ["b", "c"]},
                              "firefox": {"runtime": {"os": "Linux", "browser": "firefox"}, "cases": ["b", "c"]}}}
        self.save(self.cfg["inventory"], self.inv)
        for role, rev in (("baseline", "a"), ("candidate", "b")):
            self.cfg["receipts"][role] = {}
            for lane, spec in self.inv["lanes"].items():
                path = str(self.root / f"{role}-{lane}.json")
                self.cfg["receipts"][role][lane] = path
                self.save(path, {"version": 1, "suite": "example", "lane": lane,
                                 "revision": rev * 40, "run_id": uuid4().hex,
                                 "exit_code": 0, "reported_tests": len(spec["cases"]),
                                 "runtime": spec["runtime"], "stdout_sha256": "0"*64,
                                 "stderr_sha256": "0"*64,
                                 "tests": [{"id": i, "outcome": "passed"} for i in spec["cases"]]})

    def save(self, path, data):
        raw = json.dumps(data).encode()
        Path(path).write_bytes(raw)
        self.pins[path] = hashlib.sha256(raw).hexdigest()

    def edit(self, role, lane, fn, repin=True):
        p = self.cfg["receipts"][role][lane]
        d = json.loads(Path(p).read_bytes())
        fn(d)
        if repin:
            self.save(p, d)
        else:
            Path(p).write_text(json.dumps(d))

    def check(self):
        return evaluate(self.cfg, self.pins, "b"*40)

    def test_pass(self):
        self.assertEqual(self.check()["lanes"]["candidate"]["chrome"]["passed"], 2)

    def test_cross_browser_union_cannot_hide_errors(self):
        self.edit("candidate", "chrome", lambda d: d["tests"][1].update(outcome="skipped"))
        self.edit("candidate", "firefox", lambda d: d["tests"][0].update(outcome="skipped"))
        with self.assertRaisesRegex(ValueError, "candidate/chrome: non-passing case"):
            self.check()

    def test_fail_and_xfail_are_not_pass(self):
        for value in ("failed", "expected_failure", "error", "unexpected_success"):
            with self.subTest(value=value):
                self.edit("candidate", "chrome", lambda d: d["tests"][0].update(outcome=value))
                with self.assertRaisesRegex(ValueError, "non-passing case"):
                    self.check()

    def test_duplicate_and_dropped_with_unchanged_count(self):
        self.edit("candidate", "firefox", lambda d: d["tests"][1].update(id="b"))
        with self.assertRaisesRegex(ValueError, "duplicate case"):
            self.check()

    def test_same_count_but_wrong_test(self):
        self.edit("candidate", "firefox", lambda d: d["tests"][1].update(id="not-c"))
        with self.assertRaisesRegex(ValueError, "case inventory drift"):
            self.check()

    def test_wrong_revision_or_runtime(self):
        self.edit("candidate", "core", lambda d: d.update(revision="e"*40))
        with self.assertRaisesRegex(ValueError, "wrong suite, lane or revision"):
            self.check()
        self.edit("candidate", "core", lambda d: d.update(revision="b"*40, runtime={"os":"Windows"}))
        with self.assertRaisesRegex(ValueError, "runtime differs"):
            self.check()

    def test_missing_lane(self):
        del self.cfg["receipts"]["candidate"]["firefox"]
        with self.assertRaisesRegex(ValueError, "required receipt lanes"):
            self.check()

    def test_unpinned_mutation(self):
        self.edit("baseline", "core", lambda d: d.update(exit_code=1), repin=False)
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            self.check()

    def test_failed_process_with_passing_rows(self):
        self.edit("candidate", "core", lambda d: d.update(exit_code=1))
        with self.assertRaisesRegex(ValueError, "nonzero runner exit"):
            self.check()

    def test_reused_run_id(self):
        a = json.loads(Path(self.cfg["receipts"]["baseline"]["core"]).read_text())
        self.edit("candidate", "core", lambda d: d.update(run_id=a["run_id"]))
        with self.assertRaisesRegex(ValueError, "reused run ID"):
            self.check()

    def test_duplicate_json_keys_are_rejected_even_if_pinned(self):
        file = str(self.root / "dup.json")
        bytes_ = b'{"lane":"core","lane":"chrome"}'
        Path(file).write_bytes(bytes_)
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            read_pinned(file, {file: hashlib.sha256(bytes_).hexdigest()})

    def retry_review(self):
        original = json.loads(Path(self.cfg["receipts"]["baseline"]["firefox"]).read_text())
        replacement = original["run_id"]
        original.update(run_id=uuid4().hex, exit_code=1)
        original["tests"][0]["outcome"] = "failed"
        p = str(self.root / "first.json")
        self.save(p, original)
        row = {"role": "baseline", "lane": "firefox", "receipt": p,
               "replacement_run_id": replacement, "rationale": "Isolated full-suite rerun; kept original."}
        self.cfg["retry_review"] = [row]
        return row

    def test_failed_attempt_is_retained_in_proof(self):
        row = self.retry_review()
        item, = self.check()["reviewed_retries"]
        self.assertEqual(item["prior_receipt_sha256"], self.pins[row["receipt"]])
        self.assertEqual(item["outcomes"], {"failed": 1, "passed": 1})

    def test_retry_requires_rationale_and_correct_replacement(self):
        row = self.retry_review()
        row["rationale"] = ""
        with self.assertRaisesRegex(ValueError, "retry rationale"):
            self.check()
        row.update(rationale="Repeat full suite.", replacement_run_id="0"*32)
        with self.assertRaisesRegex(ValueError, "retry replacement"):
            self.check()
