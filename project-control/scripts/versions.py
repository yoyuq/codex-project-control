"""Recoverable workspace promotion. No destructive Git operations."""
from core import local,stamp,check,scan,sha,dump,uid,now
import authority,os,base64

def ensure_head(c,s):
    check(not s.get('journal'),'有未完成合入或回退，请先 recover')
    check(stamp(c.root,s['head'])==s['head'],'已合入文件漂移，请先核对工作区')

def read_image(root,files):
    result={}
    for name,expected in files.items():
        p=local(root,name)
        body=p.read_bytes() if p.exists() else None
        check((sha(body) if body is not None else None)==expected,'读取时文件变化 '+name)
        result[name]=base64.b64encode(body).decode() if body is not None else None
    return result

def image_hash(image):
    return {k:sha(base64.b64decode(v)) if v is not None else None for k,v in image.items()}

def install(root,name,encoded,before,after):
    p=local(root,name)
    current=stamp(root,[name])[name]
    if current==after:return
    check(current==before,'工作区冲突 '+name)
    if encoded is None:
        p.unlink()
        return
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_name('.control-'+uid()+'.tmp')
    with tmp.open('xb') as f:
        f.write(base64.b64decode(encoded))
        f.flush()
        os.fsync(f.fileno())
    try:
        check(stamp(root,[name])[name]==before,'提交前工作区变化')
        os.replace(tmp,p)
    finally:tmp.unlink(missing_ok=True)

def begin(c,h,epoch,signature,reverse=False):
    action='rollback' if reverse else 'integrate'
    with c.tx('准备回退' if reverse else '准备合入') as s:
        authority.access(s,c.token,epoch)
        ensure_head(c,s)
        r=s['rounds'][-1]
        check(r['hash']==h and r['state']=='已验收' and bool(r.get('published'))==reverse,'版本状态不匹配')
        if reverse or r['plan'].get('integration')!='workspace':
            auth=authority.verify(s,action,signature)
        else:auth=r['approval']
        names={f for t in r['plan']['tasks'].values() for f in t['writes']}
        expected=r['published'] if reverse else r['base']
        check(stamp(c.root,expected)==expected,'工作区变化，拒绝覆盖')
        if reverse:
            check(r['versionId']==s['versionId'],'只能回退当前版本')
            dest=r['backup']
            check(image_hash(dest)=={n:r['base'][n] for n in names},'备份校验失败')
        else:
            c.check_binding(s,r)
            __import__('integration').require(c,r)
            from pathlib import Path
            candidate=Path(r['candidate'])
            check(candidate.is_dir() and not candidate.is_symlink() and not candidate.is_junction()
                  and scan(candidate)==r['proof']['files'],'集成候选过期')
            dest=read_image(candidate,{n:r['proof']['files'][n] for n in names})
        original=read_image(c.root,{n:expected[n] for n in names})
        s['journal']=dict(action=action,hash=h,before=original,after=dest,auth=auth,
                          unchanged={n:v for n,v in {**s['head'],**expected}.items() if n not in names})
        s['_detail']=dict(action=action,hash=h,authorization=auth,files=sorted(names))
    return recover(c,h,epoch)

def recover(c,h,epoch,abort=False):
    with c.tx('撤销未完成操作' if abort else '提交版本') as s:
        authority.access(s,c.token,epoch)
        j=s.get('journal')
        check(j and j['hash']==h,'无匹配恢复记录')
        r=s['rounds'][-1]
        before,after=(j['after'],j['before']) if abort else (j['before'],j['after'])
        old,new=image_hash(before),image_hash(after)
        check(abort or stamp(c.root,j['unchanged'])==j['unchanged'],'其他输入变化，请核对或撤销')
        live=stamp(c.root,new)
        check(all(live[n] in (new[n],old[n]) for n in new),'存在其他修改，拒绝覆盖')
        for n in sorted(new):install(c.root,n,after[n],old[n],new[n])
        check(stamp(c.root,new)==new,'合入后核对失败')
        if not abort:
            check(stamp(c.root,j['unchanged'])==j['unchanged'],'合入期间输入变化')
            if j['action']=='integrate':
                s['versionId']=sha(dump([s['versionId'],h,new]).encode())
                r.update(previousHead=s['head'],backup=before,published={**r['base'],**new},
                         versionId=s['versionId'],integrated=now(),integrationApproval=j['auth'])
                s['head']={**s['head'],**new}
            else:
                s.update(head=r['previousHead'],versionId=r['parent'])
                r.update(state='已回退',acceptedSnapshot=False,rolledBack=now(),rollbackApproval=j['auth'])
        s['_detail']=dict(action=j['action'],hash=h,version=s['versionId'],abort=abort)
        del s['journal']
        return s['versionId']

