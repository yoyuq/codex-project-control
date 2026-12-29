from contextlib import closing
import argparse,json,sqlite3,subprocess,time
from .autonomy_outbox import Outbox
from .autonomy_tick import tick
from .autonomy_interrupt import audit_retired
from .autonomy_artifacts import publish


def main(argv=None):
    p=argparse.ArgumentParser(description='Run CPC blind controller against already hosted actor lanes')
    p.add_argument('--state',required=True)
    p.add_argument('--timeout',type=int,default=1200)
    p.add_argument('--poll',type=float,default=2.0)
    a=p.parse_args(argv)
    if not 1<=a.timeout<=3600 or not .10<=a.poll<=20:
        p.error('timeout must be 1..3600s, poll 0.1..20s')
    try:
        out=Outbox(a.state)
        with closing(out):
            deadline=time.monotonic()+a.timeout; last=None
            while time.monotonic()<deadline:
                with out.transaction():
                    audit_retired(out)
                    state=tick(out)
                out.publish_pending()
                target=publish(out,state)
                view={k:state[k] for k in ('phase','job','candidate_commit','candidate_tree','acceptance','reason') if k in state}
                view.update(owned_module_tasks=len(state.get('done',[])),snapshot=target,background_consumes_model_only_if_hosted=True)
                serialized=json.dumps(view,sort_keys=True)
                if serialized!=last:
                    print(serialized,flush=True);last=serialized
                if state['phase']=='accepted': return 0
                if state['phase']=='blocked': return 1
                time.sleep(a.poll)
            return 75
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,subprocess.SubprocessError) as exc:
        p.exit(2,f'CPC blind run blocked: {exc}\n')
