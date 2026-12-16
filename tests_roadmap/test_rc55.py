import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from roadmap.rc55 import _driver_lock, _stock, run_block


class BlockTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.root = self.state / "repo"
        self.root.mkdir()
        flow = _stock()
        flow.git(self.root,"init","-q")
        flow.git(self.root,"-c","user.name=Test","-c","user.email=t@x.test",
                 "commit","--allow-empty","-m","init")
        lanes = {k:dict(goal=k,writes=[k],checks=["ok"],modules=[k]) for k in "xy"}
        wave = dict(work=lanes,covers=["x","y"],decisions=[])
        self.plan = dict(root=str(self.root),commit=flow.snapshot(self.root)["head"],
                        modules={k:dict(paths=[k]) for k in "xy"},
                        risk="ordinary",confirmed=True,lead="lead",invariants=[],
                        rounds=[dict(wave,handoff=True),wave])
        self.write_plan()
        (self.state/"accept.py").write_text(
            'import pathlib,sys\n'
            'for lane in "xy":\n'
            '    if (pathlib.Path(sys.argv[1])/lane).read_text() != sys.argv[2]:\n'
            '        raise SystemExit(1)\n'
        )

    def write_plan(self):
        (self.state/"plan.json").write_text(json.dumps(self.plan))

    def test_two_blocks_with_stock_workers_and_verification(self):
        flow = _stock()
        for epoch, action in [(1, ["start"]), (2, ["handoff","1","successor"])]:
            with subprocess.Popen(
                [sys.executable,"-m","roadmap.rc55",str(self.state),*action],
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True
            ) as proc:
                notice = json.loads(proc.stderr.readline())
                self.assertEqual(notice["epoch"],epoch)
                def worker(lane):
                    card = flow.bridge(self.state,str(epoch),lane)
                    (self.root/lane).write_text(str(card["round"]))
                    return flow.bridge(self.state,str(epoch),lane,card["ticket"],"done")
                with ThreadPoolExecutor(2) as pool:
                    self.assertEqual([v["status"] for v in pool.map(worker,"xy")],
                                     ["handoff" if epoch==1 else "closed"]*2)
                output, error = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode,0,error)
                self.assertEqual(json.loads(output)["through"],epoch)
            if epoch == 1:
                with self.assertRaisesRegex(ValueError,"boundary"):
                    run_block(self.state,"resume")
        self.assertEqual(flow.Driver(self.state).service.verify()["rounds"],2)

    def test_denies_unconfirmed(self):
        self.plan["confirmed"] = False
        self.write_plan()
        with self.assertRaisesRegex(ValueError,"approval"):
            run_block(self.state,"start")
        self.assertFalse((self.state/".rc55-driver.lock").exists())

    def test_denies_second_rc55_driver_without_removing_first_lock(self):
        with _driver_lock(self.state):
            with self.assertRaisesRegex(ValueError,"lock exists"):
                run_block(self.state,"start")
            self.assertTrue((self.state/".rc55-driver.lock").is_file())


class WaitTests(unittest.TestCase):
    def test_linux_watch_no_idle_wakeups_and_detects_atomic_receipt(self):
        import os
        import threading
        import time
        from roadmap.rc55 import ReceiptWait
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp)
            waiter = ReceiptWait(state, "auto")
            self.addCleanup(waiter.close)
            if waiter.stats["backend"] != "inotify":
                self.skipTest("inotify unavailable")
            path = state / "in-proof.json"
            source = state / ".write-tmp"
            source.write_text("{}")
            started = time.monotonic()
            def submit():
                os.link(source, path)
            timer = threading.Timer(0.55, submit)
            try:
                timer.start()
                waiter.next(started + 4, {os.fsencode(path.name)})
                self.assertTrue(path.exists())
                self.assertGreaterEqual(waiter.stats["notifications"],1)
                self.assertEqual(waiter.stats["idle_wakeups"],0)
            finally:
                timer.cancel()
                timer.join()

    def test_forced_poll_mode_and_timeout(self):
        import time
        from roadmap.rc55 import ReceiptWait
        with tempfile.TemporaryDirectory() as temp:
            waiter = ReceiptWait(Path(temp), "poll")
            deadline = time.monotonic() + 0.015
            waiter.next(deadline, {b"in-proof.json"})
            self.assertEqual(waiter.stats["idle_wakeups"],1)
            self.assertGreaterEqual(time.monotonic(),deadline)
            self.assertEqual(waiter.stats["backend"],"poll")

    def test_unrelated_events_do_not_release_and_watch_loss_falls_back(self):
        import os
        import threading
        import time
        from roadmap.rc55 import ReceiptWait
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = root / "state"
            state.mkdir()
            waiter = ReceiptWait(state, "auto")
            self.addCleanup(waiter.close)
            if waiter.stats["backend"] != "inotify":
                self.skipTest("inotify unavailable")
            (state / "in-wrong.json").write_text("ignored")
            deadline = time.monotonic() + 0.04
            waiter.next(deadline, {b"in-right.json"})
            self.assertGreaterEqual(time.monotonic(), deadline)
            # A lost watch must immediately rescan and then use portable polling.
            timer = threading.Timer(0.045, lambda: os.rename(state, root / "moved"))
            try:
                timer.start()
                waiter.next(time.monotonic() + 1, {b"in-right.json"})
                self.assertEqual(waiter.stats["backend"], "poll-fallback")
                self.assertIsNone(waiter.fd)
            finally:
                timer.cancel()
                timer.join()

    def test_duplicate_worker_receipt_does_not_replace_original(self):
        from roadmap.rc55 import _stock
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "in-proof.json"
            flow = _stock()
            flow.put_once(target, {"note": "original"})
            with self.assertRaises(FileExistsError):
                flow.put_once(target, {"note": "duplicate"})
            self.assertEqual(json.loads(target.read_text())["note"], "original")
