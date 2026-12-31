"""Local repair operators and opt-in, supervisor-configured JSON host processes."""
import ast
from contextlib import contextmanager
from contextvars import ContextVar
import io
import json
from pathlib import Path
import subprocess
import sys
import tokenize
import time

from .contract import Blocked
from .task import need, plain, rawsha, sha, strict_pairs, wire
from .windows_paths import reject_reparse


def identity(file, repo, state):
    if not file:
        return None
    if isinstance(file, dict):
        from .model_worker import validate
        return validate(file, repo, state)
    path = Path(file)
    reject_reparse(path)
    path = path.resolve(strict=True)
    need(path.is_file() and path.suffix == '.py' and not path.is_relative_to(repo)
         and not path.is_relative_to(state), 'host must be an explicitly trusted, external Python adapter')
    return dict(path=str(path), digest=rawsha(path.read_bytes()))


_channel = ContextVar('cpc_host_channel', default=None)


@contextmanager
def channel(directory, binding):
    directory.mkdir(parents=True, exist_ok=True)
    token = _channel.set((directory, binding))
    try:
        yield
    finally:
        _channel.reset(token)


@contextmanager
def worker_slot(identity):
    if sys.platform=='win32' and identity.get('provider'):
        from .windows_guard import host_capacity
        with host_capacity() as slots:
            yield slots
    else:
        yield None


def invoke(identity, action, fields):
    from .task import atomic, read_json
    context = _channel.get()
    if context is None:
        with worker_slot(identity):
            return _call(identity, action, fields)
    directory, binding = context
    message = dict(schema='cpc.host-action.v1', action=action, payload=fields, binding=binding)
    key = sha(message)
    path = directory / (key + '.json')
    record = dict(action_id=key, action=action, host=identity['digest'], binding=binding)
    if path.exists():
        prior = read_json(path)
        need(all(prior.get(k) == v for k,v in record.items()), 'foreign host operation')
        need(prior['state']!='cancelled','host action cancelled')
        if prior['state']=='invalid_receipt':
            raise Blocked('worker_invalid_receipt','Inspect rejected operation '+key)
        if prior['state']=='completed':
            result = prior['response']
            need(result['action_id']==key and sha(result)==prior['digest'], 'changed host receipt')
            return result
        observed = _call(identity, 'observe', dict(original_action_id=key, original_action=action), binding)
        need(observed.get('original_action_id')==key,'observation identifies a different action')
        result = observed.get('response') or dict(action_id=key,status=observed.get('status'))
    else:
        queued=time.monotonic()
        with worker_slot(identity) as capacity:
            if identity.get('structured'):
                record.update(host_slots=capacity,queue_ms=round((time.monotonic()-queued)*1000))
            atomic(path, record | dict(state='in_flight'))
            try:
                started=time.time_ns()
                result = _call(identity, action, fields, binding)
                if identity.get('structured'):
                    record.update(started_ns=started,finished_ns=time.time_ns())
            except Blocked as exc:
                if exc.code=='worker_invalid_receipt' and hasattr(exc,'diagnostic'):
                    atomic(path, record | dict(state='invalid_receipt', diagnostic=exc.diagnostic))
                raise
    need(result.get('action_id')==key,'stale host receipt')
    status = result.get('status','completed')
    if status in ('approval_wait','running','failed'):
        atomic(path,record | dict(state=status))
        raise Blocked(status, 'Reconcile original host action ' + key)
    need(status=='completed','unknown host status')
    atomic(path,record | dict(state=status,response=result,digest=sha(result)))
    return result


def _call(identity, action, fields, binding=None):
    payload = dict(schema='cpc.host-action.v1', action=action, payload=fields)
    if binding is not None:
        payload['binding']=binding
    payload['action_id'] = sha(payload)
    from .project_metrics import event
    event('host',action=action,input_bytes=len(wire(payload)))
    if identity.get('provider'):
        from .model_worker import call
        response = call(identity, action, fields) | dict(action_id=payload['action_id'])
    else:
        script = Path(identity['path'])
        need(rawsha(script.read_bytes()) == identity['digest'], 'trusted host changed; review before continuing')
        result = subprocess.run([sys.executable, '-I', '-B', str(script)], cwd=script.parent,
                                input=wire(payload), capture_output=True, timeout=120)
        need(result.returncode == 0 and len(result.stdout) <= 500000, 'trusted host failed or output exceeded limit')
        response = json.loads(result.stdout.decode('utf8'), object_pairs_hook=strict_pairs)
    need(isinstance(response, dict) and response.get('action_id') == payload['action_id'],
         'stale host response')
    usage=(response.get('response') or response) if action=='observe' else response
    if isinstance(usage,dict) and isinstance(usage.get('usage'),dict):
        event('usage',values={k:v for k,v in usage['usage'].items()
              if k in ('input_tokens','output_tokens','cost_usd') and type(v) in (int,float) and v>=0})
    return response


