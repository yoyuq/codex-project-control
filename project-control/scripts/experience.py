"""Only feedback attributed to a specific version can affect signed preference reuse."""
from core import check,dump,sha
import learning

def rate(c,body):
    with c.tx('采纳效果回访') as s:
        check(set(body)=={'version','key','outcome','source'} and body['outcome'] in ('positive','negative','neutral'),'回访字段错误')
        check(isinstance(body['source'],str) and 0<len(body['source'].strip())<=100,'需独立反馈编号')
        r=next((r for r in s['rounds'] if r.get('versionId')==body['version'] and r.get('published') and not r.get('rolledBack')),None)
        check(r,'缺少有效合入版本')
        signal=r['plan'].get('learned',{}).get(body['key'])
        check(signal and any(signal['module'] in ('*',t['module']) for t in r['plan']['tasks'].values()),'该版没有使用此偏好')
        rows=s.setdefault('ratings',[])
        check(not any(x['source']==body['source'] and x['key']==body['key'] for x in rows),'禁止重复回访')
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
        row['policy']='暂停沿用' if row['negative'] else '可提议复用' if row['positive']>=2 else '待回访'
    return result

def filtered(s,selected):
    ratings=review(s)
    return {k:v for k,v in selected.items() if not ratings.get(v['id'],{}).get('negative')}

def export(s):
    stats=review(s)
    return {k:dict(module=v['module'],text=v['text'],source='approved-'+v['id']) for k,v in learning.select(s,{}).items()
        if stats.get(v['id'],{}).get('policy')=='可提议复用'}

def validate_fresh(s,p):
    __import__('strategy').validate_preferences(s,p)
    if not p.get('learned'):return
    ratings=review(s)
    for key,item in p['learned'].items():
        check(item['at']>s.get('revoked',{}).get(key,0) and not ratings.get(item['id'],{}).get('negative'),'采纳的偏好已被撤销或否决，请重新对齐')

