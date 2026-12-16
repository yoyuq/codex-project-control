"""Independent reviewer attestation. Does not grant execution permission."""
from core import check,sha,dump
import authority,re
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.exceptions import InvalidSignature
def required(s,p):
    return bool(p.get('peerKey') or (s.get('mission') and (p['risk']!='普通' or p.get('migration') or p.get('breaking'))))
def validate(s,p):
    if not required(s,p):return
    k=p.get('peerKey','')
    check(re.fullmatch('[a-f0-9]{64}',k) and k not in (s['owner'],'00'*32,'01'+'00'*31),'需要已核对的独立复核者公钥')
def request(s,v):
    r=s['rounds'][-1]
    p=r['plan']
    check(required(s,p) and r['state']=='待确认','不在待复核状态')
    validate(s,p)
    check(set(v)=={'verdict','reason','coverage'} and v['verdict'] in ('accept','reject') and 0<len(v['reason'].strip())<=400,'无效复核结论')
    check(set(v['coverage'])==set(p['requirements']) and all(type(x)==bool for x in v['coverage'].values()),'缺需求检查')
    if v['verdict']=='accept':check(all(v['coverage'].values()),'有未通过需求')
    return dict(domain='project-control/2.0-rc9',action='peer',owner=p['peerKey'],project=s['project'],epoch=s['epoch'],controller=s['controller'],version=s['versionId'],planHash=r['hash'],decision=v,goal=p['goal'],requirements=p['requirements'],tasks=p['tasks'])
def submit(c,v,sig):
    with c.tx('独立拆分复核') as s:
        req=request(s,v)
        try:Ed25519PublicKey.from_public_bytes(bytes.fromhex(req['owner'])).verify(bytes.fromhex(sig),authority.encode(req))
        except (InvalidSignature,ValueError):raise ValueError('复核签名不符') from None
        r=s['rounds'][-1]
        check(not r.get('peer') or r['peer']['epoch']!=s['epoch'],'本任期已有复核意见')
        r['peer']=dict(epoch=s['epoch'],plan=r['hash'],decision=v,signature=sig)
        if v['verdict']=='reject':r['state']='已暂停'
        s['_detail']=dict(verdict=v['verdict'],hash=r['hash'],reference=sha(sig.encode()))
def guard(s):
    if not s['rounds']:return
    r=s['rounds'][-1]
    if required(s,r['plan']):
        x=r.get('peer',{})
        check(x.get('epoch')==s['epoch'] and x.get('plan')==r['hash'] and x['decision']['verdict']=='accept','待独立复核')
        req=request(s,x['decision'])
        try:Ed25519PublicKey.from_public_bytes(bytes.fromhex(req['owner'])).verify(bytes.fromhex(x['signature']),authority.encode(req))
        except (ValueError,InvalidSignature):raise ValueError('独立复核凭据失效') from None

