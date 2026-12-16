"""Fixed test adapters and read-only Git identity. No user shell commands."""
from core import Path,check,sha,dump,stamp,scan,local,now
import os,sys,json,re,tempfile,subprocess,shutil
LIB=Path(__file__).resolve().parents[1]/'references/dev-workflow-2.17.3'
GUIDES=json.loads((LIB/'index.json').read_text('utf8'))
def guide(key):
    check(key in GUIDES,'Unknown engineering guide')
    x=GUIDES[key]
    raw=(LIB/x['path']).read_bytes()
    check(sha(raw)==x['sha'],'Guide has changed')
    return raw.decode('utf-8-sig')

def bind(t):
    out=[]
    for item in t.get('guides',[]):
        check(isinstance(item,dict) and set(item)=={'name','first','last'},'Specify a guide and line range')
        name=item['name']
        lines=guide(name).splitlines()
        a,b=item['first'],item['last']
        check(type(a)==type(b)==int and 1<=a<=b<=len(lines),'Invalid guide range')
        out.append(dict(name=name,text='\n'.join(lines[a-1:b])))
    check(len(out)<=2 and len(dump(out))<=1000,'Narrow the guide range')
    return out

def git_state(root):
    def git(*args):
        r=subprocess.run(['git','--no-optional-locks','-c','core.fsmonitor=false',*args],cwd=root,capture_output=True,timeout=12)
        check(r.returncode==0,'Requires a committed local Git baseline')
        return r.stdout.strip().decode('utf8')
    return dict(commit=git('rev-parse','--verify','HEAD'),branch=git('rev-parse','--abbrev-ref','HEAD'))

def language(n):
    if n.endswith(('.test.js','.test.mjs','.test.cjs')):return 'node'
    if re.fullmatch(r'test_\w+\.py',Path(n).name):return 'python'
    if re.fullmatch('[A-Za-z][A-Za-z0-9_]*Test.java',n) and n.endswith('Test.java'):return 'java'
    if n.endswith('.test.cpp'):return 'cpp'
    raise ValueError('No test adapter '+n)

def ready(files):
    for f in files:
        for tool in {'node':['node'],'python':[],'java':['javac','java'],'cpp':['g++']}[language(f)]:
            check(shutil.which(tool),'Tool missing, Not assigned '+tool)

def validate_tests(p,t):
    check(set(t['tests'])<=set(t['reads']),'Tests must be read-only')
    for f in t['tests']:
        if language(f)!='node':
            check(p.get('trustedNativeTests') is True,'Local tests require explicit approval trustedNativeTests')
            check(not p.get('trustedGate'),'Review the candidate before local tests, Automatic execution prohibited cycle')

def run(root,tests,node):
    groups={}
    for f in tests:groups.setdefault(language(f),[]).append(f)
    if list(groups)==['node']:return node(root,tests)
    before=scan(root)
    proofs=[]
    if 'node' in groups:proofs.append(node(root,groups.pop('node')))
    env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','TEMP','TMP','COMSPEC','PATHEXT','WINDIR')}
    def invoke(cmd,mode):
        r=subprocess.run(cmd,cwd=root,capture_output=True,timeout=60,env=env)
        data=r.stdout+r.stderr
        check(r.returncode==0 and scan(root)==before,'Tests failed or inputs changed '+sha(data)[:16])
        n=1
        if mode=='python':
            m=re.search(rb'Ran ([1-9]\d*) tests? in ',r.stderr)
            check(m and r.stderr.strip().endswith(b'OK'),'No valid cases or some tests skipped')
            n=int(m[1])
        if mode in ('cpp','java'):check(b'PASS' in r.stdout.splitlines(),'Test entry must print a separate PASS line')
        proofs.append(dict(adapter=mode,outputHash=sha(data),tests=0 if mode=='build' else n))
    with tempfile.TemporaryDirectory() as tmp:
        for mode,files in groups.items():
            for f in files:
                if mode=='python':
                    invoke([sys.executable,'-I','-B','-c',"import sys,unittest;sys.path.insert(0,'.');unittest.main(module=None)",f],mode)
                elif mode=='java':
                    invoke(['javac','-proc:none','-encoding','UTF-8','-d',tmp,'./'+f],'build')
                    invoke(['java','-ea','-cp',tmp,Path(f).stem],mode)
                elif mode=='cpp':
                    exe=str(Path(tmp)/'test.exe')
                    invoke(['g++','-std=c++17','./'+f,'-o',exe],'build')
                    invoke([exe],mode)
    return dict(files=before,at=now(),exit=0,tests=sum(x['tests'] for x in proofs),adapters=proofs,outputHash=sha(dump(proofs).encode()))

def patch(c):
    """Build a Git patch from the tested candidate without touching the live index."""
    s=c.status()
    r=s['rounds'][-1]
    check(r['state']=='Accepted' and not r.get('published'),'Pending candidate required')
    c.check_binding(s,r)
    check(scan(Path(r['candidate']))==r['proof']['files'],'Candidate changed')
    with tempfile.TemporaryDirectory() as d:
        root=Path(d)
        env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','TEMP','TMP','COMSPEC','PATHEXT')}
        env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull)
        def git(*args):
            return subprocess.run(['git','-c','core.autocrlf=false',*args],env=env,cwd=root,capture_output=True,timeout=20,check=True).stdout
        git('init','-q')
        files={f for t in r['plan']['tasks'].values() for f in t['writes']}
        for src in (c.root,Path(r['candidate'])):
            for f in files:
                q=local(root,f)
                if local(src,f).exists():
                    q.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(local(src,f),q)
            check(stamp(root,files)=={f:(r['base'] if src==c.root else r['proof']['files'])[f] for f in files},'File snapshot changed')
            if src==c.root:git('add','-f','--','.')
            else:git('add','-N','-f','--','.')
        data=git('diff','--binary','--no-ext-diff','--no-textconv')
        check(data,'No changes')
    dst=c.home/(r['hash']+'.patch')
    with dst.open('xb') as fd:fd.write(data)
    return str(dst)

