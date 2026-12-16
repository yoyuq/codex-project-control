"""RC61: real Git + coordinator IPC with deterministic simulated worker actions."""
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from roadmap.control import review
from roadmap.rc56 import sync
from roadmap.rc58 import Ledger
from roadmap.rc60 import deliver, recover

CLI = Path(__file__).resolve().parents[1] / "project-control/scripts/flow54.py"
FILES = {"core": "logic.py", "render": "view.py", "admin": "admin.py"}
# Embed expectations directly in the trusted acceptance program so they are sealed too.
ACCEPT = """import pathlib, sys
root = pathlib.Path(sys.argv[1])
expected = EXPECTATIONS[int(sys.argv[2])-1]
assert all((root / path).read_text() == value for path, value in expected.items())
"""


class Continuity(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        for file in FILES.values():
            (self.repo / file).write_text("VALUE = 0\n")
        self.git("add", ".")
        self.commit("initial")

    def cmd(self, *args, cwd=None, check=True):
        return subprocess.run(args, cwd=cwd, text=True, capture_output=True, timeout=12, check=check)

    def git(self, *args):
        return self.cmd("git", "-c", "user.name=RC61 Fixture", "-c",
                        "user.email=rc61@example.invalid", *args, cwd=self.repo).stdout.strip()

    def commit(self, msg):
        self.git("commit", "-qam", msg)
        return self.git("rev-parse", "HEAD")

    def cli(self, state, *args, check=True):
        return self.cmd(sys.executable, "-B", str(CLI), str(state), *map(str,args), check=check)

    def plan(self, name, waves, expected, confirmed=True):
        state = self.base / name
        state.mkdir()
        plan = dict(root=str(self.repo), commit=self.git("rev-parse", "HEAD"),
                    modules={"core": dict(paths=[FILES["core"]]),
                             "render": dict(paths=[FILES["render"]], uses=["core"]),
                             "admin": dict(paths=[FILES["admin"]], uses=["core"])},
                    risk="ordinary", confirmed=confirmed, lead="fixturelead",
                    invariants=["Preserve accepted behavior"], retries=0, rounds=waves)
        (state / "plan.json").write_text(json.dumps(plan))
        (state / "accept.py").write_text(ACCEPT.replace("EXPECTATIONS", repr(expected)))
        return state, plan

    def wave(self, mods, *, handoff=False, decisions=()):
        return dict(work={lane: dict(goal=mod, writes=[FILES[mod]], checks=["verify fixture"],
                                     modules=[mod]) for lane, mod in zip(("left", "right"), mods)},
                    covers=list(FILES), decisions=list(decisions), handoff=handoff)

    def state_hashes(self, state):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in state.iterdir() if p.suffix == ".log" or p.name in
                {"plan.json", "accept.py", "events.db"}}

    def block(self, state, epoch, revisions, *, fail=False, carried=(), action=("resume",)):
        command = [sys.executable, "-B", "-m", "roadmap.rc55", str(state), *map(str, action)]
        driver = subprocess.Popen(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            for i, edits in revisions.items():
                receipts = []
                for lane, (file, value) in edits.items():
                    channel = state / f"epoch-{epoch}-{lane}.json"
                    until = time.monotonic()+8
                    while time.monotonic() < until:
                        if channel.exists():
                            card = json.loads(channel.read_text())
                            if card.get("round") == i:
                                break
                        if driver.poll() is not None:
                            self.fail(f"driver stopped before round {i}: {driver.communicate()}")
                        time.sleep(.015)
                    else:
                        self.fail(f"missing round {i} card")
                    if carried:
                        self.assertTrue(set(carried) <= set(card["rules"]))
                    (self.repo / file).write_text(value)
                    if fail:
                        (self.repo / "outside.txt").write_text("scope breach")
                    args = [sys.executable, "-B", str(CLI), str(state),
                            "exchange", str(epoch), lane, card["ticket"], "Fixture work complete"]
                    receipts.append(subprocess.Popen(args, text=True, stdout=subprocess.PIPE,
                                                     stderr=subprocess.PIPE))
                for proc in receipts:
                    try:
                        out, err = proc.communicate(timeout=10)
                        self.assertEqual(proc.returncode, 0, err)
                        self.assertTrue(json.loads(out))
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.communicate()
            out, err = driver.communicate(timeout=10)
            if fail:
                self.assertNotEqual(driver.returncode, 0)
                self.assertIn("out of scope", err)
                return
            self.assertEqual(driver.returncode, 0, err)
            return json.loads(out)
        finally:
            if driver.poll() is None:
                driver.kill()
                driver.communicate()

    def test_unplanned_requirement_requires_new_approval(self):
        preserved = dict(key="page", modules=list(FILES), rule="Retain rendering behavior",
                         why="accepted contract", replaces=None)
        waves = [self.wave(("core","render"), handoff=(i==3),
                           decisions=[preserved] if i==1 else []) for i in range(1,5)]
        value = lambda i: f"VALUE = {i}\n"
        expectation = [dict(logic=value(i), view=value(i), admin=value(0)) for i in range(1,5)]
        expectation = [{f"{key}.py": val for key,val in row.items()} for row in expectation]
        first, _ = self.plan("first", waves, expectation)
        initial_inputs = self.state_hashes(first)
        rounds = {i: {"left":("logic.py",value(i)), "right":("view.py",value(i))}
                  for i in range(1,5)}
        self.assertEqual(self.block(first, 1, {i:rounds[i] for i in (1,2,3)}, action=("start",))["status"], "handoff")
        self.assertEqual(self.block(first, 2, {4:rounds[4]}, carried=("page",), action=("handoff", 1, "successor"))["status"], "closed")
        self.assertEqual(json.loads(self.cli(first, "verify").stdout)["rounds"], 4)
        sealed = self.state_hashes(first)
        self.assertTrue(all(sealed[k]==v for k,v in initial_inputs.items()))
        # This requirement is generated only once the first plan has completed.
        frozen = self.commit("promote accepted phase")
        decision = dict(key="admin", modules=["admin"], rule="Expose admin behavior",
                        why="new owner-approved request", replaces=None)
        scope = [self.wave(("admin",), decisions=[preserved,decision]) for _ in range(2)]
        scope[1]["decisions"] = []
        expected = [dict(expectation[-1], **{"admin.py":value(41+i)}) for i in (1,2)]
        second, requested = self.plan("unapproved", scope, expected, confirmed=False)
        self.assertIn("managed approval required", self.cli(second,"start",check=False).stderr)
        self.assertEqual(requested["commit"],frozen)
        # The review packet does not approve this cross-phase change.
        snapshot = sync(self.repo)
        ledger = Ledger(self.base / "review.sqlite3")
        ledger.record(project="fixture", key="legacy", kind="requirement",
                      value="Preserve the prior rendering result",
                      source="phase-1-review", approved_by="fixture-owner")
        dispatch = dict(tasks=[dict(id="admin", approved=False, checks=["new-acceptance"],
                                    writes=["admin.py"], requires=["python"])],
                        profiles=[dict(id="fixture-medium", cost=1, rank=1, capabilities=["python"])],
                        budget=1)
        packet = review(self.repo, dict(project="fixture", covered=["admin"], dispatch=dispatch),
                        snapshot, ledger)
        self.assertEqual(packet["mode"], "review-only")
        self.assertFalse(packet["routing"]["assigned"])
        self.assertEqual([x["key"] for x in packet["active_constraints"]], ["legacy"])
        # Deterministic fixture owner approval; never copied from the scheduling result.
        dispatch["tasks"][0]["approved"] = True
        ledger.record(project="fixture", module="admin", key="new", kind="decision",
                      value="Expose the admin value without changing accepted output",
                      source="phase-2-approval", approved_by="fixture-owner")
        packet = review(self.repo, dict(project="fixture", module="admin", covered=["admin"],
                                        dispatch=dispatch), snapshot, ledger)
        self.assertEqual(packet["routing"]["assigned"]["admin"]["profile"], "fixture-medium")
        self.assertEqual([x["key"] for x in packet["active_constraints"]], ["legacy", "new"])
        approved, _ = self.plan("approved", scope, expected)
        self.cli(approved, "start")
        self.assertEqual(self.block(approved, 1, {i:{"left":("admin.py",value(41+i))} for i in (1,2)})["status"],"closed")
        self.assertEqual(json.loads(self.cli(approved,"verify").stdout)["rounds"],2)
        self.assertEqual(self.state_hashes(first),sealed)

        promoted = self.commit("promote second accepted phase")
        after = review(self.repo, dict(covered=["admin"]), snapshot)
        self.assertEqual(after["impact"]["changed_modules"], ["admin"])
        self.assertEqual(after["impact"]["uncovered"], [])

        # Deliver the accepted lane to a separate, managed ref; recovery is idempotent.
        integration = self.base / "integration"
        accepted = [{"commit": promoted, "writes": ["admin.py"]}]
        command = [sys.executable, "-I", "-B", str(approved / "accept.py"), ".", "2"]
        delivered = deliver(self.repo, integration, "refs/rc60/fixture", frozen, accepted, command)
        self.assertEqual(delivered["status"], "delivered")
        self.assertEqual(recover(self.repo, integration)["candidate"], delivered["candidate"])
        self.assertEqual(self.git("rev-parse", "HEAD"), promoted)
        bad, _ = self.plan("violation", [self.wave(("admin",))], [expected[-1]])
        self.cli(bad,"start")
        self.block(bad, 1, {1:{"left":("admin.py",value(99))}},fail=True)
        self.assertEqual(list(bad.glob("*.log")), [])
        with sqlite3.connect(bad / "events.db") as db:
            kinds = [json.loads(p)["kind"] for p, in db.execute("SELECT p FROM history")]
        self.assertNotIn("pass",kinds)
        self.assertNotEqual(self.cli(bad,"verify",check=False).returncode,0)
