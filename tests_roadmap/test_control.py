import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from roadmap.rc56 import sync
from roadmap.rc58 import Ledger


class ReviewTests(unittest.TestCase):
    def test_real_cli_cross_component_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()

            def write(path, source):
                (root / path).write_text(source, encoding="utf-8")

            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write("core.py", "def pages(n):\n    return [n]\n")
            write("view.py", "from core import pages\n")
            write("render.py", "import view\n")
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            prior = base / "before.json"
            prior.write_text(json.dumps(sync(root)))
            write("core.py", "def pages(n, *, wrap=False):\n    return [n]\n")
            db = base / "memory.sqlite3"
            ledger = Ledger(db)
            ledger.record(project="paging", key="stable", kind="requirement", value="Never change defaults",
                          source="review-1", approved_by="owner")
            ledger.record(project="paging", module="core", key="wrap", kind="decision", value="Wrap is opt-in",
                          source="review-2", approved_by="owner")
            ledger.record(project="other", key="stable", kind="preference", value="Unrelated",
                          source="review-3", approved_by="owner")
            request = base / "request.json"
            request.write_text(json.dumps({
                "project": "paging", "module": "core", "covered": ["core", "view"],
                "dispatch": {"tasks": [{"id":"wrap","approved":True,"checks":["preview"],"writes":["core.py"],
                                         "requires":["python"]}],
                             "profiles": [{"id":"small","capabilities":["python"],"rank":1,"cost":2}],
                             "budget":2}}))
            before_memory = db.read_bytes()
            out = json.loads(subprocess.check_output([
                sys.executable, "-B", "-m", "roadmap.control", str(root), str(request),
                "--previous", str(prior), "--ledger", str(db)], text=True))
            self.assertEqual(out["mode"], "review-only")
            self.assertEqual(out["architecture"]["delta"]["reused"], 2)
            self.assertEqual(out["impact"]["uncovered"], ["render"])
            self.assertEqual([x["key"] for x in out["active_constraints"]], ["stable", "wrap"])
            self.assertEqual(out["routing"]["assigned"]["wrap"]["profile"], "small")
            self.assertFalse((root / "plan.json").exists())
            self.assertEqual(db.read_bytes(), before_memory)
