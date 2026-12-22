import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


INSTALL = Path(__file__).resolve().parents[1] / "install.py"


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "多平台 project"
        self.root.mkdir()
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)

    def invoke(self, *args, cwd=None):
        return subprocess.run([sys.executable, str(INSTALL), str(cwd or self.root), *args],
                              capture_output=True, text=True)

    def names(self):
        return {p.name for p in self.root.iterdir() if p.name != ".git"}

    def test_default_preview_is_read_only(self):
        self.assertEqual(self.invoke().returncode, 0)
        self.assertEqual(self.names(), set())

    def test_both_install_and_idempotence(self):
        a = self.invoke("--apply")
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(self.names(), {"CPC-WORKFLOW.md", "AGENTS.md", "CLAUDE.md"})
        snapshot = {name: (self.root / name).read_bytes() for name in self.names()}
        b = self.invoke("--apply")
        self.assertEqual(b.returncode, 0, b.stderr)
        self.assertEqual(snapshot, {name: (self.root / name).read_bytes() for name in self.names()})
        for path in ("AGENTS.md", "CLAUDE.md"):
            self.assertIn(b"CPC-WORKFLOW.md", snapshot[path])

    def test_manual_only_uses_shared_policy(self):
        a = self.invoke('--host', 'manual', '--apply')
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(self.names(), {'CPC-WORKFLOW.md'})
        self.assertEqual((self.root / 'CPC-WORKFLOW.md').read_bytes(),
                         (INSTALL.parent / 'templates/project-policy.md').read_bytes())

    def test_specific_host(self):
        self.assertEqual(self.invoke("--host", "codex", "--apply").returncode, 0)
        self.assertEqual(self.names(), {"AGENTS.md", "CPC-WORKFLOW.md"})
        self.assertEqual(self.invoke("--host", "claude", "--apply").returncode, 0)
        self.assertIn("CLAUDE.md", self.names())

    def test_do_not_write_with_existing_user_instructions(self):
        p = self.root / "CLAUDE.md"
        p.write_bytes(b"existing custom instructions")
        self.assertEqual(self.invoke("--apply").returncode, 2)
        self.assertEqual(self.names(), {"CLAUDE.md"})
        self.assertEqual(p.read_bytes(), b"existing custom instructions")

    def test_codex_override(self):
        (self.root / "AGENTS.override.md").touch()
        self.assertEqual(self.invoke("--apply").returncode, 2)
        self.assertEqual(self.names(), {"AGENTS.override.md"})

    def test_claude_dot_dir_instruction(self):
        (self.root / ".claude").mkdir()
        (self.root / ".claude" / "CLAUDE.md").touch()
        self.assertEqual(self.invoke("--apply").returncode, 2)
        self.assertEqual(self.names(), {".claude"})

    def test_not_a_git_root(self):
        p = self.root / "service"
        p.mkdir()
        self.assertEqual(self.invoke("--apply", cwd=p).returncode, 2)
        self.assertEqual(list(p.iterdir()), [])

    def test_do_not_follow_dangling_target_symlink(self):
        outside = self.root.parent / "outside"
        try:
            (self.root / "CPC-WORKFLOW.md").symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("environment does not support symlinks")
        self.assertEqual(self.invoke("--apply").returncode, 2)
        self.assertFalse(outside.exists())
        self.assertEqual(self.names(), {"CPC-WORKFLOW.md"})


if __name__ == "__main__":
    unittest.main()
