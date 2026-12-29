"""Inventory an exact committed Git tree and build a bounded static Python graph."""
import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import signal
import subprocess
import sys

from . import organize
from .requirement_intake import local_git, local_git_env, local_git_executable


MAX_TRACKED = 50_000
MAX_TREE_BYTES = 20 * 1024 * 1024
MAX_FILES = 2_500
MAX_BYTES = 64 * 1024 * 1024
METADATA = frozenset({'setup.py', 'setup.cfg', 'pyproject.toml'})
NONPROD = frozenset({'tests', 'test', 'docs', 'doc', 'examples', 'benchmarks', 'scripts', 'tools', 'fixtures'})


@contextmanager
def deadline(seconds):
    # This entry is a fresh CLI process on supported POSIX environments.
    def expired(_signum, _frame):
        raise TimeoutError('wide scan deadline exceeded')
    prev = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, prev)


def tree_bytes(repo, pin):
    env = local_git_env()
    cmd = [local_git_executable(), '--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', str(repo),
           'ls-tree', '-r', '-l', '-z', '--full-tree', pin]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env) as p:
        try:
            raw = p.stdout.read(MAX_TREE_BYTES + 1)
            organize.require(len(raw) <= MAX_TREE_BYTES, 'Git tree inventory exceeds byte limit')
            organize.require(p.wait(timeout=15) == 0, 'committed local Git tree unavailable')
            return raw
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()


@dataclass(frozen=True)
class Inventory:
    commit: str
    rows: tuple
    sizes: dict
    blocked_python: tuple


def collect(repo, pin):
    root = Path(local_git(repo, 'rev-parse', '--show-toplevel').decode().strip())
    commit = local_git(repo, 'rev-parse', 'HEAD').decode().strip()
    organize.require(root == repo and organize.HEX.fullmatch(pin) and pin == commit,
                     'wide scan requires the full committed Git root HEAD pin')
    raw = tree_bytes(repo, pin)
    organize.require(raw.count(b'\0') <= MAX_TRACKED and (not raw or raw.endswith(b'\0')),
                     'Git tree inventory exceeds path limit or is incomplete')
    counts = Counter({k: 0 for k in (
        'tracked', 'eligible', 'eligible_python', 'eligible_metadata', 'unclassified_format',
        'nonproduction_top_level', 'protected_or_non_regular', 'blob_too_large')})
    rows, blocked, sizes, roots = [], [], {}, Counter()
    for row in raw.split(b'\0'):
        if not row:
            continue
        fields, pathbytes = row.split(b'\t', 1)
        mode, kind, oid, size_raw = fields.decode('ascii').split()
        path = pathbytes.decode('utf8', 'surrogateescape')
        counts['tracked'] += 1
        if not organize.safe(path) or kind != 'blob' or mode not in {'100644', '100755'}:
            counts['protected_or_non_regular'] += 1
            if not organize.safe(path) and path.endswith('.py'):
                blocked.append(path)
            continue
        top = PurePosixPath(path).parts[0]
        if '/' in path and top.lower() in NONPROD:
            counts['nonproduction_top_level'] += 1
            continue
        metadata = path in METADATA
        if not (metadata or path.endswith('.py')):
            counts['unclassified_format'] += 1
            continue
        organize.require(organize.HEX.fullmatch(oid), 'invalid Git tree blob')
        size = int(size_raw)
        organize.require(size >= 0 and path not in sizes, 'invalid duplicate or size in Git tree')
        if size > (65536 if metadata else organize.MAX_BYTES):
            counts['blob_too_large'] += 1
            continue
        rows.append((path, mode, kind, oid))
        sizes[path] = size
        roots[top if '/' in path else '(root)'] += 1
        counts['eligible'] += 1
        counts['eligible_metadata' if metadata else 'eligible_python'] += 1
    inventory = Inventory(pin, tuple(rows), sizes, tuple(blocked))
    report = {'counts': dict(counts), 'eligible_scopes': dict(sorted(roots.items())),
              'eligible_blob_bytes': sum(sizes.values()), 'git_tree_inventory_sha256': hashlib.sha256(raw).hexdigest(),
              'untracked_considered': False, 'whole_runtime_graph': False}
    return inventory, report


