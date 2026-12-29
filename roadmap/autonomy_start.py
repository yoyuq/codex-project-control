"""Initialize blind project intake with no seeded module, owner, or target path."""
import argparse
import json
from pathlib import Path
from contextlib import closing
import sqlite3
import sys

from .autonomy_outbox import Outbox
from .autonomy_tick import planner_outcomes
from .implementation_handoff import gitstr
from .requirement_intake import encoded, packet_pages, sha, local_git
from .semantic_plan import need


def main(argv=None, *, task_context=None):
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('repo','state','brief'):
        p.add_argument('--'+key,required=True)
    p.add_argument("--allow-bounded-candidates", action="store_true",
                   help="Opt in to independently reviewed candidate-only byte edits for large Python files")
    p.add_argument("--repair-from")
    p.add_argument("--public-feedback")
    a = p.parse_args(argv)
    repo = Path(a.repo).resolve(strict=True)
    state = Path(a.state).resolve()
    try:
        need(not state.is_relative_to(repo) and not repo.is_relative_to(state), 'state cannot overlap source')
        reported = Path(local_git(repo,'rev-parse','--show-toplevel').decode('utf-8').strip())
        need(reported.is_absolute() and reported.samefile(repo),'exact Git root required')
        repair=None
        provenance=None
        if a.repair_from or a.public_feedback:
            need(a.repair_from and a.public_feedback and len(a.public_feedback.encode())<=2000,
                 'repair needs bounded independent business feedback')
            prior=Path(a.repair_from).resolve(strict=True)
            prevdb=prior/'autonomy.sqlite'; need(prevdb.is_file(),'missing original pipeline')
            with closing(sqlite3.connect(prevdb.as_uri()+'?mode=ro',uri=True)) as old, old:
                prev=json.loads(old.execute('SELECT body FROM pipeline WHERE id=1').fetchone()[0])
            need(prev['phase']=='blocked' and prev.get('acceptance',{}).get('decision')=='fail'
                 and prev['base']['repo']==str(repo) and a.brief==prev['base']['brief'],
                 'only validated failed candidate with original brief may start a repair')
            revision=prev['candidate_commit']; tree=gitstr(repo,'rev-parse',revision+'^{tree}')
            need(tree==prev['candidate_tree'],'failed candidate drifted')
            original=prev.get('provenance') or {}
            need(not original,'one bounded repair from original failed run')
            original_commit=original.get('original_commit') or gitstr(repo,'rev-parse','HEAD^{commit}')
            original_tree=gitstr(repo,'rev-parse',original_commit+'^{tree}')
            need(original_tree==prev['base']['source_tree'],'original baseline tree drifted')
            need(gitstr(repo,'rev-parse','HEAD^{commit}')==original_commit and
                 gitstr(repo,'merge-base',original_commit,revision)==original_commit,
                 'repair candidate not from preserved original Git lineage')
            cumulative=sorted(set(original.get('cumulative_paths',[])) | {p for x in prev['done'] for p in x['paths']})
            names=local_git(repo,'diff-tree','-r','--no-commit-id','--no-renames','--name-only','-z',original_commit,revision)
            actual=sorted(x.decode('utf-8') for x in names.split(b'\0') if x)
            need(cumulative==actual,'first-round admitted scope differs from candidate diff')
            provenance=dict(original_commit=original_commit,original_tree=original_tree,
                predecessor_commit=revision,predecessor_tree=tree,cumulative_paths=cumulative,
                predecessor_plan_id=prev['plan_id'],predecessor_outcome='business_acceptance_failed',
                predecessor_acceptance_id=sha(prev['acceptance']),predecessor_modules=prev['plan']['modules'],
                predecessor_links=prev['plan']['links'],predecessor_tasks=prev['plan']['tasks'],predecessor_task_receipts=prev['done'])
            repair=dict(first_pass=False,public_feedback=a.public_feedback)
        else:
            revision=gitstr(repo,'rev-parse','HEAD^{commit}')
            tree=gitstr(repo,'rev-parse','HEAD^{tree}')
        context_brief=a.brief + ('\n业务验收复盘：'+a.public_feedback if repair else '')
        out=Outbox(state,create=True)
        with closing(out):
            with out.transaction():
                out.baseline(revision)
                _, _, nonce = out.current()
                evidence = state / 'intake'
                evidence.mkdir(mode=0o700)
                locations = []
                for body in packet_pages(repo,revision,context_brief,nonce):
                    path = evidence / f'{body["page"]}.json'
                    path.write_bytes(encoded(body)+b'\n')
                    locations.append(str(path))
                base = dict(repo=str(repo),brief=a.brief,intake=locations,source_tree=tree)
                if task_context is not None:base["adaptive_task"]=task_context
                if repair: base["repair"]=repair
                if a.allow_bounded_candidates: base["allow_bounded_candidates"]=True
                out.conn.execute('CREATE TABLE pipeline (id INTEGER PRIMARY KEY CHECK(id=1), body BLOB NOT NULL)')
                stage = out.issue(role='planner',kind='blind_requirement_plan',payload=base | dict(planner_outcomes=planner_outcomes(a.allow_bounded_candidates)),logical='planner')
                out.conn.execute('INSERT INTO pipeline VALUES (1,?)',(encoded(dict(phase='planner',base=base,job=stage['job_id'],provenance=provenance)),))
            out.publish_pending()
            print(json.dumps(dict(phase='planner',job_id=stage['job_id'],commit=revision,tree=tree,intake_pages=len(locations))))
            return 0
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error) as exc:
        p.exit(2,f'CPC autonomy intake rejected: {exc}\n')
