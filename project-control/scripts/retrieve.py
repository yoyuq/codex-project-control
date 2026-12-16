"""On-demand scope, never glob unrelated files into prompts."""
from core import check,dump,sha,local,stamp
import lean,knowledge,ledger
def scope(c,files):
    check(files and len(files)<=25,'Specify target file')
    s=c.status()
    inv=knowledge.inventory(c,s)
    edges=inv['edges']
    selected=set(files)
    direct={v for k,v in edges if k in selected}
    dependents={k for k,v in edges if v in selected}
    relevant=selected|direct
    facts={k:f['text'] for k,f in s['facts'].items() if f.get('state')=='Verified' and set(f['files'])&relevant}
    history=[]
    for r in reversed(s['rounds']):
        if not r.get('published') or r.get('rolledBack'):continue
        for k,t in r['plan']['tasks'].items():
            if set(t['writes']) & relevant and len(history)<5:
                history.append([r['rev'],k,t['module'],r['versionId'][:12]])
    return dict(version=s['versionId'],base=stamp(c.root,selected),reads=sorted(direct)[:25],dependents=sorted(dependents)[:25],
        facts=list(facts)[:10],recent=history,partial=bool(inv['skipped'] or inv['truncated'] or len(direct)>25 or len(dependents)>25 or len(facts)>10))
def compact(root,p):
    import copy
    p=copy.deepcopy(p)
    for t in p['tasks'].values():
        anchors=t.pop('anchors',None)
        if anchors is None:continue
        check(anchors and not t.get('excerpts') and t.get('outputMode')=='patch' and p['risk']=='Ordinary' and not t.get('critical') and t.get('role')!='visual' and not p.get('oneCall') and not t['deps'],'Excerpt forbidden or ambiguous')
        check(set(anchors)<=set(t['reads']+t['writes']),'Outside authorized context')
        t['excerpts']={}
        for f,terms in anchors.items():
            text=local(root,f).read_bytes().decode('utf8')
            lines=text.splitlines(True)
            check(isinstance(terms,list) and 1<=len(terms)<=8,'Missing unique anchor')
            spans=[]
            for term in terms:
                check(isinstance(term,str) and term.strip() and len(term)<=150 and len(term.splitlines())==1 and text.count(term)==1,'Ambiguous anchor, Clarify scope')
                i=next(j for j,line in enumerate(lines,1) if term in line)
                spans.append((max(1,i-3),min(len(lines),i+3)))
            merged=[]
            for a,b in sorted(spans):
                if merged and a<=merged[-1][1]+1:merged[-1][1]=max(b,merged[-1][1])
                else:merged.append([a,b])
            spec=dict(sha256=sha(text.encode()),lines=merged)
            lean.excerpt(text,spec)
            t['excerpts'][f]=spec
    return p

def preview(root,p):
    counts={}
    for k,t in p['tasks'].items():
        orig=sent=0
        for f in set(t['reads']+t['writes']):
            path=local(root,f)
            if not path.is_file():continue
            text=path.read_bytes().decode('utf8')
            orig+=len(dump(text))
            if f in t.get('rewrite',[]) or t['model']=='local':continue
            spec=t.get('excerpts',{}).get(f)
            sent+=len(dump(lean.excerpt(text,spec) if spec else text))
        counts[k]=dict(originalSourceChars=orig,proposedSourceChars=sent,files=len(t['reads']+t['writes']))
    return counts

