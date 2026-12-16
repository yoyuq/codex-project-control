"""Separate unconfirmed observations, signed plan selections, and actual usage."""
from core import check,ident,dump,sha,summarize
from collections import defaultdict

def observe(c,key,module,text,source):
    check(0<len(text.strip())<=160 and 0<len(source.strip())<=100,'Register short sanitized preferences and source IDs only')
    ident(key)
    if module!='*':ident(module)
    with c.tx('Record preference signal') as s:
        rows=s.setdefault('signals',[])
        check(not any(x['key']==key and x['source']==source for x in rows),'Do not learn twice from same feedback')
        rows.append(dict(key=key,module=module,text=text,source=source,seq=s['seq']+1))
        s['_detail']=dict(key=key,module=module)

def candidates(s):
    groups=defaultdict(lambda:defaultdict(list))
    for x in s.get('signals',[]):
        if x['seq']>s.get('revoked',{}).get(x['key'],0):
            groups[x['key'],x['module']][x['text']].append(x['source'])
    return [dict(key=k,module=m,text=t,refs=sorted(set(refs)),id=sha(dump([k,m,t,refs]).encode())[:24],
                 status='Conflict' if len(v)>1 else 'Awaiting confirmation' if len(set(refs))>=2 else 'Insufficient samples')
        for (k,m),v in groups.items() for t,refs in v.items()]

def select(s,p):
    """Active local choices are reconstructed only from integrated rounds."""
    chosen={}
    for r in s['rounds']:
        if r.get('published') and not r.get('rolledBack'):
            for key,v in r['plan'].get('learned',{}).items():
                if v['at']>s.get('revoked',{}).get(key,0):chosen[key]=v
    available={x['id']:x for x in candidates(s)}
    seen=set()
    for key in p.get('useSignals',[]):
        v=available.get(key)
        check(v and v['status']=='Awaiting confirmation' and v['key'] not in seen,'Preference conflict, Duplicate or insufficient evidence')
        seen.add(v['key'])
        chosen[v['key']]=dict(v,at=s['seq']+1)
    for key in seen:
        check(key not in s['prefs'] or s['prefs'][key]['text']==chosen[key]['text'],'Explicit preference conflict, Revoke previous value')
    eligible=__import__('experience').filtered(s,chosen)
    check(seen<=eligible.keys(),'Negative feedback on this preference, Realignment needed')
    return eligible

def scoped(p,t):
    out=list(p['preferences'])
    active={k:v['text'] for k,v in p.get('learned',{}).items() if v['module'] in ('*',t['module'])}
    for k,v in p.get('profile',{}).items():
        check(isinstance(v,dict),'Invalid personal preference')
        ident(k)
        check(isinstance(v,dict) and set(v)=={'module','text','source'} and isinstance(v['text'],str) and 0<len(v['text'])<=160 and v['source'],'Personal preferences need a source and scope')
        if v['module'] in ('*',t['module']):active.setdefault(k,v['text'])
    return list(dict.fromkeys(out+list(active.values())))

def audit(rows):
    seen=set()
    totals=defaultdict(int)
    for x in rows:
        check(x['sid'] and x['sid'] not in seen,'Duplicate session')
        seen.add(x['sid'])
        check(all(type(x[k])==int and x[k]>=0 for k in ('input','cached','output','total')),'Missing or invalid usage')
        check(x['cached']<=x['input'] and x['input']+x['output']==x['total'],'Usage mismatch')
        check(x['category'] in ('Management','Engineering','Review'),'Unknown category')
        for k in ('input','output','cached','total'):totals[k]+=x[k]
        totals[x['category']]+=x['total']
    check(seen,'Missing session')
    return dict(totals,sessions=len(seen),uncached=totals['input']-totals['cached'],
                managementPercent=round(totals['Management']*100/totals['total'],2) if totals['total'] else None)

def lessons(s):
    u=summarize(s['usage'])
    groups=defaultdict(lambda:dict(attempts=0,failures=0,known=0,missing=0))
    for x in s['attempts'].values():
        t=s['rounds'][x['rev']-1]['plan']['tasks'][x['task']]
        d=groups[t['module']+'/'+x['model']]
        d['attempts']+=1
        d['failures']+=int(x['state'] in ('Failure','Blocked'))
        part=u['parts'].get(x.get('sid'))
        if not part or x.get('unknown'):d['missing']+=1
        else:d['known']+=part['total']
    return [{'group':k,**v,'advice':'Fix accounting first' if v['missing'] else 'Review breakdown and contracts' if v['failures']>=2 else 'Keep collecting'} for k,v in sorted(groups.items())]

