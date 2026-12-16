"""Recoverable workspace promotion. No destructive Git operations."""
from core import local,stamp,check,scan,sha,dump,uid,now
import authority,os,base64

def ensure_head(c,s):
    check(not s.get('journal'),'Merge or rollback unfinished, First run recover')
    check(stamp(c.root,s['head'])==s['head'],'Merged file drift, Check workspace first')

def read_image(root,files):
    result={}
    for name,expected in files.items():
        p=local(root,name)
        body=p.read_bytes() if p.exists() else None
        check((sha(body) if body is not None else None)==expected,'File changed while reading '+name)
        result[name]=base64.b64encode(body).decode() if body is not None else None
    return result

def image_hash(image):
    return {k:sha(base64.b64decode(v)) if v is not None else None for k,v in image.items()}

def install(root,name,encoded,before,after):
    p=local(root,name)
    current=stamp(root,[name])[name]
    if current==after:return
    check(current==before,'Workspace conflict '+name)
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
        check(stamp(root,[name])[name]==before,'Workspace changed before commit')
        os.replace(tmp,p)
    finally:tmp.unlink(missing_ok=True)

def begin(c,h,epoch,signature,reverse=False):
    action='rollback' if reverse else 'integrate'
    with c.tx('Prepare rollback' if reverse else 'Prepare merge') as s:
        authority.access(s,c.token,epoch)
        ensure_head(c,s)
        r=s['rounds'][-1]
        check(r['hash']==h and r['state']=='Accepted' and bool(r.get('published'))==reverse,'Version state mismatch')
        if reverse or r['plan'].get('integration')!='workspace':
            auth=authority.verify(s,action,signature)
        else:auth=r['approval']
        names={f for t in r['plan']['tasks'].values() for f in t['writes']}
        expected=r['published'] if reverse else r['base']
        check(stamp(c.root,expected)==expected,'Workspace changed, Overwrite refused')
        if reverse:
            check(r['versionId']==s['versionId'],'Only current version can be rolled back')
            dest=r['backup']
            check(image_hash(dest)=={n:r['base'][n] for n in names},'Backup verification failed')
        else:
            c.check_binding(s,r)
            __import__('integration').require(c,r)
            from pathlib import Path
            candidate=Path(r['candidate'])
            check(candidate.is_dir() and not candidate.is_symlink() and not candidate.is_junction()
                  and scan(candidate)==r['proof']['files'],'Integration candidate expired')
            dest=read_image(candidate,{n:r['proof']['files'][n] for n in names})
        original=read_image(c.root,{n:expected[n] for n in names})
        s['journal']=dict(action=action,hash=h,before=original,after=dest,auth=auth,
                          unchanged={n:v for n,v in {**s['head'],**expected}.items() if n not in names})
        s['_detail']=dict(action=action,hash=h,authorization=auth,files=sorted(names))
    return recover(c,h,epoch)

def recover(c,h,epoch,abort=False):
    with c.tx('Cancel pending action' if abort else 'Commit version') as s:
        authority.access(s,c.token,epoch)
        j=s.get('journal')
        check(j and j['hash']==h,'No matching recovery record')
        r=s['rounds'][-1]
        before,after=(j['after'],j['before']) if abort else (j['before'],j['after'])
        old,new=image_hash(before),image_hash(after)
        check(abort or stamp(c.root,j['unchanged'])==j['unchanged'],'Other inputs changed, Review or cancel')
        live=stamp(c.root,new)
        check(all(live[n] in (new[n],old[n]) for n in new),'Other edits exist, Overwrite refused')
        for n in sorted(new):install(c.root,n,after[n],old[n],new[n])
        check(stamp(c.root,new)==new,'Post-merge verification failed')
        if not abort:
            check(stamp(c.root,j['unchanged'])==j['unchanged'],'Inputs changed during merge')
            if j['action']=='integrate':
                s['versionId']=sha(dump([s['versionId'],h,new]).encode())
                r.update(previousHead=s['head'],backup=before,published={**r['base'],**new},
                         versionId=s['versionId'],integrated=now(),integrationApproval=j['auth'])
                s['head']={**s['head'],**new}
            else:
                s.update(head=r['previousHead'],versionId=r['parent'])
                r.update(state='Rolled back',acceptedSnapshot=False,rolledBack=now(),rollbackApproval=j['auth'])
        s['_detail']=dict(action=j['action'],hash=h,version=s['versionId'],abort=abort)
        del s['journal']
        return s['versionId']

