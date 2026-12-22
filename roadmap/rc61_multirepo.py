"""Local, cooperating-writer release protocol. Not distributed or production routing.

State directory and gate command must be under operator control. Gates are trusted
host programs, not sandboxed; Git archives isolate inputs from uncommitted work.
Requires a filesystem supporting flock, atomic rename and directory fsync.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import uuid

if __package__:
    from .test_matrix import evaluate as evaluate_test_matrix
else:  # Keep the historical direct-script CLI supported.
    from test_matrix import evaluate as evaluate_test_matrix

ROLES = ("provider", "consumer")
SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


def encode(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n").encode()


def digest(obj):
    return hashlib.sha256(encode(obj)).hexdigest()


def load(path):
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError(f"{path.name}: expected a JSON object")
    return obj


def syncdir(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write(path, obj):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(encode(obj))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        syncdir(path.parent)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def need(ok, message):
    if not ok:
        raise ValueError(message)


def barrier(phase):
    if os.environ.get("RC61_BARRIER") == phase:
        import time
        Path(os.environ["RC61_BARRIER_FILE"]).write_text(phase)
        while True:
            time.sleep(60)


def pair_ok(pair):
    return isinstance(pair, dict) and set(pair) == set(ROLES) and all(
        isinstance(v, str) and SHA.fullmatch(v) for v in pair.values()
    )


def check_gate_files(files, *, read=False):
    need(isinstance(files, dict) and files, "gate_files must be a nonempty hash map")
    for filename, pin in files.items():
        path = Path(filename)
        need(path.is_absolute() and isinstance(pin, str)
             and re.fullmatch(r"[0-9a-f]{64}", pin), "invalid gate file pin")
        if read:
            need(path.is_file(), f"pinned gate file missing: {filename}")
            with path.open("rb") as f:
                actual = hashlib.file_digest(f, "sha256").hexdigest()
            need(actual == pin, f"pinned gate file hash mismatch: {filename}")


def verify(record):
    proof = record["proof"]
    payload = {k: v for k, v in proof.items() if k != "sha256"}
    if "gate_files" in payload:
        check_gate_files(payload["gate_files"])
    need(pair_ok(record["pair"]) and payload["pair"] == record["pair"]
         and payload["scope"] == record["scope"] and payload["exit_code"] == 0
         and proof["sha256"] == digest(payload), "invalid pinned gate proof")


def gate(plan, pair):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GIT_", "RC61_"))}
    archive_hashes = {}
    matrix = (evaluate_test_matrix(plan["test_matrix"], plan["gate_files"], pair["provider"])
              if "test_matrix" in plan else None)
    with tempfile.TemporaryDirectory(prefix="rc61-gate-") as work:
        for role in ROLES:
            repo = Path(plan[role]["repo"])
            need(repo.is_absolute() and repo.is_dir(), f"{role}: expected absolute local repo path")
            commit = pair[role]
            git = ["git", "-C", str(repo)]
            resolved = subprocess.check_output(git + ["rev-parse", "--verify", commit + "^{commit}"], env=env)
            need(resolved.decode().strip() == commit, f"{role}: pin is not a commit")
            archive = Path(work) / (role + ".tar")
            with archive.open("wb") as f:
                subprocess.run(git + ["archive", "--format=tar", commit], stdout=f, check=True, env=env)
            with archive.open("rb") as f:
                archive_hashes[role] = hashlib.file_digest(f, "sha256").hexdigest()
            dest = Path(work) / role
            dest.mkdir()
            with tarfile.open(archive) as tar:
                tar.extractall(dest, filter="data")
            env["RC61_" + role.upper()] = str(dest)
        if "gate_files" in plan:
            check_gate_files(plan["gate_files"], read=True)
        run = subprocess.run(plan["gate"], cwd=env["RC61_PROVIDER"], env=env,
                             capture_output=True, timeout=300, check=False)
        if "gate_files" in plan:
            check_gate_files(plan["gate_files"], read=True)
        need(run.returncode == 0, f"pinned gate failed (exit {run.returncode})")
    payload = dict(pair=pair, scope=plan["scope"], argv=plan["gate"], exit_code=0,
                   archive_sha256=archive_hashes,
                   stdout_sha256=hashlib.sha256(run.stdout).hexdigest(),
                   stderr_sha256=hashlib.sha256(run.stderr).hexdigest())
    if "gate_files" in plan:
        payload["gate_files"] = plan["gate_files"]
    if matrix is not None:
        payload["test_matrix"] = matrix
    return dict(payload, sha256=digest(payload))


def release(state, action, approve, plan_path=None):
    need(isinstance(approve, str) and approve.strip(), "explicit approval scope required")
    state = Path(state)
    if not state.exists():
        state.mkdir(exist_ok=True)
        syncdir(state.parent)
    active_path, intent_path = state / "active.json", state / "intent.json"
    with (state / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        active, intent = load(active_path), load(intent_path)
        if active is not None:
            verify(active)
        if action == "recover":
            if intent is None:
                need(active is not None and active["scope"] == approve, "no approved intent or active release")
                return active
            after, before = intent["after"], intent["before"]
            need(intent["scope"] == approve == after["scope"], "approval scope mismatch")
            need(intent["sha256"] == digest({k: v for k, v in intent.items() if k != "sha256"}),
                 "intent checksum mismatch")
            verify(after)
            need(active == before or active == after, "active manifest drift; refusing recovery")
        else:
            need(intent is None, "pending intent; recover first")
            before = active
            if action == "apply":
                plan = load(Path(plan_path))
                need(isinstance(plan, dict) and plan.get("scope") == approve, "approval scope mismatch")
                need(active is None or active["scope"] == approve, "active release belongs to another scope")
                matrix_required = bool(active and
                    (active.get("matrix_required") or "test_matrix" in active["proof"]))
                need(not matrix_required or "test_matrix" in plan,
                     "test_matrix required after first adoption in this scope")
                expected = plan["expected"]
                need(expected is None or pair_ok(expected), "invalid expected pair")
                pair = {role: plan[role]["commit"] for role in ROLES}
                need(pair_ok(pair), "full provider and consumer commit IDs required")
                argv = plan["gate"]
                need(isinstance(argv, list) and argv and all(isinstance(s, str) and s for s in argv),
                     "trusted gate argv required")
                if active and active["pair"] == pair and active.get("plan_sha256") == digest(plan):
                    return active
                need((active["pair"] if active else None) == expected, "expected pair drift")
                need(pair != expected, "candidate pair already active")
                proof = gate(plan, pair)
                # A writer that bypasses flock is unsupported; detect observed drift before intent.
                need(load(active_path) == before, "active manifest drift during gate")
                after = dict(id=uuid.uuid4().hex, pair=pair, proof=proof, scope=approve,
                             plan_sha256=digest(plan), previous=(
                                 {k: active[k] for k in ("pair", "proof", "scope")} if active else None))
            else:
                need(active and active["scope"] == approve, "approval scope mismatch")
                if active.get("operation") == "rollback":
                    return active
                previous = active.get("previous")
                need(previous is not None and previous["scope"] == approve, "no approved previous pair")
                verify(previous)
                after = dict(previous, id=uuid.uuid4().hex, previous=None, operation="rollback")
            if "test_matrix" in after["proof"] or (active and
                    (active.get("matrix_required") or "test_matrix" in active["proof"])):
                after["matrix_required"] = True
            body = dict(scope=approve, before=before, after=after)
            write(intent_path, dict(body, sha256=digest(body)))
            barrier("after_intent")
        if active != after:
            need(load(active_path) == before, "active manifest drift before activation")
            write(active_path, after)
            barrier("after_replace")
        intent_path.unlink()
        syncdir(state)
        return after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("apply", "recover", "rollback"):
        command = actions.add_parser(action)
        command.add_argument("--approve", required=True)
        if action == "apply":
            command.add_argument("--plan", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(release(args.state, args.action, args.approve, getattr(args, "plan", None)), sort_keys=True))
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError, tarfile.TarError) as e:
        print(f"RC61 release refused: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
