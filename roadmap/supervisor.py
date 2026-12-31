"""One intake and durable routing decision per supervised delivery."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import subprocess
import time

from . import contract, host_adapter, obligations, project_flow, single, task
from .contract import Blocked
from .implementation_handoff import DENIED_TEXT
from .requirement_intake import local_git
from .task import need
from .windows_paths import reject_reparse
from .workspace_delivery import head

SCHEMA = 'cpc.supervisor.v1'
ROLES = ('host', 'reviewer', 'examiner', 'integrator')


def decide(brief, apply):
    need(task.plain(brief) and not DENIED_TEXT.search(brief), 'invalid or sensitive brief')
    if obligations.READ_ONLY.search(brief):
        return dict(route='read', phase='host_read_only', next_action='answer_request')
    if contract.RISK.search(brief):
        raise Blocked('risk_review', 'Risk review required before dispatch')
    intent = obligations.parse(brief, project=True)
    rows = [r for r in intent['clauses'] if r['kind'] == 'behavior']
    funcs = {obligations.example(obligations.unformat(r['text']))[0]
             for r in intent['clauses'] if r['kind'] == 'example'}
    multi = len(rows) > 1 or len(rows[0]['paths']) > 1 or len(funcs) > 1
    if intent['target'] == 'workspace' and not apply:
        raise Blocked('workspace_authorization', 'Explicit workspace authorization required')
    write = apply and intent['target'] != 'patch'
    if multi and write:
        raise Blocked('unsupported_delivery', 'Integrated delivery supports patches only')
    if intent['no_test'] and intent['require_test']:
        raise Blocked('scope_conflict', 'Contradictory test requirements')
    return dict(route='project' if multi else 'single', apply=write,
                behaviors=len(rows), example_functions=sorted(funcs))


def enroll(args, decision):
    reject_reparse(args.repo)
    repo = Path(args.repo).resolve(strict=True)
    need(Path(local_git(repo, 'rev-parse', '--show-toplevel').decode().strip()).samefile(repo),
         'exact Git root required')
    pin = head(repo)
    if args.request_id is not None:
        need(task.LABEL.fullmatch(args.request_id), 'invalid request identifier')
    key = task.sha([str(repo), args.request_id or [pin, args.brief, decision['apply']]])
    need(args.state != '', 'empty state directory')
    path = args.state or repo.parent / '.cpc-runs' / ('r-' + key[:24])
    reject_reparse(path)
    root = Path(path).resolve()
    need(not root.is_relative_to(repo) and not repo.is_relative_to(root), 'separate state required')
    actors = dict.fromkeys(ROLES)
    if args.codex is not None:
        from .model_worker import team as codex_team
        actors = codex_team(args.codex, repo, root)
        decision = dict(decision, worker_mode='codex')
    if args.team is not None:
        need(bool(args.team), 'empty team directory')
        reject_reparse(args.team)
        team = Path(args.team).resolve(strict=True)
        need(not team.is_relative_to(repo) and not team.is_relative_to(root), 'external team required')
        config = task.read_json(team / 'managed.json')
        need(config['schema'] == project_flow.SCHEMA and config['root'] == str(team)
             and config['repo'] == str(repo), 'foreign team')
        actors = config['actors']
        need(set(actors) == set(ROLES) and all(
            a is None or (isinstance(a, dict) and set(a) == {'path', 'digest'})
            for a in actors.values()), 'only explicitly configured script roles allowed with --team')
    if decision['route'] == 'project' and not all(actors.values()):
        raise Blocked('missing_team', 'Configure four trusted project roles with project init')
    if decision['route'] == 'single':
        actors = {k: v if k in ('host', 'reviewer') else None for k, v in actors.items()}
    binding = dict(schema=SCHEMA, state=str(root), repo=str(repo), brief=args.brief,
                   request_id=args.request_id, pin=pin, actors=actors, decision=decision)
    return root, binding


def check_actors(binding):
    repo, root = Path(binding['repo']), Path(binding['state'])
    actors = binding['actors']
    need(set(actors) == set(ROLES), 'invalid role set')
    if binding['decision'].get('worker_mode') == 'codex':
        from .model_worker import team
        expected = team(actors['host']['path'], repo, root)
        roles = ROLES if binding['decision']['route'] == 'project' else ('host', 'reviewer')
        need(actors == {k: v if k in roles else None for k, v in expected.items()},
             'Codex binary or role assignment changed')
        return actors
    paths = {role: actor and actor['path'] for role, actor in actors.items()}
    for role, path in paths.items():
        need(host_adapter.identity(path, repo, root) == binding['actors'][role],
             'configured role changed: ' + role)
    return paths


def project_result(project):
    lanes = {k: dict(phase=v['phase'], reason=v.get('reason'), generation=v['generation'])
             for k, v in project['lanes'].items()}
    result = dict(lanes=lanes, final=project['final'])
    if project['final']:
        return dict(result, phase='completed', next_action='none')
    phases = {v['phase'] for v in lanes.values()} - {'accepted', 'queued'}
    if project.get('phase'):
        return dict(result, phase=project['phase'], message=project.get('reason'),
                    next_action='reconcile_delivery')
    if not phases:
        return dict(result, phase='queued', next_action='resume')
    if phases <= {'running', 'approval_wait'}:
        return dict(result, phase='approval_wait' if 'approval_wait' in phases else 'running',
                    next_action='observe')
    return dict(result, phase='blocked', next_action='inspect_lanes')


def advance(binding, status, answer, resume):
    root = Path(binding['state']) / 'engine'
    reject_reparse(root)
    need(not root.is_symlink(), 'invalid engine directory')
    project = binding['decision']['route'] == 'project'
    marker = root / ('managed.json' if project else 'flow.json')
    repo, pin = binding['repo'], binding['pin']
    brief = binding['brief']
    if not status:
        if head(Path(repo)) != pin:
            raise Blocked('baseline_drift', 'Original checkout moved')
        paths = check_actors(binding)
    existing = marker.exists()
    if not existing and (root.parent / 'engine-bound.json').exists():
        raise Blocked('missing_engine', 'Previously initialized engine state is missing')
    if existing:
        saved = task.read_json(marker)
        need(saved['repo'] == repo and saved['pin'] == pin, 'foreign engine baseline')
        if project:
            need(saved['actors'] == binding['actors'], 'project roles changed')
            parents = saved.get('requests', {})
            need(not (parents or saved['lanes'] or saved['final']) or
                 (set(parents) == {'Request'} and parents['Request']['brief'] == brief and
                  set(parents['Request']['jobs']) == set(saved['lanes'])), 'foreign project request')
        else:
            need(saved['state'] == str(root) and saved['schema'] == single.SCHEMA, 'foreign single state')
            need(saved['brief'] == brief and saved.get('message_id') == binding['request_id']
                 and saved['target_mode'] == ('workspace' if binding['decision']['apply'] else 'patch')
                 and all(saved[k] == binding['actors'][k] for k in ('host', 'reviewer')),
                 'foreign single request')
    elif status:
        return dict(phase='queued', next_action='resume')
    base = dict(state=str(root), accept_local_supervisor=not status)
    if not project:
        if existing and not status and not resume and saved['phase'] == 'paused':
            return single.report(saved)
        if status or existing:
            cmd = argparse.Namespace(**base, op='status' if status else 'resume', answer=answer)
        else:
            need(answer is None, 'no pending clarification')
            cmd = argparse.Namespace(**base, op='auto', repo=repo, brief=brief, expected_pin=pin,
                                     request_id=binding['request_id'], apply=binding['decision']['apply'],
                                     host=paths['host'], reviewer=paths['reviewer'],
                                     expected_roles=(binding['actors']['host'], binding['actors']['reviewer']))
        return single.run(cmd)
    need(answer is None, 'no pending single clarification')
    if not existing:
        project_flow.run(argparse.Namespace(**base, op='init', repo=repo, **paths))
    state = project_flow.run(argparse.Namespace(**base, op='status'))
    need(state['pin'] == pin and state['actors'] == binding['actors'], 'team or baseline changed')
    if not status and not state.get('phase') and not state['final']:
        state = project_flow.run(argparse.Namespace(**base, op='run', brief=brief, id='Request',
                                                    jobs=2, no_cache=False))
    return project_result(state)


def run(args):
    incoming = None
    need(args.answer is None or args.resume, 'only resume accepts an answer')
    if args.brief is not None:
        decision = decide(args.brief, args.apply)
        if decision['route'] == 'read':
            return decision
        need(args.accept_local_supervisor, 'trusted supervision required')
        root, incoming = enroll(args, decision)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    else:
        need(args.state and not args.apply and all(v is None for v in (args.team, args.codex, args.request_id, args.repo)),
             'resume/status requires original state and no new routing options')
        reject_reparse(args.state)
        root = Path(args.state).resolve(strict=True)
    need(args.status or args.accept_local_supervisor, 'trusted supervision required')
    path = root / 'request.json'
    with (nullcontext() if args.status else task.locked(root)):
        if not path.exists():
            need(not args.status, 'no request recorded')
            need(incoming and {p.name for p in root.iterdir()} == {'.task.lock'}, 'fresh state required')
            check_actors(incoming)
            task.atomic(path, dict(binding=incoming, digest=task.sha(incoming)))
        record = task.read_json(path)
        binding = record['binding']
        need(record['digest'] == task.sha(binding) and binding['schema'] == SCHEMA
             and binding['state'] == str(root) and (incoming is None or binding == incoming),
             'request, routing, team or baseline changed')
        answer = args.answer
        deadline = None
        while True:
            try:
                result = advance(binding, args.status, answer, args.resume)
            except Blocked as exc:
                waiting = exc.code in ('approval_wait', 'running')
                result = dict(phase=exc.code if waiting else 'blocked', reason_code=exc.code,
                              next_action='observe' if waiting else 'inspect_and_resume', message=str(exc))
            if not args.status:
                marker = 'managed.json' if binding['decision']['route'] == 'project' else 'flow.json'
                if (root / 'engine' / marker).exists() and not (root / 'engine-bound.json').exists():
                    task.atomic(root / 'engine-bound.json', dict(marker=marker))
                task.atomic(root / 'progress.json', {k: v for k, v in result.items()
                            if k in ('phase', 'next_action', 'reason_code', 'message')})
            elif result['phase'] == 'queued' and (root / 'progress.json').exists():
                previous = task.read_json(root / 'progress.json')
                if previous['phase'] in ('approval_wait', 'running', 'blocked'):
                    result.update(previous)
            # Count observation time only after the first asynchronous reply.
            if deadline is None:
                deadline = time.monotonic() + args.wait
            if args.status or result['phase'] != 'running' or time.monotonic() + 1 > deadline:
                return dict(result, state=str(root), decision=binding['decision'], pin=binding['pin'])
            answer = None
            time.sleep(1)


def main(argv):
    if any(v=='--framework-profile' or v.startswith('--framework-profile=') for v in argv):
        from .framework_flow import main as framework
        return framework(argv)
    parser = argparse.ArgumentParser(prog='cpc run', allow_abbrev=False)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--brief')
    action.add_argument('--status', action='store_true')
    action.add_argument('--resume', action='store_true')
    providers = parser.add_mutually_exclusive_group()
    providers.add_argument('--team')
    providers.add_argument('--codex', metavar='ABSOLUTE_EXE',
                           help='authorize sending scoped task data to the logged-in Codex CLI')
    for key in ('repo', 'state', 'request-id', 'answer'):
        parser.add_argument('--' + key)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--accept-local-supervisor', action='store_true')
    parser.add_argument('--wait', type=int, default=30, help='automatic running-host observation window in seconds')
    args = parser.parse_args(argv)
    if args.brief is not None:
        args.repo = args.repo or '.'
    try:
        need(0 <= args.wait <= 3600, 'invalid observation window')
        result = run(args)
    except (ValueError, OSError, KeyError, TypeError, SyntaxError, subprocess.SubprocessError) as exc:
        result = dict(phase='blocked', reason_code=getattr(exc, 'code', 'rejected'), message=str(exc)[:600])
        print(json.dumps(result, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if args.status or result['phase'] in ('completed', 'host_read_only') else 1
