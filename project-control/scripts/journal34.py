"""Versioned worker communication. Only the core owns acceptance and usage."""
import re,json
from core import check,dump,sha,summarize,atomic,authority
SCHEMA='work/1'
def clean(text):
    if not isinstance(text,str) or len(text)>280 or re.search(r'(?i)bearer|token|secret|password|api.?key|sk-|secret key|\u5bc6\u94a5|\u5bc6\u7801|[\w.+-]+@[\w.-]+|https?://|\d{11}|[a-z0-9_+/=-]{32,}|\x60\x60\x60|[\x00-\x1f]',text):return ''
    return text.strip()
def notes(answer):
    if not isinstance(answer,dict):return {}
    raw=answer.get('notes')
    if type(raw)==dict:return {k:clean(v)[:120] for k,v in raw.items() if type(k)==str and len(k)<=80}
    return {'':clean(answer.get('reason'))[:120]}
def reason(value,task,shared):
    if isinstance(value,dict):value=value.get(task) or (not shared and value.get(''))
    return clean(value) or ''
def progress(c,ticket,epoch,phase,text):
    note=clean(text)
    check(phase in ('Analysis','Implementation','Self-check','Help requested') and 0<len(note)<=120 and not re.search(r'[<>|]',note),'Short progress messages only')
    with c.tx('Task progress') as s:
        authority.access(s,c.token,epoch)
        a=s['attempts'][ticket]
        r=s['rounds'][-1]
        c.guard(s,r)
        check(a['rev']==r['rev'] and a['epoch']==epoch and a['state']=='Running','Stale or reported task')
        seen=a.setdefault('updates',[])
        check(len(seen)<4 and phase not in [x['phase'] for x in seen],'Record phase changes only')
        check(not seen or phase=='Help requested' or phase in ('Implementation','Self-check') and seen[-1]['phase']=='Analysis' or phase=='Self-check' and seen[-1]['phase']=='Implementation','Phase regression')
        row=dict(seq=s['seq']+1,phase=phase,note=note)
        seen.append(row)
        if phase=='Help requested':r['state']='Pause requested'
        s['_detail']=dict(ticket=ticket,phase=phase)
    return row
def records(s):
    usage=summarize(s['usage'])['parts']
    for a in sorted(s['attempts'].values(),key=lambda x:x['seq']):
        r=s['rounds'][a['rev']-1];p=r['plan'];k=a['task'];t=p['tasks'][k]
        proof=a.get('proof') or {}
        files=proof.get('files',{})
        changed=sorted(f for f in t['writes'] if f in files and files[f]!=a['base'].get(f))
        ident=dict(schema=SCHEMA,project=s['project'],round=a['rev'],epoch=a['epoch'],plan=r['hash'],ticket=a['ticket'],task=k,module=t['module'])
        sid=a.get('sid')
        update=a.get('updates',[])
        note=clean(a.get('workerNote',a.get('reason')))[:120]
        if t['model']=='local' and proof:note='Apply exact replacements and verify '+', '.join(changed)[:48]+' · '+clean(t['result'])[:50]
        receipt=dict(model=a['model'],sid=sid,feedback=a.get('feedback'),note=note,changed=changed,
            testHash=proof.get('outputHash'),sharedWith=a.get('costTicket'),tokens=None if a.get('costTicket') or a.get('unknown') else usage.get(sid,{}).get('total'),ended=a.get('ended'))
        yield dict(**ident,request=dict(card=a['card'],planned=t['model'],deps=t['deps'],budget=p['budget']),
            progress=dict(started=a['started'],updates=update,state=a['state'],roundState=r['state'],merged=bool(r.get('published') and not r.get('rolledBack') and proof and a['state']=='Verification passed')),
            receipt=receipt)
def export(s,root):
    rows=list(records(s));modules={};journal={}
    lines=[['Round','Module','Task','Status','Worker','Work note (Self-report for reference only)']]
    for x in rows:
        m=x['module'];p=x['progress'];r=x['receipt'];k=x['ticket']
        line=[x['round'],m,x['task'],p['state'],r['model'],r['note'] or (p['updates'][-1]['note'] if p['updates'] else '—')]
        if x['round']==s['rev']:lines.append(line)
        journal.setdefault(x['round'],[]).append(x)
        mod=modules.setdefault(m,dict(active=[],history=[],lastMerged=None))
        mod['history'].append(dict(ticket=k,round=x['round'],model=r['model'],sid=r['sid'],state=p['state']))
        if p['merged']:mod['lastMerged']=k
        if x['round']==s['rev'] and p['state']=='Running' and p['roundState']=='Approved':mod['active'].append(k)
    for rev,batch in journal.items():atomic(root/'work'/('R%d.json'%rev),dump(batch))
    atomic(root/'work'/'modules.json',dump(dict(schema=SCHEMA,project=s['project'],seq=s['seq'],modules=modules)))
    return lines

