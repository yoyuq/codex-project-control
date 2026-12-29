"""Host-supplied intent, kept separate from execution authority."""
from .task import LABEL, need, plain


def build(args):
    need(plain(args.brief), 'invalid task brief')
    if args.request_id is not None:
        need(LABEL.fullmatch(args.request_id), 'invalid request ID')
    for items in (args.deliverable, args.constraint, args.assumption):
        need(len(items) <= 32 and all(plain(item, 1000) for item in items)
             and len(set(items)) == len(items), 'expected distinct bounded requirement items')
    return dict(schema='cpc.request.v1', request_id=args.request_id, revision=1,
                brief=args.brief, kind=args.kind, regression_test=args.regression_test, deliverables=args.deliverable or [args.brief],
                constraints=args.constraint, assumptions=args.assumption,
                delivery_target='answer' if args.kind == 'read' else 'candidate')


def intake(args):
    from . import task
    from .coordinator import advice, preflight

    spec = build(args)
    if args.kind == 'read':
        return task.start(args) | dict(request_spec=spec) | advice(
            'read_only', 'answer_request', 'host', 'Answer from available evidence without modifying the project.')
    if not args.kind:
        need(not any((args.repo, args.state, args.write, args.read, args.oracle, args.oracle_kind,
                      args.check, args.require, args.force_complex, args.regression_test, args.accept_local_supervisor)),
             'explicit --kind change required for engineering inputs')
        spec['delivery_target'] = None
        return dict(schema='cpc.intake.v1', request_spec=spec, phase='understanding',
                    project_state_created=False, native_dispatch=False, approval_authorized=False,
                    automatic_apply=False) | advice('intent_required', 'interpret_request', 'host',
                    'Identify read or change intent, constraints, evidence and required outcomes.')
    if not args.repo:
        return dict(schema='cpc.intake.v1', phase='understanding', request_spec=spec,
                    project_state_created=False, native_dispatch=False, approval_authorized=False,
                    automatic_apply=False) | advice('repository_required', 'identify_repository', 'host',
                    'Locate the project and prepare a clean disposable checkout.')
    preview = preflight(args)
    if preview['issues'] or (not args.force_complex and (not args.write or not args.oracle)):
        return preview | dict(request_spec=spec, phase='preparing')
    if not args.state or not args.accept_local_supervisor:
        return preview | dict(request_spec=spec, phase='preparing') | advice(
            'start_pending', 'confirm_start', 'supervisor', 'Supply separate state and trusted local supervision.')
    return task.start(args, spec=spec, preview=preview)
