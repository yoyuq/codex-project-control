"""Journaled scoped delivery. Never reset, stash, stage or replace an unrelated file."""
import os
from pathlib import Path
import stat
import subprocess
import tempfile

from .contract import Blocked
from .requirement_intake import local_git
from .task import need, rawsha, sha
from .windows_paths import reject_reparse, regular_fd


def snapshot(root, path):
    target = root / path
    reject_reparse(target)
    current = root
    for part in Path(path).parts:
        current = current / part
        need(not current.is_symlink(), 'workspace contains a symlink')
    need(target.parent.is_dir(), 'missing workspace directory')
    if not os.path.lexists(target):
        need(not any(e.name.casefold() == target.name.casefold() for e in target.parent.iterdir()),
             'case alias in workspace')
        return None
    with os.fdopen(regular_fd(target),'rb') as f:
        info = os.fstat(f.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 96000,
             'target must be a single bounded regular file')
        return f.read(96001)


def signature(data):
    return None if data is None else rawsha(data)


def head(root):
    return local_git(root, 'rev-parse', '--verify', 'HEAD^{commit}').decode().strip()


def stage(root, paths):
    return local_git(root, 'ls-files', '--stage', '-z', '--', *paths)


def initial(root, pin, originals):
    paths = sorted(originals)
    index = stage(root, paths)
    tracked = {p for p, v in originals.items() if v is not None}
    entries = [r.split(b'\t',1) for r in index.split(b'\0') if r]
    dirty = {name.decode() for _, name in entries} != tracked or len(entries) != len(tracked)
    for record, path in entries:
        mode, oid, slot = record.split()
        baseline = local_git(root,'ls-tree','-z',pin,'--',path.decode())
        dirty |= not baseline.startswith(mode + b' blob ' + oid + b'\t') or slot != b'0'
    before = {}
    for p, raw in originals.items():
        data = snapshot(root,p)
        before[p] = signature(data)
        if raw != data and not (raw is not None and data is not None and raw.replace(b'\n',b'\r\n') == data):
            dirty = True
    return dict(head=pin, index=rawsha(index), before=before, conflict=dirty)


def check_target(root, start):
    if (start['conflict'] or head(root) != start['head']
            or rawsha(stage(root, sorted(start['before']))) != start['index']):
        raise Blocked('workspace_conflict', 'Target baseline, staged content or original files conflict. Patch retained.')


def replace_one(root, path, expected, new):
    target = root / path
    if signature(snapshot(root, path)) != expected:
        raise Blocked('workspace_conflict', f'{path} changed. No overwrite.')
    if new is None:
        target.unlink()
        return
    fd, temp = tempfile.mkstemp(dir=target.parent, prefix='.cpc-')
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(new)
            stream.flush()
            os.fsync(stream.fileno())
        if expected is not None:
            os.chmod(temp, stat.S_IMODE(target.stat().st_mode))
            if signature(snapshot(root, path)) != expected:
                raise Blocked('workspace_conflict', f'{path} changed during delivery.')
            os.replace(temp, target)
        else:
            os.link(temp, target)
    finally:
        Path(temp).unlink(missing_ok=True)


def apply(root, flow, originals, outputs, persist, verify, checkpoint=lambda:None):
    start = flow['target']
    check_target(root, start)
    after = {p: signature(data) for p,data in outputs.items()}
    need(set(after)==set(start['before']), 'workspace path mismatch')
    operation = sha([flow['patch']['tree'], str(root), start, after])
    journal = flow.get('journal')
    if not journal:
        for p, sig in start['before'].items():
            if signature(snapshot(root,p)) != sig:
                raise Blocked('workspace_conflict', f'{p} changed after planning. Patch retained.')
        journal = flow['journal'] = dict(id=operation, completed=[], pending=None)
        persist()
    need(journal['id']==operation,'delivery identity changed')
    try:
        for path in sorted(outputs):
            checkpoint()
            data = snapshot(root,path)
            if path in journal['completed']:
                need(signature(data)==after[path],'previously applied file changed')
                continue
            if journal['pending']==path and signature(data)==after[path]:
                # The write reached disk, but process exit preceded the receipt.
                pass
            else:
                check_target(root,start)
                journal['pending']=path
                persist()
                replace_one(root,path,start['before'][path],outputs[path])
                need(snapshot(root,path)==outputs[path],'workspace write mismatch')
            journal['completed'].append(path)
            journal['pending']=None
            persist()
        check_target(root,start)
        materialized = {path:snapshot(root,path) for path in outputs}
        need(materialized==outputs,'workspace bytes differ from candidate')
        result = verify(materialized)
        checkpoint()
        need(result['passed'],'final scoped workspace verification failed')
        check_target(root,start)
        need(all(snapshot(root,p)==v for p,v in outputs.items()), 'workspace changed during verification')
        flow['workspace_verification']=result
        journal['verified']=True
        persist()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        # Restore only our exact writes, never a third party's subsequent edit.
        remaining = []
        pending=journal['pending']
        if pending and pending not in journal['completed'] and signature(snapshot(root,pending))==after[pending]:
            journal['completed'].append(pending)
        for p in reversed(journal['completed']):
            try:
                raw = originals[p]
                if signature(raw) != start['before'][p] and raw is not None:
                    raw = raw.replace(b'\n',b'\r\n')
                need(signature(raw)==start['before'][p], 'baseline unavailable')
                check_target(root,start)
                replace_one(root,p,after[p],raw)
            except (ValueError,OSError):
                remaining.append(p)
        journal.update(completed=remaining[::-1],pending=None,rollback_incomplete=remaining)
        persist()
        if isinstance(exc,Blocked) and exc.code in ('paused','cancelled') and not remaining:
            raise
        raise Blocked('workspace_conflict', f'{exc}. Patch retained. Inspect paths: {remaining}') from exc
