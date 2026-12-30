"""Build and verify one whole-project candidate from ledger-verified lane facts.

This module never treats actor JSON as authentication. Its caller supplies
facts from the trusted current project ledger, not lane/worker claims.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess


OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _objects(repo, *args, data=None):
    # No inherited Git repo/index/object namespace or dynamic Git options.
    # Git must operate on this checkout's object database only.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0")
    p = subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=" + os.devnull,
                        "-c", "protocol.allow=never", *args], input=data,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if p.returncode:
        raise ValueError(f"Git object operation rejected: {args[0]}")
    return p.stdout


def _oid(value):
    require(type(value) is str and OID.fullmatch(value), "expected a full Git object identity")
    return value


def _content_id(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode("ascii")).hexdigest()


def _commit_tree(repo, commit, tree):
    _oid(commit)
    _oid(tree)
    raw = _objects(repo, "cat-file", "commit", commit)
    require(raw.split(b"\n", 1)[0] == b"tree " + tree.encode("ascii"),
            "commit is not bound to the declared tree")


def _diff(repo, base, candidate, additions=frozenset()):
    raw = _objects(repo, "diff-tree", "-r", "--no-commit-id", "--raw", "--no-abbrev",
                   "--no-renames", "--no-ext-diff", "-z", base, candidate)
    if not raw:
        return {}
    require(raw.endswith(b"\0"), "unexpected Git diff wire format")
    pieces = raw[:-1].split(b"\0")
    require(len(pieces) % 2 == 0, "unexpected Git diff records")
    delta = {}
    for i in range(0, len(pieces), 2):
        metadata, path = pieces[i:i + 2]
        oldmode, newmode, _old, new, change = metadata.split()
        name = path.decode("utf-8")
        if name in additions:
            require(change == b'A' and oldmode == b':000000' and newmode == b'100644',
                    'reviewed new test must be a regular addition')
        else:
            require(change == b"M" and oldmode[1:] == newmode
                    and newmode in {b"100644", b"100755"},
                    "candidate must modify existing regular file without changing mode")
        delta[name] = (newmode, _oid(new.decode("ascii")).encode("ascii"))
    return delta


def _splice(repo, tree, replacements, *, allow_new=False):
    """Rewrite only changed branches of the Git tree, never an index."""
    immediate = {}
    downstream = {}
    for path, entry in replacements.items():
        first, sep, child = path.partition(b"/")
        if sep:
            downstream.setdefault(first, {})[child] = entry
        else:
            immediate[first] = entry
    records = _objects(repo, "ls-tree", "-z", tree).split(b"\0")[:-1]
    result = []
    for record in records:
        metadata, name = record.split(b"\t", 1)
        mode, kind, object_id = metadata.split()
        if name in immediate:
            replacement_mode, object_id = immediate.pop(name)
            require(mode == replacement_mode and kind == b"blob", "replacement leaf changed shape")
        elif name in downstream:
            require(kind == b"tree", "replacement parent is not a Git tree")
            object_id = _splice(repo, object_id.decode("ascii"), downstream.pop(name), allow_new=allow_new).encode("ascii")
        result.append(b" ".join((mode, kind, object_id)) + b"\t" + name + b"\0")
    if allow_new:
        existing = {rec.split(b"\t",1)[1].decode("utf8").casefold() for rec in records}
        for name, (mode, oid) in sorted(immediate.items()):
            folded = name.decode("utf8").casefold()
            require(mode == b'100644' and folded not in existing, 'new test aliases an existing entry')
            existing.add(folded)
            result.append(b'100644 blob ' + oid + b'\t' + name + b'\0')
        immediate.clear()
    require(not immediate and not downstream, "replacement path absent from baseline")
    return _oid(_objects(repo, "mktree", "-z", data=b"".join(result)).strip().decode("ascii"))


def _tag(value):
    return type(value) is str and bool(TAG.fullmatch(value))


def _unique_tags(values, what):
    require(type(values) in (list, tuple) and bool(values)
            and all(_tag(value) for value in values)
            and len(set(values)) == len(values), f"invalid or duplicate {what}")
    return set(values)


def _positive_checks(checks):
    require(type(checks) is list and 0 < len(checks) <= 120
            and all(type(c) is dict and set(c) == {'id', 'passed'}
                    and c['passed'] is True for c in checks),
            "independent acceptance must contain only passing named checks")
    _unique_tags([c['id'] for c in checks], "acceptance check IDs")


def _preservation(repo, lane, base_commit, base_tree, preservation):
    require(type(preservation) is dict and set(preservation) == {
        'disposition', 'event_id', 'read_review_id', 'source_base', 'source_tree',
        'target_commit', 'target_tree', 'verified_unchanged_paths', 'previous_job',
    } and preservation['disposition'] == 'preserved'
            and all(type(preservation[k]) is str and re.fullmatch(r"[0-9a-f]{64}", preservation[k])
                    for k in ('event_id', 'read_review_id', 'previous_job'))
            and (preservation['source_base'], preservation['source_tree']) ==
                (lane['base_commit'], lane['base_tree'])
            and (preservation['target_commit'], preservation['target_tree']) == (base_commit, base_tree),
            "old lane requires an exact independent preservation witness")
    paths = preservation['verified_unchanged_paths']
    require(type(paths) is list and 0 < len(paths) <= 140
            and all(type(p) is str and 0 < len(p.encode("utf-8")) <= 1024 and "\0" not in p
                    for p in paths)
            and len(paths) == len(set(paths)) and set(lane['paths']) <= set(paths),
            "preservation witness omits a proposed write or exceeds bound")
    def entries(tree):
        raw = _objects(repo, "--literal-pathspecs", "ls-tree", "-r", "-z", tree, "--", *paths)
        accepted = {}
        for record in raw.split(b"\0")[:-1]:
            metadata, path = record.split(b"\t", 1)
            name = path.decode("utf-8")
            if name in paths:
                mode, kind, object_id = metadata.split()
                require(kind == b"blob" and mode in (b"100644", b"100755"),
                        "preserved closure must contain ordinary blobs")
                accepted[name] = (mode, object_id)
        require(set(accepted) == set(paths), "preserved closure path is missing")
        return accepted
    _objects(repo, "merge-base", "--is-ancestor", lane['base_commit'], base_commit)
    require(entries(lane['base_tree']) == entries(base_tree),
            "preservation closed paths changed between source and target")
    return set(paths)


def compose(repo, *, base_commit, base_tree, expected_lane_ids, lanes, reviewed_tests=None, upstream=None, reviewed_docs=None, serial=None):
    """Combine all required ledger-approved lanes with one active common base."""
    _commit_tree(repo, base_commit, base_tree)
    expected = _unique_tags(expected_lane_ids, "expected lanes")
    require(type(lanes) in (list, tuple)
            and all(type(lane) is dict for lane in lanes), "invalid lane collection")
    got = _unique_tags([lane.get('id') for lane in lanes], "submitted lanes")
    require(got == expected, "candidate does not cover all required lanes")
    replacements = {}
    additions = set()
    reviewed_tests = reviewed_tests or {}
    reviewed_docs = reviewed_docs or {}
    require(set(reviewed_docs) <= expected, 'unexpected document owner')
    require(set(reviewed_tests) <= expected, 'unexpected test owner')
    upstream = upstream or {}
    require(set(upstream) <= expected, 'unknown downstream task')
    deltas = {}
    approved = []
    preservation_scopes = {}
    owners={}
    def order(name):
        return (len(upstream.get(name,())) if serial else 0,name)
    for lane in sorted(lanes, key=lambda x: order(x['id'])):
        required = {'id', 'phase', 'commit', 'tree', 'base_commit', 'base_tree',
                    'paths', 'acceptance', 'impact_unknowns'}
        require(required <= set(lane) <= required | {'preservation', 'job_id'}, "invalid lane facts")
        require(lane['phase'] == 'accepted', "lane is not accepted")
        require(type(lane['impact_unknowns']) is list and not lane['impact_unknowns'],
                "lane impact is unresolved")
        lane_base, lane_tree = lane['base_commit'], lane['base_tree']
        _commit_tree(repo, lane_base, lane_tree)
        commit, tree = lane['commit'], lane['tree']
        _commit_tree(repo, commit, tree)
        _objects(repo, "merge-base", "--is-ancestor", lane_base, commit)
        accepted = lane['acceptance']
        require(type(accepted) is dict and set(accepted) == {
            'decision', 'candidate_commit', 'candidate_tree', 'evidence_id', 'summary', 'checks'
        } and accepted['decision'] == 'pass' and _tag(accepted['evidence_id'])
                and type(accepted['summary']) is str
                and (accepted['candidate_commit'], accepted['candidate_tree']) == (commit, tree),
                "lane acceptance does not bind its exact candidate")
        _positive_checks(accepted['checks'])
        added = set()
        if lane['id'] in reviewed_tests:
            from .change_set import check_pair
            from .organize import safe
            path = reviewed_tests[lane['id']]
            require((lane_base == base_commit or lane['id'] in upstream) and all(safe(p) for p in lane['paths']),
                    'new tests require the current baseline and safe paths')
            docs=reviewed_docs.get(lane['id'],[])
            require(all(p in lane['paths'] and p.endswith(('.txt','.md')) for p in docs),'invalid companion document')
            check_pair([p for p in lane['paths'] if p not in docs], path)
            added.add(path)
            additions.add(path)
        delta = _diff(repo, lane_base, commit, added)
        require(added <= delta.keys(), 'reviewed new test absent')
        paths = lane['paths']
        require(type(paths) is list and all(type(p) is str for p in paths)
                and len(paths) == len(set(paths)) and bool(delta) and set(paths) == set(delta),
                "lane changed paths differ from ledger-approved paths")
        for path in delta:
            if path in owners:
                require(serial and path in serial.get(lane['id'],())
                        and owners[path] in upstream.get(lane['id'],()), "lane write paths overlap")
            owners[path]=lane['id']
        replacements.update(delta)
        deltas[lane['id']] = delta
        facts = {'id': lane['id'], 'commit': commit, 'tree': tree,
                 'evidence_id': accepted['evidence_id'], 'acceptance_id': _content_id(accepted),
                 'paths': sorted(delta)}
        if 'job_id' in lane:
            require(type(lane['job_id']) is str and re.fullmatch(r"[0-9a-f]{64}", lane['job_id']),
                    "invalid lane acceptance job binding")
            facts['job_id'] = lane['job_id']
        if lane['id'] in upstream:
            parents = set(upstream[lane['id']])
            require(parents and parents <= expected - {lane['id']} and 'preservation' not in lane
                    and all(set(upstream.get(d, ())) < parents for d in parents),
                    'invalid dependency closure')
            _objects(repo, 'merge-base', '--is-ancestor', base_commit, lane_base)
            facts.update(input_commit=lane_base,input_tree=lane_tree,providers=sorted(parents))
        elif (lane_base, lane_tree) != (base_commit, base_tree):
            witness = lane.get('preservation')
            require(witness is not None, "lane belongs to a stale or different source pin")
            preservation_scopes[lane['id']] = _preservation(repo, lane, base_commit, base_tree, witness)
            facts['preservation'] = witness
        else:
            require('preservation' not in lane, "unnecessary preservation for current source lane")
        approved.append(facts)
    for item in approved:
        if 'providers' in item:
            combined = {k:v for d in sorted(item['providers'],key=order) for k,v in deltas[d].items()}
            require(_diff(repo, base_commit, item['input_commit'], additions)==combined,
                    'task input differs from exact combined upstream changes')
        closed = preservation_scopes.get(item['id'])
        require(not closed or not ((set(replacements) - set(item['paths'])) & closed),
                "another candidate modifies a preserved lane's proved closed scope")
    combined_tree = _splice(repo, base_tree, {k.encode("utf-8"): v for k, v in replacements.items()},
                            allow_new=bool(additions))
    require(_diff(repo, base_tree, combined_tree, additions) == replacements, "composed tree changed unapproved paths")
    metadata = {
        'schema': 'cpc.project-composition.v1',
        'base_commit': base_commit, 'base_tree': base_tree,
        'candidate_tree': combined_tree, 'lanes': approved,
        'changed_paths': sorted(replacements),
    }
    record_id = _content_id(metadata)
    body = (f"tree {combined_tree}\nparent {base_commit}\n"
            "author CPC integration <cpc@example.invalid> 946684800 +0000\n"
            "committer CPC integration <cpc@example.invalid> 946684800 +0000\n\n"
            f"Compose CPC accepted lanes\n\nComposition: {record_id}\n").encode("ascii")
    commit = _oid(_objects(repo, "hash-object", "-t", "commit", "-w", "--stdin",
                           data=body).strip().decode("ascii"))
    return metadata | {'candidate_commit': commit, 'composition_id': record_id}


def _current_composition(repo, composition):
    require(type(composition) is dict and set(composition) == {
        'schema', 'base_commit', 'base_tree', 'candidate_tree', 'lanes', 'changed_paths',
        'candidate_commit', 'composition_id',
    } and composition['schema'] == 'cpc.project-composition.v1', "invalid composition record")
    commit = composition['candidate_commit']
    tree = composition['candidate_tree']
    _commit_tree(repo, composition['base_commit'], composition['base_tree'])
    _commit_tree(repo, commit, tree)
    raw = _objects(repo, "cat-file", "commit", commit)
    parents = [line for line in raw.split(b"\n\n", 1)[0].splitlines() if line.startswith(b"parent ")]
    require(parents == [b"parent " + composition['base_commit'].encode("ascii")],
            "composed commit is not based on the common source pin")
    digest = _content_id({k: v for k, v in composition.items() if k not in
                          {'candidate_commit', 'composition_id'}})
    require(composition['composition_id'] == digest and raw.endswith(
        f"\nComposition: {digest}\n".encode("ascii")), "composition identity changed")
    return commit, tree


def build_final_artifacts(repo, composition, *, modules, links):
    """Bind a reviewed architecture inventory and module archives to the composed tree."""
    commit, tree = _current_composition(repo, composition)
    require(type(modules) is list and len(modules) <= 250
            and all(type(m) is dict and set(m) == {'id', 'owner', 'paths'} for m in modules),
            "invalid reviewed module inventory")
    module_ids = _unique_tags([m['id'] for m in modules], "module IDs")
    require(type(links) is list and len(links) <= 500, "invalid reviewed relationships")
    for link in links:
        require(type(link) is dict and set(link) == {'provider', 'consumer', 'contract'}
                and _tag(link['provider']) and link['provider'] in module_ids
                and _tag(link['consumer']) and link['consumer'] in module_ids
                and link['provider'] != link['consumer']
                and type(link['contract']) is str and bool(link['contract'].strip())
                and len(link['contract'].encode("utf-8")) <= 2048,
                "invalid reviewed relationship")
    bindings = {'commit': commit, 'tree': tree, 'composition_id': composition['composition_id']}
    archives = {}
    owners = {}
    for module in sorted(modules, key=lambda m: m['id']):
        paths = module['paths']
        require(_tag(module['owner']) and type(paths) is list and 0 < len(paths) <= 2000
                and all(type(p) is str and bool(p) and "\0" not in p for p in paths)
                and len(paths) == len(set(paths)), "invalid module file inventory")
        entries = {}
        raw = _objects(repo, "--literal-pathspecs", "ls-tree", "-r", "-z", tree, "--", *paths)
        for record in raw.split(b"\0")[:-1]:
            metadata, path = record.split(b"\t", 1)
            mode, kind, oid = metadata.split()
            name = path.decode("utf-8")
            if name in paths:
                require(kind == b'blob' and mode in (b'100644', b'100755'),
                        "module evidence is not a regular Git blob")
                entries[name] = _oid(oid.decode("ascii"))
        require(set(entries) == set(paths), "module evidence path absent from final tree")
        for path in paths:
            if path in composition['changed_paths']:
                require(path not in owners, "changed path has multiple final module owners")
                owners[path] = module['id']
        archives[module['id']] = bindings | {'module': {'id': module['id'], 'owner': module['owner'],
                                                        'paths': sorted(paths)},
                                             'path_blobs': entries}
    require(set(owners) == set(composition['changed_paths']), "changed path has no final module owner")
    graph = bindings | {'schema': 'cpc.project-final-architecture.v1',
                        'modules': [archive['module'] for archive in archives.values()],
                        'links': sorted(links, key=lambda link: (link['provider'], link['consumer'],
                                                                 link['contract'])),
                        'module_archives': {k: _content_id(v) for k, v in archives.items()},
                        'coverage': 'reviewed_integrated_scopes_only',
                        'whole_repository_semantics_verified': False}
    return {'graph': graph, 'archives': archives, 'artifact_id': _content_id([graph, archives])}


def verify_final(repo, composition, artifacts, verdict, *, observed_examiner, excluded_actors):
    """Verify a distinct exam bound to exact final commit, tree and artifact bytes.

    The caller independently observes and authorizes the examiner identity; it
    must also verify the composition is still from the current project ledger.
    This method does not run or authenticate business tests.
    """
    require(_tag(observed_examiner) and type(excluded_actors) in (list, tuple, set)
            and bool(excluded_actors) and all(_tag(a) for a in excluded_actors)
            and observed_examiner not in excluded_actors, "integration examiner is not independent")
    require(type(artifacts) is dict and set(artifacts) == {'graph', 'archives', 'artifact_id'}
            and type(artifacts['graph']) is dict and {'modules', 'links'} <= set(artifacts['graph']),
            "invalid final artifact set")
    independently = build_final_artifacts(repo, composition, modules=artifacts['graph']['modules'],
                                          links=artifacts['graph']['links'])
    require(independently == artifacts, "final graph or module archives do not match candidate tree")
    require(type(verdict) is dict and set(verdict) == {
        'schema', 'decision', 'examiner', 'candidate_commit', 'candidate_tree', 'composition_id',
        'artifact_id', 'evidence_id', 'checks',
    } and verdict['schema'] == 'cpc.project-integration-verdict.v1'
            and verdict['decision'] == 'pass' and verdict['examiner'] == observed_examiner
            and _tag(verdict['evidence_id']) and all(verdict[k] == composition[k] for k in
                ('candidate_commit', 'candidate_tree', 'composition_id'))
            and verdict['artifact_id'] == artifacts['artifact_id'],
            "independent integration verdict does not bind the exact candidate and artifact set")
    require(verdict['evidence_id'] not in {l['evidence_id'] for l in composition['lanes']},
            "lane evidence may not be reused as independent integration evidence")
    _positive_checks(verdict['checks'])
    return {'phase': 'integration_accepted', 'integration_receipt_id': _content_id(verdict),
            'candidate_commit': composition['candidate_commit'],
            'candidate_tree': composition['candidate_tree'],
            'artifact_id': artifacts['artifact_id']}
