import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


class ArchitectureWatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.cache = self.base / "index.json"
        self.git("init", "-q")
        (self.repo / "a.py").write_text("def f():\n    return 1\n")
        self.git("add", "a.py")
        self.command = [sys.executable, "-B", "-m", "roadmap.rc56_watch",
                        str(self.repo), str(self.cache)]

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args])

    def invoke(self, *args):
        return subprocess.run([*self.command, *args], capture_output=True,
                              text=True, timeout=10)

    def wait_for(self, predicate):
        end = time.monotonic() + 4
        while time.monotonic() < end:
            if self.cache.exists():
                current = json.loads(self.cache.read_text())
                if predicate(current):
                    return current
            time.sleep(0.018)
        self.fail("snapshot did not converge")

    def test_live_repeated_discovery_and_warm_restart(self):
        with subprocess.Popen([*self.command, "--interval", "0.05", "--max-sweeps", "15"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            try:
                initial = self.wait_for(lambda s: "a.py" in s["files"])
                (self.repo / "b.py").write_text("from a import f\n")
                self.git("add", "b.py")
                self.assertEqual(self.wait_for(lambda s: "b.py" in s["files"])["graph"]["b"], ["a"])
                (self.repo / "a.py").write_text("def f():\n    return 2\n")
                self.wait_for(lambda s: s["files"]["a.py"]["sha256"] != initial["files"]["a.py"]["sha256"])
                self.git("rm", "--cached", "-f", "b.py")
                self.wait_for(lambda s: "b.py" not in s["files"])
                out, err = proc.communicate(timeout=5)
                self.assertEqual(proc.returncode, 0, err)
                self.assertEqual(len(out.splitlines()), 4)
            finally:
                if proc.poll() is None:
                    proc.kill()
        identity = self.cache.stat().st_ino, self.cache.stat().st_mtime_ns, self.cache.read_bytes()
        warm = self.invoke("--once")
        self.assertEqual(warm.returncode, 0, warm.stderr)
        self.assertEqual(warm.stdout, "")
        self.assertEqual((self.cache.stat().st_ino, self.cache.stat().st_mtime_ns,
                          self.cache.read_bytes()), identity)

    def test_invalid_cache_and_inner_output_do_not_write(self):
        self.cache.write_text('{"invalid":true}')
        original = self.cache.read_bytes()
        result = self.invoke("--once")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.cache.read_bytes(), original)
        inner = self.repo / "inner.json"
        result = subprocess.run([*self.command[:-1], str(inner), "--once"], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(inner.exists())
