import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from roadmap.rc58 import Ledger


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db = Path(self.directory.name) / "memory.db"
        self.ledger = Ledger(self.db)
        self.entry = dict(project="demo", key="policy", kind="requirement",
                          value="No default change", source="approval-1", approved_by="owner")

    def test_revision_revocation_and_reload(self):
        self.ledger.record(**self.entry)
        self.ledger.record(**(self.entry | dict(value="Preserve the existing default", expected=1)))
        revoked = self.ledger.revoke(project="demo", key="policy", expected=2,
                                     source="approval-3", approved_by="owner")
        self.assertIsNone(revoked["value"])
        reloaded = Ledger(self.db)
        self.assertEqual(reloaded.active("demo"), [])
        self.assertEqual([r["revision"] for r in reloaded.history("demo", "policy")], [1, 2, 3])
        self.assertEqual(reloaded.history("demo", "policy")[2]["source"], "approval-3")

    def test_scope_isolation(self):
        self.ledger.record(**self.entry)
        self.ledger.record(**(self.entry | dict(value="View API", module="view")))
        self.ledger.record(**(self.entry | dict(value="Other project", project="other")))
        self.assertEqual([r["value"] for r in self.ledger.active("demo", "view")], ["View API"])
        self.assertEqual([r["value"] for r in self.ledger.active("demo")], [self.entry["value"]])

    def test_refuse_invalid_and_stale_writes(self):
        self.ledger.record(**self.entry)
        for patch in (dict(value="Changed"), dict(expected=1, kind="preference"),
                      dict(expected=True), dict(expected=1), dict(approved_by="")):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.ledger.record(**(self.entry | patch))
        self.assertEqual(len(self.ledger.history("demo", "policy")), 1)

    def test_cli(self):
        cmd = [sys.executable, "-B", "-m", "roadmap.rc58", str(self.db)]
        subprocess.run(cmd + ["record", "demo", "alias", "--kind", "preference",
                               "--value", "Keep the alias", "--source", "approval-1",
                               "--approved-by", "owner"], check=True, capture_output=True)
        rows = subprocess.check_output(cmd + ["active", "demo"], text=True)
        self.assertEqual(json.loads(rows)[0]["value"], "Keep the alias")

    def test_context_scope_provenance_digest_and_no_write(self):
        ledger = self.ledger
        ledger.record(**self.entry)
        ledger.record(**(self.entry | dict(key="render", value="Use list marker", module="view")))
        ledger.record(**(self.entry | dict(key="other", value="Unrelated", module="view_extra")))
        ledger.record(**(self.entry | dict(key="other", value="Foreign", project="demo_extra")))
        ledger.record(**(self.entry | dict(value="Current policy", expected=1, source="approval-2")))
        ledger.record(**(self.entry | dict(key="retired", value="Old private summary")))
        ledger.revoke(project="demo", key="retired", expected=1, source="removed", approved_by="owner")
        before = self.db.read_bytes()
        ctx = Ledger(self.db, read_only=True).context("demo", "view")
        self.assertEqual([x["value"] for x in ctx["entries"]], ["Current policy", "Use list marker"])
        self.assertEqual(ctx["entries"][0]["source"], "approval-2")
        self.assertEqual(ctx["entries"][0]["approved_by"], "owner")
        self.assertEqual(ctx["entries"][0]["revision"], 2)
        self.assertNotIn("recorded_at", ctx["entries"][0])
        cmd = [sys.executable, "-B", "-m", "roadmap.rc58", str(self.db)]
        self.assertEqual(json.loads(subprocess.check_output(cmd + ["context", "demo", "--module", "view"])), ctx)
        self.assertEqual(before, self.db.read_bytes())
        self.assertNotEqual(ctx["digest"], ledger.context("demo", "view-extra")["digest"])
        self.assertNotEqual(ledger.context("demo", "x")["digest"], ledger.context("demo", "y")["digest"])

    def test_context_refuses_conflict_until_revoked(self):
        ledger = self.ledger
        ledger.record(**self.entry)
        ledger.record(**(self.entry | dict(module="view", value="Conflicting or redundant")))
        with self.assertRaisesRegex(ValueError, "ambiguous cross-scope keys: policy"):
            ledger.context("demo", "view")
        ledger.revoke(project="demo", key="policy", module="view", expected=1,
                      source="approval-2", approved_by="owner")
        self.assertEqual(ledger.context("demo", "view")["entries"][0]["value"], self.entry["value"])

    def test_read_command_does_not_create_missing_database(self):
        missing = Path(self.directory.name) / "missing.db"
        cmd = [sys.executable, "-B", "-m", "roadmap.rc58", str(missing)]
        for args in (["context", "demo"], ["active", "demo"], ["history", "demo", "policy"]):
            self.assertNotEqual(subprocess.run(cmd + args, capture_output=True).returncode, 0)
            self.assertFalse(missing.exists())
