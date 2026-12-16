"""Read-only source facts and reversible module lifecycle."""
import ast,os,re,posixpath
from core import check,ident,local,stamp
import ledger

def states(s):
    out={}
    for r in s['rounds']:
        if not r.get('published') or r.get('rolledBack'):continue
        p=r['plan']
        for t in p['tasks'].values():out.setdefault(t['module'],'active')
        out.update(p.get('lifecycle',{}))
    return out

def validate(s,p):
    life=states(s)
    changes=p.get('lifecycle',{})
    check(isinstance(changes,dict),'Lifecycle must be a mapping')
    known=set(life)|{t['module'] for t in p['tasks'].values()}
    for m,status in changes.items():
        check(m in known and status in ('active','stable','deprecated','archived'),'Unknown module or status')
    if changes:check(p.get('decision'),'Explain module status changes')
    life.update(changes)
    for t in p['tasks'].values():
        check(life.get(t['module'])!='archived','Reactivate archived module first')
    mods,links,owners=ledger.catalog(s)
    for m,status in life.items():
        if status!='archived':continue
        check(not any(m in d['up'] and life.get(k)!='archived' for k,d in mods.items()),'Active downstream modules remain')
        check(not any(m in [v['provider'],*v['consumers']] for v in {**links,**p.get('links',{})}.values()),'Resolve interface contracts first')
        check(not any(owners.get(f.casefold())==m for t in p['tasks'].values() for f in t['reads']),'Archived module still referenced')

def inventory(c,s,limit=1500):
    mods,links,owners=ledger.catalog(s)
    status=states(s)
    repo=set()
    skipped=[]
    truncated=False
    for path,dirs,files in os.walk(c.root):
        dirs[:]=sorted(d for d in dirs if d not in ('build','dist','vendor','node_modules','target','__pycache__') and not d.startswith('.') and not os.path.isjunction(os.path.join(path,d)) and not os.path.islink(os.path.join(path,d)))
        for f in sorted(files):
            if f.startswith('.') or not f.endswith(('.mjs','.cjs','.tsx','.ts','.js','.jsx','.html','.py','.cpp','.hpp','.java','.cs','.css')):continue
            rel=os.path.relpath(os.path.join(path,f),c.root).replace('\\','/')
            if len(repo)>=limit:truncated=True;break
            try:local(c.root,rel)
            except ValueError:skipped.append(rel);continue
            repo.add(rel)
        if truncated:break
    refs=set()
    for f in sorted(repo):
        try:
            p=local(c.root,f)
            if p.stat().st_size>262144:skipped.append(f);continue
            text=p.read_text('utf8')
            if p.suffix=='.py':
                for x in ast.walk(ast.parse(text)):
                    names=[i.name for i in x.names] if isinstance(x,ast.Import) else [x.module] if isinstance(x,ast.ImportFrom) and x.module else []
                    for name in names:
                        dst=name.replace('.','/')+'.py'
                        for candidate in (dst,posixpath.join(posixpath.dirname(f),dst)):
                            if candidate in repo:refs.add((f,candidate))
            else:
                for name in re.findall(r'''(?:from\s+|import\s*\(?\s*|require\(\s*|#include\s*|src=)["']([^"'\n]+)["']''',text):
                    dst=posixpath.normpath(posixpath.join(posixpath.dirname(f),name))
                    for ext in ('','.ts','.tsx','.js','.jsx','.mjs','.cjs','/index.ts','/index.js'):
                        if dst+ext in repo:refs.add((f,dst+ext));break
        except (OSError,ValueError,SyntaxError,RecursionError):skipped.append(f)
    drift=[f for f,h in s['head'].items() if stamp(c.root,[f])[f]!=h]
    suspects=[]
    for f,d in sorted(refs):
        src,dep=owners.get(f.casefold()),owners.get(d.casefold())
        if not src or not dep or src!=dep and dep not in mods[src]['up']:suspects.append([f,d])
    return dict(version=s['versionId'],states=status,drift=drift,scanned=len(repo),truncated=truncated,
        skipped=skipped,unowned=sorted(f for f in repo if f.casefold() not in owners),edges=sorted(refs),review=suspects,
        facts={k:v.get('state') for k,v in s['facts'].items()},declared={m:sorted(v['up']) for m,v in mods.items()})

def review(s,p):
    validate(s,p)
    writes=[f for t in p['tasks'].values() for f in t['writes']]
    impact=ledger.impact(s,writes)
    missing=set(impact['tests'])-{f for t in p['tasks'].values() for f in t['tests']}
    flags=[]
    if missing:flags.append('Historical tests missing')
    if p['risk']!='Ordinary':flags.append('High risk')
    if len({t['module'] for t in p['tasks'].values()})>=3:flags.append('Multiple modules')
    if any(t.get('rewrite') for t in p['tasks'].values()):flags.append('Full replacement')
    return dict(review=flags,affected=impact['affected'],suggestedTests=sorted(missing),
                uncovered=sorted(set(p['requirements'])-{i for t in p['tasks'].values() for i in t['refs']}))

