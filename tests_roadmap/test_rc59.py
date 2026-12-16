import json
import subprocess
import sys
import unittest

from roadmap.rc59 import decompose, schedule


def task(id, **opts):
    return dict({"id": id, "approved": True, "checks": ["preserve output"],
                 "writes": [id + ".py"], "requires": ["python"]}, **opts)


PROFILES = [
    dict(id="quick", rank=0, cost=1, capabilities=["python"]),
    dict(id="review", rank=1, cost=3, capabilities=["python", "review"]),
]


class RouterTests(unittest.TestCase):
    def test_dependency_and_approval_gate(self):
        t = [task("a"), task("b", deps=["a"]), task("c", approved=False)]
        self.assertEqual(schedule(t, PROFILES, 5)["blocked"],
                         {"b": "dependency", "c": "unapproved"})
        self.assertEqual(schedule(t, PROFILES, 5, completed=["a"])["waves"], [["b"]])

    def test_retry_and_budget(self):
        t = [task("a"), task("b", requires=["review"]), task("c", requires=["rust"])]
        r = schedule(t, PROFILES, 3, attempts={"a": 1})
        self.assertEqual(r["assigned"]["a"]["profile"], "review")
        self.assertEqual(r["blocked"], {"b": "budget", "c": "no_capable_profile"})
        self.assertEqual(r["remaining_budget"], 0)

    def test_scope_and_order(self):
        tasks = [task("one", writes=["pkg/core.py"]), task("two", writes=["PKG"]),
                 task("zzz")]
        self.assertEqual(schedule(tasks, PROFILES, 5)["waves"], [["one"], ["two", "zzz"]])
        with self.assertRaises(ValueError):
            schedule([task("invalid", writes=["../out"])], PROFILES, 5)

    def test_dag_and_complete_validation(self):
        with self.assertRaisesRegex(ValueError, "cycle"):
            schedule([task("a", deps=["b"]), task("b", deps=["a"])], PROFILES, 5)
        with self.assertRaisesRegex(ValueError, "unknown dependency"):
            schedule([task("a", deps=["b"])], PROFILES, 5)
        with self.assertRaisesRegex(ValueError, "completed"):
            schedule([task("a", approved=False)], PROFILES, 5, completed=["a"])

    def test_decompose_no_autoapproval(self):
        result = decompose("integration", [task("b"), task("a")])
        self.assertEqual(result[-1]["deps"], ["a", "b"])
        self.assertTrue(all(r["approved"] is False for r in result))

    def test_cli(self):
        p = subprocess.run([sys.executable, "-B", "-m", "roadmap.rc59", "-"],
                           input=json.dumps(dict(tasks=[task("a")], profiles=PROFILES,
                                                 budget=1)), capture_output=True,
                           text=True, check=True)
        self.assertEqual(json.loads(p.stdout)["assigned"]["a"]["profile"], "quick")


class FormalDispatchTests(unittest.TestCase):
    def setUp(self):
        from roadmap.rc59 import issue_dispatch, validate_receipt
        self.issue, self.validate = issue_dispatch, validate_receipt
        self.tasks = [task("a"), task("b", deps=["a"])]
        self.profiles = [dict(row, model=f"host/{row['id']}") for row in PROFILES]

    def make(self, **kwargs):
        args = dict(job="a", host_profile="quick", host_model="host/quick", revision="snapshot-1")
        return self.issue(self.tasks, self.profiles, 5, **(args | kwargs))

    def test_binding_and_foreign_receipt(self):
        packet = self.make()
        receipt = {k: packet[k] for k in ("dispatch_id", "job", "host_profile", "host_model")}
        receipt.update(status="pass", evidence="host test passed")
        self.assertTrue(self.validate(packet, receipt, current_packet=packet)["accepted"])
        self.assertFalse(self.validate(packet, receipt | {"status": "fail"},
                                       current_packet=packet)["accepted"])
        with self.assertRaisesRegex(ValueError, "foreign"):
            self.validate(packet, receipt | {"host_model": "host/review"}, current_packet=packet)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.validate(packet, receipt, current_packet=self.make(revision="snapshot-2"))
        changed = packet | {"available_budget_units": 6}
        with self.assertRaisesRegex(ValueError, "altered"):
            self.validate(changed, receipt, current_packet=changed)

    def test_model_dependencies_and_operator_approval(self):
        from roadmap.rc59 import decompose_approved
        drafted = decompose_approved("combined", [task("a"), task("b", approved=False)])
        self.assertEqual([x["approved"] for x in drafted], [True, False, False])
        with self.assertRaisesRegex(ValueError, "mismatch"):
            self.make(host_model="host/review")
        with self.assertRaisesRegex(ValueError, "not dispatchable"):
            self.make(job="b")
        packet = self.make(job="b", completed=["a"], attempts={"b": 1},
                           host_profile="review", host_model="host/review")
        self.assertEqual(packet["estimated_cost_units"], 3)

    def test_real_dispatch_cli(self):
        p = subprocess.run([sys.executable, "-B", "-m", "roadmap.rc59", "--dispatch", "-"],
                           input=json.dumps(dict(tasks=self.tasks, profiles=self.profiles, budget=5,
                                                 job="a", host_profile="quick",
                                                 host_model="host/quick")),
                           capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(p.stdout)["policy"], "rc59-dispatch/v1")
