"""Offline protocol regressions. Online acceptance uses an explicit synthetic repository."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from roadmap import host_adapter, model_worker as worker, task
from roadmap.contract import Blocked


def stream(answer):
    return b'\n'.join(task.wire(event) for event in [
        dict(type='thread.started'), dict(type='turn.started'),
        dict(type='item.completed', item=dict(type='agent_message', phase='final_answer',
                                              text=answer if isinstance(answer, str) else json.dumps(answer))),
        dict(type='turn.completed', usage=dict(input_tokens=25, output_tokens=8)),
    ])


class Roles(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state = self.root / 'state'
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.exe = self.root / 'codex.exe'
        self.exe.write_bytes(b'identity only')
        self.roles = worker.team(self.exe, self.repo, self.state)

    def test_role_binding_and_binary_change(self):
        self.assertEqual(len({a['digest'] for a in self.roles.values()}), 4)
        host = self.roles['host']
        self.assertEqual(host_adapter.identity(host, self.repo, self.state), host)
        with self.assertRaises(ValueError):
            worker.validate(host | dict(role='reviewer'), self.repo, self.state)
        self.exe.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            worker.validate(host, self.repo, self.state)
        with self.assertRaises(ValueError):
            worker.team(self.exe, self.root, self.state)

    def test_codex_requires_explicit_selection_and_frozen_roles(self):
        from argparse import Namespace
        from roadmap import project_flow, supervisor
        team = self.root / 'team'
        team.mkdir()
        task.atomic(team / 'managed.json', dict(schema=project_flow.SCHEMA, root=str(team),
                    repo=str(self.repo), actors=self.roles))
        args = Namespace(repo=self.repo, request_id='msg', brief='fix alpha and fix beta',
                         state=self.state, team=team, codex=None)
        decision = supervisor.decide(args.brief, False)
        with patch.object(supervisor, 'head', return_value='a' * 40), patch.object(
                supervisor, 'local_git', return_value=str(self.repo).encode()):
            with self.assertRaisesRegex(ValueError, 'script roles'):
                supervisor.enroll(args, decision)
            args.team, args.codex = None, self.exe
            _, binding = supervisor.enroll(args, decision)
        self.assertEqual(supervisor.check_actors(binding), self.roles)
        binding['actors']['reviewer'] = self.roles['host']
        with self.assertRaises(ValueError):
            supervisor.check_actors(binding)

    def test_wrong_role_and_sensitive_context(self):
        with self.assertRaises(ValueError):
            worker.prompt('reviewer', 'implement', {})
        fields = dict(brief='fix count', clarification=None, options=[], unrelated='should not leave')
        self.assertNotIn(b'should not leave', worker.prompt('host', 'plan', fields))
        with self.assertRaises(ValueError):
            worker.prompt('host', 'plan', fields | dict(options=[dict(description='password="example-only"')]))

    def test_review_rejects_injected_metadata_and_tools(self):
        good = dict(decision='accept', reason='contract matches')
        self.assertEqual(worker.parse('review', stream(good), {})['usage']['input_tokens'], 25)
        for data in [stream(good | dict(action_id='forged')), stream(good | dict(status='completed')),
                     stream(good) + b'\n' + stream(good), stream('{"decision":"block","decision":"accept"}'),
                     stream(good).replace(b'agent_message', b'command_execution'), stream(good).splitlines()[2]]:
            with self.assertRaises(ValueError):
                worker.parse('review', data, {})

    def test_requires_one_ordered_turn_and_metered_final_message(self):
        lines = stream(dict(decision='accept', reason='ok')).splitlines()
        invalid = [lines[1:], lines[:2] + lines, lines[:2] + lines[2:][::-1],
                   lines + lines[2:], lines[:2] + [lines[2].replace(b'agent_message', b'reasoning'), lines[3]]]
        for usage in ({}, None, dict(input_tokens=True, output_tokens=2), dict(input_tokens=2, output_tokens=-1)):
            invalid.append(lines[:3] + [task.wire(dict(type='turn.completed', usage=usage))])
        for seq in invalid:
            with self.assertRaises(ValueError):
                worker.parse('review', b'\n'.join(seq), {})

    def test_worker_timeout_preserves_unknown_operation(self):
        with host_adapter.channel(self.state, 'job'), patch.object(worker.subprocess, 'run') as run:
            run.side_effect = worker.subprocess.TimeoutExpired('codex', 180)
            for _ in range(2):
                with self.assertRaises(Blocked) as exc:
                    host_adapter.invoke(self.roles['host'], 'plan', dict(brief='fix f', clarification=None, options=[]))
                self.assertEqual(exc.exception.code, 'worker_uncertain')
            self.assertEqual(run.call_count, 1)

    def test_exam_requires_fresh_cases_for_every_plan(self):
        fields = dict(plans={'A': dict(cases=[dict(args=[1])]), 'B': dict(cases=[])})
        examples = [dict(args=[2], expected=True)]
        def check(cases):
            return worker.parse('integrate', stream(dict(decision='accept', reason='boundary', cases=cases)), fields)
        self.assertEqual(check(dict(A=examples, B=examples))['decision'], 'accept')
        for cases in [dict(A=examples), dict(A=examples * 2, B=examples),
                      dict(A=[dict(args=[1], expected=True)], B=examples)]:
            with self.assertRaises(ValueError):
                check(cases)

    def test_structured_plan_is_bound_to_identity_and_denies_invalid_response_replay(self):
        actor = worker.team(self.exe,self.repo,self.state,structured=True)['host']
        self.assertNotEqual(actor['digest'],self.roles['host']['digest'])
        self.assertEqual(actor,worker.validate(actor,self.repo,self.state))
        fields=dict(brief='fix a',clarification=None,options=[])
        with host_adapter.channel(self.state,'campaign'),patch.object(worker.subprocess,'run') as run:
            run.return_value.returncode=0
            run.return_value.stdout=stream(dict(selection=dict(path='a.py',function='a')))
            self.assertEqual(host_adapter.invoke(actor,'plan',fields)['function'],'a')
            self.assertIn('--output-schema',run.call_args.args[0])
            run.return_value.stdout=stream(dict(question='private-diagnostic-data'))
            for _ in range(2):
                with self.assertRaises(Blocked) as exc:
                    host_adapter.invoke(actor,'plan',fields|dict(brief='fix b'))
                self.assertEqual(exc.exception.code,'worker_invalid_receipt')
            self.assertEqual(run.call_count,2)
            rows=[json.loads(p.read_bytes()) for p in self.state.glob('*.json')]
            rejected,=[r for r in rows if r['state']=='invalid_receipt']
            self.assertEqual(rejected['diagnostic']['reason'],'invalid selection envelope')
            self.assertNotIn('private-diagnostic-data',json.dumps(rejected))

    def test_completed_receipt_replays_and_unknown_never_redispatches(self):
        fields = dict(brief='fix example', clarification=None, options=[])
        actor = self.roles['host']
        with host_adapter.channel(self.state, 'job'), patch.object(worker.subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = stream(dict(question='Which function?'))
            first = host_adapter.invoke(actor, 'plan', fields)
            self.assertEqual(first, host_adapter.invoke(actor, 'plan', fields))
            self.assertEqual(run.call_count, 1)
            cmd = run.call_args.args[0]
            self.assertIn('--no-subagents', cmd)
            self.assertIn('read-only', cmd)
            self.assertNotIn('fix example', cmd)
            self.assertFalse(Path(run.call_args.kwargs['cwd']).exists())
            run.return_value.returncode = 1
            fields['brief'] = 'fix another'
            for code in ('worker_failed', 'worker_uncertain'):
                with self.assertRaises(Blocked) as exc:
                    host_adapter.invoke(actor, 'plan', fields)
                self.assertEqual(exc.exception.code, code)
            self.assertEqual(run.call_count, 2)
