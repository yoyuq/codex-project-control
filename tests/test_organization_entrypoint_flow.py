"""Real organizer CLI fixtures without any execution of synthetic repo code."""
import unittest
import test_organization_entrypoints as old


class EntrypointFlowTest(unittest.TestCase):
    setUp = old.PackagingEntrypointsTest.setUp
    write = old.PackagingEntrypointsTest.write
    meta = old.PackagingEntrypointsTest.meta
    git = old.PackagingEntrypointsTest.git
    commit = old.PackagingEntrypointsTest.commit
    cli = old.PackagingEntrypointsTest.cli
    edges = old.PackagingEntrypointsTest.edges

    def classic_source(self, compare="item.name == name or item.name == name.lower()"):
        self.write("app/main.py", f"""
            import sys
            if sys.version_info < (3, 10):
                from importlib_metadata import entry_points as ep
            else:
                from importlib.metadata import entry_points as ep
            def choose(name):
                if name == "alternate":
                    name = "start"
                try:
                    group = ep(group="sample.plugins")
                    found = [item for item in group if {compare}]
                    return found[0].load()
                except IndexError:
                    return None
        """)

    def test_try_chooser_and_package_reexport(self):
        self.classic_source()
        self.write("apps/__init__.py", "from .work import create as exposed\n")
        self.meta("""
            [project.entry-points."sample.plugins"]
            start = "apps:exposed"
        """)
        self.commit()
        relation, = self.edges()
        e, = relation["evidence"]
        self.assertEqual("apps:exposed", e["symbol"])
        self.assertEqual("apps/work.py", e["provider"]["path"])
        self.assertIn("apps/__init__.py", [a["path"] for a in relation["supporting_evidence"]])

    def test_proven_sink_but_non_name_selector_is_unknown(self):
        self.classic_source("bool(item)")
        self.commit()
        a = self.cli()
        self.assertEqual([], self.edges(a))
        self.assertIn("entrypoint_loader_selection_unproved", {u["reason"] for u in a["unknown"]})

    def test_unapproved_toml_still_reports_proven_sink(self):
        self.classic_source()
        self.commit()
        a = self.cli(with_meta=False)
        self.assertEqual([], self.edges(a))
        relevant = [u for u in a["unknown"] if u["reason"] == "entrypoint_consumed_local_declaration_absent"]
        self.assertEqual(1, len(relevant))
        self.assertEqual("app/main.py", relevant[0]["path"])

    def test_reexport_shadowed_and_external_are_not_proven(self):
        self.classic_source()
        self.write("apps/__init__.py", "from .work import create as exposed\nif choice: exposed = make_other()\n")
        self.meta("""
            [project.entry-points."sample.plugins"]
            start = "apps:exposed"
            foreign = "unavailable:Factory"
        """)
        self.commit()
        a = self.cli()
        self.assertEqual([], self.edges(a))
        self.assertEqual({"start", "foreign"}, {u["name"] for u in a["unknown"] if u["reason"] in {"entrypoint_local_object_unresolved","entrypoint_external_or_out_of_scope_target_unverified"}})
