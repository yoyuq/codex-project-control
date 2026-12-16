"""Derive accepted architecture from versioned plans. Never execute project code."""
from core import check,ident,local,dump,sha,summarize
import json,re,posixpath
from collections import defaultdict

def catalog(s):
    modules={}
    links={}
    owners={}
    for r in s['rounds']:
        if not r.get('published') or r.get('rolledBack'):continue
        p=r['plan']
        for t in p['tasks'].values():
            m=t['module']
            d=modules.setdefault(m,{k:set() for k in ('reads','writes','tests','contracts','up')})
            for k in ('reads','writes','tests','contracts'):d[k].update(t.get(k,[]))
            d['up'].update(p['tasks'][k]['module'] for k in t['deps'])
            d['up'].discard(m)
            for f in t['writes']:owners[f.casefold()]=m
        links.update(p.get('links',{}))
    for key,v in links.items():
        for m in [v['provider'],*v['consumers']]:
            modules[m]['contracts'].add(key)
        for m in v['consumers']:modules[m]['up'].add(v['provider'])
    for m,d in modules.items():
        for f in d['reads']:
            other=owners.get(f.casefold())
            if other and other!=m:d['up'].add(other)
    return modules,links,owners

def closure(modules,start):
    found=set(start)
    while True:
        more={m for m,d in modules.items() if d['up'] & found}-found
        if not more:return sorted(found)
        found.update(more)

def impact(s,files):
    mods,links,_=catalog(s)
    keys={f.casefold() for f in files}
    direct={m for m,d in mods.items() if any(f.casefold() in keys for f in d['reads']|d['writes'])}
    affected=closure(mods,direct)
    return dict(direct=sorted(direct),affected=affected,
                contracts=sorted(k for k,v in links.items() if v['provider'] in affected),
                tests=sorted({f for m in affected for f in mods[m]['tests']}))

def contract_guard(s,p):
    mods,existing,owners=catalog(s)
    tasks=p['tasks']
    known=set(mods)|{t['module'] for t in tasks.values()}
    check(len(known)==len({m.casefold() for m in known}),'Module case collision')
    links=dict(existing)
    check(isinstance(p.get('links',{}),dict),'links Expected an object')
    for k,v in p.get('links',{}).items():
        ident(k)
        check(isinstance(v,dict) and set(v)=={'provider','consumers','rule','tests'},'Invalid contract fields')
        a,b=v['provider'],v['consumers']
        check(a in known and isinstance(b,list) and b and set(b)<=known-{a},'Invalid contract endpoints')
        check(isinstance(v['rule'],str) and 0<len(v['rule'].strip())<=240,'Missing or oversized contract rule')
        check(isinstance(v['tests'],list) and v['tests'] and all(isinstance(f,str) for f in v['tests']),'Missing contract tests')
        if k in existing and existing[k]!=v:
            check(p['risk'] in ('Breaking','Migration','High') and p.get('decision'),'Contract revision requires high-risk review, decision and rollback')
            check(a==existing[k]['provider'] and set(b)>=set(existing[k]['consumers']),'Do not silently remove contract endpoints')
        links[k]=v
    for f in ('decision','incident'):
        if f in p:check(isinstance(p[f],str) and 0<len(p[f].strip())<=500,'Provide a short sanitized record')
    for t in tasks.values():
        check(isinstance(t.get('contracts',[]),list) and all(ident(k) for k in t.get('contracts',[])),'Invalid contract ID')
    for t in tasks.values():
        for f in t['writes']:
            check(owners.setdefault(f.casefold(),t['module'])==t['module'],'File ownership conflict '+f)
    for k,v in links.items():
        participants={v['provider'],*v['consumers']}
        related=[(key,t) for key,t in tasks.items() if t['module'] in participants]
        updated=p.get('links',{}).get(k) and v!=existing.get(k)
        if updated:check(any(t['module']==v['provider'] for _,t in related),'Provider required for contract changes')
        if related:
            check(set(v['tests'])<={f for _,t in related for f in t['tests']},'Contract retest omitted '+k)
            for key,t in related:
                check(k in t.get('contracts',[]),'Missing contract '+k+' / '+key)
                if t['module']!=v['provider']:
                    for upstream,other in related:
                        if other['module']==v['provider']:
                            check(upstream in t['deps'],'Consumer must depend on provider '+upstream)
        for t in tasks.values():
            if k in t.get('contracts',[]):check(t['module'] in participants,'Unregistered contract participant')
    return {k:v['rule'] for k,v in links.items() if any(k in t.get('contracts',[]) for t in tasks.values())}

