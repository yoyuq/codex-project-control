"""Opt-in real upstream regression campaign. Only the fixed public Django histories are supported."""
import argparse
import os
import tempfile
import io
import json
from pathlib import Path
import subprocess
import sys
import time
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roadmap import framework_repair, host_adapter, model_worker, windows_guard
from roadmap.task import atomic, locked, need, rawsha, sha

# Pinned baseline, test-only overlay, suite labels, failing methods and task text.
COLLECTION = {'36182':14,'36341':10,'36290':59}
CASES = {
    '36182': ('d3d9f3a5a4a0864dd626d1fe634c19c3ec9336d4','92d5b2f389314f12ad3f5c192e9c56a3938b2b32',
              ['template_tests.syntax_tests.test_querystring'], ['test_querystring_remove_all_params'],
              'Repair querystring in the template tags. Removing all parameters from a populated QueryDict '
              'must return a lone question mark to clear the query. Empty input with no effective parameters '
              'still returns an empty string. Preserve repeated values, escaping, encoding and the '
              'existing support for empty plain mappings. Consider list-valued parameters including empty lists.'),
    '36341': ('9e7cc2b628fe8fd3895986af9b7fc9525034c1b0','305aa4d0c5507072fa3a1c2f03fba9559329b499',
              ['template_tests.filter_tests.test_wordwrap'], ['test_wrap_preserve_newlines','test_wrap_preserve_whitespace'],
              'Repair wrap in text utilities used by the wordwrap template filter. Preserve blank lines, '
              'whitespace-only lines verbatim even beyond width (including tabs), paragraph boundaries '
              'and final newline. Keep existing wrapping for nonblank lines and long words.'),
    '36290': ('9e7cc2b628fe8fd3895986af9b7fc9525034c1b0','8ebdd37a0b1755842baae3bd34d388156ad4bf53',
              ['composite_pk.test_filter','foreign_object.tests.MultiColumnFKTests'],
              ['test_filter_by_pk_in_none','test_prefetch_foreignobject_null_hidden_forward_skipped'],
              'Repair TupleIn composite key lookup. Discard direct RHS rows containing any None before '
              'SQL generation in native and fallback paths. When no valid rows remain, short-circuit '
              'without executing a query, including prefetch of a nullable composite foreign key. '
              'Keep mixed valid rows, arity checks, expressions and subquery behavior.'),
}

