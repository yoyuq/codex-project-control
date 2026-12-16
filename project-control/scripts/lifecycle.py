"""Local dispatch and bounded continuity. Never infer credentials or resume an arbitrary thread."""
from core import check,stamp,local,dump,sha
import lean
def session(c,s,t):
    group=sha(dump([s['project'],t['module']]).encode())[:16]
    fresh={'id':group,'mode':'isolated','calls':1}
    if t.get('localEdits'):return dict(fresh,mode='local',calls=0)
    if t.get('separate') or t.get('critical') or t.get('role')=='visual':return fresh
    for r in reversed(s['rounds']):
        if not r.get('published') or r.get('rolledBack'):continue
        if r['plan'].get('mission')!=s.get('mission') or r['rev']+4<s['rev']:break
        for k,old in r['plan']['tasks'].items():
            if old['module']!=t['module']:continue
            common=sorted(set(old['writes']) & set(t['writes']+t['reads']))
            if not common:continue
            if not all(r['published'].get(f) and r['published'][f]==s['head'].get(f) for f in common):return fresh
            if stamp(c.root,common)!={f:s['head'][f] for f in common}:return fresh
            return dict(fresh,mode='handoff',rev=r['rev'],version=r['versionId'],task=k,files=common)
    return fresh

def bind(c,s,p):
    for t in p['tasks'].values():
        if 'localEdits' in t:
            check(p['risk']=='Ordinary' and not p.get('oneCall') and not t.get('critical') and not t['deps'] and not t.get('rewrite') and not t.get('role')=='visual','Scripts limited to independent ordinary edits')
            check(t.get('outputMode')=='patch' and t['model']=='local' and not t.get('excerpts') and not t.get('routing'),'Only listed local patches accepted')
            check(len(t['writes'])==1 and set(t['localEdits'])==set(t['writes']),'Invalid edit scope')
            for f,edits in t['localEdits'].items():
                check(len(edits)<=8 and len(dump(edits))<=1200,'Split local edits')
                text=local(c.root,f).read_bytes().decode('utf8')
                check(lean.apply_edits(text,edits)!=text,'No actual changes')
        else:check(t['model']!='local','Local action missing patch')
    return {k:session(c,s,t) for k,t in p['tasks'].items()}

def execute(c,key,h,epoch):
    s=c.read()
    r=s['rounds'][-1]
    c.guard(s,r)
    t=r['plan']['tasks'][key]
    check(t['model']=='local' and r['plan']['sessions'][key]['mode']=='local','Local execution not authorized')
    tid,d,card=c.claim(key,h,epoch)
    try:
        lean.materialize(r['plan'],[(tid,d,card)],t['localEdits'])
    except (OSError,ValueError,KeyError,TypeError) as exc:
        c.returned(tid,'local-'+tid,None,'local','FAILED',str(exc),local_only=True)
        raise
    with c.tx('Local receipt') as state:
        c._returned(state,tid,'local-'+tid,None,'local','ACCEPT','Deterministic patch',True)
        state['attempts'][tid].update(deterministic=True,receipt=dict(executor='local',modelCalls=0,patchHash=sha(dump(t['localEdits']).encode())))
    return tid

