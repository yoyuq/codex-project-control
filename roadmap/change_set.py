"""Narrow opt-in for a production Python module and its companion regression test."""
import ast
import base64
import hashlib
import os
from pathlib import PurePosixPath

from .implementation_handoff import prodpath
from .requirement_intake import local_git
from .semantic_plan import need
from .windows_paths import reject_reparse


def check_pair(writes, test):
    sources = [p for p in writes if p != test]
    need(len(sources) == 1 and test in writes, 'paired tests require exactly one source')
    source = PurePosixPath(sources[0])
    need(source.suffix == '.py' and source.stem.isidentifier() and prodpath(str(source))
         and test == f'tests/test_{source.stem}.py',
         'expected a production Python source and tests/test_<module>.py')
    return source


def test_metadata(repo, pin, path, cache):
    from .task_capabilities import scope_blob
    target = repo / path
    reject_reparse(target)
    need(not target.parent.is_symlink() and target.parent.is_dir() and not target.is_symlink(),
         'test directory must already exist and be ordinary')
    tree = local_git(repo, 'ls-tree', '-z', pin, '--', 'tests')
    need(tree.startswith(b'040000 tree ') and tree.endswith(b'\ttests\0'), 'missing tracked tests directory')
    if local_git(repo, 'ls-tree', '-z', pin, '--', ':(literal)' + path):
        return scope_blob(repo, pin, path, cache)
    # Reject ignored files and case aliases, including paths absent from a sparse checkout.
    siblings = local_git(repo, 'ls-tree', '-z', '--name-only', pin + ':tests').split(b'\0')
    need(not any(os.fsdecode(name).casefold() == target.name.casefold() for name in siblings)
         and not os.path.lexists(target)
         and all(x.name.casefold() != target.name.casefold() for x in target.parent.iterdir()),
         'test target conflicts with an existing path')
    return dict(path=path, mode='100644', blob=None, size=0, operation='create'), 0


def validate_test(source, before, after, proof, metadata, cache):
    """Allow only new test functions and direct imports of the paired module."""
    from .task_capabilities import scoped_analysis
    old, new = ast.parse(before.decode('utf8')), ast.parse(after.decode('utf8'))
    compile(new, proof['path'], 'exec', dont_inherit=True)
    need(before == b'' or after.startswith(before), 'existing tests must be preserved')
    need([ast.dump(n) for n in new.body[:len(old.body)]] == [ast.dump(n) for n in old.body],
         'existing test definitions changed')
    names = {n.name for n in old.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    modules = {source.stem, '.'.join(source.with_suffix('').parts)}
    found = False
    reserved = {n.id for n in ast.walk(old) if isinstance(n, ast.Name)} | names
    for node in new.body[len(old.body):]:
        if isinstance(node, ast.Import):
            need(all(a.name in modules and a.asname is None and a.name.split('.')[0] not in reserved for a in node.names),
                 'only the paired module may be imported')
            continue
        if isinstance(node, ast.ImportFrom):
            need(not node.level and node.module in modules
                 and all(a.asname is None and a.name != '*' and a.name not in reserved for a in node.names), 'unapproved test import')
            continue
        need(isinstance(node, ast.FunctionDef) and node.name.startswith('test_')
             and node.name not in reserved and not node.decorator_list and not node.returns
             and not node.args.defaults and not node.args.kwonlyargs and not node.args.args
             and not node.args.posonlyargs and not node.args.vararg and not node.args.kwarg
             and not getattr(node, 'type_params', []) and any(isinstance(n, ast.Assert) for n in node.body),
             'append distinct zero-argument test functions with assertions')
        reserved.add(node.name)
        found = True
    need(found, 'a regression test function is required')
    # Recheck imports and risk signals on the actual candidate without altering the baseline cache.
    oid = hashlib.sha256(f'blob {len(after)}\0'.encode() + after).hexdigest()
    projected = dict(metadata)
    projected[proof['path']] = dict(blob=oid, size=len(after))
    signals = scoped_analysis(projected, cache | {oid: base64.b64encode(after).decode('ascii')})
    need(not signals and set(proof['signals']) <= {'python_interface_or_import_boundary_changed'},
         'regression test exceeds local risk or dependency scope')
    proof.update(signals=[], role='regression_test', operation='create' if metadata[proof['path']]['blob'] is None else 'modify')
