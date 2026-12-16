"""Run a pinned Django 5.2 checkout and record its real unittest results."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

CORE = ("pagination", "requests_tests", "generic_views", "template_tests", "admin_views")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("checkout", type=Path)
    p.add_argument("lane", choices=("core", "chrome", "firefox"))
    p.add_argument("output", type=Path)
    args = p.parse_args()
    checkout, dest = args.checkout.resolve(), args.output.resolve()
    if dest.is_relative_to(checkout):
        p.error("receipt must be outside checkout")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    git = ["git", "-C", str(checkout)]
    def commit():
        return subprocess.check_output(git + ["rev-parse", "HEAD"], text=True, env=env).strip()
    def clean():
        return not subprocess.check_output(git + ["status", "--porcelain", "--untracked-files=all"], env=env)
    rev = commit()
    if not clean() or dest.exists():
        p.error("a clean checkout and a new destination are required")
    env.update(PYTHONPATH=os.pathsep.join(map(str, (checkout, Path(__file__).resolve().parent))),
               PYTHONDONTWRITEBYTECODE="1")
    opts = (["--exclude-tag=selenium", *CORE] if args.lane == "core"
            else ["--headless", "--selenium=" + args.lane, "admin_views"])
    argv = [sys.executable, "-B", "tests/runtests.py", "--parallel=1", "-v", "2",
            "--settings=rc61_django_settings", *opts]
    with tempfile.TemporaryDirectory(prefix="rc61-matrix-") as directory:
        raw = Path(directory) / "result.json"
        env["RC61_DJANGO_RAW"] = str(raw)
        run = subprocess.run(argv, cwd=checkout, env=env, capture_output=True,
                             check=False, timeout=240)
        print(run.stdout.decode(errors="replace"), end="")
        print(run.stderr.decode(errors="replace"), end="", file=sys.stderr)
        if not raw.is_file() or not clean() or commit() != rev:
            raise SystemExit("no complete runner result or checkout drift")
        payload = json.loads(raw.read_bytes())
    payload.update(version=1, suite="django-5.2-selected", lane=args.lane, revision=rev,
                   run_id=uuid.uuid4().hex, exit_code=run.returncode,
                   stdout_sha256=hashlib.sha256(run.stdout).hexdigest(),
                   stderr_sha256=hashlib.sha256(run.stderr).hexdigest())
    with dest.open("x", encoding="utf-8") as output:
        json.dump(payload, output, sort_keys=True, separators=(",", ":"))
        output.write("\n")
    return int(run.returncode != 0)


if __name__ == "__main__":
    raise SystemExit(main())
