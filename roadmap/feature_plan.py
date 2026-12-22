"""Admit an external proposed feature plan against a frozen Git catalog."""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from .organize import scan, head, git, fingerprint, require


def bounded(value, limit):
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit, 'invalid text length')
    require(not any(ord(c) < 32 and c not in '\n\t' for c in value), 'invalid text encoding')
    return value


def cards(root, scopes, requirement, proposal):
    bounded(requirement, 8192)
    require(set(proposal) == {'assignments', 'handoff'}, 'unexpected proposal fields')
    a = scan(root, scopes)
    commit = a['source_commit']
    roles = {m['role']: (m['id'], set(m['paths'])) for m in a['modules'].values()}
    rows = proposal['assignments']
    require(isinstance(rows, list) and 2 <= len(rows) <= 12, 'need bounded assignments')
    owners = {}
    paths = set()
    for row in rows:
        require(set(row) == {'role', 'path', 'line', 'reason'}, 'unexpected assignment fields')
        role, path, line = (row[k] for k in ('role', 'path', 'line'))
        require(role in roles and path in roles[role][1] and path not in paths, 'unlisted, foreign, or duplicate path')
        require(type(line) is int and line > 0, 'invalid Git line')
        slug = git(root, 'rev-parse', f'{commit}:{path}').decode('ascii').strip()
        content = git(root, 'show', f'{commit}:{path}').splitlines()
        require(line <= len(content) and content[line - 1].strip(), 'invalid or empty Git line')
        paths.add(path)
        owners.setdefault(role, []).append(dict(path=path, line=line, blob=slug, reason=bounded(row['reason'], 512)))
    h = proposal['handoff']
    require(set(h) == {'from', 'to', 'interface', 'acceptance'}, 'unexpected handoff fields')
    require(len(owners) == 2 and set(owners) == {h['from'], h['to']}, 'handoff must join exactly the two assigned roles')
    for k in ('interface','acceptance'):
        bounded(h[k], 1024)
    require(head(root) == commit, 'Git changed while planning')
    plan = {'source_commit':commit, 'requirement_sha256':hashlib.sha256(requirement.encode()).hexdigest(),
            'handoff':h, 'owners': owners}
    plan['plan_id'] = fingerprint(plan)
    plan['status'] = 'admitted_proposal_not_executed'
    plan['cards'] = [
        {'role':role, 'stage':step, 'action':'implement_feature_in_isolated_copy',
         'allow_write':sorted(x['path'] for x in owners[role]), 'evidence':owners[role],
         'source_commit':commit, 'plan_id':plan['plan_id'], 'requirement_sha256':plan['requirement_sha256'],
         'handoff':h, 'depends_on':h['from'] if step == 2 else None}
        for step, role in enumerate((h['from'],h['to']),1)]
    return plan


def verify_stages(root, plan, provider, consumer):
    previous = plan['source_commit']
    stage_records = []
    for card, commit in zip(plan['cards'], (provider, consumer), strict=True):
        require(type(commit) is str and len(commit) == 40 and all(c in '0123456789abcdef' for c in commit),
                'use a full commit hash')
        line = git(root, 'rev-list', '--parents', '-n', '1', commit).decode('ascii').split()
        require(line == [commit, previous], 'stages must be single commits in the correct order')
        changed = git(root, 'diff', '--name-only', '--no-renames', '-z', previous, commit).decode().strip('\0').split('\0')
        require('' not in changed and set(changed) <= set(card['allow_write']), 'stage touched unadmitted paths')
        for path in changed:
            require(git(root, 'ls-tree', commit, '--', path).split(b' ',1)[0]
                    == git(root, 'ls-tree', previous, '--', path).split(b' ',1)[0]
                    in (b'100644',b'100755'),
                    'stage deleted a file or replaced it with a non-plain file')
        stage_records.append({'role':card['role'], 'commit':commit, 'changed':sorted(changed)})
        previous = commit
    return {'plan_id':plan['plan_id'], 'status':'paths_verified_not_functionally_accepted', 'stages':stage_records}


def check_receipts(plan, stages, receipts):
    """Check host-routed acknowledgements structurally, not identity or test truth."""
    require(isinstance(receipts, list) and len(receipts) == 2, 'two independent role receipts required')
    by_role = {}
    keys = {'role','plan_id','final_commit','stage_commit','outcome','verification'}
    for r in receipts:
        require(set(r) == keys, 'unexpected receipt fields')
        require(r['role'] not in by_role, 'duplicate receipt role')
        require(r['plan_id'] == plan['plan_id'] and r['final_commit'] == stages[-1]['commit'],
                'stale plan or final commit')
        require(r['outcome'] == 'verified', 'role did not verify')
        bounded(r['verification'], 2048)
        by_role[r['role']] = r
    require(set(by_role) == {s['role'] for s in stages}, 'receipt role does not match plan')
    for stage in stages:
        require(by_role[stage['role']]['stage_commit'] == stage['commit'], 'receipt stage commit mismatch')
    return {'final_commit':stages[-1]['commit'], 'receipt_status':'both_host_acknowledgements_match',
            'identity_and_test_truth_verified_by_cli':False, 'handoff':plan['handoff'], 'receipts':receipts}



def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('project', type=Path)
    p.add_argument('--scope', action='append', required=True)
    p.add_argument('--requirement', type=Path, required=True)
    p.add_argument('--proposal', type=Path, required=True)
    p.add_argument('--verify-stages', nargs=2, metavar=('PROVIDER_COMMIT','CONSUMER_COMMIT'))
    p.add_argument('--receipts', type=Path)
    a = p.parse_args()
    try:
        require(a.requirement.stat().st_size <= 8192 and a.proposal.stat().st_size <= 32768, 'file too large')
        result = cards(a.project.resolve(strict=True), a.scope, a.requirement.read_text(encoding='utf-8'),
                       json.loads(a.proposal.read_text(encoding='utf-8')))
        require(not a.receipts or a.verify_stages, 'receipts require ordered stage verification')
        if a.verify_stages:
            plan = result
            result = verify_stages(a.project.resolve(strict=True), plan, *a.verify_stages)
            if a.receipts:
                require(a.receipts.stat().st_size <= 8192, 'receipt file too large')
                result.update(check_receipts(plan,result['stages'],json.loads(a.receipts.read_text(encoding='utf-8'))))
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    except (ValueError, OSError, TypeError, KeyError, AttributeError, subprocess.SubprocessError) as e:
        print(f'feature-plan: {e}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
