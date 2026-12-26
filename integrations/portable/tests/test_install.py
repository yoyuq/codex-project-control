import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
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
                              capture_output=True, encoding="utf-8", errors="strict")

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

    def test_cli_utf8_on_non_ascii_root_under_legacy_io(self):
        root = Path(self.tmp.name) / "\u4e2d\u6587 \U0001f680 project"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
        env = dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="cp936")
        result = subprocess.run([sys.executable, str(INSTALL), str(root), "--apply"],
                                env=env, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "strict"))
        self.assertIn("\u5df2\u521b\u5efa CPC-WORKFLOW.md", result.stdout.decode("utf-8", "strict"))
        self.assertEqual(result.stderr, b"")
        self.assertFalse(result.stdout.startswith(b"\xef\xbb\xbf"))
        self.assertEqual((root / "AGENTS.md").read_bytes(),
                         (INSTALL.parent / "templates/AGENTS.md").read_bytes())
        user_rule = root / "AGENTS.override.md"
        user_rule.write_bytes("\u7528\u6237\u539f\u59cb\u6307\u4ee4".encode("utf-8"))
        snapshot = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
        blocked = subprocess.run([sys.executable, str(INSTALL), str(root), "--apply"],
                                 env=env, capture_output=True)
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("\u505c\u6b62\uff1a", blocked.stderr.decode("utf-8", "strict"))
        self.assertFalse(blocked.stderr.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(snapshot, {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()})

    def test_git_root_validation_rejects_bad_output_without_writes(self):
        spec = importlib.util.spec_from_file_location("portable_installer_under_test", INSTALL)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sibling = self.root.parent / "other root"
        sibling.mkdir()
        nested = self.root / "service"
        nested.mkdir()
        bad_outputs = [b"relative-root\n", b"\xff\n", b"\n",
                       (str(sibling) + "\n").encode("utf-8"),
                       (str(nested) + "\n").encode("utf-8"),
                       (str(self.root.parent / "absent") + "\n").encode("utf-8")]
        for output in bad_outputs:
            with self.subTest(output=output), patch.object(module.subprocess, "run",
                    return_value=subprocess.CompletedProcess([], 0, stdout=output, stderr=b"")):
                with self.assertRaises((ValueError, OSError)):
                    module.run(self.root, "both", True)
                self.assertEqual(self.names(), {"service"})
                self.assertEqual(list(nested.iterdir()), [])
                self.assertEqual(list(sibling.iterdir()), [])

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
