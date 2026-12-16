import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from roadmap import rc56


class StaticGraph(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True)

    def write(self, name, text, stage=True):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if stage:
            self.git("add", name)

    def test_relative_package_edges_and_cli(self):
        self.write("pkg/__init__.py", "")
        self.write("pkg/api.py", "def value(x=1): pass\n")
        self.write("pkg/client.py", "from . import api\n")
        self.write("entry.py", "import pkg.client\n")
        self.write("untracked.py", "raise SystemExit", stage=False)
        invocation = subprocess.check_output([sys.executable, "-B", "-m", "roadmap.rc56", str(self.root)])
        report = json.loads(invocation)
        self.assertEqual(report["graph"]["pkg.client"], ["pkg", "pkg.api"])
        self.assertEqual(report["graph"]["entry"], ["pkg", "pkg.client"])
        self.assertNotIn("untracked", report["graph"])

    def test_incremental_add_delete_change_and_reuse(self):
        for name in ("a.py", "b.py", "c.py"):
            self.write(name, "pass")
        before = rc56.sync(self.root)
        self.write("a.py", "import c", stage=False)
        (self.root / "b.py").unlink()
        self.write("d.py", "pass")
        with patch.object(rc56, "_facts", wraps=rc56._facts) as parse:
            delta = rc56.sync(self.root, before)["delta"]
        self.assertEqual(parse.call_count, 2)
        self.assertEqual(delta, {"added": ["d.py"], "changed": ["a.py"], "deleted": ["b.py"], "reused": 1})

    def test_static_unknowns_and_unsafe_paths(self):
        self.write("bad.py", "def")
        self.write("dynamic.py", 'raise RuntimeError("not executed")\n__import__("test")')
        self.write("link.py", "pass")
        file = self.root / "link.py"
        file.unlink()
        file.symlink_to("/etc/passwd")
        result = rc56.sync(self.root)
        self.assertEqual(result["unknowns"]["bad.py"], ["could not parse"])
        self.assertIn("dynamic dependency", result["unknowns"]["dynamic.py"][0])
        self.assertIn("link.py", result["unknowns"])
        self.assertNotIn("link", result["graph"])

    def test_monorepo_namespace_configured_root_and_ambiguous_module(self):
        self.write("services/a/pyproject.toml", '[tool.setuptools]\npackage-dir = {"" = "lib"}\n')
        self.write("services/a/lib/corp/api.py", "def read(): pass")
        self.write("services/a/lib/corp/conflict.py", "pass")
        self.write("services/b/pyproject.toml", "[project]\nname = 'worker'\n")
        self.write("services/b/src/corp/worker.py", "from . import api, conflict")
        self.write("services/b/src/corp/conflict.py", "pass")
        self.write("apps/web/package.json", '{"name":"web"}')
        first = json.loads(subprocess.check_output([sys.executable, "-B", "-m", "roadmap.rc56", str(self.root)]))
        self.assertEqual(first["graph"]["corp.worker"], ["corp.api"])
        self.assertNotIn("corp.conflict", first["graph"])
        self.assertEqual(len(first["ambiguous_modules"]["corp.conflict"]), 2)
        path = "services/b/src/corp/worker.py"
        self.assertIn("ambiguous import: corp.conflict", first["unknowns"][path])
        self.assertEqual(first["path_components"][path], "services/b")
        self.assertEqual(first["manifest_inventory"]["apps/web/package.json"]["kind"], "javascript")
        self.git("mv", path, "services/b/src/corp/renamed.py")
        renamed = rc56.sync(self.root, first)
        self.assertEqual(renamed["delta"]["deleted"], [path])
        self.assertEqual(renamed["delta"]["added"], ["services/b/src/corp/renamed.py"])
        self.assertNotIn("corp.worker", renamed["graph"])
        self.assertEqual(renamed["graph"]["corp.renamed"], ["corp.api"])

    def test_manifest_changes_module_identity_without_source_reparse(self):
        self.write("svc/pyproject.toml", "[project]\nname = 'service'\n")
        self.write("svc/lib/pkg/core.py", "pass")
        first = rc56.sync(self.root)
        self.assertIn("lib.pkg.core", first["graph"])
        self.write("svc/pyproject.toml", '[tool.setuptools]\npackage-dir = {"" = "lib"}', stage=False)
        with patch.object(rc56, "_facts", wraps=rc56._facts) as parse:
            second = rc56.sync(self.root, first)
        self.assertEqual(parse.call_count, 0)
        self.assertIn("pkg.core", second["graph"])
        self.assertEqual(second["delta"]["changed"], ["svc/lib/pkg/core.py"])
