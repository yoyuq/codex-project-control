import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from roadmap.requirement_intake import collect, local_git
from roadmap.autonomy_project import Project
from roadmap.knowledge import Repo

class GitRootAndEolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp).resolve()
        self.repo = self.root / "Repo"
        self.repo.mkdir()
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q", "--template=")
        self.git("config", "--local", "core.autocrlf", "true")
        (self.repo / "main.py").write_bytes(b"def value(): return 1\r\n")
        self.git("add", "main.py")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", "commit", "-qm", "baseline")
        self.head = self.git("rev-parse", "HEAD").decode().strip()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], env=self.env)

    def test_physical_repo_identity_accepts_real_root(self):
        manifest, rows = collect(self.repo, self.head, "value")
        self.assertEqual(rows[0]["path"], "main.py")
        self.assertEqual(Repo(self.repo).head, self.head)

    def test_unicode_repo_path_and_cli_stdout(self):
        dest = self.root / "\u4ed3\u5e93\u6d4b\u8bd5"
        dest.mkdir()
        subprocess.check_call(["git", "-C", str(dest), "init", "-q", "--template="], env=self.env)
        subprocess.check_call(["git", "-C", str(dest), "config", "--local", "core.autocrlf", "false"], env=self.env)
        (dest / "main.py").write_bytes(b"def value(): return 1\n")
        subprocess.check_call(["git", "-C", str(dest), "add", "main.py"], env=self.env)
        subprocess.check_call(["git", "-C", str(dest), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", "commit", "-qm", "baseline"], env=self.env)
        head = subprocess.check_output(["git", "-C", str(dest), "rev-parse", "HEAD"], env=self.env).decode().strip()
        self.assertEqual(collect(dest, head, "value")[1][0]["path"], "main.py")
        self.assertEqual(Repo(dest).head, head)
        cli = Path(__file__).resolve().parents[1]/"cpc.py"
        import json
        state = self.root / "\u72b6\u6001"
        r = subprocess.run([sys.executable, "-B", str(cli), "autonomy-project", "init", "--repo", str(dest), "--state", str(state)], env=dict(self.env, PYTHONIOENCODING="cp936"), capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace"))
        self.assertFalse(r.stdout.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(json.loads(r.stdout)["base_commit"], head)
        self.assertEqual(r.stderr, b"")
        for cmd,args in (("add",["--id","unicode","--brief","\u4fee\u6539 value"]),("run",["--once"])):
            r = subprocess.run([sys.executable,"-B",str(cli),"autonomy-project",cmd,"--state",str(state),*args], env=dict(self.env,PYTHONIOENCODING="cp936"),capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace"))
            self.assertFalse(r.stdout.startswith(b"\xef\xbb\xbf"))
            self.assertEqual(r.stderr,b"")
            result=json.loads(r.stdout)
        self.assertEqual(result["requirements"][0]["phase"],"planner")
        self.assertEqual(len(list((state/"lanes/unicode/exchange/planner/in").glob("*.json"))),1)

    def test_nested_rejected(self):
        nested = self.repo / "nested"
        nested.mkdir()
        with self.assertRaisesRegex(ValueError, "use a committed Git root"):
            collect(nested, self.head, "value")
        with self.assertRaisesRegex(ValueError, "use the exact Git root"):
            Repo(nested)

    def test_distinct_sibling_rejected_as_reported_root(self):
        other = self.root / "Repo2"; other.mkdir()
        original = local_git
        def forged(repo, *args):
            if args == ("rev-parse", "--show-toplevel"):
                return str(other).encode() + b"\n"
            return original(repo, *args)
        with patch("roadmap.requirement_intake.local_git", forged):
            with self.assertRaisesRegex(ValueError, "use a committed Git root"):
                collect(self.repo, self.head, "value")
        original_run = Repo.run
        def forged_run(actor, *args):
            if args == ("rev-parse", "--show-toplevel"):
                return str(other).encode()+b"\n"
            return original_run(actor, *args)
        with patch.object(Repo, "run", forged_run):
            with self.assertRaisesRegex(ValueError, "use the exact Git root"):
                Repo(self.repo)

    def test_explicit_eol_clean_state_and_dirty_rejection(self):
        self.assertEqual(local_git(self.repo,"status","--porcelain","--untracked-files=all"), b"")
        project = Project(self.root / "state", self.repo)
        project.conn.close()
        (self.repo / "main.py").write_bytes(b"def value(): return 2\r\n")
        with self.assertRaisesRegex(ValueError,"clean disposable checkout"):
            Project(self.root / "dirty", self.repo)
        (self.repo / "main.py").write_bytes(b"def value(): return 1\r\n")
        (self.repo / "untracked.txt").write_bytes(b"untracked")
        with self.assertRaisesRegex(ValueError,"clean disposable checkout"):
            Project(self.root / "untracked", self.repo)

    @unittest.skipUnless(os.name == "nt", "Windows path alias test")
    def test_windows_case_and_slash(self):
        top = local_git(self.repo,"rev-parse","--show-toplevel").decode().strip()
        self.assertIn("/", top)
        # Same file, not a string equality shortcut. In case-sensitive directories an alias may not exist.
        alias = self.repo.with_name(self.repo.name.swapcase())
        if alias.exists() and alias.samefile(self.repo):
            self.assertEqual(collect(alias,self.head,"value")[1][0]["path"],"main.py")
        self.assertEqual(collect(Path(top),self.head,"value")[1][0]["path"],"main.py")

    def test_symlink_alias_preserves_exact_root(self):
        alias=self.root/"alias"
        try:
            alias.symlink_to(self.repo,target_is_directory=True)
        except OSError as exc:
            self.skipTest("directory symlink unavailable: " + str(exc))
        self.assertEqual(collect(alias,self.head,"value")[1][0]["path"],"main.py")
        self.assertEqual(Repo(alias).head, self.head)
