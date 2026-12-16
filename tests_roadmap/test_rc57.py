from pathlib import Path
import json
import sys
import tempfile
import subprocess
import unittest
from roadmap.rc56 import sync
from roadmap.rc57 import assess


class Impact(unittest.TestCase):
    def test_multi_hop_signature_and_body_only_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(["git", "init", "-q", temp], check=True)
            for file, text in {
                "api.py": "def read(x=1): return x",
                "adapter.py": "from api import read",
                "app.py": "import adapter",
                "unrelated.py": "pass",
            }.items():
                (root / file).write_text(text)
            subprocess.run(["git", "-C", temp, "add", "."], check=True)
            before = sync(root)
            (root / "api.py").write_text("def read(*, x=1): return x")
            after = sync(root, before)
            report = assess(before, after, ["api", "adapter"])
            self.assertEqual(report["changes"], [{"module": "api", "symbol": "read", "kind": "signature-changed"}])
            self.assertEqual(report["impacted"], ["adapter", "api", "app"])
            self.assertEqual(report["uncovered"], ["app"])
            self.assertEqual(report["directly_impacted"], ["adapter"])
            self.assertEqual(report["transitive_only"], ["app"])
            self.assertFalse(report["coverage_satisfies_static_graph"])
            (root / "api.py").write_text("def read(*, x=1): return x * 2")
            body_change = assess(after, sync(root, after))
            self.assertEqual(body_change["changes"], [])
            self.assertEqual(body_change["impacted"], report["impacted"])
            self.assertIsNone(body_change["uncovered"])
            (root / "api.py").unlink()
            self.assertIn("app", assess(after, sync(root, after))["impacted"])

    def test_class_method_detail(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(["git", "init", "-q", temp], check=True)
            path = root / "api.py"
            path.write_text("class Client:\n def read(self, x): pass")
            subprocess.run(["git", "-C", temp, "add", "."], check=True)
            before = sync(root)
            path.write_text("class Client:\n def read(self, *, x): pass\n def close(self): pass")
            finding, = assess(before, sync(root, before))["changes"]
            self.assertEqual(finding["symbol"], "Client")
            self.assertEqual(finding["public_methods"], [
                {"symbol": "close", "kind": "added"},
                {"symbol": "read", "kind": "signature-changed"},
            ])

    def test_matching_import_priority_stale_and_dynamic_uncertainty(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(["git", "init", "-q", temp], check=True)
            for name, source in {
                "api": "def read(x): pass\ndef unrelated(): pass",
                "exact": "from api import read as read_data",
                "unrelated": "from api import unrelated",
                "qualified": "import api as services\nservices.read(1)",
                "dynamic": "import api\ngetattr(api, 'read')(1)\n__import__('another')",
                "stale": "from api import read",
            }.items():
                (root / (name + ".py")).write_text(source)
            subprocess.run(["git", "-C", temp, "add", "."], check=True)
            before = sync(root)
            (root / "api.py").write_text("def read(*, x): pass\ndef unrelated(): pass\ndef extra(): pass")
            after = sync(root, before)
            (root / "stale.py").write_text("from api import unrelated")
            r = assess(before, after, root=root)
            self.assertEqual(r["priority_modules"], ["exact", "qualified"])
            self.assertEqual({e["interface"] for e in r["priority_evidence"]}, {"api.read"})
            self.assertEqual(r["priority_evidence_unknown"], {"stale.py": "source differs from snapshot"})
            self.assertIn("dynamic.py", r["uncertain"])
            self.assertIn("unrelated", r["impacted"])
            self.assertIn({"module": "api", "symbol": "extra", "kind": "added"}, r["changes"])
            old_file, new_file = root / "before.json", root / "after.json"
            old_file.write_text(json.dumps(before))
            new_file.write_text(json.dumps(after))
            report = subprocess.check_output([sys.executable, "-B", "-m", "roadmap.rc57",
                                              str(old_file), str(new_file), "--root", temp])
            self.assertEqual(json.loads(report), r)

    def test_newly_ambiguous_api_not_collapsed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(["git", "init", "-q", temp], check=True)
            (root / "api.py").write_text("def f(): pass")
            (root / "client.py").write_text("from api import f")
            subprocess.run(["git", "-C", temp, "add", "."], check=True)
            before = sync(root)
            (root / "src").mkdir()
            (root / "src/api.py").write_text("def f(x): pass")
            subprocess.run(["git", "-C", temp, "add", "."], check=True)
            r = assess(before, sync(root, before), root=root)
            self.assertEqual(r["ambiguous_modules"], ["api"])
            self.assertEqual(r["changes"], [{"module": "api", "kind": "ambiguous-interface"}])
            self.assertEqual(r["impacted"], ["api", "client"])
            self.assertEqual(r["priority_modules"], [])
