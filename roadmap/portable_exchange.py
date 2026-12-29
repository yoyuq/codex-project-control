"""Local file exchange for one bounded provider/consumer candidate at a time."""
import argparse
import ast
import base64
import binascii
import json
import os
from pathlib import Path
import secrets
from contextlib import closing
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from .implementation_consumer import access as consumer_access
from .implementation_handoff import (
    DENIED_TEXT, MAX_FILE, MAX_TOTAL, event, exact, gitstr, pin_blob,
)
from .requirement_intake import encoded, local_git, local_git_env, local_git_executable, sha
from .scoped_host import is_tag
from .semantic_plan import need, strict_pairs

JOB = "cpc.portable-job.v1"
RESPONSE = "cpc.portable-candidate.v1"
BINDINGS = "attempt_id trial_id offer_id role worker source_commit source_tree proposed_path".split()
CARD_LIMIT = 4 * MAX_TOTAL + 32768


def read_json(path, cap):
    from .windows_paths import regular_fd
    import stat
    with os.fdopen(regular_fd(path), "rb") as f:
        info=os.fstat(f.fileno());need(stat.S_ISREG(info.st_mode) and info.st_nlink==1, "expected ordinary single-link exchange file")
        data = f.read(cap + 1)
    need(len(data) <= cap, "exchange file exceeds byte limit")
    return json.loads(data.decode("utf-8"), object_pairs_hook=strict_pairs,
                      parse_constant=lambda s: reject_constant(s))


def reject_constant(value):
    raise ValueError("nonstandard JSON constant: " + value)


def write_new(path, data):
    # Never overwrite another exchange file, including a symlink.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(encoded(data) + b"\n")
        f.flush()
        os.fsync(f.fileno())


def active(ledger, role):
    if role == "provider":
        need(ledger["status"] == "awaiting_host_readonly_claim",
             "provider is not accepting a portable job")
        return ledger["offer_id"]
    need(role == "consumer" and ledger["status"] == "consumer_candidate_expected",
         "consumer needs its independently authorized work offer")
    return ledger["consumer_work"]["offer_id"]


def issue(args, conn, ledger):
    card = read_json(args.card, CARD_LIMIT)
    role = card.get("role") if type(card) is dict else None
    offer = active(ledger, role)
    need(card.get("offer_id") == offer and sha({k: v for k, v in card.items() if k != "offer_id"}) == offer,
         "card is not the exact active ledger offer")
    need(card["schema"] == ("cpc.implementation-preflight-offer.v1" if role == "provider"
                           else "cpc.consumer-work-packet.v1"), "not a candidate work card")
    need(is_tag(args.worker) and (role == "provider" or args.worker == card["worker"]),
         "worker must be named by the trusted local operator and match authorization")
    row = conn.execute("SELECT body, consumed FROM portable_exchange WHERE offer=?", (offer,)).fetchone()
    if not row:
        job = dict(schema=JOB, attempt_id=secrets.token_hex(16), worker=args.worker,
                   card=card, **{k: card[k] for k in BINDINGS if k not in ("attempt_id", "worker")})
        conn.execute("INSERT INTO portable_exchange(offer,body) VALUES (?,?)", (offer, encoded(job)))
    else:
        job = json.loads(row[0])
        need(not row[1] and job["worker"] == args.worker, "cannot reassign an issued portable job")
    # Commit before export. Interrupted export is recoverable with identical
    # issue arguments and a different nonexistent output filename.
    conn.commit()
    write_new(args.job, job)
    return {"status": "portable_job_exported", "role": role, "worker": job["worker"],
            "attempt_id": job["attempt_id"], "dispatch_started": False, "write_admitted": False}


def build_candidate(repo, state, job, replacement):
    pin, tree, path = (job[k] for k in ("source_commit", "source_tree", "proposed_path"))
    old = pin_blob(repo, pin, path)
    need(gitstr(repo, "rev-parse", pin + "^{tree}") == tree, "portable source tree drifted")
    need(local_git(repo, "cat-file", "blob", old["blob"]) != replacement, "candidate does not change source")
    text = replacement.decode("utf-8")
    need(not DENIED_TEXT.search(text), "possible sensitive content in candidate; review locally")
    ast.parse(text, filename=path)
    return write_candidate_objects(repo,state,pin,tree,[(old,replacement)])


