import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest


class PackagingEntrypointsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "subject"
        self.root.mkdir()
        self.state = self.root.parent / "state.sqlite"
        self.git("init", "-q")
        self.write("app/__init__.py", "")
        self.write("apps/__init__.py", "")
        self.write("apps/work.py", "def create(): return 1\n")
        self.write("apps/other.py", "class Thing: pass\n")
        self.write("app/reader.py", """
            from importlib.metadata import entry_points as choices
            GROUP = "sample.plugins"
            def get():
                return choices(group=GROUP)
        """)
        self.write("app/main.py", """
            from app.reader import get as plugin_group
            def launch(name):
                entries = [entry for entry in plugin_group() if entry.name == name]
                if entries:
                    return entries[0].load()
        """)
        self.meta("""
            [project.entry-points."sample.plugins"]
            start = 'apps.work:create'
            other = 'apps.other:Thing'
            external = 'other_provider.pkg:factory'
            missing = 'apps.work:unknown'
            [project.entry-points."sample.unused"]
            start = 'apps.other:Thing'
        """)

    def write(self, path, data):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(textwrap.dedent(data).lstrip("\n"))

    def meta(self, data):
        self.write("pyproject.toml", data)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True).stdout

    def commit(self):
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")

    def cli(self, op="scan", with_meta=True):
        argv = [sys.executable, "-B", "-m", "roadmap.organize", op, str(self.root)]
        if op != "scan":
            argv += [str(self.state)]
        if op in {"scan", "sync"}:
            argv += ["--scope", "app", "--scope", "apps"]
            if with_meta:
                argv += ["--scope", "pyproject.toml"]
        if op == "dispatch":
            argv += ["--changed-only"]
        p = subprocess.run(argv, capture_output=True, text=True)
        self.assertEqual(0, p.returncode, p.stderr)
        return json.loads(p.stdout)

    def edges(self, a=None):
        a = self.cli() if a is None else a
        return [x for x in a["contracts"].values() if x.get("relation_kind") == "source_python_entrypoint"]

    def test_local_decl_helper_and_exact_git_authorization(self):
        self.commit()
        a = self.cli()
        self.assertEqual(a, self.cli())
        self.assertEqual({"start", "other"}, {c["evidence"][0]["name"] for c in self.edges(a)})
        self.assertEqual({"sample.plugins"}, {c["evidence"][0]["group"] for c in self.edges(a)})
        for contract in self.edges(a):
            e, = contract["evidence"]
            for node in [e["consumer"], e["provider"], e["declaration"], *contract["supporting_evidence"]]:
                self.assertEqual(node["blob"], self.git("rev-parse", f"HEAD:{node['path']}").strip())
            self.assertIn("runtime precedence", contract["condition"])
        self.assertEqual({"external", "missing"}, {o["name"] for o in a["unknown"] if o["reason"] in {"entrypoint_local_object_unresolved","entrypoint_external_or_out_of_scope_target_unverified"}})
        self.assertTrue(any(o["reason"] == "entrypoint_runtime_installation_and_precedence_unknown" for o in a["unknown"]))

    def test_without_approved_metadata_no_declaration_is_parsed(self):
        self.meta("deliberate invalid")
        self.commit()
        a = self.cli(with_meta=False)
        self.assertEqual([], self.edges(a))
        self.assertFalse(any(o["path"] == "pyproject.toml" for o in a["unknown"]))
        self.assertIn("invalid_pyproject_entrypoints_source", {o["reason"] for o in self.cli()["unknown"]})

    def test_new_unpermitted_metadata_in_nested_project_not_read(self):
        self.write("app/pyproject.toml", "this nested TOML should not be scanned")
        self.commit()
        a = self.cli(with_meta=False)
        self.assertEqual([], self.edges(a))
        self.assertFalse(any(o["path"] == "app/pyproject.toml" for o in a["unknown"]))

    def test_metadata_oversize_preserves_diagnostic_but_no_edges(self):
        self.meta("#" + "x" * 66000)
        self.commit()
        a = self.cli()
        self.assertEqual([], self.edges(a))
        self.assertIn("entrypoint_metadata_too_large", {o["reason"] for o in a["unknown"]})

    def test_fake_comment_and_multiline_string_no_line_claim(self):
        self.meta("""
        [tool.demo]
        multiline = '''
        [project.entry-points."sample.plugins"]
        start = 'apps.work:create'
        '''
        # [project.entry-points."sample.plugins"]
        # start = 'apps.work:create'
        """)
        self.commit()
        self.assertEqual([], self.edges())

    def test_declared_but_unused_group_and_missing_load(self):
        self.write("app/main.py", """
            from app.reader import get as plugin_group
            def launch(name):
                entries = [entry for entry in plugin_group() if entry.name == name]
                if entries:
                    return entries[0]
        """)
        self.commit()
        self.assertEqual([], self.edges())

    def test_forged_lookup_or_shadowed_helper_is_not_metadata(self):
        self.write("app/main.py", """
            from app.reader import get as plugin_group
            def launch(name, plugin_group):
                entries = [entry for entry in plugin_group() if entry.name == name]
                if entries:
                    return entries[0].load()
        """)
        self.commit()
        self.assertEqual([], self.edges())

    def test_loop_literal_name_and_import_alias(self):
        self.write("app/main.py", """
            import importlib.metadata as metadata
            def launch():
                for item in metadata.entry_points(group="sample.plugins"):
                    if item.name == "start":
                        return item.load()
        """)
        self.commit()
        c, = self.edges()
        self.assertEqual("start", c["evidence"][0]["name"])

    def test_target_change_reopens_only_matching_review_roles(self):
        self.commit()
        left = self.cli("sync")
        self.write("apps/work.py", "def create(): return 2\n")
        self.commit()
        right = self.cli("sync")
        l, = [c for c in self.edges(left["analysis"]) if c["evidence"][0]["name"] == "start"]
        r, = [c for c in self.edges(right["analysis"]) if c["evidence"][0]["name"] == "start"]
        self.assertEqual(l["contract_id"], r["contract_id"])
        self.assertNotEqual(l["fingerprint"], r["fingerprint"])
        self.assertEqual(2, len(right["new_or_changed"]))
        offered = self.cli("dispatch")["requests"]
        self.assertEqual(2, len(offered))
        self.assertEqual({r["contract_id"]}, {q["contract"] for q in offered})
        consumer, = [q for q in offered if q["side"] == "consumer"]
        self.assertEqual(["app/main.py", "app/reader.py", "pyproject.toml"], consumer["scope"])


if __name__ == "__main__":
    unittest.main()
