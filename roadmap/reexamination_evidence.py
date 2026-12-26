"""Machine-checkable, bounded evidence bundles; not proof of execution or identity."""
import base64
from difflib import unified_diff
import json
from hashlib import sha256
import re

from .semantic_plan import need, strict_pairs
from .requirement_intake import sha
from .scoped_host import is_tag, plain

DIGEST=re.compile(r'[a-f0-9]{64}\Z')
CAP=524288


def exact(value,keys):
    return type(value) is dict and set(value)==set(keys.split())


def parse(raw):
    need(type(raw) is bytes and 0<len(raw)<=CAP,'evidence bundle size')
    return json.loads(raw.decode('utf-8'),object_pairs_hook=strict_pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid JSON number')))


def _artifacts(items):
    need(type(items) is list and 1<=len(items)<=240,'missing/oversized artifact inventory')
    found={}
    for item in items:
        need(exact(item,'kind sha256 content_b64') and item['kind'] in ('test','log')
             and type(item['sha256']) is str and DIGEST.fullmatch(item['sha256'])
             and item['sha256'] not in found and type(item['content_b64']) is str,'invalid/duplicate artifact')
        raw=base64.b64decode(item['content_b64'],validate=True)
        need(0<len(raw)<=196608 and bool(raw.strip()) and sha256(raw).hexdigest()==item['sha256']
             and base64.b64encode(raw).decode()==item['content_b64'],'artifact content digest or size differs')
        found[item['sha256']]=(item['kind'],raw)
    return found


def _ref(artifacts,oid,kind):
    need(type(oid) is str and oid in artifacts and artifacts[oid][0]==kind,'missing correctly typed actual execution artifact')
    return artifacts[oid][1]


def _command(row):
    args=row['command']
    need(type(args) is list and 1<=len(args)<=64 and all(plain(x,1024) for x in args)
         and type(row['exit_code']) is int and -255<=row['exit_code']<=255,'invalid actual execution metadata')


def _check(row,artifacts):
    need(exact(row,'id passed test_sha256 log_sha256 command exit_code')
         and is_tag(row['id']) and type(row['passed']) is bool,'invalid execution check row')
    _command(row)
    _ref(artifacts,row['test_sha256'],'test')
    _ref(artifacts,row['log_sha256'],'log')
    need(row['test_sha256']!=row['log_sha256'],'test and execution log must be distinct artifacts')


def validate_oracle(raw, proof, old, pin, tree):
    obj=parse(raw)
    need(exact(obj,'schema binding original_checks reproductions approved_fresh_checks artifacts')
         and obj['schema']=='cpc.oracle-evidence.v2','structured oracle evidence bundle required')
    binding={k:proof[k] for k in ('lane','failed_job','failed_receipt_sha256','candidate_commit','candidate_tree')}
    need(obj['binding']==binding|dict(baseline_commit=pin,baseline_tree=tree),'oracle evidence does not bind exact original failure/baseline/candidate')
    artifacts=_artifacts(obj['artifacts'])
    rows=obj['original_checks']
    old_checks={x['id']:x['passed'] for x in old['checks']}
    need(len(old_checks)==len(old['checks']) and not all(old_checks.values()),
         'ambiguous duplicate original check IDs or absent original failure')
    need(type(rows) is list and len(rows)==len(old_checks),'original check manifest incomplete')
    for row in rows:
        _check(row,artifacts)
        # Original composite harness may exit nonzero with several successful checks.
        need(row['passed'] or row['exit_code']!=0,'original failed check lacks failed execution')
    need({x['id']:x['passed'] for x in rows}==old_checks,'manifest does not match sealed original checks')
    failed=sorted(k for k,v in old_checks.items() if not v)
    reproductions=obj['reproductions']
    need(type(reproductions) is list and len(reproductions)==len(failed),'one actual baseline/candidate reproduction per originally failed check required')
    seen=set()
    for rep in reproductions:
        need(exact(rep,'id test_sha256 observation baseline candidate') and rep['id'] in failed and rep['id'] not in seen
             and plain(rep['observation'],512),'invalid/duplicate wrong-oracle reproduction')
        seen.add(rep['id'])
        _ref(artifacts,rep['test_sha256'],'test')
        for side,commit,tree_id in [('baseline',pin,tree),('candidate',proof['candidate_commit'],proof['candidate_tree'])]:
            run=rep[side]
            need(exact(run,'commit tree log_sha256 command exit_code') and (run['commit'],run['tree'])==(commit,tree_id),
                 'oracle reproduction does not bind the correct Git tree')
            _command(run)
            log=_ref(artifacts,run['log_sha256'],'log')
            need(run['exit_code']==0 and rep['observation'].encode('utf-8') in log,
                 'oracle observation not present in a successful baseline/candidate reproduction log')
    approved=obj['approved_fresh_checks']
    need(type(approved) is list and len(rows)<=len(approved)<=120,'missing approved fresh execution manifest')
    original={x['id']:x for x in rows};seen=set();corrections=[]
    for row in approved:
        need(exact(row,'id test_sha256 command') and is_tag(row['id']) and row['id'] not in seen,
             'invalid or duplicate approved fresh check')
        seen.add(row['id'])
        _ref(artifacts,row['test_sha256'],'test')
        _command(row | dict(exit_code=0))
        if row['id'] in original:
            old=original[row['id']]
            need((row['test_sha256']==old['test_sha256'])==old['passed'],
                 'original passing test source must be unchanged; failed oracle requires independently reviewed corrected source')
            if old['passed']:
                need(row['command']==old['command'],'original passing test command must be unchanged')
            if not old['passed']:
                before=_ref(artifacts,old['test_sha256'],'test').decode('utf-8')
                after=_ref(artifacts,row['test_sha256'],'test').decode('utf-8')
                diff=''.join(unified_diff(before.splitlines(keepends=True),after.splitlines(keepends=True),
                                          fromfile='original',tofile='corrected',lineterm='\n',n=2))
                need(diff and len(diff.encode('utf-8'))<=8192 and len(diff.splitlines())<=128,
                     'oracle test correction exceeds bounded reviewable textual diff')
                corrections.append(dict(id=row['id'],old_test_sha256=old['test_sha256'],
                                        corrected_test_sha256=row['test_sha256'],
                                        diff_sha256=sha256(diff.encode('utf-8')).hexdigest(),diff=diff))
    need(set(original)<=seen,'approved fresh manifest omits original checks')
    need(len(corrections)==len(failed),'each original failed oracle requires one exact corrected test')
    return dict(check_manifest_sha256=sha(rows),failed_checks=failed,
                approved_manifest_sha256=sha(approved),approved_fresh_checks=approved,
                correction_manifest_sha256=sha(corrections),oracle_corrections=corrections)


def validate_fresh(raw, marker, job, commit, tree, review_sha):
    obj=parse(raw)
    need(exact(obj,'schema examiner_job candidate_commit candidate_tree check_manifest_sha256 oracle_review_receipt_sha256 approved_manifest_sha256 correction_manifest_sha256 checks artifacts')
         and obj['schema']=='cpc.reexamination-execution.v1' and obj['examiner_job']==job
         and (obj['candidate_commit'],obj['candidate_tree'])==(commit,tree)
         and obj['check_manifest_sha256']==marker['check_manifest_sha256']
         and obj['oracle_review_receipt_sha256']==review_sha
         and obj['approved_manifest_sha256']==marker['approved_manifest_sha256']
         and obj['correction_manifest_sha256']==marker['correction_manifest_sha256'],'fresh execution evidence does not bind exact examiner, tree, frozen checks and oracle review')
    artifacts=_artifacts(obj['artifacts'])
    rows=obj['checks']
    need(type(rows) is list and 0<len(rows)<=120,'invalid fresh check manifest')
    for row in rows:
        _check(row,artifacts)
        need(row['passed']==(row['exit_code']==0),'fresh per-check execution exit code contradicts verdict')

    seen={x['id'] for x in rows}
    expected={x['id']:(x['test_sha256'],x['command']) for x in marker['approved_fresh_checks']}
    need(len(seen)==len(rows) and seen==set(expected)
         and all((x['test_sha256'],x['command'])==expected[x['id']] for x in rows),
         'fresh execution does not use exactly the independently approved check IDs, test artifacts and commands')
    return {x['id']:x['passed'] for x in rows}