def trace(s,query=None):
    usage=summarize(s['usage'])['parts']
    attempts=defaultdict(list)
    for a in s['attempts'].values():attempts[a['rev'],a['task']].append(a)
    if s.get('repair'):
        x=s['repair']
        if not query or query in (x['ticket'],x['task'],x['sid']):
            yield dict(round='Unregistered',task=x['task'],module='Unregistered',refs=[],contracts=[],
                       ticket=x['ticket'],session=x['sid'],controller='Unknown',executorController='Unknown',
                       model=x['model'],planned='Unknown',tokens=usage.get(x['sid'],{}).get('total'),
                       writes=[],tests=[],status='External rework',acceptance=s.get('external_gate','Unverified'),
                       approval='',proof=None,human='')
    for r in reversed(s['rounds']):
        p=r['plan']
        for key,t in p['tasks'].items():
            for a in attempts[r['rev'],key] or [{}]:
                sid=a.get('sid','')
                record=dict(adoptedBy=a.get('adoptedBy'),version=r.get('versionId'),parent=r.get('parent'),rolledBack=r.get('rolledBack'),round='R'+str(r['rev']),task=key,module=t['module'],refs=t['refs'],
                    contracts=t.get('contracts',[]),ticket=a.get('ticket',''),session=sid,
                    controller=r.get('controller','Unknown'),executorController=a.get('controller','Unknown'),model=a.get('model','Unknown'),planned=t['model'],
                    costTicket=a.get('costTicket'),tokens=None if a.get('costTicket') else usage.get(sid,{}).get('total'),writes=t['writes'],tests=t['tests'],
                    status=a.get('state','Unclaimed'),acceptance=r['state'],approval=r.get('approval',''),
                    proof=r.get('proof',{}).get('exit'),human=r.get('human',''))
                if not query or query in [key,*t['reads'],*t['writes'],*t['refs'],*record['contracts'],record['round'],record['module'],record['ticket'],sid,record['controller']]:
                    yield record

def lookup(s,logs,query):
    events=defaultdict(list)
    for seq,at,op,data in logs:
        if seq>s['seq']:continue
        d=json.loads(data)
        events[d['rev'],d.get('ticket','')].append([seq,op])
    for row in trace(s,query):
        n=row['round']
        if n.startswith('R'):
            rev=int(n[1:])
            r=s['rounds'][rev-1]
            a=s['attempts'].get(row['ticket'],{})
            files=a.get('proof',{}).get('files',{})
            row['changes']={f:dict(before=a.get('base',{}).get(f),after=files[f]) for f in row['writes'] if f in files}
            row['planHash']=r['hash']
            row['events']=sorted(events[rev,'']+(events[rev,row['ticket']] if row['ticket'] else []))
        yield row

def hints(root,mods):
    """Unconfirmed import edges from registered JS/TS files only."""
    owners={f:m for m,d in mods.items() for f in d['writes']}
    routes=defaultdict(set)
    for f,m in owners.items():
        try:
            path=local(root,f)
            if not path.is_file():
                yield [m,f,'—','Workspace missing or not merged']
                continue
            if path.suffix not in ('.js','.mjs','.ts','.jsx','.tsx','.cjs','.html'):continue
            if path.stat().st_size>262144:
                yield [m,f,'—','File too large, Not scanned']
                continue
            text=path.read_text(encoding='utf8')
            for route in set(re.findall(r'/api/[A-Za-z0-9_/-]+',text)):
                routes[route].add((m,f))
            for rel in set(re.findall(r'''(?:from\s+|import\s*\(?\s*|require\(\s*)["'](\.[^"'\n]+)["']''',text)):
                dest=posixpath.normpath(posixpath.join(posixpath.dirname(f),rel))
                target=owners.get(dest)
                if target!=m and target not in mods[m]['up']:
                    yield [m,f,target or dest,'Static reference needs review']
        except (OSError,ValueError):
            yield [m,f,'—','Cannot read']


    for route,pairs in routes.items():
        for m,f in pairs:
            for target,_ in pairs:
                if target!=m and target not in mods[m]['up'] and m not in mods[target]['up'] and m<target:
                    yield [m,f,target,'Shared path '+route+', Direction unverified']

def suggest(root,s,files):
    mods,_,_=catalog(s)
    hits=set(impact(s,files)['affected'])
    return sorted(line for line in hints(root,mods) if hits.intersection([line[0],line[2]]) or line[2] in files)

