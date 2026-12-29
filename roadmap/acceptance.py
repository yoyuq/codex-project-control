"""Scope-limited execution evidence. Check results never imply user delivery."""
from .task import issue, save


def summary(state):
    request = state['request']
    proof = state.get('verification') or {}
    oracle = request.get('oracle') or {}
    observed = {item['id']: item['passed'] for item in proof.get('checks', [])}
    checks = [{'id': key, 'status': ('not_observed' if key not in observed else
                                     'passed' if observed[key] else 'failed')}
              for key in oracle.get('checks', [])]
    return dict(checks=checks, execution=proof.get('reason', 'not_run'),
                candidate_tree=proof.get('tree'), delivery='patch_exported' if state.get('patch') else 'pending',
                repair_count=sum('repair_checks' in h for h in state['history']))


def repair(root, state):
    """Reissue only after an actual, correctly formed negative business check."""
    request = state['request']
    proof = state['verification']
    if ('spec' not in request or state['phase'] != 'needs_upgrade'
            or state['route']['mode'] == 'complex' or proof.get('reason') != 'oracle_failed'
            or proof.get('exit') != 0 or proof.get('passed') is not False):
        return False
    oracle = request['oracle']
    candidate = state['candidate']
    if (proof['oracle_sha256'] != oracle['sha256'] or proof['tree'] != candidate['tree']
            or proof['commit'] != candidate['commit']
            or [x['id'] for x in proof['checks']] != oracle['checks']):
        return False
    failed = [x['id'] for x in proof['checks'] if x['passed'] is False]
    previous = [h['repair_checks'] for h in state['history'] if 'repair_checks' in h]
    if not failed or len(previous) >= 2 or failed in previous:
        return False

    # Keep full evidence private. Only the public check names and candidate identity
    # belong on a new worker card, never the verifier's error stream.
    state.setdefault('repair_evidence', []).append(dict(
        epoch=state['epoch'], verification=proof, attempt=state['verification_attempt'],
        review=state.get('review'), candidate=candidate))
    state['history'].append(dict(epoch=state['epoch'], mode=state['route']['mode'],
                                 card_id=state['card']['card_id'], repair_checks=failed,
                                 previous_commit=candidate['commit'], previous_tree=candidate['tree']))
    for key in ('candidate', 'candidate_contents', 'verification', 'verification_attempt', 'review', 'upgrade'):
        state.pop(key, None)
    state['epoch'] += 1
    issue(state)
    save(root, state)
    return True
