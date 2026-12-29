"""Export a replay-checked local patch without touching the checkout or normal index."""
import os
from pathlib import Path
import subprocess
import tempfile

from .requirement_intake import local_git, local_git_env, local_git_executable
from .task import exact_checkout, load, locked, need, rawsha, save
from .windows_paths import reject_reparse


def replay(repo, scratch, base, patch):
    env = local_git_env() | {'GIT_INDEX_FILE': str(scratch / 'replay-index')}

    def git(*args, data=b''):
        result = subprocess.run([local_git_executable(), '--no-optional-locks',
                                 '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=' + str(scratch),
                                 '-C', str(repo), *args], env=env, capture_output=True, input=data, timeout=30)
        need(result.returncode == 0, 'isolated patch replay failed')
        return result.stdout.strip()

    git('read-tree', base)
    git('apply', '--cached', '--whitespace=nowarn', '-', data=patch)
    return git('write-tree').decode('ascii')


def export_patch(root, authorized):
    need(authorized, 'trusted local supervision required')
    with locked(root):
        state = load(root)
        req = state['request']
        need(state['phase'] == 'verified_candidate' and state['route']['mode'] in ('small', 'standard'),
             'patch export requires a verified scoped candidate')
        candidate = state['candidate']
        proof = state['verification']
        repo = Path(req['repo'])
        base = req['commit']
        commit, tree = candidate['commit'], candidate['tree']
        exact_checkout(repo, base, req['tree'])
        need(proof['passed'] is True and proof['commit'] == commit and proof['tree'] == tree
             and proof['oracle_sha256'] == req['oracle']['sha256']
             and proof['checks'] == [dict(id=k, passed=True) for k in req['oracle']['checks']],
             'verification does not cover this candidate')
        if state['route']['mode'] == 'standard':
            review = state['review']
            need(review['decision'] == 'accept' and review['reviewer'] != req['worker']
                 and (review['commit'], review['tree']) == (commit, tree), 'missing independent review')
        lineage = local_git(repo, 'rev-parse', commit + '^{tree}', commit + '^').decode('ascii').splitlines()
        need(lineage == [tree, base], 'candidate lineage changed')
        paths = local_git(repo, 'diff-tree', '-r', '--no-commit-id', '--name-only', '--no-renames',
                          '-z', base, commit).decode('ascii').split('\0')[:-1]
        need(sorted(paths) == candidate['changed_paths'] and set(paths) <= set(state['write']),
             'candidate paths do not match the authorized scope')
        patch = local_git(repo, 'diff', '--binary', '--full-index', '--no-renames', '--no-ext-diff',
                          '--no-textconv', '--no-color', '--src-prefix=a/', '--dst-prefix=b/', base, commit, '--')
        need(patch, 'empty candidate patch')
        target = root / ('candidate-' + tree + '.patch')
        reject_reparse(target)
        record = dict(schema='cpc.patch.v1', task_id=req['task_id'], base=base, commit=commit,
                      tree=tree, path=str(target), sha256=rawsha(patch), changed_paths=sorted(paths),
                      replay_verified=True, applied=False)
        need(state.get('patch', record) == record, 'previous export differs')
        with tempfile.TemporaryDirectory(dir=root, prefix='.patch-') as tmp:
            scratch = Path(tmp)
            need(replay(repo, scratch, base, patch) == tree, 'patch does not reproduce the verified tree')
            staged = scratch / 'candidate.patch'
            with staged.open('xb') as out:
                out.write(patch)
                out.flush()
                os.fsync(out.fileno())
            try:
                os.link(staged, target)
            except FileExistsError:
                need(not target.is_symlink() and target.is_file() and target.stat().st_size == len(patch)
                     and target.read_bytes() == patch, 'refusing to overwrite an existing export')
        if 'patch' not in state:
            state['patch'] = record
            save(root, state)
        return record
