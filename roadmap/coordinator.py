"""Read-only decisions for the supervisor. No dispatch, approval or state transitions."""
from pathlib import Path


def advice(code, action, owner, message):
    return dict(reason_code=code, next_action=action, owner=owner, message=message)


_LOCAL = {
    'awaiting_implementation': ('implement', 'implementer', 'Prepare the scoped candidate.'),
    'awaiting_review': ('review_candidate', 'reviewer', 'Review the exact candidate independently.'),
    'awaiting_verification': ('verify_candidate', 'supervisor', 'Run the frozen business checks.'),
    'approval_wait': ('wait_for_host_approval', 'host', 'Reconcile approval in the original session.'),
    'verifying': ('reconcile_attempt', 'supervisor', 'Check the running attempt before recovery.'),
    'blocked_capability': ('restore_verifier', 'supervisor', 'Restore isolated verification before retry.'),
    'verified_candidate': ('inspect_delivery', 'supervisor', 'Candidate verified. Delivery is pending.'),
    'accepted': ('inspect_delivery', 'supervisor', 'Acceptance recorded. Check integration and delivery.'),
    'impact_hold': ('review_impact', 'supervisor', 'Resolve the outstanding change impact.'),
    'full_pending': ('inspect_startup', 'supervisor', 'Full controller startup is incomplete.'),
}


def describe(view, host=None, *, oracle_required=False):
    phase = view['phase']
    if host and host.get('action') == 'inspect_checkout_drift':
        return advice('checkout_drift', 'inspect_checkout_drift', 'supervisor',
                      'Reconcile the changed baseline before proceeding.')
    if phase == 'verified_candidate' and view.get('patch'):
        return advice('patch_exported', 'inspect_patch', 'supervisor',
                      'Patch exported. Check the recorded file before use. No worktree changes applied.')
    if phase == 'blocked':
        block = view.get('planner_block')
        if block:
            code = block['reason_code']
            action, owner = {
                'ambiguous_requirements': ('clarify_requirement', 'user'),
                'missing_evidence': ('collect_evidence', 'supervisor'),
                'unsupported_scope': ('review_scope', 'supervisor'),
                'approval_required': ('check_authorization', 'supervisor'),
                'unsafe_execution': ('inspect_execution_boundary', 'supervisor'),
            }.get(code, ('inspect_blocker', 'supervisor'))
            return advice(code, action, owner, block['explanation'])
        if view.get('acceptance'):
            return advice('acceptance_failed', 'inspect_failure', 'supervisor',
                          view['acceptance']['summary'])
        return advice('controller_blocked', 'inspect_blocker', 'supervisor',
                      view.get('reason') or 'Inspect the sealed decision.')
    if phase == 'needs_upgrade':
        return advice(phase, 'review_upgrade', 'supervisor', view['upgrade']['reason'])
    if phase == 'quarantined':
        return advice(phase, 'inspect_lane', 'supervisor', view.get('reason') or 'Inspect the isolated lane.')
    if phase == 'accepted' and host and host.get('lane'):
        return advice('lane_accepted', 'inspect_integration', 'supervisor',
                      'Lane accepted. Check project composition and final examination.')
    if phase in _LOCAL:
        return advice(phase, *_LOCAL[phase])
    if not host:
        return advice(phase, 'inspect_state', 'supervisor', 'Reconcile controller state.')
    action = host['action']
    if action == 'wait_for_host_approval':
        return advice('approval_wait', *_LOCAL['approval_wait'])
    if action in ('dispatch_unbound', 'verify_receipt') and phase == 'examiner' and oracle_required:
        attempt = view.get('verification_attempt') or {}
        if attempt.get('status') == 'running':
            return advice('verifying', *_LOCAL['verifying'])
        proof = view.get('verification') or {}
        if proof.get('job_id') != view.get('current_job'):
            return advice('awaiting_verification', *_LOCAL['awaiting_verification'])
        if proof.get('reason') == 'guard_unavailable':
            return advice('blocked_capability', *_LOCAL['blocked_capability'])
    owner = 'host' if action == 'continue_existing_host' else 'supervisor'
    return advice(host.get('issue', action), action, owner, action.replace('_', ' ').capitalize() + '.')