def propose(plan, original, attempt):
    """Enumerate single-token repairs. No repository code runs in this process."""
    body = next(n for n in ast.parse(original).body
                if isinstance(n, ast.FunctionDef) and n.name == plan['function'])
    swaps = {'<':'<=', '<=':'<', '>':'>=', '>=':'>', '==':'!=', '!=':'==',
             '+':'-', '-':'+', 'min':'max', 'max':'min'}
    tokens = list(tokenize.generate_tokens(io.StringIO(original).readline))
    choices = [t for t in tokens if body.body[0].lineno <= t.start[0] <= body.end_lineno
               and t.string in swaps]
    # Upper bounds commonly appear last in a chained interval.
    choices.reverse()
    if attempt >= len(choices):
        raise Blocked('implementation_required', 'No more bounded edits. A trusted implementation host is required.')
    token = choices[attempt]
    lines = original.splitlines(keepends=True)
    i, j = token.start
    line = lines[i-1]
    lines[i-1] = line[:j] + swaps[token.string] + line[token.end[1]:]
    return ''.join(lines)


def independent_review(plan, before, after):
    """Separate deterministic AST policy. Only one operator in the selected function may change."""
    left, right = ast.parse(before), ast.parse(after)
    need(len(left.body) == len(right.body), 'unexpected module changes')
    changes = []
    for old, new in zip(left.body, right.body):
        if ast.dump(old) == ast.dump(new):
            continue
        need(isinstance(old, ast.FunctionDef) and old.name == plan['function']
             and isinstance(new, ast.FunctionDef), 'unrelated definition changed')
        old_nodes, new_nodes = list(ast.walk(old)), list(ast.walk(new))
        need(len(old_nodes) == len(new_nodes), 'structural change outside local review policy')
        for a, b in zip(old_nodes, new_nodes):
            if type(a) != type(b):
                need({type(a), type(b)} in ({ast.Lt,ast.LtE}, {ast.Gt,ast.GtE},
                     {ast.Eq,ast.NotEq}, {ast.Add,ast.Sub}), 'unsupported operator replacement')
                changes.append(type(b).__name__)
            elif isinstance(a, ast.Name) and a.id != b.id:
                need({a.id,b.id} == {'min','max'}, 'unexpected identifier change')
                changes.append(b.id)
            else:
                for key, value in ast.iter_fields(a):
                    if not isinstance(value, (list, ast.AST)):
                        need(getattr(b,key,None) == value, 'non-operator value changed')
    need(len(changes) == 1, 'expected exactly one bounded operator correction')
    return 'Independent AST policy checked one operator edit: ' + changes[0]


def review(config, plan, old, new, test, candidate):
    if config:
        decision = invoke(config, 'review', dict(plan=plan, original=old, source=new,
                          regression=test, commit=candidate['commit'], tree=candidate['tree']))
        need(decision.get('decision') in ('accept','block') and plain(decision.get('reason'),1000),
             'invalid independent review')
        return decision['decision'],decision['reason']
    return 'accept',independent_review(plan, old, new)



def pending(directory, binding):
    from .task import read_json
    for path in sorted(directory.glob('*.json')):
        entry = read_json(path)
        need(entry['binding'] == binding and path.stem == entry['action_id'], 'foreign action journal')
        if entry['state'] not in ('completed','cancelled'):
            yield path,entry


def cancel_pending(directory, binding, actors):
    from .task import atomic
    for path,entry in pending(directory,binding):
        actor = next((a for a in actors if a and a['digest']==entry['host']),None)
        need(actor,'missing original host')
        with channel(directory/'control',binding):
            reply=invoke(actor,'cancel',dict(original_action_id=entry['action_id']))
        need(reply.get('original_action_id')==entry['action_id'] and reply.get('cancelled') is True,
             'host did not confirm cancellation')
        atomic(path,entry | dict(state='cancelled',cancellation=reply))
