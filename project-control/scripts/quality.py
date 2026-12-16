"""Read-only quality and routing. No model calls, no silent policy changes."""
from meter import summarize,check
from collections import defaultdict
from statistics import median

def grade(key,answers):
    check(isinstance(key,dict) and key and set(key)==set(answers),'Answer ID mismatch')
    result={k:dict(correct=0,count=0,wrong=[]) for k in ('Critical','Ordinary','Unknown','Invalidated')}
    for q,r in key.items():
        check(r.get('source') and r['kind'] in result,'Question missing evidence or category')
        group=result[r['kind']]
        group['count']+=1
        if r['answer']==answers[q]:group['correct']+=1
        else:group['wrong'].append(q)
    for kind,row in result.items():
        row['accuracy']=row['correct']/row['count'] if row['count'] else None
        row['passed']=row['accuracy']>=(.95 if kind=='Ordinary' else 1) if row['count'] else None
    return result

def advise(s,mode):
    costs=summarize(s['usage'])
    samples=defaultdict(list)
    incomplete=0
    for r in s['rounds']:
        if r['mode']!=mode or r['plan'].get('oneCall'):continue
        attempts=[a for a in s['attempts'].values() if a['rev']==r['rev']]
        models=set(a.get('model') for a in attempts)
        if r['state']!='Accepted' or len(models)!=1 or 'Unknown' in models or any(a.get('sid') not in costs['parts'] for a in attempts):
            incomplete+=1
            continue
        cost=sum(costs['parts'][a['sid']]['total'] for a in attempts)
        samples[next(iter(models))].append((cost,len(attempts)-len(r['plan']['tasks'])))
    ranking=sorted([dict(model=k,n=len(x),medianTokens=median(y[0] for y in x),retries=sum(y[1] for y in x)) for k,x in samples.items()],key=lambda x:(x['retries']/x['n'],x['medianTokens']))
    return dict(mode=mode,excluded=incomplete,history=ranking,advisory='Comparable history is advisory, Do not change approved model automatically',eligible=[o['model'] for o in ranking if o['n']>=3])

def impact(s,files):
    if not s['rounds']:return {}
    tasks=s['rounds'][-1]['plan']['tasks']
    names={n.casefold() for n in files}
    hit={k for k,t in tasks.items() if any(p.casefold() in names for p in t['reads']+t['writes'])}
    while True:
        downstream={k for k,t in tasks.items() if hit.intersection(t['deps'])}
        if downstream<=hit:break
        hit|=downstream
    facts=[k for k,f in s['facts'].items() if any(p.casefold() in names for p in f['files'])]
    return dict(tasks=sorted(hit),modules=sorted({tasks[k]['module'] for k in hit}),facts=facts,scope='Explicit paths and dependencies this round, Check undeclared relationships manually')