ORACLE = r"""
import sys,os,unittest,json
import importlib.util, importlib.machinery, io, zipfile
archive=os.path.abspath('framework.zip')
with open(archive,'rb') as stream:
    bundle=zipfile.ZipFile(io.BytesIO(stream.read()))
class Source(importlib.machinery.SourceFileLoader):
    def get_data(self,path):
        try:
            return bundle.read(os.path.relpath(path,archive).replace(os.sep,'/'))
        except KeyError as exc:
            raise FileNotFoundError(path) from exc
    def get_code(self,fullname):
        return self.source_to_code(self.get_data(self.path),self.path)
class Packages:
    @staticmethod
    def find_spec(fullname,path=None,target=None):
        stem=fullname.replace('.','/')
        for key in (stem+'/__init__.py',stem+'.py'):
            if key in bundle.NameToInfo:
                file=os.path.join(archive,*key.split('/'))
                return importlib.util.spec_from_file_location(fullname,file,loader=Source(fullname,file))
sys.meta_path.insert(0,Packages)
import django
from django.conf import settings
settings.configure(SECRET_KEY='offline', USE_I18N=True, USE_TZ=False, LANGUAGE_CODE='en',
    LOCALE_PATHS=[os.path.abspath('locale')],
    DEFAULT_AUTO_FIELD='django.db.models.AutoField',INSTALLED_APPS=apps,
    DATABASES={'default':{'ENGINE':'django.db.backends.sqlite3','NAME':':memory:'}},
    TEMPLATES=[{'BACKEND':'django.template.backends.django.DjangoTemplates'}])
django.setup()
if native is not None:
    from django.db import connection
    connection.features.supports_tuple_lookups=native
from django.test.runner import DiscoverRunner
class Result(unittest.TextTestResult):
    def record_error(self,test,err):
        exc=err[1]
        info={'test':test.id(),'exception':type(exc).__name__}
        if isinstance(exc,AttributeError) and exc.name:
            info.update(attribute=exc.name,receiver=type(exc.obj).__name__)
        errors.append(info)
        failed.append(test.id())
    def addError(self,test,err):
        self.record_error(test,err)
        super().addError(test,err)
    def startTest(self,test):
        ids.append(test.id())
        super().startTest(test)
    def addSubTest(self,test,subtest,err):
        if err is not None:
            if issubclass(err[0],test.failureException):
                failed.append(test.id())
            else:
                self.record_error(test,err)
        super().addSubTest(test,subtest,err)
    def addFailure(self,test,err):
        failed.append(test.id())
        super().addFailure(test,err)
class Runner(unittest.TextTestRunner):
    resultclass=Result
    def run(self,suite):
        result=super().run(suite)
        assert not result.skipped and not result.unexpectedSuccesses and not result.expectedFailures
        assert len(result.errors)==len(errors) and len(result.failures)+len(errors)==len(failed)
        return result
class Discover(DiscoverRunner):
    test_runner=Runner
ids,failed,errors=[],[],[]
import contextlib
with contextlib.redirect_stdout(sys.stderr):
    n=Discover(verbosity=1,interactive=False,parallel=1).run_tests(labels)
assert n==len(failed)
assert isinstance(django.__loader__,Source)
for label in labels:
    module=label if label in sys.modules else label.rsplit('.',1)[0]
    assert isinstance(sys.modules[module].__loader__,Source)
print(json.dumps({'tests':ids,'failed':sorted(set(failed)),'errors':errors}))
"""


def git(repo,*args):
    return subprocess.check_output(['git','--no-replace-objects','-C',repo,*args])


def tree(repo,pin):
    return {row.split('\t',1)[1]:row.split()[2] for row in
            git(repo,'ls-tree','-r',pin).decode().splitlines() if row.startswith(('100644 blob','100755 blob'))}


def framework(repo, deps, case):
    base, fix, labels, _, _ = CASES[case]
    git(repo,'merge-base','--is-ancestor',base,fix)
    index=tree(repo,base)
    paths={p:oid for p,oid in index.items() if p.startswith('django/') and p.endswith('.py')}
    suites=tuple('tests/'+label.split('.')[0]+'/' for label in labels)
    tests={p[6:]:oid for p,oid in index.items() if p.startswith(suites) and p.endswith('.py')}
    changed=set(git(repo,'diff','--name-only',fix+'^',fix,'--','tests').decode().splitlines())
    tests.update({p[6:]:oid for p,oid in tree(repo,fix).items() if p in changed and p.startswith(suites) and p.endswith('.py')})
    selected=paths|tests
    data=io.BytesIO(git_input(repo,selected.values()))
    files={}
    for lang in ('en','fi'):
        path=f'locale/{lang}/LC_MESSAGES/django.mo'
        files[path]=git(repo,'show',base+':django/conf/'+path)
    for p,oid in selected.items():
        name,kind,size=data.readline().split()
        need(name.decode()==oid and kind==b'blob','bad upstream object')
        files[p]=data.read(int(size))
        need(data.read(1)==b'\n','short upstream read')
    for package in ('asgiref','sqlparse','tzdata'):
        for f in sorted((deps/package).rglob('*.py')):
            files[f.relative_to(deps).as_posix()]=f.read_bytes()
    return files,paths


def git_input(repo,oids):
    return subprocess.check_output(['git','--no-replace-objects','-C',repo,'cat-file','--batch'],
                                    input=''.join(oid+'\n' for oid in oids).encode())


