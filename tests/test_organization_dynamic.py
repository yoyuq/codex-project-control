import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest


class DynamicOrganizerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()
        self.state = self.root.parent / "state.sqlite"
        self.git("init", "-q")
        for path in ("app/__init__.py", "plugins/__init__.py"):
            self.write(path, "")
        self.write("plugins/ok.py", "def worker(): return 1\n")
        self.write("plugins/other.py", "def worker(): return 2\n")
        self.write("app/registry.py", """
            TABLE = {'go': ('plugins.ok', 'label'), 'absent': ('nope.missing', 'label'),
                     'computed': (unknown_target, 'label')}
        """)

    def write(self, p, data):
        f = self.root / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(textwrap.dedent(data).lstrip("\n"))

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True).stdout

    def save(self):
        self.git("add", ".")
        self.git("-c", "user.name=QA", "-c", "user.email=qa@example.invalid", "-c",
                 "commit.gpgsign=false", "commit", "-qm", "fixture")

    def organize(self, cmd="scan"):
        argv = [sys.executable, "-B", "-m", "roadmap.organize", cmd, str(self.root)]
        if cmd != "scan":
            argv += [str(self.state)]
        if cmd in {"scan", "sync"}:
            argv += ["--scope", "app", "--scope", "plugins"]
        if cmd == "dispatch":
            argv += ["--changed-only"]
        p = subprocess.run(argv, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    @staticmethod
    def dynamic(a):
        return [c for c in a["contracts"].values() if c.get("relation_kind") == "source_dynamic_import"]

    def runner(self, tail="", head="from app.registry import TABLE"):
        self.write("app/runner.py", head + "\n" + textwrap.dedent("""
            def load(module):
                return __import__(module, None, None, ['worker'])

            def run(name):
                for module, label in TABLE.values():
                    if name == label:
                        return load(module)
        """) + textwrap.dedent(tail))

    def test_registry_decl_flow_loader_and_versioned_git_evidence(self):
        self.runner()
        self.save()
        a = self.organize()
        self.assertEqual(a, self.organize())
        self.assertEqual(1, len(self.dynamic(a)))
        c, = self.dynamic(a)
        ev, = c["evidence"]
        self.assertEqual("plugins.ok", ev["symbol"])
        self.assertEqual("app/runner.py", ev["consumer"]["path"])
        self.assertEqual("app/registry.py", ev["declaration"]["path"])
        self.assertEqual("plugins/ok.py", ev["provider"]["path"])
        self.assertTrue(any(u.get("symbol") == "nope.missing" and u["reason"] == "dynamic_import_target_unresolved" for u in a["unknown"]))
        self.assertTrue(any(u["reason"] == "registry_target_dynamic_expression" for u in a["unknown"]))
        for role in c["supporting_evidence"] + [ev["consumer"], ev["provider"]]:
            self.assertEqual(role["blob"], self.git("rev-parse", f"HEAD:{role['path']}").strip())
            self.assertGreater(role["line"], 0)
        self.assertFalse(c["intra_module"])

    def test_real_git_delta_reopens_only_affected_contract(self):
        self.runner()
        self.write("app/plain.py", "import plugins.other\n")
        self.save()
        a = self.organize("sync")
        c, = self.dynamic(a["analysis"])
        self.write("plugins/ok.py", "def worker(): return 4\n")
        self.save()
        b = self.organize("sync")
        c2, = self.dynamic(b["analysis"])
        self.assertEqual(c["contract_id"], c2["contract_id"])
        self.assertNotEqual(c["fingerprint"], c2["fingerprint"])
        self.assertEqual(2, len(b["new_or_changed"]))
        requests = self.organize("dispatch")["requests"]
        self.assertEqual(2, len(requests))
        self.assertEqual({r["contract"] for r in requests}, {c["contract_id"]})
        consumer, = [r for r in requests if r["side"] == "consumer"]
        self.assertEqual(consumer["scope"], ["app/registry.py", "app/runner.py"])
        self.assertTrue(all(r["constraints"]["write_paths"] == [] and not r["constraints"]["network"] for r in requests))

    def test_unconsumed_and_local_shadowed_registry(self):
        self.runner("""
            def dormant():
                return "plugins.ok"
        """, head="from app.registry import TABLE\nTABLE = {}")
        self.save()
        self.assertEqual([], self.dynamic(self.organize()))

    def test_guarded_registry_rebind_and_mutation(self):
        self.runner("""
            if may_happen:
                TABLE['go'] = ('plugins.other', 'label')
        """)
        self.save()
        self.assertEqual([], self.dynamic(self.organize()))

    def test_loop_and_helper_rebinds(self):
        self.runner("""
            if may_happen:
                load = lambda string: None
        """)
        self.save()
        self.assertEqual([], self.dynamic(self.organize()))

    def test_builtin_and_importlib_object_shadow(self):
        self.runner(head="""
from app.registry import TABLE
import importlib as lib
lib.import_module = unrelated
__import__ = unrelated
""")
        p = self.root / "app/runner.py"
        p.write_text(p.read_text() + "\nlib.import_module('plugins.other')\n")
        self.save()
        self.assertEqual([], self.dynamic(self.organize()))

    def test_literal_loader_alias_and_runtime_entrypoints_unknown(self):
        self.write("app/runner.py", """
            from importlib import import_module as load
            from importlib.metadata import entry_points as installed

            load('plugins.ok')
            load(name_from_settings)
            installed(group='myproject.plugins')
        """)
        self.save()
        a = self.organize()
        c, = self.dynamic(a)
        self.assertEqual(["plugins.ok"], [e["symbol"] for e in c["evidence"]])
        self.assertTrue(any(u["reason"] == "installed_entrypoint_target_unknown" for u in a["unknown"]))

    def test_intra_owner_graph_without_misleading_two_role_jobs(self):
        self.write("app/tools/__init__.py", "")
        self.write("app/tools/child.py", "data = 1\n")
        self.write("app/tools/loader.py", "import importlib\nimportlib.import_module('app.tools.child')\n")
        self.save()
        scan = self.organize("sync")
        c, = self.dynamic(scan["analysis"])
        self.assertTrue(c["intra_module"])
        self.assertEqual([], scan["new_or_changed"])


if __name__ == "__main__":
    unittest.main()