def main(argv=None, *, bounded_worker=False):
    parser = argparse.ArgumentParser(prog='cpc_run wide-scan', description=__doc__)
    parser.add_argument('--repo', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--file-budget', type=int, default=1000)
    parser.add_argument('--byte-budget', type=int, default=16*1024*1024)
    parser.add_argument('--timeout', type=int, default=120)
    a = parser.parse_args(argv)
    # Windows has no SIGALRM. An outer trusted CPC-only subprocess imposes
    # the wall deadline, not an unbounded scan or repository-supplied command.
    if os.name=='nt' and not bounded_worker:
        if not 1 <= a.timeout <= 300:
            print(json.dumps({'status':'wide_scan_rejected','reason':'wide scan timeout outside supported range','graph':None}))
            return 2
        child_argv=list(sys.argv[1:] if argv is None else argv)
        code=("import sys;sys.path.insert(0,"+repr(str(Path(__file__).resolve().parents[1]))+
              ");from roadmap.wide_scan import main;raise SystemExit(main(sys.argv[1:],bounded_worker=True))")
        try:
            proc=subprocess.run([sys.executable,'-I','-B','-c',code,*child_argv],capture_output=True,
                                timeout=a.timeout,check=False)
            if proc.returncode in (0,2) and proc.stdout:
                json.loads(proc.stdout.decode('utf8'));print(proc.stdout.decode('utf8').strip());return proc.returncode
        except (OSError,ValueError,subprocess.SubprocessError):
            pass
        print(json.dumps({'status':'wide_scan_rejected','reason':'local bounded scan timed out or failed',
                          'graph':None,'dispatch_started':False,'write_admitted':False}));return 2
    graph, report = None, None
    budget = {'files': a.file_budget, 'blob_bytes': a.byte_budget, 'seconds': a.timeout}
    try:
        organize.require((hasattr(signal, 'setitimer') or bounded_worker and os.name=='nt') and 1 <= a.file_budget <= MAX_FILES
                         and 1 <= a.byte_budget <= MAX_BYTES and 1 <= a.timeout <= 300,
                         'unsupported platform or wide scan budget outside supported range')
        from contextlib import nullcontext
        with (nullcontext() if bounded_worker and os.name=='nt' else deadline(a.timeout)):
            repo = Path(a.repo).resolve(strict=True)
            prepared, report = collect(repo, a.commit)
            if (not report['counts']['eligible_python'] or len(prepared.rows) > a.file_budget
                    or report['eligible_blob_bytes'] > a.byte_budget):
                status, rc = 'bounded_scope_not_admitted', 2
            else:
                graph = organize._scan(repo, [], prepared=prepared)
                status, rc = 'bounded_static_graph', 0
            answer = {'status': status, 'budget': budget, 'source_commit': a.commit, 'inventory': report,
                      'selection': 'validated_automatic_safe_git_inventory', 'graph': graph,
                      'dispatch_started': False, 'write_admitted': False}
            payload = json.dumps(answer, sort_keys=True, ensure_ascii=True, allow_nan=False)
    except (ValueError, OSError, subprocess.SubprocessError, RecursionError) as e:
        reason = str(e) if isinstance(e, ValueError) else (
            'wide scan deadline exceeded' if isinstance(e, TimeoutError) else 'local bounded scan could not complete')
        payload = json.dumps({'status': 'wide_scan_rejected', 'reason': reason, 'graph': None,
                              'inventory': report, 'budget': budget, 'dispatch_started': False,
                              'write_admitted': False}, sort_keys=True)
        rc = 2
    print(payload)
    return rc
