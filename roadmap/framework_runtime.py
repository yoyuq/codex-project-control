"""Trusted, pinned source/test bundles for framework-level scoped repairs."""
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from zipfile import ZipFile, ZipInfo

from . import windows_guard
from .implementation_handoff import prodpath
from .organize import safe
from .requirement_intake import local_git_executable
from .task import need, rawsha, strict_pairs
from .windows_paths import no_aliases, portable_name

LOADER = r"""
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
"""

UNITTEST = LOADER + r"""
import contextlib
class Observations(unittest.TestResult):
    def startTest(self,test):
        names.append(test.id())
        super().startTest(test)
    def addSubTest(self,test,subtest,err):
        if err is not None:
            problems[test.id()]=err[0].__name__
        super().addSubTest(test,subtest,err)
    def addError(self,test,err):
        problems[test.id()]=err[0].__name__
        super().addError(test,err)
    def addFailure(self,test,err):
        problems[test.id()]=err[0].__name__
        super().addFailure(test,err)
names,problems=[],{}
with contextlib.redirect_stdout(sys.stderr):
    loader=unittest.TestLoader()
    suite=loader.loadTestsFromNames(labels)
    if loader.errors:
        raise RuntimeError(loader.errors)
    count=suite.countTestCases()
    result=Observations()
    suite.run(result)
    if (count!=len(names) or not count or result.skipped or result.unexpectedSuccesses or
        result.expectedFailures or result.wasSuccessful()!= (not problems) or
        not all(isinstance(sys.modules[k].__loader__,Source) for k in modules)):
        raise RuntimeError('incomplete framework test run')
print(json.dumps(dict(tests=names,problems=problems)))
"""


def git(repo, *args, index=None, data=None):
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1',GIT_NO_REPLACE_OBJECTS='1',
               GIT_TERMINAL_PROMPT='0')
    if index:
        env['GIT_INDEX_FILE']=str(index)
    return subprocess.check_output([local_git_executable(),'--no-optional-locks','-c','core.fsmonitor=false',
                                    '-C',repo,*args],env=env,input=data,timeout=120)


def project(repo, state, profile):
    pin=profile['base']
    need(re.fullmatch('[0-9a-f]{40}',pin) and git(repo,'rev-parse','HEAD').decode().strip()==pin,
         'checkout must match approved commit')
    need(set(profile)=={'base','roots','test_roots','overlays','labels','expected','count'},
         'unexpected framework profile')
    roots=profile['roots']
    tests=profile['test_roots']
    need(all(type(items) is list and items for items in (roots,tests,profile['labels'],profile['expected']))
         and all(safe(p) for p in roots+tests),'invalid source and test roots')
    need(all(re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',v) for v in profile['labels']),
         'invalid unittest labels')
    def under(p,dirs):
        return any(p.startswith(d+'/') for d in dirs)
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        index=Path(tmp)/'index'
        git(repo,'read-tree',pin,index=index)
        for path,revision in profile['overlays'].items():
            need(safe(path) and under(path,tests) and not prodpath(path) and path.endswith('.py')
                 and re.fullmatch('[0-9a-f]{40}',revision),'only pinned upstream tests can be overlaid')
            delta=git(repo,'diff','--no-ext-diff','--no-renames',revision+'^',revision,'--',path)
            git(repo,'apply','--cached','-',index=index,data=delta)
        changed=git(repo,'diff','--cached','--name-only',pin,index=index).decode().splitlines()
        need(sorted(changed)==sorted(profile['overlays']),'test overlay scope changed')
        entries=git(repo,'ls-files','-sz',index=index).split(b'\0')
    choices={}
    for line in entries:
        if not line:
            continue
        head,name=line.split(b'\t',1)
        p=name.decode('utf8')
        if not p.endswith('.py') or not under(p,roots+tests):
            continue
        mode,oid,stage=head.split()
        need(mode in (b'100644',b'100755') and stage==b'0' and portable_name(p)
             and all(re.fullmatch(r'[\w-]+',part) for part in p[:-3].split('/')),'nonportable Python path')
        choices[p]=oid
    need(0<len(choices)<=5000 and no_aliases(choices),'missing or ambiguous package')
    sizes=git(repo,'cat-file','--batch-check=%(objectsize)',data=b'\n'.join(choices.values())+b'\n')
    need(sum(map(int,sizes.splitlines()))<=32000000,'source archive budget exceeded')
    stream=io.BytesIO(git(repo,'cat-file','--batch',data=b'\n'.join(choices.values())+b'\n'))
    files={}
    for p,oid in choices.items():
        name,kind,size=stream.readline().split()
        need(name==oid and kind==b'blob','source identity changed')
        files[p]=stream.read(int(size))
        need(stream.read(1)==b'\n','truncated source archive')
    sources={p:v for p,v in files.items() if under(p,roots) and not under(p,tests) and prodpath(p) and safe(p)
             and all(s.isidentifier() for s in p[:-3].split('/'))}
    return files,sources


def check(root,files,profile):
    if os.name!='nt':
        raise ValueError('package execution requires the native Windows guard')
    labels=profile['labels']
    modules=[]
    for lab in labels:
        parts=lab.split('.')
        matches=['.'.join(parts[:n]) for n in range(1,len(parts)+1)
                 if '/'.join(parts[:n])+'.py' in files and any('/'.join(parts[:n]).startswith(d+'/')
                 for d in profile['test_roots'])]
        need(matches,'unresolved frozen test module')
        modules.append(matches[-1])
    script=('labels='+repr(labels)+'\nmodules='+repr(modules)+'\n'+UNITTEST).encode()
    buf=io.BytesIO()
    with ZipFile(buf,'w') as z:
        for path,data in sorted(files.items()):
            z.writestr(ZipInfo(path),data)
    archive=buf.getvalue()
    metrics={}
    rc,out,err,why=windows_guard.guarded_oracle('oracle.python',root,{'framework.zip':archive},
                                               script,metrics=metrics)
    need(not why and not rc,'isolated framework failure '+str((rc,why,metrics,rawsha(err))))
    result=json.loads(out,object_pairs_hook=strict_pairs)
    need(type(result) is dict and set(result)=={'tests','problems'} and type(result['tests']) is list
         and type(result['problems']) is dict and all(isinstance(k,str) for k in result['tests'])
         and all(isinstance(v,str) and v.isidentifier() for v in result['problems'].values()),
         'invalid framework observations')
    ids=result['tests']
    need(len(ids)==len(set(ids))==profile['count']>0 and set(result['problems'])<=set(ids)
         and all(any(i.startswith(label+'.') or i==label for i in ids) for label in labels),
         'changed test coverage')
    return dict(tests=sorted(ids),problems=result['problems'],metrics=metrics,archive=rawsha(archive),
                oracle=rawsha(script))
