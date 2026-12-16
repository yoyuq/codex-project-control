"""Owner approvals bind canonical UTF-8 messages. Private keys stay off the controller."""
import hashlib,json,re,secrets
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.exceptions import InvalidSignature
from meter import check

def encode(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()

def fingerprint(token):
    check(isinstance(token,str) and re.fullmatch('[0-9a-f]{64}',token),'This term requires a 256 bit random credential')
    return hashlib.sha256(token.encode()).hexdigest()

def access(s,token,epoch):
    check(type(epoch) is int and epoch==s['epoch'],'Missing or expired term')
    check(secrets.compare_digest(fingerprint(token),s['cap']),'Current lead is not authorized')

def request(s,action,extra=None):
    check(action in ('approve','experience','integrate','rollback','takeover','discard','redirect'),'Invalid signing operation')
    r=s['rounds'][-1] if s['rounds'] else {}
    check(r or action in ('takeover','redirect'),'No plan')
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
        check(extra and extra['cap']!=s['cap'] and extra['controller']!=s['controller'],'Takeover requires a new identity and credentials')
        obj['next']=extra
    return obj

def verify(s,action,signature,extra=None):
    data=encode(request(s,action,extra))
    check(isinstance(signature,str) and re.fullmatch('[0-9a-f]{128}',signature),'Requires separately signed Ed25519 Approval')
    try:Ed25519PublicKey.from_public_bytes(bytes.fromhex(s['owner'])).verify(bytes.fromhex(signature),data)
    except (InvalidSignature,ValueError):raise ValueError('Approval expired or mismatched') from None
    return hashlib.sha256(signature.encode()).hexdigest()

def transfer(c,s,epoch,sid,model,signature):
    check(epoch==s['epoch'] and sid.strip() and model.strip(),'Invalid handoff')
    cap=fingerprint(c.token)
    receipt=verify(s,'takeover',signature,dict(controller=sid,model=model,cap=cap))
    check(not s.get('window'),'Close previous lead usage window first')
    prior=s['controller']
    s.update(controller=sid,model=model,cap=cap,epoch=epoch+1)
    if s['rounds'] and s['rounds'][-1]['state']=='Awaiting user evaluation':
        r=s['rounds'][-1]
        r['state']='Approved'
        r.setdefault('retiredProof',[]).append(r.pop('proof'))
        r.pop('candidate',None)
    for a in s['attempts'].values():
        if a['rev']==s['rev'] and a['state'] in ('Awaiting verification','Verification passed','Awaiting takeover') and s['rounds'][-1]['state']=='Approved':
            a['state']='Awaiting takeover'
    s.setdefault('_detail',{}).update(previous=prior,current=sid,model=model,authorization=receipt)