def execute(folder,files,labels,native=None):
    buf=io.BytesIO()
    from zipfile import ZipInfo
    with ZipFile(buf,'w') as bundle:
        for p,v in sorted(files.items()):
            if not p.startswith('locale/'):
                bundle.writestr(ZipInfo(p),v)
    apps=sorted({label.split('.')[0] for label in labels if not label.startswith('template_tests.')})
    code=('native='+repr(native)+'\napps='+repr(apps)+'\nlabels='+repr(labels)+'\n'+ORACLE).encode()
    archive=buf.getvalue()
    projection={p:v for p,v in files.items() if p.startswith('locale/')}
    projection['framework.zip']=archive
    rc,out,err,why=windows_guard.guarded_oracle('oracle.python',folder,projection,code)
    if rc or why:
        raise RuntimeError((rc,why,err.decode(errors='replace')[-2000:]))
    return json.loads(out)|dict(bundle=sha({p:rawsha(v) for p,v in projection.items()}),
                                oracle=rawsha(code),native=native)


def replay(repo, folder, pin, changes, patch):
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        env=dict(os.environ, GIT_INDEX_FILE=str(Path(scratch)/'index'), GIT_NO_REPLACE_OBJECTS='1')
        def call(*args, data=None):
            return subprocess.check_output(['git','-C',repo,*args],env=env,input=data)
        call('read-tree',pin)
        call('apply','--cached','--whitespace=error','-',data=patch)
        need(call('diff','--cached','--name-only',pin).decode().splitlines()==sorted(changes)
             and all(call('show',':'+p)==v for p,v in changes.items()),'replay differs from tested candidate')
        return call('write-tree').decode().strip()


def trial(repo, deps, folder, exe, case, iteration):
    start=time.monotonic()
    pin,fix,labels,expected,brief=CASES[case]
    files,paths=framework(repo,deps,case)
    sources={p:files[p] for p in paths}
    roles=model_worker.team(exe,repo,folder,structured=True)
    modes=(True,False) if case=='36290' else (None,)
    baseline=[execute(folder,files,labels,m) for m in modes]
    for row in baseline:
        need(len(row['tests'])==COLLECTION[case],'incomplete upstream collection')
        framework_repair.validate_run(row,expected)
    atomic(folder/'baseline.json',dict(runs=baseline))
    binding=sha([case,iteration,brief,baseline,roles])
    def verify(path,data):
        proof=[execute(folder,files|{path:data},labels,m) for m in modes]
        for old,new in zip(baseline,proof):
            framework_repair.validate_run(new,expected,old)
        return proof
    exchange=folder/'exchange'
    with host_adapter.channel(exchange,binding):
        path,data,patch,proof,attempt=framework_repair.repair(folder,roles,pin,brief,sources,verify)
    final_tree=replay(repo,folder,pin,{path:data},patch)
    receipts=[json.loads(p.read_bytes()) for p in exchange.glob('*.json')]
    need({'plan','review_plan','implement','review'} <= {r['action'] for r in receipts}
         and all(r['state']=='completed' and r['binding']==binding and sha(r['response'])==r['digest']
             for r in receipts),'incomplete worker actions')
    result=dict(case=case,iteration=iteration,base=pin,upstream_tests=fix,modules=len(sources),
                patch_sha256=rawsha(patch),tree=final_tree,path=path,baseline=baseline,proof=proof,
                actions=sorted(r['action'] for r in receipts),attempt=attempt,
                usage={k:sum(r['response']['usage'][k] for r in receipts)
                       for k in ('input_tokens','output_tokens')},seconds=round(time.monotonic()-start,2))
    (folder/'candidate.patch').write_bytes(patch)
    atomic(folder/'verified.json',result)
    return result


