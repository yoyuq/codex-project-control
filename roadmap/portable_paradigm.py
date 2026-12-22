"""Host-neutral formatting for existing CPC autonomy work cards and receipts."""
import argparse
import json
import math
from pathlib import Path
import re
import sys

from .autonomy_outbox import JOB, MAX_RECORD, RESULT, ROLES, Outbox
from .requirement_intake import encoded
from .semantic_plan import need, strict_pairs

KEYS = ('job_id', 'role', 'revision', 'epoch')
OID = re.compile(r'[a-f0-9]{40}(?:[a-f0-9]{24})?\Z')
DIGEST = re.compile(r'[a-f0-9]{64}\Z')


def reject_constant(_):
    raise ValueError('non-finite JSON number')


def finite_float(token):
    value = float(token)
    need(math.isfinite(value), 'out-of-range JSON number')
    return value


def read_object(path):
    return json.loads(Outbox.bytes_at(path).decode('utf-8'),
                      object_pairs_hook=strict_pairs, parse_constant=reject_constant, parse_float=finite_float)


def binding(card):
    need(type(card) is dict and set(card) == {'schema', 'kind', 'payload', *KEYS}
         and card['schema'] == JOB and isinstance(card['kind'], str) and bool(card['kind'])
         and type(card['payload']) is dict and type(card['job_id']) is str
         and bool(DIGEST.fullmatch(card['job_id'])) and type(card['role']) is str
         and card['role'] in ROLES and type(card['revision']) is str
         and bool(OID.fullmatch(card['revision'])) and type(card['epoch']) is int and card['epoch'] > 0,
         'expected one CPC autonomy job card; integration and guarded exchange are separate')
    return {k: card[k] for k in KEYS}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='op', required=True)
    for name in ('binding', 'receipt'):
        cmd = sub.add_parser(name)
        cmd.add_argument('--job', required=True, type=Path)
        if name == 'receipt':
            cmd.add_argument('--result', required=True, type=Path,
                             help='role-specific JSON object; no result envelope')
    args = p.parse_args(argv)
    try:
        card = read_object(args.job)
        bound = binding(card)
        if args.op == 'binding':
            record = dict(schema='cpc.paradigm-binding.v1', kind=card['kind'], **bound)
        else:
            payload = read_object(args.result)
            need(type(payload) is dict, 'role-specific result must be a JSON object')
            record = dict(schema=RESULT, **bound, result=payload)
        body = encoded(record)
        need(len(body) <= MAX_RECORD, 'formatted record exceeds exchange limit')
        sys.stdout.buffer.write(body + b'\n')
        return 0
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        print(f'CPC format rejected: {exc}', file=sys.stderr)
        return 2
