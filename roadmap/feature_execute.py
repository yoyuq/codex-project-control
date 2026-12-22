"""CPC execution-capability gate. Native execution never falls back."""
import argparse
import json
import sys

EX_UNAVAILABLE = 69
EX_PROTOCOL = 76


def decide(backend):
    # Capability is installed by the trusted distribution; no environment flag,
    # plan field, subprocess executable or host observation grants native spawn.
    if backend == 'dot-native':
        return {'backend':backend,'status':'unavailable','started':False,
                'fallback_allowed':False,'successor_released':False,
                'reason':'no_supported_standalone_dot_spawn_capability'}
    if backend == 'dot-host-relay':
        return {'backend':backend,'status':'manual_host_required','started':False,
                'fallback_allowed':False,'successor_released':False,
                'reason':'manual_collaboration_and_authoritative_sender_required'}
    if backend == 'local-subprocess':
        return {'backend':backend,'status':'available_explicit_local','started':False,
                'fallback_allowed':False,'successor_released':False}
    raise ValueError('unknown execution backend')


def main(argv=None, run_local=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backend',choices=['dot-native','dot-host-relay','local-subprocess'], default='dot-native')
    p.add_argument('--capabilities',action='store_true')
    p.add_argument('scheduler_args',nargs=argparse.REMAINDER)
    a=p.parse_args(argv)
    result=decide(a.backend)
    if a.capabilities:
        print(json.dumps(result,sort_keys=True))
        return 0
    if a.backend != 'local-subprocess':
        print(json.dumps(result,sort_keys=True))
        return EX_UNAVAILABLE if a.backend=='dot-native' else EX_PROTOCOL
    args=a.scheduler_args
    if not args or args[0] != '--':
        p.error('pass local feature_scheduler arguments after --')
    if run_local is None:
        from . import feature_scheduler
        def run_local(values):
            before=sys.argv
            try:
                sys.argv=[before[0],*values]
                return feature_scheduler.main()
            finally:
                sys.argv=before
    return run_local(args[1:])


if __name__=='__main__':
    raise SystemExit(main())
