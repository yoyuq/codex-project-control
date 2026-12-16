"""Continuously synchronize a local RC56 architecture snapshot, without editing the project."""
import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time

from .rc56 import sync


@contextmanager
def writer(output):
    lock = output.with_name(output.name + ".writer")
    owner = lock.open("x", encoding="utf-8")
    try:
        with owner:
            owner.write(str(os.getpid()) + "\n")
        yield
    finally:
        lock.unlink()


def atomic_write(output, value):
    fd, name = tempfile.mkstemp(prefix=".rc56-", dir=output.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=True, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, output)
    finally:
        temp.unlink(missing_ok=True)


def facts(snapshot):
    return {key: value for key, value in snapshot.items() if key != "delta"}


def run(root, output, *, interval=1.0, max_sweeps=None, notify=None):
    """Publish only material changes; malformed or foreign cache fails closed."""
    root = Path(root).resolve(strict=True)
    if not math.isfinite(interval) or not 0.05 <= interval <= 3600:
        raise ValueError("interval must be between 0.05 and 3600 seconds")
    if max_sweeps is not None and (not isinstance(max_sweeps, int) or max_sweeps < 1):
        raise ValueError("max_sweeps must be positive")
    git_root = Path(subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "--show-toplevel"], text=True
    ).rstrip("\n")).resolve(strict=True)
    if root != git_root:
        raise ValueError("watch requires the Git repository root")
    git_dirs = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"], text=True
    ).splitlines()
    output = Path(output)
    if output.is_symlink():
        raise ValueError("snapshot must not be a symbolic link")
    output = output.resolve()
    if any(output.is_relative_to(p) for p in [git_root, *map(Path, git_dirs)]):
        raise ValueError("snapshot must be outside the Git project and its metadata")
    with writer(output):
        previous = None
        if output.exists():
            previous = json.loads(output.read_text(encoding="utf-8"))
            if (not isinstance(previous, dict) or previous.get("root") != str(root)
                    or not isinstance(previous.get("files"), dict)
                    or not isinstance(previous.get("graph"), dict)
                    or not isinstance(previous.get("schema"), int)):
                raise ValueError("cache is malformed or belongs to a different Git root")
        sweep = 0
        while max_sweeps is None or sweep < max_sweeps:
            snapshot = sync(root, previous)
            sweep += 1
            if previous is None or facts(previous) != facts(snapshot):
                atomic_write(output, snapshot)
                if notify is not None:
                    notify({"event": "published", "sweep": sweep, "delta": snapshot["delta"]})
            previous = snapshot
            if max_sweeps is None or sweep < max_sweeps:
                time.sleep(interval)
        return sweep


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--interval", type=float, default=1.0)
    limit = parser.add_mutually_exclusive_group()
    limit.add_argument("--once", action="store_true")
    limit.add_argument("--max-sweeps", type=int)
    args = parser.parse_args()
    try:
        run(args.root, args.output, interval=args.interval,
            max_sweeps=1 if args.once else args.max_sweeps,
            notify=lambda event: print(json.dumps(event, ensure_ascii=True), flush=True))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"RC56 synchronization stopped: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
