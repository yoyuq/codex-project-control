"""Write-scope backend for Linux. Not a general-purpose security sandbox."""
import json
import os
from pathlib import Path, PurePosixPath
import sqlite3
import stat
import subprocess


def paths(root, allowed):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("checkout required")
    accepted = []
    for raw in sorted(set(allowed)):
        rel = PurePosixPath(raw)
        if raw != str(rel) or rel.is_absolute() or not rel.parts or any(
            s in (".", "..", ".git") for s in rel.parts
        ):
            raise ValueError("noncanonical or forbidden path")
        f = root
        for comp in rel.parts:
            f = f / comp
            if f.is_symlink():
                raise ValueError("symlink in allowlist")
        st = f.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError("expected a private, pre-existing regular file")
        accepted.append((str(f), "/work/" + raw))
    return root, accepted


MAX_GUARDED_INPUT = 96_000


def run_private(root, allowed, argv, *, timeout=30, input_bytes=None):
    """Caller owns private isolated checkout exclusively until completion."""
    if not argv or not str(argv[0]).startswith("/usr/bin/"):
        raise ValueError("explicit executable in sandbox required")
    if input_bytes is not None and (type(input_bytes) is not bytes or len(input_bytes) > MAX_GUARDED_INPUT):
        raise ValueError("guarded input exceeds scope")
    root, accepted = paths(root, allowed)
    cmd = ["/usr/bin/bwrap", "--unshare-user", "--unshare-pid", "--unshare-ipc",
           "--disable-userns", "--die-with-parent", "--cap-drop", "ALL",
           "--clearenv", "--setenv", "PATH", "/usr/bin", "--setenv", "LC_ALL", "C.UTF-8",
           "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
           "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
           "--proc", "/proc", "--ro-bind", str(root), "/work", "--chdir", "/work"]
    for src, dst in accepted:
        cmd.extend(("--bind", src, dst))
    transport = {"stdin": subprocess.DEVNULL} if input_bytes is None else {"input": input_bytes}
    return subprocess.run([*cmd, "--", *argv], **transport,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          close_fds=True, timeout=timeout, check=False)


class Ledger:
    """Supervisor only. Store outside worker-visible mounts; never trust worker claims."""
    def __init__(self, path):
        self.db=None
        try:
            self.db = sqlite3.connect(path, isolation_level=None)
            self.db.execute("""CREATE TABLE IF NOT EXISTS receipts(
                slot TEXT PRIMARY KEY, binding TEXT NOT NULL, state TEXT NOT NULL,
                evidence TEXT)""")
        except BaseException:
            if self.db is not None:self.close()
            raise

    def close(self):
        self.db.close()

    @staticmethod
    def binding(role, attempt, revision):
        if not all(isinstance(x, str) and x for x in (role, attempt, revision)):
            raise ValueError("empty receipt identity")
        return json.dumps([role, attempt, revision])

    def reserve(self, slot, role, attempt, revision, *, prior=None):
        data = self.binding(role, attempt, revision)
        if prior is None:
            return self.db.execute("INSERT OR IGNORE INTO receipts VALUES(?,?,'leased',NULL)",
                                   (slot, data)).rowcount == 1
        if data == prior:
            return False
        return self.db.execute("""UPDATE receipts SET binding=?, state='leased', evidence=NULL
            WHERE slot=? AND binding=?""", (data, slot, prior)).rowcount == 1

    def complete(self, slot, binding, result, *, validated_evidence=None):
        # Only caller-validated output enters evidence; stdout cannot supply identity.
        success = result.returncode == 0 and isinstance(validated_evidence, str) and bool(validated_evidence)
        return self.db.execute("""UPDATE receipts SET state=?, evidence=? WHERE slot=?
            AND binding=? AND state='leased'""",
            ("accepted" if success else "rejected", validated_evidence if success else None,
             slot, binding)).rowcount == 1

    def accepted(self, slot, binding):
        row = self.db.execute("""SELECT evidence FROM receipts WHERE slot=?
            AND binding=? AND state='accepted'""", (slot, binding)).fetchone()
        return row[0] if row else None


def execute_lease(ledger, *, slot, role, attempt, revision, checkout, allowed, argv,
                  validate, timeout=30, input_bytes=None):
    """One supervisor-owned attempt. validate(result) returns evidence or None.

    The returned boolean is not an authorization to publish outside this slot.
    Always check accepted() against the *current* binding during promotion.
    Do not replay after ambiguous launch/exit; use the scheduler's reconciliation.
    """
    binding = ledger.binding(role, attempt, revision)
    # Claim once from a durable lease, before process launch. A crash after this
    # write leaves an ambiguous running lease, not an invitation to spawn again.
    claimed = ledger.db.execute("""UPDATE receipts SET state='running' WHERE slot=?
        AND binding=? AND state='leased'""", (slot, binding)).rowcount == 1
    if not claimed:
        return False
    try:
        transport = {} if input_bytes is None else {"input_bytes": input_bytes}
        result = run_private(checkout, allowed, argv, timeout=timeout, **transport)
        evidence = validate(result) if result.returncode == 0 else None
    except subprocess.TimeoutExpired:
        return False  # supervisor still needs host reconciliation
    except (OSError, ValueError):
        result = subprocess.CompletedProcess(argv, 125)
        evidence = None
    success = result.returncode == 0 and isinstance(evidence, str) and bool(evidence)
    changed = ledger.db.execute("""UPDATE receipts SET state=?, evidence=? WHERE slot=?
        AND binding=? AND state='running'""",
        ("accepted" if success else "rejected", evidence if success else None,
         slot, binding)).rowcount == 1
    return success and changed
