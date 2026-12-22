"""Local branch integration with explicit scope, trusted gate and ref CAS."""
import argparse
import contextlib
import contextvars
import hashlib
import uuid
import fcntl
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile

OID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
LOCK_FD = contextvars.ContextVar("rc60_lock_fd", default=())
REF = re.compile(r"refs/rc60/[a-z][a-z0-9_-]{0,62}\Z")


def git(repo, *args, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
         "-c", "rerere.enabled=false", "-c", "user.name=RC60", "-c",
         "user.email=rc60@example.invalid", "-C", str(repo), *args],
        check=check, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env, timeout=60, pass_fds=LOCK_FD.get(),
    )


def current(repo, ref):
    p = git(repo, "show-ref", "--verify", "--hash", ref, check=False)
    return p.stdout.decode().strip() if p.returncode == 0 else None


def atomic(file, data):
    fd, name = tempfile.mkstemp(dir=file.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, file)
        dfd = os.open(file.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        Path(name).unlink(missing_ok=True)


@contextlib.contextmanager
def locked(repo, state):
    repo, state = Path(repo).resolve(strict=True), Path(state).resolve()
    if state.is_relative_to(repo) or repo.is_relative_to(state):
        raise ValueError("state and dedicated checkout must be separate")
    if Path(git(repo, "rev-parse", "--show-toplevel").stdout.decode().strip()) != repo:
        raise ValueError("dedicated repo root required")
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / "rc60.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        token = LOCK_FD.set((handle.fileno(),))
        try:
            yield repo, state / "intent.json"
        finally:
            LOCK_FD.reset(token)


def check_ref(repo, ref):
    if not isinstance(ref, str) or not REF.fullmatch(ref):
        raise ValueError("ref must be refs/rc60/<name>")
    entries = git(repo, "worktree", "list", "--porcelain").stdout.splitlines()
    if f"branch {ref}".encode() in entries:
        raise ValueError("managed ref is checked out")
    if git(repo, "symbolic-ref", "-q", ref, check=False).returncode == 0:
        raise ValueError("symbolic integration ref refused")


def finish(repo, file, record):
    if record["repo"] != str(repo):
        raise ValueError("record belongs to a different checkout")
    ref, candidate, expected = (record[k] for k in ("ref", "candidate", "expected"))
    check_ref(repo, ref)
    if not OID.fullmatch(candidate) or (expected is not None and not OID.fullmatch(expected)):
        raise ValueError("malformed intent object ids")
    found = current(repo, ref)
    if found == candidate:
        record["status"] = "delivered"
        atomic(file, record)
        return record
    if record["status"] == "delivered" or found != expected:
        return dict(record, status="drift", actual=found)
    pin = record.get("pin")
    if not pin or not re.fullmatch(r"refs/rc60-candidates/[0-9a-f]{32}", pin) or current(repo, pin) != candidate:
        raise ValueError("validated candidate pin missing or changed")
    git(repo, "update-ref", "--no-deref", ref, candidate, expected or "0" * len(candidate))
    record["status"] = "delivered"
    atomic(file, record)
    return record


def cleanup(repo, state):
    meta = state / "worktree.json"
    if not meta.exists():
        return
    info = json.loads(meta.read_text())
    ident = info["id"]
    if info["repo"] != str(repo) or not re.fullmatch("[0-9a-f]{32}", ident):
        raise ValueError("invalid worktree marker")
    parent = state / f"worktree-{ident}"
    work = parent / "candidate"
    marker = parent / "owner"
    if parent.exists() or parent.is_symlink():
        if parent.is_symlink() or work.is_symlink() or marker.is_symlink():
            raise ValueError("generated worktree path changed")
        entries = git(repo, "worktree", "list", "--porcelain", "-z").stdout.split(b"\0\0")
        record = next((entry for entry in entries if entry.split(b"\0")[0] ==
                       b"worktree " + os.fsencode(work)), None)
        if record is not None:
            if not marker.is_file() or marker.read_text() != ident or b"detached" not in record.split(b"\0"):
                raise ValueError("generated worktree ownership could not be confirmed")
            git(repo, "worktree", "remove", "--force", str(work))
        if work.exists():
            work.rmdir()  # Do not recursively delete an unregistered path.
        if marker.exists():
            if marker.read_text() != ident:
                raise ValueError("generated marker changed")
            marker.unlink()
        parent.rmdir()
    meta.unlink()


def recover(repo, state):
    with locked(repo, state) as (repo, file):
        if not file.exists():
            if not (file.parent / "worktree.json").exists():
                raise FileNotFoundError(file)
            record = dict(repo=str(repo), status="interrupted_before_intent")
            atomic(file, record)
        else:
            record = json.loads(file.read_text())
        if record.get("status") in ("intent", "delivered"):
            record = finish(repo, file, record)
        cleanup(repo, file.parent)
        return record


def paths(result):
    return {os.fsdecode(p) for p in result.stdout.split(b"\0") if p}


def scope(raw):
    if not isinstance(raw, list) or not raw or any(
        not isinstance(p, str) or not p or "\\" in p or "\0" in p
        or PurePosixPath(p).is_absolute() or ".." in PurePosixPath(p).parts
        or str(PurePosixPath(p)) != p or p == "." for p in raw
    ) or len(set(raw)) != len(raw):
        raise ValueError("explicit unique canonical relative files required")
    return set(raw)


def deliver(repo, state, ref, base, lanes, accept, *, record_overlap=False, _resolution=None):
    """Deliver trusted lane commits, using one state directory per attempt."""
    if not isinstance(base, str) or not OID.fullmatch(base):
        raise ValueError("full base commit required")
    if not isinstance(accept, list) or not accept or any(not isinstance(arg, str) for arg in accept):
        raise ValueError("approved acceptance argv required")
    if not isinstance(lanes, list) or not 1 <= len(lanes) <= 2:
        raise ValueError("one or two lanes required")
    with locked(repo, state) as (repo, file):
        if file.exists() or (file.parent / "worktree.json").exists():
            raise ValueError("existing transaction; use recover or a fresh state directory")
        check_ref(repo, ref)
        git(repo, "cat-file", "-e", f"{base}^{{commit}}")
        expected = current(repo, ref)
        if expected not in (None, base):
            raise ValueError("integration ref diverges from requested base")
        if _resolution and expected != _resolution["expected"]:
            raise ValueError("managed ref changed since conflict")
        changed = set()
        overlap = set()
        sequences = []
        for lane in lanes:
            commit, writes = lane["commit"], scope(lane["writes"])
            if not isinstance(commit, str) or not OID.fullmatch(commit):
                raise ValueError("full lane commit required")
            for a in writes:
                for b in changed:
                    a_, b_ = a.casefold(), b.casefold()
                    if a_ == b_ or a_.startswith(b_ + "/") or b_.startswith(a_ + "/"):
                        if not record_overlap:
                            raise ValueError(f"overlapping scopes: {a}, {b}")
                        overlap.update((a, b))
            commits = git(repo, "rev-list", "--reverse", "--ancestry-path",
                          "--parents", f"{base}..{commit}").stdout.decode().splitlines()
            if not commits or len(commits) > 32 or (_resolution and len(commits) != 1):
                raise ValueError("expected a bounded linear lane from the base")
            chain, parent_oid = [], base
            for line in commits:
                parts = line.split()
                if len(parts) != 2 or parts[1] != parent_oid:
                    raise ValueError("merge or non-linear lane refused")
                tip = parts[0]
                touched = paths(git(repo, "diff", "--name-only", "--no-renames", "-z", parent_oid, tip))
                if not touched or not touched <= writes:
                    raise ValueError("lane changed undeclared files or was empty")
                chain.append(tip)
                parent_oid = tip
            if parent_oid != commit or not paths(git(repo, "diff", "--name-only", "--no-renames", "-z", base, commit)):
                raise ValueError("lane tip mismatched or net changes were empty")
            sequences.append(chain)
            changed.update(writes)
        record = dict(repo=str(repo), ref=ref, base=base, expected=expected)
        record.update(writes=sorted(changed), lane_tips=[lane["commit"] for lane in lanes])
        if _resolution:
            record["resolution"] = _resolution
        ident = uuid.uuid4().hex
        parent = file.parent / f"worktree-{ident}"
        atomic(file.parent / "worktree.json", dict(repo=str(repo), id=ident))
        parent.mkdir(mode=0o700)
        (parent / "owner").write_text(ident)
        work = parent / "candidate"
        try:
            git(repo, "worktree", "add", "--detach", str(work), base)
            for chain in sequences:
                p = git(work, "cherry-pick", *chain, check=False)
                if p.returncode != 0:
                    conflict = sorted(paths(git(work, "diff", "--name-only", "--diff-filter=U", "-z")))
                    record.update(status="conflict" if conflict else "integration_failed", conflict_paths=conflict)
                    atomic(file, record)
                    return record
            if overlap:
                record.update(status="conflict", conflict_paths=sorted(overlap), reason="overlapping scopes require human resolution")
                atomic(file, record)
                return record
            candidate = git(work, "rev-parse", "HEAD").stdout.decode().strip()
            try:
                result = subprocess.run(accept, cwd=work, check=False, timeout=120,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        pass_fds=LOCK_FD.get())
                code = result.returncode
            except (OSError, subprocess.TimeoutExpired):
                code = None
            if (code != 0 or git(work, "status", "--porcelain=v1", "-z").stdout
                    or git(work, "rev-parse", "HEAD").stdout.decode().strip() != candidate):
                record.update(status="gate_failed", exit_code=code)
                atomic(file, record)
                return record
            pin = f"refs/rc60-candidates/{ident}"
            git(repo, "update-ref", "--no-deref", pin, candidate, "0" * len(candidate))
            record.update(status="intent", candidate=candidate, pin=pin)
            atomic(file, record)
            return finish(repo, file, record)
        finally:
            cleanup(repo, file.parent)


def resolve(repo, conflict_state, state, commit, writes, accept, *, approved_by):
    """Submit a human-approved replacement; never change the conflict journal."""
    repo = Path(repo).resolve(strict=True)
    if not isinstance(approved_by, str) or not approved_by.strip() or len(approved_by) > 120:
        raise ValueError("explicit human approver required")
    prior_file = Path(conflict_state).resolve(strict=True) / "intent.json"
    raw = prior_file.read_bytes()
    prior = json.loads(raw)
    if prior.get("status") != "conflict" or prior.get("repo") != str(repo):
        raise ValueError("matching conflict record required")
    if not scope(writes) <= set(prior["writes"]):
        raise ValueError("resolution expands original allowed scope")
    resolution = dict(approved_by=approved_by.strip(), conflict_sha256=hashlib.sha256(raw).hexdigest(),
                      expected=prior["expected"])
    return deliver(repo, state, prior["ref"], prior["base"],
                   [dict(commit=commit, writes=writes)], accept, _resolution=resolution)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dedicated-repo", action="store_true", required=True)
    ops = parser.add_subparsers(dest="op", required=True)
    for name in ("deliver", "recover", "resolve"):
        op = ops.add_parser(name)
        op.add_argument("repo")
        op.add_argument("state")
        if name == "resolve":
            op.add_argument("conflict_state")
        if name in ("deliver", "resolve"):
            op.add_argument("plan", type=Path)
    arg = parser.parse_args(argv)
    try:
        if arg.op == "resolve":
            out = resolve(arg.repo, arg.conflict_state, arg.state, **json.loads(arg.plan.read_text()))
        elif arg.op == "deliver":
            plan = json.loads(arg.plan.read_text())
            if set(plan) - {"ref", "base", "lanes", "accept", "record_overlap"}:
                raise ValueError("unknown delivery plan key")
            out = deliver(arg.repo, arg.state, **plan)
        else:
            out = recover(arg.repo, arg.state)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"RC60: {exc}\n")
    print(json.dumps(out))
    return 0 if out["status"] == "delivered" else 1


if __name__ == "__main__":
    raise SystemExit(main())