def write_candidate_objects(repo,state,pin,tree,replacements):
    """Internal Git plumbing; callers must independently validate every pinned path and replacement."""
    need(replacements and len({old["path"] for old,_ in replacements})==len(replacements),
         "duplicate or empty validated candidate paths")
    need(gitstr(repo,"rev-parse",pin+"^{tree}")==tree,"portable source tree drifted")
    with tempfile.TemporaryDirectory(prefix="portable-index-", dir=state) as scratch:
        env = local_git_env() | {
            "GIT_INDEX_FILE": str(Path(scratch) / "index"),
            "GIT_AUTHOR_NAME": "CPC Local Import", "GIT_AUTHOR_EMAIL": "cpc-local@localhost",
            "GIT_COMMITTER_NAME": "CPC Local Import", "GIT_COMMITTER_EMAIL": "cpc-local@localhost",
            "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
        }
        def plumbing(*argv, data=None):
            proc = subprocess.run(
                [local_git_executable(), "--no-optional-locks", "-c", "core.fsmonitor=false",
                 "-c", "commit.gpgsign=false", "-C", str(repo), *argv], env=env, timeout=15,
                input=data, stdin=subprocess.DEVNULL if data is None else None,
                capture_output=True, check=False,
            )
            need(proc.returncode == 0, "portable candidate Git plumbing failed")
            return proc.stdout.decode("ascii").strip()

        plumbing("read-tree", pin)
        for old,replacement in sorted(replacements,key=lambda item:item[0]["path"]):
            blob = plumbing("hash-object", "-w", "--no-filters", "--stdin", data=replacement)
            index_row = f"{old['mode']} {blob}\t{old['path']}\0".encode("ascii")
            plumbing("update-index", "-z", "--index-info", data=index_row)
        candidate_tree = plumbing("write-tree")
        candidate = plumbing("commit-tree", candidate_tree, "-p", pin, "-m", "CPC portable candidate")
    return dict(commit=candidate, tree=candidate_tree, base=pin, base_tree=tree, changed_paths=sorted(old["path"] for old,_ in replacements))