def preflight(a):
    """Evaluate the real adaptive router in memory. Never invoke start(), issue() or verify()."""
    from . import task
    from .implementation_handoff import prodpath, pin_blob
    from .requirement_intake import local_git
    from .windows_paths import reject_reparse

    task.need(task.plain(a.brief), 'invalid task brief')
    reject_reparse(a.repo)
    repo = Path(a.repo).resolve(strict=True)
    pin, tree = task.exact_checkout(repo)
    test = a.regression_test
    writes, reads = task.checked_scope(a.write + ([test] if test else []), a.read)
    oracle = task.oracle_read(a)
    req = dict(repo=str(repo), commit=pin, tree=tree, brief=a.brief, oracle=oracle,
               force_complex=a.force_complex, regression_test=test, required=sorted(set(a.require)))
    if getattr(a,'scope',None):
        req['scope']=a.scope
    temporary = dict(request=req, write=writes, read=reads, cache={}, metrics={'source_blob_reads': 0})
    issues = []
    result = dict(schema='cpc.preflight.v1', commit=pin, tree=tree, mode=None,
                  issues=issues, runtime_probed=False, project_state_created=False,
                  native_dispatch=False, approval_authorized=False, automatic_apply=False)
    for path in writes + reads:
        if path != test and not local_git(repo, 'ls-tree', '-z', pin, '--', ':(literal)' + path):
            issues.append(dict(code='missing_tracked_file', path=path))
    if not issues:
        try:
            route = task.route(temporary, None, diagnostics=issues)
            result.update(mode=route['mode'], route=route)
            if route['mode'] == 'complex':
                for path in writes:
                    if not prodpath(path):
                        issues.append(dict(code='unsupported_production_scope', path=path))
                    elif path.endswith('.py'):
                        try:
                            pin_blob(repo, pin, path)
                        except ValueError as exc:
                            issues.append(dict(code='unsupported_file', path=path, detail=str(exc)))
        except (ValueError, SyntaxError) as exc:
            issues.append(dict(code='unsupported_scope', detail=str(exc)))
    if issues:
        result.update(advice(issues[0]['code'], 'resolve_preflight', 'supervisor',
                             'Review the reported limitations before dispatch.'))
    elif not writes:
        result.update(advice('unknown_write_scope', 'identify_scope', 'host',
                             'Identify the affected files or plan an authorized full intake.'))
    elif not oracle:
        result.update(advice('no_presealed_business_oracle', 'prepare_acceptance', 'host',
                             'Prepare checks from a trusted contract or use independent full examination.'))
    else:
        result.update(advice('prerequisites_present', 'confirm_start', 'supervisor',
                             'Recheck scope and authorization at start. Runtime verification is pending.'))
    return result


def resume(root, args):
    """Consume at most one host result, then run only deterministic controller steps."""
    from . import task

    task.need(args.accept_local_supervisor, 'trusted local supervision required')
    task.need(bool(args.receipt) == bool(args.observed_worker), 'receipt and observed worker must be paired')
    with task.locked(root):
        state = task.load(root)
        view = task.view(root, state)
        if args.receipt:
            task.need(view['next_action'] in ('implement', 'dispatch_unbound', 'continue_existing_host',
                                              'recover_missing_receipt'),
                      'cannot submit during a wait or to an inactive task')
            view = task.submit(root, state, args)
        # No unbounded polling. Stop for every host decision, failed check or permission gate.
        for _ in range(4):
            action = view['next_action']
            if action == 'verify_candidate':
                view = task.verify(root, state, args)
                if not view['verification']['passed']:
                    from .acceptance import repair
                    if repair(root, state):
                        view = task.view(root, state)
                    break
            elif action in ('verify_receipt', 'controller_publish_card'):
                view = task.advance_full(root, state)
            else:
                break
        return view


def main(argv):
    import argparse
    import json
    import sqlite3
    import subprocess
    from . import task
    from .request_spec import intake
    from .windows_paths import reject_reparse

    parser = argparse.ArgumentParser(prog='cpc')
    commands = parser.add_subparsers(dest='op', required=True)
    start = commands.add_parser('start')
    task.add_request_arguments(start, 'start', coordinated=True)
    start.add_argument('--request-id')
    for field in ('deliverable', 'constraint', 'assumption'):
        start.add_argument('--' + field, action='append', default=[])
    commands.add_parser('status').add_argument('--state', required=True)
    export = commands.add_parser('deliver')
    export.add_argument('--state', required=True)
    export.add_argument('--accept-local-supervisor', action='store_true')
    step = commands.add_parser('resume')
    step.add_argument('--state', required=True)
    step.add_argument('--answer')
    step.add_argument('--receipt')
    step.add_argument('--observed-worker')
    step.add_argument('--accept-local-supervisor', action='store_true')
    args = parser.parse_args(argv)
    if args.op in ('status','resume') and (Path(args.state)/'flow.json').is_file():
        from .single import main as single
        return single(argv)
    if getattr(args,'answer',None) is not None:
        parser.error('--answer requires a waiting single request')
    try:
        if args.op == 'start':
            result = intake(args)
        else:
            reject_reparse(args.state)
            root = Path(args.state).resolve(strict=True)
            if args.op == 'deliver':
                from .delivery import export_patch
                result = export_patch(root, args.accept_local_supervisor)
            elif args.op == 'status':
                result = task.view(root, task.load(root))
            else:
                result = resume(root, args)
    except (OSError, ValueError, TypeError, KeyError, SyntaxError, sqlite3.Error, subprocess.SubprocessError) as exc:
        parser.exit(2, f'CPC coordinator rejected: {exc}\n')
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if args.op == 'resume' and result.get('verification') and not result['verification']['passed']:
        return 69 if result['verification'].get('reason') == 'guard_unavailable' else 1
    return 0
