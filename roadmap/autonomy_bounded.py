"""Versioned large-file candidate path. This module never admits guarded apply."""
import ast
import base64
import hashlib
import io
from pathlib import Path
import subprocess
import tempfile
import tokenize

from .implementation_handoff import DENIED_TEXT, MAX_FILE, gitstr, prodpath, validpath
from .requirement_intake import HEX, local_git, local_git_env, local_git_executable
from .semantic_plan import need

MODE = 'bounded_hunks_v1'
MAX_BLOB = 128 * 1024
MAX_DELTA = 2048
MAX_HUNKS = 4


def profile():
    return dict(result_mode=MODE, old_whole_file_cap=MAX_FILE, file_cap=MAX_BLOB,
                changed_bytes_cap=MAX_DELTA, max_hunks=MAX_HUNKS,
                candidate_only=True, apply_admitted=False)


def bounded_pin(repo, revision, path):
    need(type(revision) is str and HEX.fullmatch(revision) and
         validpath(path) and prodpath(path), 'bounded profile needs exact committed production Python')
    raw = local_git(repo, 'ls-tree', '-lz', '--full-tree', revision, '--', ':(literal)' + path)
    rows = raw.rstrip(b'\0').split(b'\0')
    need(len(rows) == 1 and b'\t' in rows[0], 'bounded path must exist exactly once')
    head, name = rows[0].split(b'\t', 1)
    mode, kind, oid, size = head.decode('ascii').split()
    need(name.decode('utf-8') == path and mode in ('100644', '100755') and kind == 'blob'
         and HEX.fullmatch(oid) and MAX_FILE < int(size) <= MAX_BLOB,
         'bounded profile requires one existing ordinary large Python blob in range')
    return dict(path=path, mode=mode, blob=oid, size=int(size))


def utf8_source(raw):
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    except SyntaxError as exc:
        raise ValueError('bounded profile requires UTF-8 without an alternate encoding cookie') from exc
    need(encoding == 'utf-8', 'bounded profile requires UTF-8 without BOM or alternate encoding')
    return raw.decode('utf-8')


def raw_text(repo, pin):
    raw = local_git(repo, 'cat-file', 'blob', pin['blob'])
    need(len(raw) == pin['size'] and b'\0' not in raw, 'bounded base blob byte mismatch')
    text = utf8_source(raw)
    need(not DENIED_TEXT.search(text), 'possible sensitive text in bounded base; review locally')
    return raw


def planner_scopes(plan, repo, revision):
    scopes = []
    for task in plan['tasks']:
        if task.get('result_mode') == MODE:
            pin = bounded_pin(repo, revision, task['paths'][0])
            scopes.append(dict(task_id=task['id'], path=pin['path'], base_blob=pin['blob']))
    return sorted(scopes, key=lambda x: x['task_id'])