def integrated(repo, deps, out, members):
    pin=members[0]['base']
    files,changes,labels,patch={}, {}, [], b''
    expected=[]
    for item in members:
        need(item['base']==pin and item['path'] not in changes,'incompatible integration inputs')
        case=item['case']
        snapshot,_=framework(repo,deps,case)
        need(all(files[p]==snapshot[p] for p in files.keys() & snapshot.keys()),'inconsistent dependency')
        files.update(snapshot)
        labels.extend(CASES[case][2])
        expected.extend(item['proof'][0]['tests'])
        part=(out/f"{item['iteration']}-{case}"/'candidate.patch').read_bytes()
        need(rawsha(part)==item['patch_sha256'],'changed member patch')
        patch+=part
        changes[item['path']]=git(repo,'show',item['tree']+':'+item['path'])
    tree_id=replay(repo,out,pin,changes,patch)
    runs=[execute(out,files|changes,labels,m) for m in (True,False)]
    for run in runs:
        need(not run['failed'] and not run['errors'] and sorted(run['tests'])==sorted(expected),
             'integrated suite failed or changed')
    return dict(tree=tree_id,proof=runs,patch_sha256=rawsha(patch))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for flag in ('repo','out','codex','deps'):
        parser.add_argument('--'+flag,type=Path,required=True)
    parser.add_argument('--authorize-public-django',action='store_true',required=True)
    parser.add_argument('--rounds',type=int,choices=range(1,5),default=1)
    parser.add_argument('--soak-minutes',type=int,default=0)
    parser.add_argument('--case',choices=CASES,action='append')
    args=parser.parse_args()
    repo,out=args.repo.resolve(strict=True),args.out.resolve()
    need(not out.is_relative_to(repo) and not out.is_relative_to(Path(__file__).resolve().parents[1]),
         'external state required')
    out.mkdir(parents=True,exist_ok=False)
    selected=args.case or list(CASES)
    need(len(set(selected))==len(selected) and 0<=args.soak_minutes<=240,'invalid campaign')
    deps=args.deps.resolve(strict=True)
    start=time.monotonic()
    from run_checkpoint import snapshot
    frozen=snapshot()
    initial=git(repo,'status','--porcelain')
    need(not initial,'use a clean, dedicated Django checkout')
    need(not deps.is_relative_to(repo),'use separately installed dependencies')
    before=git(repo,'rev-parse','HEAD')
    binary=model_worker.fingerprint(args.codex)
    results,joins=[],[]
    def recheck():
        for iteration in range(args.rounds):
            members=[r for r in results if r['iteration']==iteration and r['case'] in ('36341','36290')]
            if len(members)==2:
                receipt=integrated(repo,deps,out,members)
                if len(joins)>=args.rounds:
                    need(receipt==joins[iteration],'repeated integration drift')
                joins.append(receipt)
                atomic(out/f'integration-{len(joins)}.json',receipt)
                print(time.strftime('%FT%T'),'integration',iteration,len(joins),flush=True)
    if args.soak_minutes:
        need({'36341','36290'}<=set(selected),'soak requires both same-base tasks')
    with locked(out):
        for iteration in range(args.rounds):
            for case in selected:
                folder=out/f'{iteration}-{case}'
                folder.mkdir()
                print(time.strftime('%FT%T'),folder.name,'start',flush=True)
                need(model_worker.fingerprint(args.codex)==binary and frozen==snapshot(),
                     'worker or engine changed during campaign')
                r=trial(repo,deps,folder,args.codex,case,iteration)
                results.append(r)
                print(time.strftime('%FT%T'),folder.name,r['path'],r['actions'],r['seconds'],flush=True)
        model_seconds=round(time.monotonic()-start,2)
        recheck()
        while time.monotonic()-start<args.soak_minutes*60:
            recheck()
        need(frozen==snapshot() and git(repo,'status','--porcelain')==initial
             and before==git(repo,'rev-parse','HEAD') and model_worker.fingerprint(args.codex)==binary,
             'source, worker or target drift')
        atomic(out/'results.json',dict(seconds=round(time.monotonic()-start,2),repair_seconds=model_seconds,
                                      source=frozen,binary=binary,checkout=before.decode().strip(),
                                      integrations=joins,results=results))


if __name__=='__main__':
    main()