def receive(args, conn, ledger, state):
    need(args.accept_local_supervisor,
         "trusted local supervisor acknowledgment required; never forward a worker self-assertion")
    job = read_json(args.job, CARD_LIMIT)
    result = read_json(args.response, 4 * MAX_FILE // 3 + 8192)
    need(exact(job, "schema card " + " ".join(BINDINGS)) and job["schema"] == JOB,
         "invalid portable job")
    need(exact(result, "schema content_b64 " + " ".join(BINDINGS)) and result["schema"] == RESPONSE,
         "invalid candidate receipt shape; worker cannot approve, execute, or submit extra paths")
    offer = active(ledger, job["role"])
    row = conn.execute("SELECT body, consumed FROM portable_exchange WHERE offer=?", (offer,)).fetchone()
    need(row and not row[1] and row[0] == encoded(job), "job was not issued by this supervisor or was consumed")
    need(all(job[k] == result[k] for k in BINDINGS), "receipt does not bind exact job revision, path, role, worker and attempt")
    need(args.observed_worker == job["worker"], "independently observed worker does not match assigned worker")
    repo = Path(args.repo).resolve(strict=True)
    need(ledger["repo_root_id"] == sha(str(repo)), "different source repository")
    need(type(result["content_b64"]) is str, "candidate bytes must be base64 string")
    replacement = base64.b64decode(result["content_b64"], validate=True)
    need(len(replacement) <= MAX_FILE and base64.b64encode(replacement).decode() == result["content_b64"],
         "candidate payload exceeds limit or uses noncanonical encoding")
    candidate = build_candidate(repo, state, job, replacement)
    # Both transitions and the consumed marker belong to one SQLite transaction.
    def core_call(action, payload):
        input_file = Path(scratch) / "event.json"
        write_new(input_file, payload)
        options = SimpleNamespace(repo=str(repo), state=str(state), action=action, input=input_file,
                                  observed_sender=args.observed_worker, observed_event=payload["event_id"])
        try:
            return consumer_access(options, ledger) if job["role"] == "consumer" else event(options, ledger)
        finally:
            input_file.unlink()

    with tempfile.TemporaryDirectory(prefix="portable-events-", dir=state) as scratch:
        attempt = job["attempt_id"]
        fields = dict(trial_id=job["trial_id"], offer_id=offer)
        if job["role"] == "provider":
            fields |= dict(role="provider", worker=args.observed_worker)
            core_call("implementation-receive",
                      fields | dict(event_id="portable-claim-" + attempt, kind="claim", payload={}))
            output = core_call("implementation-receive",
                               fields | dict(event_id="portable-result-" + attempt,
                                             kind="attest_imported_commit", payload=candidate))
        else:
            output = core_call("implementation-consumer-receive",
                               fields | dict(event_id="portable-result-" + attempt, actor=args.observed_worker,
                                             schema="cpc.consumer-candidate.v1", candidate=candidate))
    receipt_id = sha(result)
    ledger["events"].append(dict(seq=len(ledger["events"]) + 1, kind="portable_supervisor_observed_candidate",
                                 receipt_id=receipt_id, offer_id=offer, attempt_id=attempt,
                                 observed_sender=args.observed_worker))
    conn.execute("UPDATE portable_exchange SET consumed=1 WHERE offer=?", (offer,))
    conn.execute("UPDATE ledger SET body=? WHERE id=1", (encoded(ledger).decode(),))
    return output | {"portable_receipt_id": receipt_id, "portable_attempt_id": attempt,
                     "authority": "explicit_trusted_local_supervisor"}


def create_response(args):
    job = read_json(args.job, CARD_LIMIT)
    need(exact(job, "schema card " + " ".join(BINDINGS)) and job["schema"] == JOB,
         "invalid portable job")
    with open(args.source, "rb") as f:
        replacement = f.read(MAX_FILE + 1)
    need(len(replacement) <= MAX_FILE, "candidate payload exceeds file limit")
    result = {k: job[k] for k in BINDINGS} | dict(
        schema=RESPONSE, content_b64=base64.b64encode(replacement).decode())
    write_new(args.response, result)
    return {"status": "portable_result_exported", "role": job["role"],
            "attempt_id": job["attempt_id"], "write_admitted": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    for action, flags in {
        "exchange-issue": ("state", "card", "worker", "job"),
        "exchange-receive": ("repo", "state", "job", "response", "observed-worker"),
        "exchange-result": ("job", "source", "response"),
    }.items():
        p = subs.add_parser(action)
        for flag in flags:
            p.add_argument("--" + flag, required=True)
        if action.endswith("receive"):
            p.add_argument("--accept-local-supervisor", action="store_true")
    try:
        args = parser.parse_args(argv)
        if args.action == "exchange-result":
            sys.stdout.buffer.write(encoded(create_response(args)) + b"\n")
            return 0
        state = Path(args.state).resolve(strict=True)
        db = state / "admission.db"
        need(db.is_file(), "no established implementation ledger")
        with closing(sqlite3.connect(db, timeout=5)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT body FROM ledger WHERE id=1").fetchone()
            need(row, "invalid implementation ledger")
            ledger = json.loads(row[0])
            conn.execute("CREATE TABLE IF NOT EXISTS portable_exchange("
                         "offer TEXT PRIMARY KEY, body BLOB NOT NULL, consumed INTEGER DEFAULT 0)")
            result = issue(args, conn, ledger) if args.action == "exchange-issue" else receive(args, conn, ledger, state)
        sys.stdout.buffer.write(encoded(result) + b"\n")
        return 0
    except (OSError, ValueError, TypeError, KeyError, SyntaxError, OverflowError, RecursionError, binascii.Error,
            sqlite3.Error, subprocess.SubprocessError) as exc:
        parser.exit(2, f"CPC portable exchange rejected: {exc}\n")
