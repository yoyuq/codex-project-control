"""Owner approvals bind canonical UTF-8 messages. Private keys stay off the controller."""
import hashlib,json,re,secrets
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.exceptions import InvalidSignature
from meter import check

def encode(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()

def fingerprint(token):
    check(isinstance(token,str) and re.fullmatch('[0-9a-f]{64}',token),'需要本任期的 256 位随机凭据')
    return hashlib.sha256(token.encode()).hexdigest()

def access(s,token,epoch):
    check(type(epoch) is int and epoch==s['epoch'],'缺少任期或任期已过期')
    check(secrets.compare_digest(fingerprint(token),s['cap']),'当前总控未获授权')

def request(s,action,extra=None):
    check(action in ('approve','experience','integrate','rollback','takeover','discard','redirect'),'签署操作无效')
    r=s['rounds'][-1] if s['rounds'] else {}
    check(r or action in ('takeover','redirect'),'没有计划')
    obj=dict(domain='project-control/2.0-rc42',project=s['project'],root=s['root'],owner=s['owner'],
             controller=s['controller'],epoch=s['epoch'],action=action,rev=s['rev'],
             planHash=r.get('hash'),state=r.get('state'),version=s['versionId'],
             plan=r.get('plan'),candidate=r.get('proof',{}).get('files'))
    if s.get('mission'):
        obj.update(mission=s['mission'],exam=s.get('exam'),review=r.get('review'),reports=r.get('reports'))
    if r.get('peer'):obj['peer']=r['peer']
    if action=='redirect':
        obj.update(nextMission=extra,sequence=s['seq'])
    if action=='takeover':
        check(extra and extra['cap']!=s['cap'] and extra['controller']!=s['controller'],'接管须使用新身份与新凭据')
        obj['next']=extra
    return obj

def verify(s,action,signature,extra=None):
    data=encode(request(s,action,extra))
    check(isinstance(signature,str) and re.fullmatch('[0-9a-f]{128}',signature),'需要独立签署的 Ed25519 批准')
    try:Ed25519PublicKey.from_public_bytes(bytes.fromhex(s['owner'])).verify(bytes.fromhex(signature),data)
    except (InvalidSignature,ValueError):raise ValueError('批准不匹配或已过期') from None
    return hashlib.sha256(signature.encode()).hexdigest()

def transfer(c,s,epoch,sid,model,signature):
    check(epoch==s['epoch'] and sid.strip() and model.strip(),'无效交接')
    cap=fingerprint(c.token)
    receipt=verify(s,'takeover',signature,dict(controller=sid,model=model,cap=cap))
    check(not s.get('window'),'先结算原总控窗口')
    prior=s['controller']
    s.update(controller=sid,model=model,cap=cap,epoch=epoch+1)
    if s['rounds'] and s['rounds'][-1]['state']=='待体验':
        r=s['rounds'][-1]
        r['state']='已批准'
        r.setdefault('retiredProof',[]).append(r.pop('proof'))
        r.pop('candidate',None)
    for a in s['attempts'].values():
        if a['rev']==s['rev'] and a['state'] in ('待复验','复验通过','待接管') and s['rounds'][-1]['state']=='已批准':
            a['state']='待接管'
    s.setdefault('_detail',{}).update(previous=prior,current=sid,model=model,authorization=receipt)

