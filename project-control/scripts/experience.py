"""Only feedback attributed to a specific version can affect signed preference reuse."""
from core import check,dump,sha
import learning

def rate(c,body):
    with c.tx('Preference follow-up') as s:
        check(set(body)=={'version','key','outcome','source'} and body['outcome'] in ('positive','negative','neutral'),'Invalid follow-up fields')
        check(isinstance(body['source'],str) and 0<len(body['source'].strip())<=100,'Unique feedback ID required')
        r=next((r for r in s['rounds'] if r.get('versionId')==body['version'] and r.get('published') and not r.get('rolledBack')),None)
        check(r,'Valid merge version missing')
        signal=r['plan'].get('learned',{}).get(body['key'])
        check(signal and any(signal['module'] in ('*',t['module']) for t in r['plan']['tasks'].values()),'Preference not used in this version')
        rows=s.setdefault('ratings',[])
        check(not any(x['source']==body['source'] and x['key']==body['key'] for x in rows),'Duplicate follow-up prohibited')
        item=dict(body,signal=signal['id'],rev=r['rev'],seq=s['seq']+1)
        rows.append(item)
        s['_detail']=dict(feedback=item)
        return item

def review(s):
    valid={r['versionId'] for r in s['rounds'] if r.get('versionId') and r.get('published') and not r.get('rolledBack')}
    result={}
    for item in s.get('ratings',[]):
        if item['version'] not in valid or item['seq']<=s.get('revoked',{}).get(item['key'],0):continue
        row=result.setdefault(item['signal'],dict(key=item['key'],positive=0,negative=0,neutral=0))
        row[item['outcome']]+=1
        row['policy']='Suspend reuse' if row['negative'] else 'Reuse may be proposed' if row['positive']>=2 else 'Follow-up pending'
    return result

def filtered(s,selected):
    ratings=review(s)
    return {k:v for k,v in selected.items() if not ratings.get(v['id'],{}).get('negative')}

def export(s):
    stats=review(s)
    return {k:dict(module=v['module'],text=v['text'],source='approved-'+v['id']) for k,v in learning.select(s,{}).items()
        if stats.get(v['id'],{}).get('policy')=='Reuse may be proposed'}

def validate_fresh(s,p):
    __import__('strategy').validate_preferences(s,p)
    if not p.get('learned'):return
    ratings=review(s)
    for key,item in p['learned'].items():
        check(item['at']>s.get('revoked',{}).get(key,0) and not ratings.get(item['id'],{}).get('negative'),'Applied preference revoked or rejected, Realign requirements')

