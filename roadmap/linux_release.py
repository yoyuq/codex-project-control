"""Check the identity and runtime of an unpacked Linux CLI candidate."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

VERSION = "2.0.0-rc.63"
ROOT = Path(__file__).resolve().parents[1]
PYTHON = (3, 12)


def _git(root, *args):
    try:
        result = subprocess.run(("git", *args), cwd=root, check=True,
                                capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise ValueError("Git is required and must be on PATH") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"Git could not verify the source checkout: {exc.stderr.strip()}") from exc
    return result.stdout.strip()


def preflight(root, expected_revision):
    if not re.fullmatch("[0-9a-f]{40}", expected_revision):
        raise ValueError("expected an independent, full lowercase Git revision")
    if sys.platform != "linux" or sys.version_info[:2] != PYTHON:
        raise ValueError("this Linux CLI candidate requires Linux and Python 3.12")
    root = root.resolve()
    if Path(_git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("run the CLI from the candidate's own checkout")
    revision = _git(root, "rev-parse", "--verify", "HEAD")
    if revision != expected_revision:
        raise ValueError(f"wrong candidate revision: expected {expected_revision}, got {revision}")
    if _git(root, "status", "--porcelain=v1", "--untracked-files=no"):
        raise ValueError("candidate has tracked changes; preserve it and make a fresh checkout")
    try:
        import cryptography
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        Ed25519PrivateKey.generate()
    except ImportError as exc:
        raise ValueError("cryptography is required; install it in the candidate's venv as documented") from exc
    try:
        ZoneInfo("Asia/Shanghai")
    except ZoneInfoNotFoundError as exc:
        raise ValueError("time zone data is required; install tzdata in the candidate's venv as documented") from exc
    return {"version": VERSION, "revision": revision, "tracked_clean": True,
            "required_timezone": "Asia/Shanghai",
            "platform": sys.platform, "python": ".".join(map(str, sys.version_info[:3])),
            "cryptography": cryptography.__version__, "git": _git(root, "--version")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--revision", required=True, help="full Git revision from the verified release manifest")
    args = parser.parse_args()
    try:
        info = preflight(ROOT, args.revision)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Linux CLI preflight: {exc}\n")
    print(json.dumps(info, sort_keys=True))


if __name__ == "__main__":
    main()