def export(s,root,tables,write,render):
    mods,links,_=catalog(s)
    from knowledge import states
    life=states(s)
    tables['Lifecycle']=[['Module','Status']]+[[m,v] for m,v in sorted(life.items())]
    write('architecture/LIFECYCLE.md',render(tables['Lifecycle']))
    arch=tables['Architecture'][:1]
    rows=list(trace(s))
    join=lambda items:','.join(sorted(items)) or '—'
    chain=[['Round','Requirement','Module','Task','Assignment','sessions','Model','Workers','Acceptance','Writes','Tests']]
    for x in rows:
        chain.append([x['round'],join(x['refs']),x['module'],x['task'],x['ticket'],x['session'],
                      x['model'],x['status'],x['acceptance'],join(x['writes']),join(x['tests'])])
    tables['Traceability']=chain
    tables['Contracts']=[['ID','Provider','Consumer','Rule','Required test']]+[
        [k,v['provider'],join(v['consumers']),v['rule'],join(v['tests'])] for k,v in links.items()]
    tables['Unverified']=[['Module','Files','Reference','Status'],*sorted(hints(root,mods))]
    write('TRACE.md',render(chain))

    req=[['Round','Status','ID','Content','Required','Task']]
    decisions=[['Round','Status','Goal','Decision rationale','Rollback','Planned lead']]
    diag=[['Round','Assignment','Status','Description']]
    for r in s['rounds']:
        n='R'+str(r['rev'])
        p=r['plan']
        for k,v in p['requirements'].items():
            req.append([n,r['state'],k,v,'Yes' if k in p['hard'] else '',join(t for t,d in p['tasks'].items() if k in d['refs'])])
        decisions.append([n,r['state'],p['goal'],p.get('decision','Unregistered'),p.get('rollback','—'),r.get('controller','Unknown')])
        if p.get('incident'):diag.append([n,'—','Register',p['incident']])
        for k,t in p['tasks'].items():
            write('tasks/'+n+'/'+k+'.md',t['result']+'\n\n'+dump(t))
    for a in s['attempts'].values():
        if a['state'] not in ('Running','Verification passed','Awaiting verification'):
            diag.append(['R'+str(a['rev']),a['ticket'],a['state'],a.get('feedback','Unknown')])
    write('diagnostics/INDEX.md',render(diag))
    write('requirements/INDEX.md',render(req))
    write('requirements/PREFERENCES.md',dump(s['prefs']))
    write('architecture/DECISIONS.md',render(decisions))
    write('architecture/CONTRACTS.md',render(tables['Contracts']))
    write('architecture/REVIEW.md',render(tables['Unverified']))
    write('RISKS.md',render(tables['Risk'])+'\n\n'+render(diag))
    edges=[['Provider','Downstream','Relationship']]
    for m,d in sorted(mods.items()):
        if life.get(m)!='archived':arch.append([m,*[join(d[k]) for k in ('reads','writes','contracts','up')]])
        for up in sorted(d['up']):
            edges.append([up,m,join(k for k,v in links.items() if v['provider']==up and m in v['consumers'])])
        base='modules/'+m+'/'
        tasks=[chain[0]]+[row for row in chain[1:] if row[2]==m]
        rules=[tables['Contracts'][0]]+[row for row in tables['Contracts'][1:] if row[0] in d['contracts']]
        write(base+'README.md','## '+m+' · Cumulative merged scope\n\n'+life[m]+'\n\n'+render([arch[0],[m,*[join(d[k]) for k in ('reads','writes','contracts','up')]]])+
              '\n\n Impact '+join(set(closure(mods,[m]))-{m})+'\n\n'+render(rules)+'\n\n## Round history and current work\n\n'+render(tasks))
        write(base+'TESTS.md',join(d['tests']))
    tables['Architecture']=arch
    tables['Dependencies']=edges
    write('architecture/DEPENDENCIES.md',render(edges))
    write('architecture/DATAFLOW.md','Registered contract providers and consumers. Check rules to determine actual data flow. \n\n'+render(tables['Contracts']))
    for who in {a['sid'] for a in s.get('controllers',[])}|{s['controller'],*(a.get('controller') for a in s['attempts'].values()),*(r.get('controller') for r in s['rounds'])}-{None}:
        write('sessions/controller-'+sha(who.encode())[:16]+'/work.md','Lead '+who+'\n\n Record usage '+str(summarize(s['usage'])['parts'].get(who,{}).get('total','Unknown'))+'\n\n'+render([decisions[0]]+[line for line in decisions[1:] if line[-1]==who])+'\n\n'+render([chain[0]]+[line for line,x in zip(chain[1:],rows) if x['executorController']==who]))