def decode_part(part):
    need(type(part) is str and len(part) <= 4 * ((MAX_DELTA + 2)//3), 'bounded hunk field size/type')
    data = base64.b64decode(part, validate=True)
    need(base64.b64encode(data).decode('ascii') == part, 'bounded hunk encoding is noncanonical')
    data.decode('utf-8')  # Do not let an edited span straddle a code point.
    return data


def bounded_bytes(raw, hunks, path):
    need(type(hunks) is list and 1 <= len(hunks) <= MAX_HUNKS, 'bounded hunk count')
    offset, cost, pieces = 0, 0, []
    for hunk in hunks:
        need(type(hunk) is dict and set(hunk) == {'start_byte', 'old_b64', 'new_b64'}, 'bounded hunk shape')
        start = hunk['start_byte']
        need(type(start) is int and offset <= start < len(raw), 'bounded hunk order/range')
        old, new = decode_part(hunk['old_b64']), decode_part(hunk['new_b64'])
        need(old and old != new and raw[start:start+len(old)] == old, 'bounded hunk old bytes mismatch')
        cost += len(old)+len(new)
        need(cost <= MAX_DELTA and cost <= max(64, len(raw)//20), 'bounded delta exceeds limits')
        pieces.extend((raw[offset:start], new))
        offset = start + len(old)
    pieces.append(raw[offset:])
    new = b''.join(pieces)
    need(new != raw and 0 < len(new) <= MAX_BLOB and b'\0' not in new, 'bounded candidate bytes/size')
    text = utf8_source(new)
    need(not DENIED_TEXT.search(text), 'possible sensitive text in bounded candidate; review locally')
    try:
        ast.parse(text, filename=path)
    except (SyntaxError, RecursionError) as exc:
        raise ValueError('bounded candidate is not parseable Python') from exc
    return new, cost


def bounded_build(repo, state, authority, response, expected_head):
    fields = {'result_mode','candidate_commit','candidate_tree','path','base_blob','authorization_id','hunks','summary'}
    need(type(response) is dict and set(response) == fields and all(
         response[key] == authority[key] for key in fields - {'hunks','summary'}), 'bounded response authority mismatch')
    base, tree, path = (authority[k] for k in ('candidate_commit','candidate_tree','path'))
    need(type(base) is str and HEX.fullmatch(base) and type(tree) is str and HEX.fullmatch(tree),
         'bounded authority needs exact Git commit/tree')
    need(gitstr(repo, 'rev-parse', 'HEAD^{commit}') == expected_head and
         gitstr(repo, 'rev-parse', base+'^{tree}') == tree, 'bounded baseline or predecessor drift')
    pin = bounded_pin(repo, base, path)
    need(pin['blob'] == authority['base_blob'], 'bounded base blob drift')
    raw = raw_text(repo, pin)
    updated, cost = bounded_bytes(raw, response['hunks'], path)
    # Reuse the portable importer plumbing pattern with a separate verified profile.
    with tempfile.TemporaryDirectory(prefix='bounded-index-', dir=state) as scratch:
        env = local_git_env() | {'GIT_INDEX_FILE':str(Path(scratch)/'index'),
            'GIT_AUTHOR_NAME':'CPC Bounded Candidate','GIT_AUTHOR_EMAIL':'bounded-candidate@localhost',
            'GIT_COMMITTER_NAME':'CPC Bounded Candidate','GIT_COMMITTER_EMAIL':'bounded-candidate@localhost',
            'GIT_AUTHOR_DATE':'2000-01-01T00:00:00Z','GIT_COMMITTER_DATE':'2000-01-01T00:00:00Z'}
        def git(*args, data=None):
            proc = subprocess.run(
                [local_git_executable(),'--no-optional-locks','-c','core.fsmonitor=false',
                 '-c','core.hooksPath=/dev/null','-c','commit.gpgsign=false','-C',str(repo),*args],
                env=env,input=data,stdin=subprocess.DEVNULL if data is None else None,
                capture_output=True,timeout=15,check=False)
            need(proc.returncode == 0, 'bounded candidate object operation failed')
            return proc.stdout
        need(gitstr(repo, 'rev-parse', 'HEAD^{commit}') == expected_head, 'bounded baseline moved during validation')
        blob = git('hash-object','-w','--no-filters','--stdin',data=updated).strip().decode('ascii')
        git('read-tree',tree)
        git('update-index','-z','--index-info',data=f"{pin['mode']} {blob}\t{path}\0".encode('utf-8'))
        after = git('write-tree').strip().decode('ascii')
        need(git('diff-tree','--no-commit-id','--name-status','--no-renames','-r','-z',tree,after)
             == b'M\0'+path.encode('utf-8')+b'\0', 'bounded candidate changed files outside approved path')
        need(gitstr(repo,'rev-parse','HEAD^{commit}') == expected_head, 'bounded baseline moved before candidate object')
        commit = git('commit-tree',after,'-p',base,'-m','CPC bounded candidate; no apply').strip().decode('ascii')
    return dict(commit=commit,tree=after,base=base,base_tree=tree,changed_paths=[path],
                result_mode=MODE,input_bytes=len(raw),output_bytes=len(updated),
                changed_bytes_upper_bound=cost,output_sha256=hashlib.sha256(updated).hexdigest(),
                guarded_apply_admitted=False,target_executed=False)
