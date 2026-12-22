import unittest
from textwrap import dedent

import test_organization_entrypoints as old


class FieldFlowTest(unittest.TestCase):
    setUp = old.PackagingEntrypointsTest.setUp
    write = old.PackagingEntrypointsTest.write
    meta = old.PackagingEntrypointsTest.meta
    git = old.PackagingEntrypointsTest.git
    commit = old.PackagingEntrypointsTest.commit
    cli = old.PackagingEntrypointsTest.cli
    edges = old.PackagingEntrypointsTest.edges

    def fixture(self, extra="", group="sample.plugins", key="ep.name", loader="self.items[name].load()"):
        self.write("app/main.py", dedent(f"""
            from importlib.metadata import EntryPoint, entry_points
            class Loader:
                GROUP = "{group}"
                items: dict[str, EntryPoint] = {{}}
                @staticmethod
                def points():
                    return entry_points(group=Loader.GROUP)
                def initialize(self):
                    for ep in Loader.points():
                        self.items[{key}] = ep
                def load_plugin(self, name):
                    return {loader}
                def list_plugins(self):
                    return [ep.name for ep in entry_points(group=Loader.GROUP)]
        """) + extra)

    def test_typed_field_queries_anchors_and_runtime_unknown(self):
        self.fixture()
        self.commit()
        a = self.cli()
        self.assertEqual({"start","other"}, {c["evidence"][0]["name"] for c in self.edges(a)})
        self.assertTrue(any(u["reason"] == "entrypoint_cache_runtime_order_or_external_mutation_unknown" for u in a["unknown"]))
        by_line = [u["line"] for u in a["unknown"] if u["reason"] == "entrypoint_query_observed_not_evidence_of_load" and u["path"] == "app/main.py"]
        self.assertEqual(len(by_line), 2)
        for c in self.edges(a):
            lines = {e["line"] for e in c["supporting_evidence"] if e["path"] == "app/main.py"}
            self.assertTrue({4,7,9,10} <= lines)
            self.assertIn("source_python_entrypoint", c["relation_kind"])

    def test_mutation_and_wrong_key_do_not_supply_edges(self):
        for extra, key in [(
                "\n    def release(self, name):\n        del self.items[name]\n", "ep.name"), ("", "'alias'")]:
            with self.subTest(key=key, mutation=extra):
                self.fixture(extra=extra,key=key)
                self.commit()
                a = self.cli()
                self.assertEqual([], self.edges(a))
                self.assertTrue(any(u["reason"] == "entrypoint_typed_cache_write_or_group_unproved" for u in a["unknown"]))

    def test_cache_escape_is_not_an_infallible_typed_store(self):
        self.fixture(extra="\n    def exported_cache(self):\n        return self.items\n")
        self.commit()
        self.assertEqual([], self.edges())

    def test_query_only_and_direct_name_filter(self):
        self.write("app/main.py", """
            from importlib.metadata import entry_points as ep
            def data():
                return [x.name for x in ep(group="sample.plugins")]
            def launch():
                return ep(group="sample.plugins", name="start")[0].load()
        """)
        self.commit()
        a = self.cli()
        c, = self.edges(a)
        self.assertEqual("start", c["evidence"][0]["name"])
        self.assertEqual(2, len([u for u in a["unknown"] if u["reason"] == "entrypoint_query_observed_not_evidence_of_load" and u["path"] == "app/main.py"]))

    def test_read_only_enumeration_no_load_edge(self):
        self.fixture(loader="self.items[name].value")
        self.commit()
        a = self.cli()
        self.assertEqual([], self.edges(a))
        self.assertTrue(any(u["reason"] == "entrypoint_query_observed_not_evidence_of_load" for u in a["unknown"]))
