"""Project-scoped, explicitly approved requirements and design memory.

Approver/source are attestations from the host, not authenticated identities.
Store only project-relevant summaries, never credentials or personal records.
Context export omits historical values and database timestamps, not secrets embedded
in an approved summary or provenance string; the host must review text at ingress.
"""
import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

KINDS = ("requirement", "preference", "decision")
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}\Z")
SCHEMA = """CREATE TABLE IF NOT EXISTS rc58_events (
 project TEXT NOT NULL, module TEXT NOT NULL, key TEXT NOT NULL,
 revision INTEGER NOT NULL, kind TEXT NOT NULL, value TEXT,
 source TEXT NOT NULL, approved_by TEXT NOT NULL,
 recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY (project, module, key, revision)
)"""


def _id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("invalid identifier")
    return value


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"expected nonempty summary up to {limit} characters")
    if any(ord(c) < 32 and c not in ("\n", "\t") for c in value):
        raise ValueError("invalid control character")
    return value.strip()


class Ledger:
    """Immutable event history, optimistic revision checks, no global memory."""

    def __init__(self, db, *, read_only=False):
        self.db = db
        self.read_only = read_only
        if not read_only:
            with closing(self._connect()) as con, con:
                con.execute(SCHEMA)

    def _connect(self):
        target = Path(self.db).resolve(strict=True).as_uri() + "?mode=ro" if self.read_only else self.db
        con = sqlite3.connect(target, timeout=10, uri=self.read_only)
        con.row_factory = sqlite3.Row
        return con

    @staticmethod
    def _scope(project, module, key):
        return _id(project), "" if module is None else _id(module), _id(key)

    def _append(self, *, project, module, key, expected, kind, value, source, approved_by):
        if self.read_only:
            raise ValueError("ledger is read-only")
        scope = self._scope(project, module, key)
        source, approved_by = _text(source, 160), _id(approved_by)
        if type(expected) is not int or expected < 0:
            raise ValueError("expected revision must be a nonnegative integer")
        with closing(self._connect()) as con, con:
            con.execute("BEGIN IMMEDIATE")
            old = con.execute(
                "SELECT * FROM rc58_events WHERE project=? AND module=? AND key=? "
                "ORDER BY revision DESC LIMIT 1", scope
            ).fetchone()
            if expected != (old["revision"] if old else 0):
                raise ValueError("stale expected revision")
            if value is None:
                if not old or old["value"] is None:
                    raise ValueError("no active entry to revoke")
                kind = old["kind"]
            elif old and old["kind"] != kind:
                raise ValueError("kind is immutable for a scoped key")
            elif old and old["value"] == value:
                raise ValueError("identical value is not a revision")
            row = con.execute(
                "INSERT INTO rc58_events "
                "(project,module,key,revision,kind,value,source,approved_by) "
                "VALUES (?,?,?,?,?,?,?,?) RETURNING *",
                (*scope, expected + 1, kind, value, source, approved_by)
            ).fetchone()
            return dict(row)

    def record(self, *, project, key, kind, value, source, approved_by, module=None, expected=0):
        if kind not in KINDS:
            raise ValueError("unknown memory kind")
        return self._append(project=project, module=module, key=key, expected=expected,
                            kind=kind, value=_text(value, 2000), source=source,
                            approved_by=approved_by)

    def revoke(self, *, project, key, source, approved_by, expected, module=None):
        return self._append(project=project, module=module, key=key, expected=expected,
                            kind=None, value=None, source=source, approved_by=approved_by)

    def active(self, project, module=None):
        """Exact scope: pass None for project-level entries; never guess precedence."""
        scope = (_id(project), "" if module is None else _id(module))
        with closing(self._connect()) as con:
            rows = con.execute(
                "SELECT e.* FROM rc58_events e WHERE project=? AND module=? AND value IS NOT NULL "
                "AND revision = (SELECT max(other.revision) FROM rc58_events other "
                "WHERE other.project=e.project AND other.module=e.module AND other.key=e.key)"
                " ORDER BY key", scope
            )
            return [dict(row) for row in rows]

    def context(self, project, module=None):
        """Export the current approved summaries from project and exact module scope."""
        project = _id(project)
        module_scope = "" if module is None else _id(module)
        with closing(self._connect()) as con:
            rows = con.execute(
                "SELECT e.module,e.key,e.revision,e.kind,e.value,e.source,e.approved_by "
                "FROM rc58_events e WHERE project=? AND module IN ('',?) AND value IS NOT NULL "
                "AND revision=(SELECT max(other.revision) FROM rc58_events other "
                "WHERE other.project=e.project AND other.module=e.module AND other.key=e.key) "
                "ORDER BY key,module", (project, module_scope)
            )
            entries = [dict(row) for row in rows]
        keys = [entry["key"] for entry in entries]
        conflicts = sorted({b for a, b in zip(keys, keys[1:]) if a == b})
        if conflicts:
            raise ValueError("ambiguous cross-scope keys: " + ", ".join(conflicts))
        out = dict(schema="rc58-context/v1", project=project, module=module, entries=entries)
        payload = json.dumps(out, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return out | {"digest": sha256(payload.encode("utf-8")).hexdigest()}

    def history(self, project, key, module=None):
        with closing(self._connect()) as con:
            return [dict(row) for row in con.execute(
                "SELECT * FROM rc58_events WHERE project=? AND module=? AND key=? ORDER BY revision",
                self._scope(project, module, key)
            )]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db")
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("record", "revoke", "active", "history", "context"):
        p = sub.add_parser(action)
        p.add_argument("project")
        p.add_argument("--module")
        if action not in ("active", "context"):
            p.add_argument("key")
        if action in ("record", "revoke"):
            p.add_argument("--source", required=True)
            p.add_argument("--approved-by", required=True)
            p.add_argument("--expected", required=action == "revoke", default=0, type=int)
        if action == "record":
            p.add_argument("--kind", choices=KINDS, required=True)
            p.add_argument("--value", required=True)
    args = vars(parser.parse_args())
    try:
        action = args.pop("action")
        ledger = Ledger(args.pop("db"), read_only=action in ("active", "history", "context"))
        print(json.dumps(getattr(ledger, action)(**args), ensure_ascii=False))
    except (ValueError, sqlite3.Error, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
