"""Opt-in online check. Only a new, synthetic Git project can be used."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path)
    parser.add_argument('--codex', required=True, type=Path)
    parser.add_argument('--single', action='store_true')
    parser.add_argument('--packing', action='store_true', help='exercise integer arithmetic instead of fits')
    parser.add_argument('--authorize-synthetic-requests', required=True, action='store_true')
    args = parser.parse_args()
    out = args.out.resolve()
    if out.is_relative_to(ROOT) or not args.codex.is_absolute():
        parser.error('use a fresh external directory and absolute trusted Codex executable')
    out.mkdir(mode=0o700, exist_ok=False)
    repo, state = out / 'repo', out / 'state'
    (repo / 'tests').mkdir(parents=True)
    (repo / 'tests/__init__.py').write_bytes(b'')
    (repo / 'capacity.py').write_bytes(b'def fits(seats, guests):\n'
        b'    """At most seats guests can attend.\n    >>> fits(5, 5)\n    True\n    """\n'
        b'    return guests < seats\n')
    brief = '修复 fits 容量边界，fits(5, 5) == True，fits(5, 6) == False'
    if args.packing:
        (repo / 'capacity.py').write_bytes(b'def cartons(items, size):\n'
            b'    """Minimum boxes for nonnegative item count and positive integer size.\n'
            b'    >>> cartons(8, 3)\n    3\n    """\n    return items // size\n')
        brief = '修复 cartons 整数分箱计算，cartons(8, 3) == 3，cartons(6, 3) == 2，cartons(0, 3) == 0'
    if not args.single:
        (repo / 'reward.py').write_bytes(b'def qualifies(points):\n'
            b'    """At least 10 points qualifies.\n    >>> qualifies(10)\n    True\n    """\n'
            b'    return points > 10\n')
        brief += '，修复 qualifies 积分边界，qualifies(10) == True，qualifies(9) == False'
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_') and k != 'PYTHONPATH'}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', PYTHONUTF8='1')

    def call(*cmd):
        return subprocess.check_output(cmd, cwd=repo, env=env)

    for command in ('init -q --template=', 'config core.autocrlf false', 'add .',
                    '-c user.name=Lab -c user.email=lab@example.invalid commit -qm example'):
        call('git', *command.split())
    cli = [sys.executable, '-B', ROOT / 'cpc.py', 'run', '--state', state]
    def supervise(*options):
        proc = subprocess.run([*cli, *options], cwd=repo, env=env, capture_output=True)
        if proc.returncode:
            (out / 'blocked.json').write_bytes(proc.stdout)
            raise ValueError('supervisor failed, inspect local state and blocked.json')
        return json.loads(proc.stdout)
    result = supervise('--brief', brief, '--codex', args.codex, '--accept-local-supervisor')
    if result['phase'] != 'completed' or result['decision']['worker_mode'] != 'codex':
        raise ValueError('online check did not complete')
    delivered = result['patch'] if args.single else result['final']
    patch = Path(delivered['path'] if args.single else delivered['patch'])
    if hashlib.sha256(patch.read_bytes()).hexdigest() != delivered['sha256']:
        raise ValueError('changed delivery')
    call('git', 'apply', '--check', patch)
    if call('git', 'status', '--porcelain') or result != json.loads(call(*cli, '--status')):
        raise ValueError('target or delivered state changed')
    def receipts():
        return {p: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).digest())
                for p in (state / 'engine').rglob('*.json') if len(p.stem) == 64}
    before = receipts()
    if (supervise('--resume', '--accept-local-supervisor') != result or receipts() != before
            or call('git', 'status', '--porcelain')):
        raise ValueError('resume changed delivery, operation records or workspace')
    records = []
    for file in (state / 'engine').rglob('*.json'):
        if len(file.stem) != 64 or not (file.parent.name == 'exchange' or file.parent.parent.name == 'plans'):
            continue
        rec = json.loads(file.read_bytes())
        if rec['action_id'] != file.stem or rec['state'] != 'completed':
            raise ValueError('unknown operation')
        records.append(rec)
    actual = Counter(row['action'] for row in records)
    expected = (dict(plan=1, implement=1, review=1) if args.single else
                dict(decompose=1, review_graph=1, plan=2, review_plan=2, implement=2, review=2, examine=2, integrate=1))
    if actual != expected or not all(row['response']['usage']['input_tokens'] > 0 for row in records):
        raise ValueError('missing, repeated or unmetered worker call')
    summary = dict(actions=actual, route=result['decision']['route'], phase=result['phase'],
                   packing=args.packing, resume_rechecked=True,
                   patch_sha256=delivered['sha256'], status_rechecked=True, git_apply_check=True,
                   clean=True, usage={k:sum(row['response']['usage'][k] for row in records)
                                      for k in ('input_tokens','output_tokens')})
    (out / 'summary.json').write_bytes(json.dumps(summary, sort_keys=True, indent=2).encode())
    print(summary)


if __name__ == '__main__':
    main()
